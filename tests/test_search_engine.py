import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import scripts.page_extractor as page_extractor

from scripts.database import initialize
from bs4 import BeautifulSoup
from scripts.page_extractor import (public_http_url, extract_structured_data, ensure_schema, store_fetch, source_type_for_url, extract_commercial_terms, robots_allowed, extract_pdf_text, ocr_image_text, extract_commercial_signals, _image_candidates, apply_price_evidence_quality_rules)
from scripts.search_engine_v2 import (
    ACTIVE_ENGINES, canonical, save, score_result, classify_result, detect_product_category, bing_html, select_daily_queries, connect
)


class ProductActivationTests(unittest.TestCase):
    def test_product_activation_defaults_to_closed_and_rejects_unknown_ids(self):
        import json
        from scripts.product_config import load_active_products
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "active_products.json"
            path.write_text(json.dumps({"enabled": False, "active_products": ["sugar"]}), encoding="utf-8")
            self.assertEqual(load_active_products(path), set())
            path.write_text(json.dumps({"enabled": True, "active_products": []}), encoding="utf-8")
            self.assertEqual(load_active_products(path), set())
            path.write_text(json.dumps({"enabled": True, "active_products": ["sugar"]}), encoding="utf-8")
            self.assertEqual(load_active_products(path), {"sugar"})
            path.write_text(json.dumps({"enabled": True, "active_products": ["not_a_real_product"]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_active_products(path)

    def test_search_engine_run_makes_no_network_call_without_active_products(self):
        import scripts.search_engine_v2 as engine
        with patch.object(engine, "load_active_products", return_value=set()):
            with patch.dict(engine.ACTIVE_ENGINES, {"blocked": Mock(side_effect=AssertionError("network called"))}):
                self.assertIsNone(engine.run(["فروش عمده شکر"]))

class DatabaseTests(unittest.TestCase):
    def test_page_fetch_registers_source_and_classifies_origin_not_seller(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "radar.db"
            con = sqlite3.connect(db_path)
            ensure_schema(con)
            url = "https://t.me/s/public_sugar_channel"
            with patch.dict("os.environ", {"GITHUB_RUN_ID": "run-123", "GITHUB_RUN_ATTEMPT": "2"}):
                store_fetch(con, url, "http_200", {
                    "url": url,
                    "domain": "t.me",
                    "title": "فروش شکر عمده",
                    "seller": "شرکت پخش نمونه"
                })
            row = con.execute(
                "SELECT source_type,source_name,status FROM sources WHERE url=?",
                (url,)
            ).fetchone()
            self.assertEqual(row, ("social_platform", "t.me", "http_200"))
            run_identity = con.execute(
                "SELECT run_id,run_attempt FROM page_fetches WHERE url=?",
                (url,)
            ).fetchone()
            self.assertEqual(run_identity, ("run-123", "2"))
            con.close()
        self.assertEqual(
            source_type_for_url("https://buskool.com/sugar"),
            "marketplace_or_directory"
        )
        self.assertEqual(
            source_type_for_url("https://factory.example.ir/contact"),
            "business_website"
        )
        self.assertEqual(
            source_type_for_url("https://www.ilna.ir/news/1"),
            "news_publisher"
        )
        self.assertEqual(
            source_type_for_url("https://ensani.ir/fa/article/1"),
            "research_publisher"
        )

    def test_placeholder_seller_names_are_not_verified_identities(self):
        self.assertFalse(page_extractor.is_valid_seller_identity("https://supplier.example", "Unknown"))
        self.assertFalse(page_extractor.is_valid_seller_identity("https://supplier.example", "نامشخص"))
        self.assertTrue(page_extractor.is_valid_seller_identity("https://supplier.example", "شرکت نمونه"))

    def test_hospital_and_clinic_names_are_not_verified_as_sugar_sellers(self):
        for name in (
            "بیمارستان نمونه",
            "درمانگاه مرکزی",
            "کلینیک تخصصی",
            "City General Hospital",
            "Central Medical Center",
        ):
            with self.subTest(name=name):
                self.assertFalse(
                    page_extractor.is_valid_seller_identity(
                        "https://example.org", name
                    )
                )
        # Do not reject ordinary commercial entities merely for being unfamiliar.
        self.assertTrue(
            page_extractor.is_valid_seller_identity(
                "https://example.org", "شرکت پخش نمونه"
            )
        )

    def test_platform_brand_matching_handles_zero_width_joiners(self):
        self.assertTrue(
            page_extractor.is_platform_brand_seller(
                "https://www.parscenter.com/Products/Sugar",
                "پارس‌سنتر"
            )
        )
        self.assertFalse(
            page_extractor.is_platform_brand_seller(
                "https://www.parscenter.com/Products/Sugar",
                "شرکت نمونه شکر"
            )
        )
        self.assertTrue(
            page_extractor.is_platform_brand_seller(
                "https://parsiano.ir/listing/sugar",
                "پارسیانو | سامانه خرید و فروش محصولات کشاورزی"
            )
        )

    def test_only_verified_domestic_seller_price_enters_price_history(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "radar.db"
            con = sqlite3.connect(db_path)
            page_extractor.ensure_schema(con)
            result = {
                "url": "https://supplier.example.ir/sugar",
                "domain": "supplier.example.ir",
                "title": "شرکت نمونه فروش شکر",
                "seller": "شرکت نمونه",
                "products": ["شکر"],
                "structured_offers": [],
                "prices": ["هر کیلو شکر ۱۸۰,۰۰۰ تومان"],
                "commercial_terms": {},
                "visual_evidence": [],
                "commercial_signals": {
                    "iran_local_presence": True,
                    "source_is_not_supplier": False,
                    "seller_identity_verified": True
                },
                "normalized_prices": [{
                    "product": "شکر",
                    "amount": 180000,
                    "currency": "IRR_TOMAN",
                    "unit": "kg",
                    "raw_evidence": "هر کیلو شکر ۱۸۰,۰۰۰ تومان",
                    "review_required": False,
                    "review_reasons": [],
                    "confidence": 0.92
                }]
            }
            page_extractor.store_fetch(con, result["url"], "http_200", result)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0], 1)
            row = con.execute(
                "SELECT seller,currency,unit,quality_status FROM price_history"
            ).fetchone()
            self.assertEqual(row, ("شرکت نمونه", "IRR_TOMAN", "kg", "trusted"))
            con.close()

    def test_store_fetch_never_trusts_publisher_prices_even_with_spoofed_signals(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            url = "https://www.ilna.ir/news/sugar"
            result = {
                "url": url, "domain": "www.ilna.ir", "seller": "شرکت نمونه",
                "products": ["شکر"],
                "commercial_signals": {
                    "iran_local_presence": True,
                    "source_is_not_supplier": False,
                    "seller_identity_verified": True
                },
                "normalized_prices": [{
                    "amount": 180000, "currency": "IRR_TOMAN", "unit": "kg",
                    "raw_evidence": "هر کیلو شکر ۱۸۰,۰۰۰ تومان",
                    "confidence": 0.95
                }]
            }
            page_extractor.store_fetch(con, url, "http_200", result)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0], 0)
            evidence = con.execute(
                "SELECT review_required,review_reasons FROM price_evidence"
            ).fetchone()
            self.assertEqual(evidence[0], 1)
            self.assertIn("source_is_not_supplier", evidence[1])
            con.close()

    def test_store_fetch_rejects_marketplace_brand_as_seller_identity(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            url = "https://buskool.com/listing/sugar"
            result = {
                "url": url, "domain": "buskool.com", "seller": "باسکول",
                "products": ["شکر"],
                "commercial_signals": {
                    "iran_local_presence": True,
                    "source_is_not_supplier": False,
                    "seller_identity_verified": True
                },
                "normalized_prices": [{
                    "amount": 180000, "currency": "IRR_TOMAN", "unit": "kg",
                    "raw_evidence": "هر کیلو شکر ۱۸۰,۰۰۰ تومان",
                    "confidence": 0.95
                }]
            }
            page_extractor.store_fetch(con, url, "http_200", result)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0], 0)
            evidence = con.execute(
                "SELECT review_required,review_reasons FROM price_evidence"
            ).fetchone()
            self.assertEqual(evidence[0], 1)
            self.assertIn("seller_identity_unverified", evidence[1])
            con.close()

    def test_store_fetch_keeps_named_local_marketplace_seller_eligible(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            url = "https://buskool.com/listing/sugar-123"
            result = {
                "url": url, "domain": "buskool.com", "seller": "شرکت پخش نمونه",
                "products": ["شکر"],
                "commercial_signals": {
                    "iran_local_presence": True,
                    "source_is_not_supplier": False,
                    "seller_identity_verified": True
                },
                "normalized_prices": [{
                    "amount": 180000, "currency": "IRR_TOMAN", "unit": "kg",
                    "raw_evidence": "هر کیلو شکر ۱۸۰,۰۰۰ تومان",
                    "confidence": 0.95
                }]
            }
            page_extractor.store_fetch(con, url, "http_200", result)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0], 1)
            con.close()

    def test_hospital_phone_is_retained_as_raw_data_but_not_supplier_contact(self):
        import json
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            url = "https://hospital.example.org/contact"
            page_extractor.store_fetch(con, url, "http_200", {
                "url": url,
                "domain": "hospital.example.org",
                "title": "بیمارستان نمونه",
                "seller": "بیمارستان نمونه",
                "phones": ["02112345678"],
                "products": ["شکر"],
                "commercial_signals": {
                    "iran_local_presence": True,
                    "supplier_roles": ["wholesaler"],
                    "bulk_or_tonnage_claim": True
                },
                "normalized_prices": []
            })
            row = con.execute(
                "SELECT phones,commercial_signals,seller FROM page_fetches WHERE url=?",
                (url,)
            ).fetchone()
            self.assertIn("02112345678", json.loads(row[0]))
            signals = json.loads(row[1])
            self.assertFalse(signals["seller_identity_verified"])
            self.assertFalse(signals["supplier_contact_eligible"])
            self.assertEqual(
                signals["contact_identity_status"],
                "not_verified_as_supplier_contact"
            )
            self.assertEqual(row[2], "بیمارستان نمونه")
            con.close()

    def test_legacy_publisher_and_aggregator_pages_are_not_sellers(self):
        import json
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            old_signals = json.dumps({
                "iran_local_presence": True,
                "iran_local_presence_evidence": ["iranian_country_domain"],
                "supplier_roles": ["manufacturer", "distributor"],
                "primary_supply_chain_candidate": True
            })
            for url, seller in (
                ("https://www.snn.ir/news/1", "خبرگزاری دانشجو"),
                ("https://alanchand.com/price/sugar", "AlanChand")
            ):
                con.execute("""
                    INSERT INTO page_fetches(url,seller,normalized_prices,commercial_signals)
                    VALUES(?,?,?,?)
                """, (url, seller, "[]", old_signals))
                con.execute("""
                    INSERT INTO sources(url,source_type,source_name)
                    VALUES(?,?,?)
                """, (url, "business_website", "old-source-type"))
            page_extractor.migrate_non_supplier_page_records(con)
            rows = con.execute("""
                SELECT url,seller,commercial_signals FROM page_fetches ORDER BY url
            """).fetchall()
            self.assertEqual(rows[0][1], "")
            self.assertEqual(rows[1][1], "")
            for _, _, raw in rows:
                signals = json.loads(raw)
                self.assertTrue(signals["source_is_not_supplier"])
                self.assertFalse(signals["iran_local_presence"])
                self.assertEqual(signals["supplier_roles"], [])
            source_types = {
                row[0]: row[1] for row in con.execute(
                    "SELECT url,source_type FROM sources"
                )
            }
            self.assertEqual(source_types["https://www.snn.ir/news/1"], "news_publisher")
            self.assertEqual(source_types["https://alanchand.com/price/sugar"], "price_aggregator")
            con.close()

    def test_legacy_price_history_is_quarantined_or_corrected(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(Path(tmp) / "radar.db")
            page_extractor.ensure_schema(con)
            con.execute("""
                INSERT INTO price_evidence
                (url,seller,product,amount,currency,unit,raw_evidence,confidence,review_required)
                VALUES(?,?,?,?,?,?,?,?,0)
            """, (
                "https://shop.example/sugar", "Shop", "شکر دانه ریز",
                7110000, "IRR_TOMAN", "kg",
                "گلوکز زرنام گالن ۴۵ کیلوگرمی ۷,۱۱۰,۰۰۰ تومان", 0.92
            ))
            con.execute("""
                INSERT INTO price_history(product,seller,price,currency,unit,source_url)
                VALUES(?,?,?,?,?,?)
            """, ("شکر دانه ریز", "Shop", 7110000, "IRR_TOMAN", "kg",
                  "https://shop.example/sugar"))
            con.execute("""
                INSERT INTO price_evidence
                (url,seller,product,amount,currency,unit,raw_evidence,confidence,review_required)
                VALUES(?,?,?,?,?,?,?,?,0)
            """, (
                "https://shop.example/sugar", "Shop", "شکر دانه ریز",
                8850000, "IRR_TOMAN", "kg",
                "پودر شکر کیسه ۵۰ کیلویی ۸,۸۵۰,۰۰۰ تومان", 0.92
            ))
            con.execute("""
                INSERT INTO price_history(product,seller,price,currency,unit,source_url)
                VALUES(?,?,?,?,?,?)
            """, ("شکر دانه ریز", "Shop", 8850000, "IRR_TOMAN", "kg",
                  "https://shop.example/sugar"))
            page_extractor.quarantine_legacy_price_evidence(con)
            rows = con.execute("""
                SELECT amount,unit,review_required FROM price_evidence ORDER BY amount
            """).fetchall()
            self.assertEqual(rows[0], (7110000.0, "kg", 1))
            self.assertEqual(rows[1], (8850000.0, "50kg_bag", 0))
            history = con.execute("""
                SELECT price,unit,quality_status FROM price_history ORDER BY price
            """).fetchall()
            self.assertEqual(history[0], (7110000.0, "kg", "needs_review"))
            self.assertEqual(history[1], (8850000.0, "50kg_bag", "trusted"))
            con.close()

    def test_schema_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "nested" / "radar.db"
            con = initialize(db_path)
            names = {
                row[0] for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertTrue({
                "search_results", "search_runs", "result_sources"
            } <= names)
            run_columns = {
                row[1] for row in con.execute("PRAGMA table_info(search_runs)")
            }
            self.assertTrue({"run_id", "run_attempt"} <= run_columns)
            con.close()

            import scripts.search_engine_v2 as engine
            old_db = engine.DB
            engine.DB = db_path
            try:
                self.assertTrue(save(
                    "q", "فروش شکر عمده",
                    "https://example.com/item?id=7&utm_source=x",
                    "قیمت شکر تناژ", "test"
                ))
                self.assertFalse(save(
                    "q2", "فروش شکر عمده",
                    "https://example.com/item?id=7",
                    "قیمت شکر تناژ", "test"
                ))
                con = __import__("sqlite3").connect(db_path)
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM search_results").fetchone()[0],
                    1
                )
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM result_sources").fetchone()[0],
                    2
                )
                con.close()
            finally:
                engine.DB = old_db

    def test_duplicate_merge_preserves_best_lead_evidence(self):
        import sqlite3
        import scripts.search_engine_v2 as engine
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "radar.db"
            old_db = engine.DB
            engine.DB = db_path
            try:
                url = "https://supplier.example.com/listing/99"
                self.assertTrue(save(
                    "sugar supplier", "Brazilian ICUMSA 45 sugar exporter",
                    url, "Bulk quotation FOB Santos metric ton; Iran stock; +989121234567", "test"
                ))
                self.assertFalse(save(
                    "general", "Unrelated article about university sports",
                    url, "General information only", "test2"
                ))
                con = sqlite3.connect(db_path)
                row = con.execute(
                    "SELECT title,quality_status FROM search_results WHERE url=?",
                    (url,)
                ).fetchone()
                con.close()
                self.assertEqual(row[0], "Brazilian ICUMSA 45 sugar exporter")
                self.assertEqual(row[1], "high_potential")
            finally:
                engine.DB = old_db

    def test_canonical_keeps_identity_query(self):
        self.assertEqual(
            canonical("https://EXAMPLE.com/item/?id=42&utm_source=ad#top"),
            "https://example.com/item?id=42"
        )

    def test_canonical_unwraps_google_redirect(self):
        self.assertEqual(
            canonical("https://www.google.com/url?q=https%3A%2F%2Fexample.com%2Fitem%3Fid%3D5"),
            "https://example.com/item?id=5"
        )

    def test_canonical_rejects_non_http(self):
        self.assertEqual(canonical("javascript:alert(1)"), "")

    def test_relevance_scoring_prefers_supplier_results(self):
        score, reason, domain = score_result(
            "فروش شکر برزیلی عمده",
            "قیمت تناژ مستقیم واردکننده",
            "https://supplier.example.ir/listing/12"
        )
        self.assertGreater(score, 0)
        self.assertIn("شکر", reason)
        self.assertEqual(domain, "supplier.example.ir")

    def test_classifies_commercial_sugar_leads(self):
        status, reason = classify_result(
            "فروش شکر برزیلی عمده تناژ", "قیمت هر تن، تأمین مستقیم",
            "https://supplier.example.com/sugar", 18
        )
        self.assertEqual(status, "review")
        self.assertEqual(reason, "supplier_candidate_location_requires_verification")

    def test_search_provider_challenges_are_not_reported_as_empty_results(self):
        from scripts.search_engine_v2 import provider_challenge_reason
        self.assertIn(
            "unfortunately, bots use",
            provider_challenge_reason("Unfortunately, bots use DuckDuckGo too.")
        )
        self.assertIn(
            "anubis could not load",
            provider_challenge_reason("Anubis could not load its JavaScript.")
        )
        self.assertEqual(provider_challenge_reason("No results found"), "")

    def test_sugar_query_does_not_promote_other_product_category(self):
        from scripts.search_engine_v2 import score_result
        score, _, _ = score_result(
            "کارخانه تولید نبات عمده تبریز",
            "فروش مستقیم نبات و نبات چوبی",
            "https://advieh.example.ir/nabat",
            expected_category="sugar"
        )
        self.assertEqual(score, 0)
        status, reason = classify_result(
            "کارخانه تولید نبات عمده تبریز",
            "فروش مستقیم نبات و نبات چوبی",
            "https://advieh.example.ir/nabat",
            35,
            expected_category="sugar"
        )
        self.assertEqual(status, "low_relevance")
        self.assertEqual(reason, "query_product_mismatch_expected_sugar")

    def test_iran_locality_evidence_upgrades_local_supplier_candidate(self):
        from scripts.search_engine_v2 import iran_locality_evidence
        evidence = iran_locality_evidence(
            "فروش شکر وارداتی عمده تماس 02188776655",
            "https://supplier.example.ir/sugar"
        )
        self.assertIn("iranian_business_domain", evidence)
        status, reason = classify_result(
            "فروش شکر وارداتی عمده", "پخش مستقیم موجودی انبار",
            "https://supplier.example.ir/sugar", 18
        )
        self.assertEqual(status, "high_potential")
        self.assertIn("iran_locality_evidence", reason)

    def test_city_mention_and_marketplace_domain_do_not_prove_seller_location(self):
        from scripts.search_engine_v2 import iran_locality_evidence
        evidence = iran_locality_evidence(
            "خبر فروش شکر در تهران و اصفهان، ارسال به سراسر ایران",
            "https://divar.ir/v/sugar"
        )
        self.assertEqual(evidence, [])

    def test_explicit_business_location_context_is_locality_evidence(self):
        from scripts.search_engine_v2 import iran_locality_evidence
        evidence = iran_locality_evidence(
            "شرکت مستقر در تهران، دفتر مرکزی و واحد فروش",
            "https://supplier.example.com/contact"
        )
        self.assertIn("iran_business_location_context", evidence)

    def test_legacy_search_rows_reclassify_news_and_price_aggregators(self):
        import sqlite3
        from scripts.search_engine_v2 import reclassify_known_non_supplier_results
        con = sqlite3.connect(":memory:")
        con.execute("""
            CREATE TABLE search_results(
                id INTEGER PRIMARY KEY,title TEXT,snippet TEXT,url TEXT,
                relevance_score INTEGER,product_category TEXT,
                quality_status TEXT,quality_reason TEXT,relevance_reason TEXT
            )
        """)
        con.executemany("""
            INSERT INTO search_results
            (id,title,snippet,url,relevance_score,product_category,
             quality_status,quality_reason,relevance_reason)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, [
            (1, "عرضه شکر در بازار", "فروش شکر عمده", "https://snn.ir/news/1",
             45, "sugar", "high_potential", "old", "old"),
            (2, "قیمت شکر خام امروز", "قیمت لحظه‌ای شکر", "https://alanchand.com/sugar",
             42, "sugar", "high_potential", "old", "old"),
            (3, "فروش شکر عمده", "تأمین مستقیم شکر", "https://supplier.example.ir/sugar",
             40, "sugar", "high_potential", "old", "old"),
        ])
        self.assertEqual(reclassify_known_non_supplier_results(con), 2)
        rows = {
            row[0]: (row[1], row[2])
            for row in con.execute("SELECT id,quality_status,quality_reason FROM search_results")
        }
        self.assertEqual(rows[1], ("review", "news_publisher_not_supplier"))
        self.assertEqual(rows[2], ("review", "price_aggregator_not_supplier"))
        self.assertEqual(rows[3][0], "high_potential")
        con.close()

    def test_marketplace_listing_is_review_until_vendor_identity_is_extracted(self):
        status, reason = classify_result(
            "خرید عمده شکر سفید ۵۰ کیلویی",
            "فروش شکر عمده از غرفه‌داران",
            "https://basalam.com/cat/grocery/sugar", 48,
            expected_category="sugar"
        )
        self.assertEqual(status, "review")
        self.assertEqual(reason, "marketplace_listing_requires_vendor_identity")

    def test_news_publisher_ir_domain_is_not_seller_locality(self):
        from scripts.search_engine_v2 import iran_locality_evidence
        evidence = iran_locality_evidence(
            "خبر اقتصادی درباره عرضه شکر در تهران",
            "https://www.ilna.ir/news/sugar"
        )
        self.assertNotIn("iranian_business_domain", evidence)

    def test_multilingual_icumsa_and_trade_scoring(self):
        score, reason, domain = score_result(
            "Brazilian ICUMSA 45 VHP sugar exporter",
            "Bulk quotation FOB Santos, 12,500 metric tons",
            "https://exporter.example.com/offer/45"
        )
        self.assertGreaterEqual(score, 12)
        self.assertIn("icumsa", reason.lower())
        status, _ = classify_result(
            "Brazilian ICUMSA 45 VHP sugar exporter",
            "Bulk quotation FOB Santos, 12,500 metric tons",
            "https://exporter.example.com/offer/45", score
        )
        self.assertEqual(status, "review")
        self.assertEqual(_, "supplier_candidate_location_requires_verification")

    def test_short_english_tokens_do_not_create_false_positive(self):
        score, _, _ = score_result(
            "Ten years of research about a sugar substitute",
            "Content about sports and university education",
            "https://example.com/article"
        )
        self.assertLessEqual(score, 0)

    def test_does_not_promote_incidental_keyword_match(self):
        status, reason = classify_result(
            "مقاله آموزشی درباره شکر", "اطلاعات عمومی و دستور تهیه",
            "https://example.com/blog", 1
        )
        self.assertIn(status, {"low_relevance", "irrelevant"})

    def test_import_export_and_origin_terms_never_hard_exclude_queries(self):
        from scripts.search_engine_v2 import is_domestic_scope_query
        for query in (
            "فروش شکر وارداتی موجودی انبار تهران",
            "کارخانه ایرانی شکر صادراتی کیفیت بالا",
            "Brazil sugar exporter FOB Santos CIF",
            "bulk sugar exporter metric ton quotation",
            "فروش برنج پاکستانی عمده ایران"
        ):
            self.assertTrue(is_domestic_scope_query(query), query)
        self.assertFalse(is_domestic_scope_query("   "))

    def test_daily_rotation_does_not_drop_import_export_queries(self):
        selected = select_daily_queries([
            "فروش شکر عمده ایران قیمت تناژ",
            "Brazil sugar exporter FOB Santos",
            "Iran rice wholesale warehouse price",
            "global wheat exporter CIF quotation"
        ], day=date(2026, 12, 25), daily_limit=50)
        self.assertEqual(len(selected), 4)

    def test_active_providers_cover_all_configured_nonblocked_search_engines(self):
        self.assertEqual(
            set(ACTIVE_ENGINES),
            {"bing", "google_news", "duckduckgo", "yahoo", "startpage", "ecosia"}
        )
        self.assertNotIn("mojeek", ACTIVE_ENGINES)  # Known HTTP 403 from hosted runner.

    def test_private_and_local_urls_are_blocked(self):
        self.assertFalse(public_http_url("http://127.0.0.1/admin"))
        self.assertFalse(public_http_url("http://localhost/"))
        self.assertFalse(public_http_url("file:///etc/passwd"))
        self.assertFalse(public_http_url("http://192.168.1.1/"))

    def test_contact_page_discovery_prioritizes_contact_sales_and_about_links(self):
        soup = BeautifulSoup("""
            <a href="/contact-us">Contact us</a>
            <a href="/sales">واحد فروش</a>
            <a href="/about">درباره شرکت</a>
            <a href="https://other.example/contact">تماس با ما</a>
            <a href="/products">محصولات</a>
        """, "html.parser")
        from scripts.page_extractor import discover_contact_pages
        found = discover_contact_pages(soup, "https://factory.example.com/", max_pages=3)
        self.assertEqual(len(found), 3)
        self.assertTrue(all(url.startswith("https://factory.example.com/") for url in found))
        self.assertNotIn("https://other.example/contact", found)
        self.assertNotIn("https://factory.example.com/products", found)

    def test_factory_claim_without_homepage_locality_is_retained_for_verification(self):
        signals = extract_commercial_signals(
            "شرکت تولیدکننده شکر و کارخانه تولید شکر سفید",
            normalized_prices=[],
            page_url="https://company.example.com/"
        )
        self.assertTrue(signals["factory_lead_without_public_price"])
        self.assertTrue(signals["factory_lead_location_needs_verification"])
        self.assertEqual(signals["locality_verification_status"], "not_established_from_this_page")

    def test_extracts_jsonld_product_seller_and_offer(self):
        soup = BeautifulSoup("""
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Brazilian Refined Sugar",
          "offers": {
            "@type": "Offer",
            "price": "520",
            "priceCurrency": "USD",
            "seller": {"@type": "Organization", "name": "Example Sugar Export"}
          }
        }
        </script>
        """, "html.parser")
        data = extract_structured_data(soup)
        self.assertIn("Brazilian Refined Sugar", data["products"])
        self.assertIn("Example Sugar Export", data["sellers"])
        self.assertEqual(data["offers"][0]["price"], "520")
        self.assertEqual(data["offers"][0]["currency"], "USD")

    def test_page_fetch_schema_migrates_and_stores_seller(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            con = sqlite3.connect(db_path)
            con.execute("""
                CREATE TABLE page_fetches (
                    id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL,
                    domain TEXT, title TEXT, prices TEXT, phones TEXT,
                    keywords TEXT, excerpt TEXT, status TEXT,
                    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            ensure_schema(con)
            store_fetch(con, "https://news.example.com/redirect/1", "http_200", {
                "url": "https://publisher.example/sugar-offer",
                "domain": "publisher.example",
                "title": "Bulk sugar",
                "seller": "Example Exporter",
                "products": ["Brazilian sugar"],
                "structured_offers": [{"price": "500", "currency": "USD"}],
                "normalized_prices": [{
                    "amount": 500, "currency": "USD",
                    "unit": "metric_ton", "packaging": None,
                    "raw_evidence": "USD 500 per metric ton", "confidence": 0.92
                }],
                "commercial_terms": {"incoterms": ["FOB"], "ports": ["Santos"]},
            })
            row = con.execute(
                "SELECT domain,seller,products,structured_offers,normalized_prices,commercial_terms FROM page_fetches"
            ).fetchone()
            self.assertEqual(row[0], "publisher.example")
            self.assertEqual(row[1], "Example Exporter")
            self.assertIn("Brazilian sugar", row[2])
            self.assertIn("500", row[3])
            self.assertIn("metric_ton", row[4])
            self.assertIn("FOB", row[5])
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_evidence").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0], 0)
            self.assertEqual(
                con.execute("SELECT review_required FROM price_evidence").fetchone()[0], 1
            )
            self.assertEqual(
                con.execute("SELECT url FROM price_evidence").fetchone()[0],
                "https://publisher.example/sugar-offer"
            )
            con.close()
    

    def test_detects_multiple_food_product_categories(self):
        cases = {
            "Bulk basmati rice exporter": "rice",
            "فروش روغن آفتابگردان عمده": "vegetable_oil",
            "فروش عدس عمده": "lentils",
            "فروش لپه آذرشهری": "split_peas",
            "کنسرو ماهی تن عمده": "canned_tuna",
            "فروش رب گوجه فرنگی": "tomato_paste",
            "پخش ادویه زردچوبه و فلفل": "spices",
            "فروش نشاسته ذرت خوراکی": "starch",
            "فروش ویفر شکلاتی عمده": "wafers",
            "قهوه فوری عمده": "coffee",
            "فروش تخم مرغ کارتنی عمده": "eggs",
            "fresh vegetables wholesale supplier Iran": "fresh_vegetables",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(detect_product_category(text), expected)

    def test_daily_rotation_covers_all_categories_before_second_query_pass(self):
        from datetime import date
        from scripts.search_engine_v2 import PRODUCT_CATEGORIES
        queries = []
        for category, terms in PRODUCT_CATEGORIES.items():
            queries.append(terms[0] + " wholesale supplier Iran")
            queries.append(terms[0] + " bulk price Iran")
        selected = select_daily_queries(queries, day=date(2026, 12, 25), daily_limit=None)
        covered = {detect_product_category(query) for query in selected}
        self.assertEqual(covered, set(PRODUCT_CATEGORIES))
        self.assertEqual(len(selected), len(PRODUCT_CATEGORIES))

    def test_flexible_catalog_includes_user_priority_products(self):
        from scripts.market_taxonomy import MARKET_CHANNELS, CUSTOMER_SEGMENTS
        from scripts.search_engine_v2 import PRODUCT_CATEGORIES
        required = {
            "eggs", "soft_drinks", "laundry_detergent", "soap", "bleach",
            "baby_diapers", "sanitary_pads", "dairy", "meat", "poultry",
            "sausages", "cold_cuts", "starch", "spices", "nuts", "dried_fruits",
        }
        self.assertTrue(required.issubset(PRODUCT_CATEGORIES))
        self.assertIn("eggs", MARKET_CHANNELS["food_distribution_core"]["products"])
        self.assertIn("soft_drinks", MARKET_CHANNELS["food_distribution_core"]["products"])
        self.assertIn("household_cleaning", MARKET_CHANNELS)
        self.assertIn("personal_care_cosmetics", MARKET_CHANNELS)
        self.assertNotEqual(
            MARKET_CHANNELS["household_cleaning"]["label_fa"],
            MARKET_CHANNELS["personal_care_cosmetics"]["label_fa"]
        )
        self.assertNotEqual(
            MARKET_CHANNELS["household_cleaning"]["label_fa"],
            "لوازم آرایشی و بهداشتی"
        )
        self.assertIn("supermarkets", CUSTOMER_SEGMENTS)
        self.assertIn("restaurants", MARKET_CHANNELS["food_distribution_core"]["customers"])
        self.assertIn("supermarkets", MARKET_CHANNELS["meat_poultry"]["customers"])
        self.assertIn("supermarkets", MARKET_CHANNELS["processed_meat"]["customers"])
        self.assertIn("expiry_date_and_shelf_life_review",
                      MARKET_CHANNELS["jam_and_preserves"]["operating_note"])


    def test_supplier_profile_score_is_separate_from_product_relevance(self):
        from scripts.search_engine_v2 import supplier_profile_evidence
        score, reason = supplier_profile_evidence(
            "شرکت پخش تخصصی نوشابه با قیمت رقابتی",
            "خرید حجمی، موجودی انبار و تماس واحد فروش تهران",
            "https://supplier.example.com/wholesale",
            "soft_drinks"
        )
        self.assertGreaterEqual(score, 50)
        self.assertIn("seller_role", reason)
        self.assertIn("scale_or_price_claim", reason)
        self.assertIn("product_identified:soft_drinks", reason)

    def test_example_queries_cover_every_product_category(self):
        from scripts.search_engine_v2 import PRODUCT_CATEGORIES
        query_path = Path(__file__).resolve().parents[1] / "data" / "queries.example.txt"
        queries = [
            line.strip() for line in query_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        covered = {
            category for query in queries
            if (category := detect_product_category(query)) is not None
        }
        self.assertEqual(covered, set(PRODUCT_CATEGORIES))

    def test_focused_high_volume_distributor_claims_are_scored_as_signals(self):
        score, reasons, _ = __import__(
            "scripts.search_engine_v2", fromlist=["score_result"]
        ).score_result(
            "پخش تخصصی نوشابه با قیمت رقابتی",
            "خرید حجمی و بار تریلی؛ موجودی بالا",
            "https://supplier.example/wholesale"
        )
        self.assertIn("focused_high_volume_distribution_signal", reasons)
        self.assertGreater(score, 0)

    def test_normalizes_explicit_prices_without_guessing_units(self):
        from scripts.price_normalizer import normalize_price_evidence
        parsed = normalize_price_evidence("Offer: USD 520 per metric ton; ۴۵۰۰۰ تومان هر کیلو; ۹۰۰۰۰۰ تومان کیسه ۵۰ کیلویی")
        self.assertGreaterEqual(len(parsed), 2)
        usd = next(item for item in parsed if item["currency"] == "USD")
        self.assertEqual(usd["amount"], 520)
        self.assertEqual(usd["unit"], "metric_ton")
        toman = next(item for item in parsed if item["currency"] == "IRR_TOMAN")
        self.assertEqual(toman["amount"], 45000)
        self.assertEqual(toman["unit"], "kg")
        bag = next(item for item in parsed if item["amount"] == 900000)
        self.assertEqual(bag["unit"], "50kg_bag")
        self.assertEqual(bag["packaging"], "50kg")

    def test_bing_html_fallback_extracts_external_links_without_headings(self):
        from types import SimpleNamespace
        response = SimpleNamespace(
            text='<html><body><div><a href="https://supplier.example.com/sugar">Brazilian sugar wholesale supplier</a><p>Bulk offer FOB price per metric ton</p></div></body></html>',
            status_code=200,
            headers={"Content-Type": "text/html"},
            content=b"x",
        )
        results = bing_html(response)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][1], "https://supplier.example.com/sugar")

    def test_bing_html_fallback_unwraps_ck_a_base64_destination(self):
        import base64
        from types import SimpleNamespace
        target = "https://iran-sugar.example/suppliers/bulk"
        token = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        html = (
            '<html><body><div class="result">'
            '<a href="/ck/a?u=a1' + token + '&ntb=1">'
            'فروش عمده شکر و تأمین تناژ در ایران</a>'
            '<p>موجودی انبار و قیمت همکاری</p></div></body></html>'
        )
        response = SimpleNamespace(
            text=html, status_code=200,
            headers={"Content-Type": "text/html"}, content=html.encode()
        )
        results = bing_html(response)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][1], target)

    def test_bing_html_fallback_keeps_short_labels_with_result_context(self):
        from types import SimpleNamespace
        html = (
            '<html><body><div class="b_algo">'
            '<a href="https://supplier.example.ir/sugar">وب</a>'
            '<p>عرضه عمده شکر، موجودی انبار و تماس واحد فروش شرکت</p>'
            '</div></body></html>'
        )
        response = SimpleNamespace(
            text=html, status_code=200,
            headers={"Content-Type": "text/html"}, content=html.encode()
        )
        results = bing_html(response)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], "وب")
        self.assertEqual(results[0][1], "https://supplier.example.ir/sugar")
        self.assertIn("موجودی انبار", results[0][2])

    def test_daily_query_rotation_is_bounded_and_category_balanced(self):
        from datetime import date
        queries = [
            "Brazilian sugar wholesale supplier Iran stock",
            "Sugar wholesale quotation Iran warehouse",
            "raw sugar bulk supplier Iran",
            "refined sugar factory Iran wholesale",
            "white sugar wholesale Iran",
            "rice wholesale supplier Iran",
            "basmati rice warehouse Iran",
            "rice bulk quotation Iran",
            "wheat bulk supplier Iran",
            "milling wheat factory Iran",
            "wheat grain wholesale Iran",
            "sunflower oil bulk supplier Iran",
            "vegetable oil factory Iran",
            "edible oil wholesale Iran",
            "corn maize supplier Iran",
            "yellow corn bulk supplier Iran",
            "corn wholesale quotation Iran",
        ]
        day_one = select_daily_queries(queries, day=date(2026, 12, 25), daily_limit=10)
        day_two = select_daily_queries(queries, day=date(2026, 12, 26), daily_limit=10)
        self.assertLessEqual(len(day_one), 10)
        self.assertLessEqual(len(day_two), 10)
        self.assertNotEqual(day_one, day_two)
        self.assertTrue(any("sugar" in q.lower() for q in day_one))
        self.assertTrue(any("rice" in q.lower() for q in day_one))

    def test_normalizes_brazilian_currency_and_european_decimal_format(self):
        from scripts.price_normalizer import normalize_price_evidence
        parsed = normalize_price_evidence("R$ 1.234,56 por kg; USD 1,250.75 per metric ton")
        brl = next(item for item in parsed if item["currency"] == "BRL")
        usd = next(item for item in parsed if item["currency"] == "USD")
        self.assertEqual(brl["amount"], 1234.56)
        self.assertEqual(brl["unit"], "kg")
        self.assertEqual(usd["amount"], 1250.75)
        self.assertEqual(usd["unit"], "metric_ton")

    def test_extracts_incoterms_moq_ports_and_origin_mentions(self):
        terms = extract_commercial_terms(
            "MOQ: 25 metric tons, FOB Santos, origin Brazil, CIF Bandar Abbas"
        )
        self.assertEqual(terms["incoterms"], ["CIF", "FOB"])
        self.assertEqual(terms["minimum_orders"][0]["quantity"], 25)
        self.assertEqual(terms["minimum_orders"][0]["unit"], "metric tons")
        self.assertIn("Santos", terms["ports"])
        self.assertIn("Bandar Abbas", terms["ports"])
        self.assertIn("Brazil", terms["origin_country_mentions"])

    def test_robots_policy_is_cached_per_origin(self):
        from unittest.mock import Mock, patch
        import requests
        session = requests.Session()
        response = Mock(status_code=404)
        with patch("scripts.page_extractor.public_http_url", return_value=True), \
             patch("scripts.page_extractor.safe_get", return_value=response) as fetch:
            self.assertTrue(robots_allowed("https://example.com/a", session))
            self.assertTrue(robots_allowed("https://example.com/b", session))
            fetch.assert_called_once()

    def test_robots_temporary_failure_is_distinguished_from_policy_block(self):
        from unittest.mock import Mock, patch
        import requests
        temporary = requests.Session()
        response = Mock(status_code=503)
        response.raise_for_status.side_effect = requests.HTTPError("503 Service Unavailable")
        with patch("scripts.page_extractor.public_http_url", return_value=True), \
             patch("scripts.page_extractor.safe_get", return_value=response):
            self.assertFalse(robots_allowed("https://temporary.example/item", temporary))
        origin = ("https", "temporary.example")
        self.assertEqual(
            temporary._food_radar_robots_status[origin],
            "robots_temporarily_unavailable"
        )

    def test_robots_forbidden_is_recorded_as_policy_block(self):
        from unittest.mock import Mock, patch
        import requests
        session = requests.Session()
        response = Mock(status_code=403)
        with patch("scripts.page_extractor.public_http_url", return_value=True), \
             patch("scripts.page_extractor.safe_get", return_value=response):
            self.assertFalse(robots_allowed("https://blocked.example/item", session))
        origin = ("https", "blocked.example")
        self.assertEqual(
            session._food_radar_robots_status[origin],
            "robots_disallowed_http_403"
        )

    def test_extracts_selectable_pdf_text(self):
        from unittest.mock import Mock, patch
        page = Mock()
        page.extract_text.return_value = "Brazilian sugar FOB Santos USD 520 per metric ton"
        reader = Mock()
        reader.pages = [page]
        with patch("pypdf.PdfReader", return_value=reader):
            text = extract_pdf_text(b"%PDF-test")
        self.assertIn("FOB Santos", text)
        self.assertIn("USD 520", text)

    def test_logistics_clue_surfaces_quiet_distribution_lead_as_review(self):
        score, reason, _ = score_result(
            "کامیون حامل شکر و تخلیه بار",
            "ورودی کامیون و باسکول محموله",
            "https://example.ir/warehouse"
        )
        self.assertIn("distribution_logistics_clue", reason)
        status, why = classify_result(
            "کامیون حامل شکر و تخلیه بار",
            "ورودی کامیون و باسکول محموله",
            "https://example.ir/warehouse",
            score
        )
        self.assertEqual(status, "review")
        self.assertEqual(why, "product_and_distribution_logistics_clue")

    def test_logistics_alone_does_not_create_supplier_lead(self):
        score, _reason, _domain = score_result(
            "مرکز پخش و ناوگان کامیون",
            "باسکول و تخلیه بار",
            "https://example.ir/logistics"
        )
        status, _why = classify_result(
            "مرکز پخش و ناوگان کامیون",
            "باسکول و تخلیه بار",
            "https://example.ir/logistics",
            score
        )
        self.assertNotEqual(status, "high_potential")

    def test_iranian_news_publishers_are_review_sources_not_supplier_candidates(self):
        status, reason = classify_result(
            "عرضه شکر از محل موجودی کارخانجات قند و شکر",
            "شرکت بازرگانی دولتی ایران عرضه شکر را اعلام کرد",
            "https://snn.ir/fa/news/1", 45,
            expected_category="sugar"
        )
        self.assertEqual(status, "review")
        self.assertEqual(reason, "news_publisher_not_supplier")

    def test_google_news_aggregator_is_review_not_verified_supplier(self):
        status, reason = classify_result(
            "Brazilian sugar exporter bulk supplier offer",
            "Wholesale supplier quotation for sugar",
            "https://news.google.com/rss/articles/example", 40
        )
        self.assertEqual(status, "review")
        self.assertEqual(reason, "news_aggregator_requires_original_source")

    def test_migrates_legacy_google_news_leads_to_review(self):
        import sqlite3
        import scripts.search_engine_v2 as engine
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy-news.db"
            old_db = engine.DB
            engine.DB = db_path
            try:
                con = engine.connect()
                con.execute("""
                    INSERT INTO search_results
                    (query,title,url,domain,relevance_score,quality_status)
                    VALUES(?,?,?,?,?,?)
                """, (
                    "sugar supplier", "Sugar exporter wholesale offer",
                    "https://news.google.com/rss/articles/legacy",
                    "news.google.com", 40, "high_potential"
                ))
                con.commit()
                con.close()
                con = engine.connect()
                row = con.execute(
                    "SELECT quality_status,quality_reason FROM search_results"
                ).fetchone()
                con.close()
                self.assertEqual(row[0], "review")
                self.assertEqual(row[1], "news_aggregator_requires_original_source")
            finally:
                engine.DB = old_db

    def test_ocr_helper_uses_local_tesseract(self):
        from unittest.mock import patch, Mock
        import sys
        from io import BytesIO
        from PIL import Image
        image = Image.new("RGB", (20, 20), "white")
        data = BytesIO()
        image.save(data, format="PNG")
        fake = Mock()
        fake.image_to_string.return_value = "Brazilian sugar USD 520"
        with patch.dict(sys.modules, {"pytesseract": fake}):
            text = ocr_image_text(data.getvalue())
        self.assertIn("USD 520", text)
        fake.image_to_string.assert_called_once()

    def test_commercial_signals_keep_unpriced_bulk_listing(self):
        signals = extract_commercial_signals(
            "فروش شکر تناژ بالا زیر قیمت کارخانه جهت استعلام تماس بگیرید تلفن +989121234567", []
        )
        self.assertTrue(signals["bulk_or_tonnage_claim"])
        self.assertTrue(signals["factory_or_direct_claim"])
        self.assertFalse(signals["factory_lead_without_public_price"])
        self.assertTrue(signals["quote_required"])
        self.assertTrue(signals["price_on_contact_claim"])
        self.assertTrue(signals["commercial_offer_without_public_price"])
        self.assertTrue(signals["price_missing"])

    def test_placeholder_toman_price_is_flagged_not_discarded(self):
        signals = extract_commercial_signals(
            "شکر کیلویی ۱۰۰۰ تومان", [{
                "amount": 1000, "currency": "IRR_TOMAN", "unit": "kg"
            }]
        )
        self.assertTrue(signals["price_placeholder_or_outlier_review"])
        self.assertIn(
            "very_low_toman_per_kg_requires_manual_validation",
            signals["price_review_reasons"]
        )
        self.assertTrue(signals["price_missing"])

    def test_verified_domestic_toman_price_is_not_missing(self):
        signals = extract_commercial_signals(
            "شرکت فروش شکر هر کیلو ۱۸۰,۰۰۰ تومان",
            [{
                "amount": 180000, "currency": "IRR_TOMAN", "unit": "kg",
                "review_required": False
            }],
            page_url="https://seller.example.ir/contact"
        )
        self.assertFalse(signals["price_missing"])

    def test_robots_policy_closes_response_after_404(self):
        class FakeRobotsResponse:
            status_code = 404

            def __init__(self):
                self.close = Mock()

            def raise_for_status(self):
                return None

        response = FakeRobotsResponse()
        session = type("FakeSession", (), {})()
        with patch.object(page_extractor, "public_http_url", return_value=True), \
             patch.object(page_extractor, "safe_get", return_value=response):
            allowed = page_extractor.robots_allowed(
                "https://example.com/public-listing", session
            )
        self.assertTrue(allowed)
        response.close.assert_called_once()


    def test_extract_page_closes_response_after_success_and_early_return(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}
            url = "https://example.com/item"
            text = "<html><head><title>Test</title></head><body>شکر عمده</body></html>"
            apparent_encoding = "utf-8"
            encoding = None

            def __init__(self):
                self.close = Mock()

            def raise_for_status(self):
                return None

        response = FakeResponse()
        with patch.object(page_extractor, "public_http_url", return_value=True), \
             patch.object(page_extractor, "robots_allowed", return_value=True), \
             patch.object(page_extractor, "safe_get", return_value=response):
            result, reason = page_extractor.extract_page(
                "https://example.com/item", Mock()
            )
        self.assertIsNone(reason)
        self.assertIsNotNone(result)
        response.close.assert_called_once()

        redirected = FakeResponse()
        redirected.url = "https://redirect.example.com/item"
        with patch.object(page_extractor, "public_http_url", return_value=True), \
             patch.object(page_extractor, "robots_allowed", side_effect=[True, False]), \
             patch.object(page_extractor, "safe_get", return_value=redirected):
            result, reason = page_extractor.extract_page(
                "https://example.com/item", Mock()
            )
        self.assertIsNone(result)
        self.assertEqual(reason, "redirect_target_robots_disallowed")
        redirected.close.assert_called_once()


    def test_news_pages_skip_contact_page_crawling_and_image_ocr(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}
            url = "https://www.ilna.ir/news/1"
            text = "<html><head><title>خبر عرضه شکر</title></head><body>عرضه شکر توسط کارخانه‌ها</body></html>"
            apparent_encoding = "utf-8"
            encoding = None

            def raise_for_status(self):
                return None

            def close(self):
                return None

        with patch.object(page_extractor, "public_http_url", return_value=True), \
             patch.object(page_extractor, "robots_allowed", return_value=True), \
             patch.object(page_extractor, "safe_get", return_value=FakeResponse()), \
             patch.object(page_extractor, "extract_linked_contact_pages", side_effect=AssertionError("publisher contact crawl")), \
             patch.object(page_extractor, "extract_image_evidence", side_effect=AssertionError("publisher image OCR")):
            result, reason = page_extractor.extract_page(
                "https://www.ilna.ir/news/1", Mock()
            )
        self.assertIsNone(reason)
        self.assertIsNotNone(result)
        self.assertEqual(result["seller"], "")
        self.assertEqual(result["commercial_signals"]["source_role"], "news_publisher")

    def test_image_candidates_prioritize_sugar_sack_and_skip_tracking(self):
        soup = BeautifulSoup("""
          <img src="/assets/pixel.gif" alt="tracking pixel" width="1" height="1">
          <img src="/media/warehouse-sugar-sacks.jpg" alt="گونی شکر کارخانه">
          <img src="/media/truck.jpg" alt="تریلی بار شکر">
        """, "html.parser")
        candidates = _image_candidates(soup, "https://example.com/listing/1")
        self.assertEqual(len(candidates), 2)
        self.assertIn("warehouse-sugar-sacks", candidates[0]["url"])


    def test_normalizes_price_with_explicit_kg_before_amount(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence("شکر هر کیلو ۱۰۰۰ تومان")
        self.assertTrue(items)
        self.assertEqual(items[0]["currency"], "IRR_TOMAN")
        self.assertEqual(items[0]["unit"], "kg")

    def test_product_filter_excludes_adjacent_other_catalog_prices(self):
        from scripts.price_normalizer import normalize_price_evidence
        text = (
            "پودر شکر کیسه ۵۰ کیلویی ۸,۸۵۰,۰۰۰ تومان "
            "گلوکز زرنام گالن ۴۵ کیلوگرمی ۷,۱۱۰,۰۰۰ تومان"
        )
        items = normalize_price_evidence(text, product_terms=["شکر", "sugar"])
        self.assertEqual([item["amount"] for item in items], [8850000.0, 7110000.0])
        self.assertEqual(items[0]["unit"], "50kg_bag")
        self.assertEqual(items[0]["packaging"], "50kg")
        self.assertTrue(items[1]["review_required"])
        self.assertEqual(items[1]["product_match_status"], "unmatched")
        self.assertIn("price_product_context_not_matched", items[1]["review_reasons"])

    def test_package_weight_is_not_misread_as_per_kg_price(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence("گلوکز گالن ۴۵ کیلوگرمی ۷,۱۱۰,۰۰۰ تومان")
        self.assertTrue(items)
        self.assertEqual(items[0]["unit"], "45kg_pack")
        self.assertFalse(items[0]["review_required"])

    def test_toman_followed_by_installment_count_is_not_a_second_price(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence("شکر ۷۸,۲۵۰ تومان ۴ قسط ماهانه")
        self.assertEqual([item["amount"] for item in items], [78250.0])

    def test_tiered_quantity_prices_keep_per_kg_unit_without_fake_bulk_packaging(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence(
            "شکر هر کیلو ۲۲,۵۰۰ تومان از ۱۰۰ کیلو تا ۳۰۰ کیلویی ۲۱,۵۰۰ تومان "
            "از ۳۰۰ کیلو تا ۱۰۰۰ کیلو ۲۱,۰۰۰ تومان",
            product_terms=["شکر", "sugar"]
        )
        self.assertEqual([item["amount"] for item in items], [22500.0, 21500.0, 21000.0])
        self.assertEqual([item["unit"] for item in items], ["kg", "kg", "kg"])
        self.assertTrue(all(item["packaging"] is None for item in items))

    def test_sugar_substitute_prices_are_not_sugar_commodity_prices(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence(
            "شیرین‌کننده طبیعی استویا سان‌تین – شکر رژیمی ۲۲,۵۰۰,۰۰۰ تومان",
            product_terms=["شکر", "sugar"]
        )
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["review_required"])
        self.assertIn(
            "product_context_excluded_from_active_category",
            items[0]["review_reasons"]
        )

    def test_price_without_explicit_unit_is_quarantined_for_review(self):
        from scripts.price_normalizer import normalize_price_evidence
        items = normalize_price_evidence("شکر ۲۵۰٬۰۰۰ تومان")
        self.assertTrue(items)
        self.assertIsNone(items[0]["unit"])
        self.assertTrue(items[0]["review_required"])
        self.assertIn("missing_explicit_unit_or_packaging", items[0]["review_reasons"])


    def test_default_daily_query_limit_expanded_for_social_discovery(self):
        query_file = Path(__file__).resolve().parents[1] / "data" / "queries.example.txt"
        queries = [
            line.strip()
            for line in query_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        selected = select_daily_queries(queries, day=date(2026, 12, 25))
        from scripts.search_engine_v2 import PRODUCT_CATEGORIES
        self.assertEqual(len(selected), len(PRODUCT_CATEGORIES))
        self.assertGreater(len(selected), 50)


class FactoryRFQSignalTests(unittest.TestCase):
    def test_factory_without_public_price_is_kept_as_quote_lead(self):
        from scripts.page_extractor import extract_commercial_signals
        signals = extract_commercial_signals(
            "Iranian sugar manufacturer. Request a quote for bulk orders. Sales +989121234567",
            normalized_prices=[]
        )
        self.assertTrue(signals["manufacturer_or_factory_claim"])
        self.assertTrue(signals["price_missing"])
        self.assertTrue(signals["price_on_contact_claim"])
        self.assertTrue(signals["factory_or_direct_claim"])
        self.assertIn("manufacturer", signals["supplier_roles"])
        self.assertTrue(signals["iran_local_presence"])
        self.assertTrue(signals["factory_lead_without_public_price"])

    def test_capacity_email_and_rfq_link_are_extracted_as_evidence(self):
        from bs4 import BeautifulSoup
        from scripts.page_extractor import extract_commercial_signals
        soup = BeautifulSoup("""
          <a href="/export/request-quote">Request a quote</a>
          <a href="mailto:sales@example.com">Sales</a>
          <a href="tel:+989121234567">Call sales</a>
          <form id="rfq-form" action="/submit-rfq"></form>
        """, "html.parser")
        signals = extract_commercial_signals(
            "کارخانه تولید شکر ظرفیت تولید ۵۰۰۰۰ تن در سال",
            [], soup, "https://factory.example.com/products"
        )
        self.assertTrue(signals["manufacturer_or_factory_claim"])
        self.assertTrue(signals["capacity_claims"])
        self.assertIn("sales@example.com", signals["contact_emails"])
        self.assertIn("+989121234567", signals["contact_phones"])
        self.assertTrue(any("submit-rfq" in link for link in signals["rfq_or_sales_links"]))
        self.assertIn("https://factory.example.com/export/request-quote",
                      signals["rfq_or_sales_links"])
        self.assertTrue(signals["price_missing"])
        self.assertTrue(signals["iran_local_presence"])
        self.assertTrue(signals["factory_lead_without_public_price"])
        self.assertTrue(signals["quote_required"])

    def test_importer_and_distributor_are_primary_supply_chain_candidates(self):
        from scripts.page_extractor import extract_commercial_signals
        signals = extract_commercial_signals(
            "شرکت پخش و واردکننده برنج پاکستانی؛ فروش عمده و قیمت با استعلام. "
            "نشانی دفتر مرکزی تهران، تماس +989121234567",
            normalized_prices=[]
        )
        self.assertIn("importer", signals["supplier_roles"])
        self.assertIn("distributor", signals["supplier_roles"])
        self.assertTrue(signals["iran_local_presence"])
        self.assertTrue(signals["primary_supply_chain_candidate"])
        self.assertTrue(signals["commercial_offer_without_public_price"])
        self.assertTrue(signals["quote_required"])

    def test_supplier_lead_priority_preserves_factory_and_bulk_quote_candidates(self):
        from scripts.page_extractor import extract_commercial_signals
        signals = extract_commercial_signals(
            "کارخانه تولید شکر سفید، شرکت پخش عمده، ظرفیت تولید سالانه ۵۰۰۰۰ تن، "
            "فروش تناژی، قیمت با استعلام و تماس فروش +989121234567",
            normalized_prices=[],
            page_url="https://sugar-factory.example/"
        )
        self.assertEqual(signals["supplier_channel_candidate"], "factory_or_manufacturer")
        self.assertEqual(signals["supplier_lead_priority"], "high_follow_up")
        self.assertGreaterEqual(signals["supplier_lead_priority_score"], 65)
        self.assertIn("capacity_claim_found", signals["supplier_lead_priority_reasons"])
        self.assertEqual(signals["procurement_next_step"], "request_current_quote")

    def test_unverified_supplier_leads_are_retained_not_discarded(self):
        from scripts.page_extractor import extract_commercial_signals
        signals = extract_commercial_signals(
            "شرکت تولیدکننده شکر، قیمت با استعلام",
            normalized_prices=[],
            page_url="https://unknown-factory.example/"
        )
        self.assertEqual(signals["supplier_channel_candidate"], "factory_or_manufacturer")
        self.assertEqual(signals["supplier_lead_priority"], "retain_for_review")
        self.assertTrue(signals["factory_lead_location_needs_verification"])
        self.assertEqual(
            signals["procurement_next_step"],
            "verify_supplier_and_request_quote"
        )

    def test_daily_query_budget_is_shared_across_repeated_runs(self):
        from scripts.search_engine_v2 import apply_daily_query_budget
        queries = ["broad sugar", "sugar supplier", "sugar channel"]
        self.assertEqual(
            apply_daily_query_budget(queries, {"broad sugar"}, 3),
            ["sugar supplier", "sugar channel"]
        )
        self.assertEqual(
            apply_daily_query_budget(queries, set(queries), 3),
            []
        )
        self.assertEqual(
            apply_daily_query_budget(queries, set(), 0),
            []
        )

    def test_daily_queries_cover_broad_supplier_and_channel_lanes(self):
        queries = [
            "شکر عمده فروشی قیمت روز ایران",
            "فروش شکر تناژ مستقیم کارخانه ایران",
            "site:telegram.me فروش شکر برزیلی عمده",
        ]
        selected = select_daily_queries(queries, day=date(2026, 12, 25), daily_limit=3)
        self.assertEqual(len(selected), 3)
        self.assertTrue(any("site:" not in q.lower() and "کارخانه" not in q for q in selected))
        self.assertTrue(any("کارخانه" in q or "تناژ" in q for q in selected))
        self.assertTrue(any("site:" in q.lower() for q in selected))

    def test_news_directory_and_price_aggregator_sources_are_distinguished(self):
        self.assertEqual(source_type_for_url("https://snn.ir/fa/news/1"), "news_publisher")
        self.assertEqual(source_type_for_url("https://jooyeshgar.com/product/1"), "marketplace_or_directory")
        self.assertEqual(source_type_for_url("https://alanchand.com/agriculture/sugar"), "price_aggregator")
        self.assertEqual(source_type_for_url("https://gostaresh.news/news/1"), "news_publisher")
        self.assertEqual(source_type_for_url("https://www.digikala.com/search/category-sugar"), "marketplace_or_directory")
        self.assertEqual(source_type_for_url("https://parsiano.ir/listing/1"), "marketplace_or_directory")

    def test_explicit_company_name_can_be_extracted_from_business_title(self):
        self.assertEqual(
            page_extractor.seller_name_from_title(
                "وارد کننده پخش و فروش قند و شکر برزیلی | شرکت ستاره بهار"
            ),
            "شرکت ستاره بهار"
        )
        self.assertEqual(
            page_extractor.seller_name_from_title("قیمت شکر عمده امروز | قیمت قند و شکر ایران"),
            ""
        )
        self.assertEqual(
            page_extractor.seller_name_from_title("شکر سفید خوراکی | زاندس"),
            "زاندس"
        )

    def test_supplier_roles_are_scoped_to_active_product_context(self):
        text = (
            "شرکت گوهرنوش واردکننده شکر برزیلی در ایران. "
            + ("متن عمومی. " * 35)
            + "این شرکت کارخانه تولید آبمیوه و نوشیدنی دارد."
        )
        signals = extract_commercial_signals(
            text, normalized_prices=[], page_url="https://goharnoosh.com",
            product_terms=["شکر", "sugar"]
        )
        self.assertIn("importer", signals["supplier_roles"])
        self.assertNotIn("manufacturer", signals["supplier_roles"])

    def test_stale_jalali_and_gregorian_price_dates_are_detected(self):
        self.assertTrue(
            page_extractor.is_stale_price_reference(
                "قیمت شکر در تاریخ ۱۴۰۱/۱۲/۰۶",
                now=date(2026, 12, 25)
            )
        )
        self.assertFalse(
            page_extractor.is_stale_price_reference(
                "قیمت روز شکر ۱۴۰۵/۱۰/۰۴",
                now=date(2026, 12, 25)
            )
        )
        self.assertFalse(
            page_extractor.is_stale_price_reference(
                "price updated 2026-12-25",
                now=date(2026, 12, 25)
            )
        )

    def test_non_toman_and_global_reference_prices_are_quarantined(self):
        prices = [
            {
                "amount": 550.0, "currency": "USD", "unit": "metric_ton",
                "raw_evidence": "شکر خام در بازار جهانی به طور کلی 500 تا 550 دلار به ازای هر تن"
            },
            {
                "amount": 180000.0, "currency": "IRR_TOMAN", "unit": "kg",
                "raw_evidence": "شکر هر کیلو ۱۸۰,۰۰۰ تومان"
            }
        ]
        apply_price_evidence_quality_rules(
            prices, {
                "iran_local_presence": True,
                "source_is_not_supplier": False,
                "seller_identity_verified": True
            }
        )
        self.assertTrue(prices[0]["review_required"])
        self.assertIn("non_toman_price_not_domestic_comparable", prices[0]["review_reasons"])
        self.assertIn("global_or_historical_market_reference", prices[0]["review_reasons"])
        self.assertFalse(prices[1]["review_required"])

    def test_news_and_research_publishers_are_not_supplier_entities(self):
        signals = extract_commercial_signals(
            "کارخانه تولید شکر، فروش عمده و درخواست استعلام قیمت",
            normalized_prices=[],
            page_url="https://www.ilna.ir/news/sugar"
        )
        self.assertEqual(signals["source_role"], "news_publisher")
        self.assertTrue(signals["publisher_is_not_supplier"])
        self.assertEqual(signals["supplier_roles"], [])
        self.assertFalse(signals["factory_lead_without_public_price"])
        self.assertFalse(signals["commercial_offer_without_public_price"])

    def test_foreign_phone_prefix_is_not_iran_locality_evidence(self):
        signals = extract_commercial_signals(
            "Sugar bulk exporter, call +971 50 123 4567",
            normalized_prices=[],
            page_url="https://supplier.example.com/sugar"
        )
        self.assertFalse(signals["iran_local_presence"])
        self.assertNotIn("iranian_phone_number", signals["iran_local_presence_evidence"])

    def test_sugar_category_supports_turkish_and_russian_terms(self):
        self.assertEqual(detect_product_category("şeker fabrikası ihracat"), "sugar")
        self.assertEqual(detect_product_category("сахарный завод экспорт"), "sugar")
        self.assertEqual(detect_product_category("چای سیاه CTC عمده"), "tea")


class DailyQueryBudgetTests(unittest.TestCase):
    def test_daily_query_limit_expands_sugar_coverage_without_changing_active_products(self):
        from scripts.search_engine_v2 import daily_query_limit
        self.assertEqual(daily_query_limit({"sugar"}), 53)
        self.assertEqual(daily_query_limit(set()), 0)
        self.assertEqual(daily_query_limit({"sugar", "rice", "oil"}), 53)

    def test_daily_budget_still_deduplicates_across_runs(self):
        from scripts.search_engine_v2 import apply_daily_query_budget, daily_query_limit
        queries = ["q1", "q2", "q1", "q3"]
        self.assertEqual(
            apply_daily_query_budget(queries, {"q1"}, daily_query_limit({"sugar"})),
            ["q2", "q3"]
        )


class QueryBatchingTests(unittest.TestCase):
    def test_single_daily_run_uses_the_full_daily_query_budget(self):
        from scripts.search_engine_v2 import limit_queries_per_run
        queries = [f"q{i}" for i in range(80)]
        self.assertEqual(limit_queries_per_run(queries, {"sugar"}), queries[:53])
        self.assertEqual(limit_queries_per_run(queries, {"sugar", "rice"}), queries[:53])


class SourceQueryCoverageTests(unittest.TestCase):
    def test_sugar_queries_cover_major_public_iranian_marketplaces_and_social_channels(self):
        from scripts.search_engine_v2 import detect_product_category
        query_file = Path(__file__).resolve().parents[1] / "data" / "queries.example.txt"
        queries = [
            line.strip() for line in query_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        required_domains = (
            "torob.com", "basalam.com", "parscenter.com", "jooyeshgar.com",
            "panikad.com", "eforosh.com", "iran-tejarat.com", "shahr24.com",
            "facebook.com", "tiktok.com", "x.com", "linkedin.com",
            "youtube.com", "aparat.com", "splus.ir", "igap.net",
            "soroushplus.com", "whatsapp.com"
        )
        for domain in required_domains:
            with self.subTest(domain=domain):
                self.assertTrue(
                    any(domain in query and detect_product_category(query) == "sugar"
                        for query in queries),
                    f"Missing sugar discovery query for {domain}"
                )


if __name__ == "__main__":
    unittest.main()


class CommercialPackagePriceNormalizationTests(unittest.TestCase):
    def test_carton_with_multiple_net_packs_normalizes_exactly(self):
        from scripts.price_normalizer import normalize_commercial_price
        parsed = normalize_commercial_price(
            "هر کارتن ۱۲ بسته ۹۰۰ گرمی، قیمت ۱,۳۰۰,۰۰۰ تومان"
        )
        self.assertEqual(parsed["total_price"], 1300000)
        self.assertEqual(parsed["package_count"], 12)
        self.assertAlmostEqual(parsed["total_net_weight_kg"], 10.8)
        self.assertAlmostEqual(parsed["price_per_kg"], 120370.37, places=2)
        self.assertEqual(parsed["normalization_status"], "normalized")

    def test_50kg_sack_normalizes_as_single_sale_unit(self):
        from scripts.price_normalizer import normalize_commercial_price
        parsed = normalize_commercial_price("گونی ۵۰ کیلویی قیمت ۵,۷۲۰,۰۰۰ تومان")
        self.assertEqual(parsed["sale_unit"], "sack")
        self.assertAlmostEqual(parsed["total_net_weight_kg"], 50)
        self.assertAlmostEqual(parsed["price_per_kg"], 114400)

    def test_box_without_known_pack_weight_is_not_normalized(self):
        from scripts.price_normalizer import normalize_commercial_price
        parsed = normalize_commercial_price("قیمت هر باکس ۷۱۴,۶۰۵ تومان")
        self.assertEqual(parsed["normalization_status"], "price_found_weight_ambiguous")
        self.assertIsNone(parsed["price_per_kg"])

    def test_multi_product_query_limit_is_shared_and_hard_capped(self):
        from scripts.search_engine_v2 import limit_queries_per_run
        queries = [f"q{i}" for i in range(120)]
        self.assertEqual(len(limit_queries_per_run(queries, {"sugar", "rice"})), 53)
        self.assertEqual(limit_queries_per_run(queries, set()), [])


class PersianAndFinglishTradeVocabularyTests(unittest.TestCase):
    def test_trade_terms_include_common_persian_and_finglish_variants(self):
        from scripts.search_engine_v2 import TRADE_TERMS
        expected = (
            "توزیع", "توزیع کننده", "توزیع‌کننده", "بنکداری",
            "بازرگانی", "شرکت بازرگانی", "pakhsh", "pakhshi",
            "tozi", "tozie", "bonakdar", "bonakdari",
            "bazargani", "bazargan", "tejarat",
        )
        for term in expected:
            self.assertIn(term, TRADE_TERMS)

    def test_finglish_distribution_terms_surface_supplier_role_evidence(self):
        from scripts.search_engine_v2 import supplier_profile_evidence
        for term in ("pakhsh", "tozi", "bonakdari", "bazargani"):
            score, reasons = supplier_profile_evidence(
                f"sugar {term} wholesale Iran", "", "https://example.ir"
            )
            self.assertGreater(score, 0, term)
            self.assertIn("seller_role", reasons, term)

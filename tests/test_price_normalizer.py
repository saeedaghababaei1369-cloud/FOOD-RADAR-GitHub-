import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.price_normalizer import normalize_price_evidence, normalize_commercial_price
from scripts.page_extractor import ensure_schema, store_fetch


class PersianPriceParsingTests(unittest.TestCase):
    def test_persian_compound_thousand_is_one_amount(self):
        rows = normalize_price_evidence("هر کیلوگرم شکر فله از ۶۷ هزار و ۶۹۰ تومان به ۷۸ هزار و ۵۰۰ تومان افزایش یافت")
        self.assertEqual([r["amount"] for r in rows], [67690, 78500])
        self.assertTrue(all(r["unit"] == "kg" for r in rows))

    def test_thousand_without_remainder(self):
        rows = normalize_price_evidence("قیمت هر کیلو شکر ۶۷ هزار تومان")
        self.assertEqual(rows[0]["amount"], 67000)

    def test_low_toman_per_kg_is_review_only(self):
        rows = normalize_price_evidence("قیمت هر کیلو شکر ۱۴ تومان تا ۱۵ تومان")
        self.assertTrue(rows)
        self.assertTrue(all(r["review_required"] for r in rows))
        self.assertTrue(all("implausibly_low_toman_per_kg" in r["review_reasons"] for r in rows))

    def test_comparative_price_is_retained_but_marked_for_review(self):
        rows = normalize_price_evidence(
            "قیمت هر کیلو شکر ۱۰,۷۱۴ تومان؛ اختلاف قیمت نسبت به هفته قبل"
        )
        self.assertEqual([row["amount"] for row in rows], [10714])
        self.assertTrue(rows[0]["review_required"])
        self.assertIn(
            "comparative_or_historical_price_context",
            rows[0]["review_reasons"]
        )

    def test_rock_candy_adjacent_price_is_retained_but_not_trusted_as_sugar(self):
        rows = normalize_price_evidence(
            "قیمت هر کیلو شکر و نبات ۱۴۴,۰۰۰ تومان",
            product_terms=["شکر", "sugar"]
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["amount"], 144000)
        self.assertTrue(rows[0]["review_required"])
        self.assertIn(
            "adjacent_product_context_requires_review",
            rows[0]["review_reasons"]
        )

    def test_unmatched_product_price_is_preserved_as_review_evidence(self):
        rows = normalize_price_evidence(
            "گلوکز زرنام گالن ۴۵ کیلوگرمی ۷,۱۱۰,۰۰۰ تومان",
            product_terms=["شکر", "sugar"]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount"], 7110000)
        self.assertTrue(rows[0]["review_required"])
        self.assertEqual(rows[0]["product_match_status"], "unmatched")
        self.assertIn("price_product_context_not_matched", rows[0]["review_reasons"])

    def test_three_kilo_pack_price_is_not_mislabeled_as_per_kg(self):
        rows = normalize_price_evidence(
            "قیمت بسته ۳ کیلویی شکر ۳۴۵,۰۰۰ تومان",
            product_terms=["شکر", "sugar"]
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["amount"], 345000)
        self.assertEqual(rows[0]["unit"], "3kg_pack")
        self.assertNotEqual(rows[0]["unit"], "kg")

    def test_multiple_sacks_use_explicit_package_count_for_total_weight(self):
        row = normalize_commercial_price("قیمت ۲,۵۰۰,۰۰۰ تومان برای ۵ گونی ۲۵ کیلویی")
        self.assertEqual(row["package_count"], 5)
        self.assertEqual(row["net_weight_per_package_kg"], 25)
        self.assertEqual(row["total_net_weight_kg"], 125)
        self.assertEqual(row["price_per_kg"], 20000)
        self.assertEqual(row["normalization_status"], "normalized")

    def test_multiple_cartons_use_explicit_package_count(self):
        row = normalize_commercial_price("قیمت ۱,۲۰۰,۰۰۰ تومان برای ۲ کارتن ۱۲ کیلوگرمی")
        self.assertEqual(row["package_count"], 2)
        self.assertEqual(row["total_net_weight_kg"], 24)
        self.assertEqual(row["price_per_kg"], 50000)

    def test_dotted_thousands_price_is_parsed(self):
        row = normalize_commercial_price("قیمت ۲.۵۰۰.۰۰۰ تومان برای ۵ گونی ۲۵ کیلویی")
        self.assertEqual(row["total_price"], 2500000)
        self.assertEqual(row["total_net_weight_kg"], 125)
        self.assertEqual(row["price_per_kg"], 20000)

    def test_explicit_one_sack_is_normalized_as_single_package(self):
        row = normalize_commercial_price("قیمت ۵۰۰,۰۰۰ تومان برای یک گونی ۲۵ کیلویی")
        self.assertEqual(row["package_count"], 1)
        self.assertEqual(row["total_net_weight_kg"], 25)
        self.assertEqual(row["price_per_kg"], 20000)
        self.assertEqual(row["normalization_status"], "normalized")

    def test_weight_without_explicit_package_count_is_not_normalized(self):
        row = normalize_commercial_price("قیمت ۲,۵۰۰,۰۰۰ تومان برای گونی ۲۵ کیلویی")
        self.assertIsNone(row["package_count"])
        self.assertIsNone(row["total_net_weight_kg"])
        self.assertIsNone(row["price_per_kg"])
        self.assertEqual(row["normalization_status"], "price_found_weight_ambiguous")

    def test_pallet_count_and_lot_weight_remain_ambiguous(self):
        row = normalize_commercial_price("قیمت ۲۰,۰۰۰,۰۰۰ تومان برای ۲ پالت، وزن ۱ تن")
        self.assertEqual(row["package_count"], 2)
        self.assertIsNone(row["total_net_weight_kg"])
        self.assertIsNone(row["price_per_kg"])
        self.assertEqual(row["normalization_status"], "price_found_weight_ambiguous")

    def test_package_normalization_is_persisted_to_price_evidence_and_page_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(str(Path(tmp) / "radar.db"))
            ensure_schema(con)
            package = {
                "sale_unit": "sack", "package_count": 5,
                "net_weight_per_package_kg": 25,
                "total_net_weight_kg": 125,
                "price_per_kg": 20000,
                "confidence": 0.98,
                "normalization_status": "normalized",
            }
            price = {
                "amount": 2500000, "currency": "IRR_TOMAN", "unit": "25kg_bag",
                "packaging": "25kg", "raw_evidence": "قیمت ۲,۵۰۰,۰۰۰ تومان برای ۵ گونی ۲۵ کیلویی",
                "confidence": 0.92, "review_required": False,
                "review_reasons": [], "package_normalization": package,
            }
            store_fetch(con, "https://example.test/sugar", "http_200", {
                "title": "شکر", "seller": "فروشنده آزمایشی",
                "products": ["شکر"], "normalized_prices": [price],
            })
            evidence = con.execute("""
                SELECT sale_unit,package_count,net_weight_per_package_kg,
                       total_net_weight_kg,package_price_per_kg,
                       package_normalization_confidence,package_normalization_status
                FROM price_evidence
            """).fetchone()
            page_prices = con.execute(
                "SELECT normalized_prices FROM page_fetches"
            ).fetchone()[0]
            con.close()
            self.assertEqual(evidence, ("sack", 5, 25, 125, 20000, 0.98, "normalized"))
            self.assertIn('"package_normalization"', page_prices)

    def test_legacy_price_evidence_schema_gets_package_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(str(Path(tmp) / "legacy.db"))
            con.execute("""
                CREATE TABLE price_evidence (
                    id INTEGER PRIMARY KEY, url TEXT NOT NULL, seller TEXT,
                    product TEXT, amount REAL NOT NULL, currency TEXT NOT NULL,
                    unit TEXT, packaging TEXT, raw_evidence TEXT NOT NULL,
                    confidence REAL, review_required INTEGER DEFAULT 0,
                    review_reasons TEXT, observed_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            ensure_schema(con)
            columns = {row[1] for row in con.execute("PRAGMA table_info(price_evidence)")}
            con.close()
            self.assertTrue({
                "sale_unit", "package_count", "net_weight_per_package_kg",
                "total_net_weight_kg", "package_price_per_kg",
                "package_normalization_confidence", "package_normalization_status",
            }.issubset(columns))

    def test_review_price_is_preserved_but_not_added_to_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(str(Path(tmp) / "radar.db"))
            ensure_schema(con)
            store_fetch(con, "https://example.test/sugar", "http_200", {
                "title": "شکر",
                "products": ["شکر"],
                "normalized_prices": [{
                    "amount": 14, "currency": "IRR_TOMAN", "unit": "kg",
                    "raw_evidence": "هر کیلو شکر ۱۴ تومان",
                    "confidence": 0.92, "review_required": True,
                    "review_reasons": ["implausibly_low_toman_per_kg"]
                }]
            })
            evidence = con.execute("SELECT review_required, amount FROM price_evidence").fetchone()
            history_count = con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
            con.close()
            self.assertEqual(evidence, (1, 14))
            self.assertEqual(history_count, 0)


if __name__ == "__main__":
    unittest.main()
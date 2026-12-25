import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.price_normalizer import normalize_price_evidence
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

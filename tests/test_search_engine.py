import tempfile
import unittest
from pathlib import Path

from scripts.database import initialize
from scripts.search_engine_v2 import canonical, save


class DatabaseTests(unittest.TestCase):
    def test_schema_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "nested" / "radar.db"
            con = initialize(db_path)
            names = {
                row[0] for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertTrue({"search_results", "search_runs", "result_sources"} <= names)
            con.close()

            # Exercise the actual save path against a temporary project DB.
            import scripts.search_engine_v2 as engine
            old_db = engine.DB
            engine.DB = db_path
            try:
                self.assertTrue(save("q", "title", "https://example.com/item?id=7&utm_source=x", "s", "test"))
                self.assertFalse(save("q2", "title", "https://example.com/item?id=7", "s", "test"))
                con = __import__("sqlite3").connect(db_path)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM search_results").fetchone()[0], 1)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM result_sources").fetchone()[0], 2)
                con.close()
            finally:
                engine.DB = old_db

    def test_canonical_keeps_identity_query(self):
        self.assertEqual(
            canonical("https://EXAMPLE.com/item/?id=42&utm_source=ad#top"),
            "https://example.com/item?id=42"
        )

    def test_canonical_rejects_non_http(self):
        self.assertEqual(canonical("javascript:alert(1)"), "")


if __name__ == "__main__":
    unittest.main()

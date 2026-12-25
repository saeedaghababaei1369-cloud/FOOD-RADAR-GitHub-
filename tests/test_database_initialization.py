import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.database import initialize


class DatabaseInitializationTests(unittest.TestCase):
    def test_initialize_creates_missing_parent_and_shared_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "nested" / "data" / "radar.db"
            con = initialize(db_path)
            try:
                tables = {
                    row[0] for row in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                self.assertTrue({"sources", "search_results", "search_runs",
                                 "result_sources", "observations", "price_history"}
                                .issubset(tables))
                run_columns = {
                    row[1] for row in con.execute("PRAGMA table_info(search_runs)")
                }
                self.assertTrue({"run_id", "run_attempt"}.issubset(run_columns))
                self.assertEqual(
                    con.execute("PRAGMA foreign_keys").fetchone()[0], 1
                )
            finally:
                con.close()
            self.assertTrue(db_path.is_file())

    def test_initialize_migrates_legacy_search_tables_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy" / "radar.db"
            db_path.parent.mkdir(parents=True)
            con = sqlite3.connect(db_path)
            con.executescript("""
                CREATE TABLE search_results (
                    id INTEGER PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT
                );
                CREATE TABLE search_runs (
                    id INTEGER PRIMARY KEY,
                    query TEXT,
                    source TEXT,
                    results_count INTEGER
                );
                INSERT INTO search_results(url, title)
                VALUES ('https://example.ir/sugar', 'نمونه قدیمی');
                INSERT INTO search_runs(query, source, results_count)
                VALUES ('فروش عمده شکر', 'legacy', 1);
            """)
            con.commit()
            con.close()

            con = initialize(db_path)
            try:
                self.assertEqual(
                    con.execute("SELECT title FROM search_results").fetchone()[0],
                    "نمونه قدیمی"
                )
                self.assertEqual(
                    con.execute("SELECT results_count FROM search_runs").fetchone()[0],
                    1
                )
                run_columns = {
                    row[1] for row in con.execute("PRAGMA table_info(search_runs)")
                }
                self.assertTrue({"started_at", "notes", "run_id", "run_attempt"}
                                .issubset(run_columns))
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()

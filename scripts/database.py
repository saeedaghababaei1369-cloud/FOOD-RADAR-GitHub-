import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"


def ensure_column(con, table, column, definition):
    columns = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initialize(db_path=DB):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript("""
    CREATE TABLE IF NOT EXISTS sources (
        id INTEGER PRIMARY KEY,
        url TEXT UNIQUE NOT NULL,
        source_type TEXT,
        source_name TEXT,
        added_at TEXT DEFAULT CURRENT_TIMESTAMP,
        last_checked TEXT,
        status TEXT DEFAULT 'pending'
    );

    CREATE TABLE IF NOT EXISTS search_results (
        id INTEGER PRIMARY KEY,
        query TEXT,
        title TEXT,
        url TEXT NOT NULL,
        snippet TEXT,
        engine TEXT,
        domain TEXT,
        relevance_score INTEGER DEFAULT 0,
        relevance_reason TEXT,
        found_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS search_runs (
        id INTEGER PRIMARY KEY,
        query TEXT,
        source TEXT,
        results_count INTEGER DEFAULT 0,
        started_at TEXT DEFAULT CURRENT_TIMESTAMP,
        notes TEXT
    );

    CREATE TABLE IF NOT EXISTS result_sources (
        id INTEGER PRIMARY KEY,
        result_id INTEGER NOT NULL,
        engine TEXT NOT NULL,
        query TEXT NOT NULL,
        discovered_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(result_id, engine, query),
        FOREIGN KEY(result_id) REFERENCES search_results(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS observations (
        id INTEGER PRIMARY KEY,
        source_id INTEGER,
        product TEXT,
        brand TEXT,
        seller TEXT,
        phone TEXT,
        price REAL,
        currency TEXT,
        quantity REAL,
        unit TEXT,
        packaging TEXT,
        minimum_order TEXT,
        location TEXT,
        delivery_cost REAL,
        final_price REAL,
        evidence TEXT,
        risk_flags TEXT,
        confidence REAL,
        observed_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(source_id) REFERENCES sources(id)
    );

    CREATE TABLE IF NOT EXISTS price_history (
        id INTEGER PRIMARY KEY,
        product TEXT NOT NULL,
        seller TEXT,
        price REAL,
        currency TEXT,
        unit TEXT,
        source_url TEXT,
        observed_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Upgrade older databases in place without deleting collected records.
    for column, definition in (
        ("query", "TEXT"), ("title", "TEXT"), ("url", "TEXT"),
        ("snippet", "TEXT"), ("engine", "TEXT"), ("domain", "TEXT"),
        ("relevance_score", "INTEGER DEFAULT 0"),
        ("relevance_reason", "TEXT"), ("found_at", "TEXT")
    ):
        ensure_column(con, "search_results", column, definition)
    for column, definition in (
        ("query", "TEXT"), ("source", "TEXT"),
        ("results_count", "INTEGER DEFAULT 0"),
        ("started_at", "TEXT"), ("notes", "TEXT"),
        ("run_id", "TEXT"), ("run_attempt", "TEXT")
    ):
        ensure_column(con, "search_runs", column, definition)

    con.execute("""
        UPDATE search_results SET found_at = CURRENT_TIMESTAMP
        WHERE found_at IS NULL OR found_at = ''
    """)
    con.execute("""
        UPDATE search_runs SET started_at = CURRENT_TIMESTAMP
        WHERE started_at IS NULL OR started_at = ''
    """)
    con.executescript("""
    CREATE INDEX IF NOT EXISTS idx_product ON observations(product);
    CREATE INDEX IF NOT EXISTS idx_price ON observations(price);
    CREATE INDEX IF NOT EXISTS idx_seller ON observations(seller);
    CREATE INDEX IF NOT EXISTS idx_history_product ON price_history(product);
    CREATE INDEX IF NOT EXISTS idx_search_found_at ON search_results(found_at);
    CREATE INDEX IF NOT EXISTS idx_search_domain ON search_results(domain);
    CREATE INDEX IF NOT EXISTS idx_search_runs_query ON search_runs(query);
    CREATE INDEX IF NOT EXISTS idx_search_runs_identity ON search_runs(run_id, run_attempt);
    """)
    con.commit()
    return con


if __name__ == "__main__":
    con = initialize()
    tables = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    print("پایگاه داده آماده است.")
    print("مسیر:", DB)
    print("جدول‌ها:")
    for (name,) in tables:
        print("-", name)
    con.close()

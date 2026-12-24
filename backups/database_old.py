import sqlite3
from pathlib import Path

BASE = Path.home() / "food_radar"
DB = BASE / "data" / "radar.db"

con = sqlite3.connect(DB)
con.execute("PRAGMA journal_mode=WAL")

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

CREATE TABLE IF NOT EXISTS search_runs (
    id INTEGER PRIMARY KEY,
    query TEXT,
    source TEXT,
    results_count INTEGER DEFAULT 0,
    started_at TEXT DEFAULT CURRENT_TIMESTAMP,
    notes TEXT
);

CREATE INDEX IF NOT EXISTS idx_product
ON observations(product);

CREATE INDEX IF NOT EXISTS idx_price
ON observations(price);

CREATE INDEX IF NOT EXISTS idx_seller
ON observations(seller);

CREATE INDEX IF NOT EXISTS idx_history_product
ON price_history(product);
""")

con.commit()

tables = con.execute("""
SELECT name FROM sqlite_master
WHERE type='table' ORDER BY name
""").fetchall()

print("پایگاه داده آماده است.")
print("مسیر:", DB)
print("جدول‌های ساخته‌شده:")
for table in tables:
    print("-", table[0])

con.close()

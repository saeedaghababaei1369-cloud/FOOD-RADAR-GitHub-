import requests, feedparser, sqlite3, time
from pathlib import Path
from urllib.parse import urlencode

BASE = Path.home() / "food_radar"
DB = BASE / "data" / "radar.db"
QUERY_FILE = BASE / "data" / "queries.txt"

con = sqlite3.connect(DB)
con.execute("PRAGMA journal_mode=WAL")

con.executescript("""
CREATE TABLE IF NOT EXISTS search_results (
 id INTEGER PRIMARY KEY,
 query TEXT,
 title TEXT,
 url TEXT,
 snippet TEXT,
 engine TEXT,
 found_at TEXT DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(query,url)
);
""")

queries = [
 x.strip() for x in QUERY_FILE.read_text(encoding="utf-8").splitlines()
 if x.strip() and not x.startswith("#")
]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 FoodRadar/1.0"})

total = 0

for i, query in enumerate(queries, 1):
    print(f"\n[{i}/{len(queries)}] جست‌وجو: {query}")

    try:
        params = urlencode({"format": "rss", "q": query})
        url = "https://www.bing.com/search?" + params
        response = session.get(url, timeout=25)
        response.raise_for_status()

        feed = feedparser.parse(response.content)
        count = 0

        for item in feed.entries:
            link = item.get("link", "").strip()
            if not link:
                continue

            title = item.get("title", "")
            snippet = item.get("summary", "")

            con.execute("""
                INSERT OR IGNORE INTO search_results
                (query,title,url,snippet,engine)
                VALUES (?,?,?,?,?)
            """, (query, title, link, snippet, "Bing RSS"))

            con.execute("""
                INSERT OR IGNORE INTO sources
                (url,source_type,source_name,status)
                VALUES (?,?,?,?)
            """, (link, "search_result", "Bing", "pending"))

            count += 1

        con.commit()
        total += count
        print("نتیجه دریافتی:", count)

    except Exception as e:
        print("خطا:", str(e))

    time.sleep(2)

print("\nجست‌وجو تمام شد.")
print("تعداد نتایج دریافتی:", total)

saved = con.execute(
    "SELECT COUNT(*) FROM search_results"
).fetchone()[0]

print("کل نتایج ذخیره‌شده:", saved)
con.close()

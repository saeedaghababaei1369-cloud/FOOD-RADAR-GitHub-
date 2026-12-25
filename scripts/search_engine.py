import requests, feedparser, sqlite3, time, re
from pathlib import Path
from urllib.parse import urlparse

try:
    from scripts.product_config import load_active_products
    from scripts.search_engine_v2 import detect_product_category
    from scripts.database import initialize as initialize_database
except ModuleNotFoundError:
    from product_config import load_active_products
    from search_engine_v2 import detect_product_category
    from database import initialize as initialize_database

ACTIVE_PRODUCTS = load_active_products()
if not ACTIVE_PRODUCTS:
    print("موتور قدیمی نیز قفل است: هیچ کالایی فعال نشده و هیچ درخواست اینترنتی ارسال نمی‌شود.")
    raise SystemExit(0)

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
QUERY_FILE = BASE / "data" / "queries.txt"

POSITIVE = [
    "شکر", "قند", "فروش", "عمده", "تناژ", "تن", "کیلو",
    "قیمت", "بارگیری", "انبار", "کارخانه", "واردات",
    "تامین", "تأمین", "پخش", "بنکدار", "برزیلی",
    "sugar", "wholesale", "bulk", "supplier", "refinery"
]
NEGATIVE = [
    "basketball", "football", "carmax", "lexus", "gym",
    "domain reselling", "university", "soapbox", "gaming",
    "بازی", "ورزش", "دانشگاه", "خودرو"
]
TARGET_DOMAINS = [
    "buskool.com", "divar.ir", "sheypoor.com",
    "bazar", "anbar", "telegram.me", "t.me",
    "instagram.com", "rubika.ir"
]

def score_result(title, snippet, url):
    text = f"{title} {snippet} {url}".lower()
    score = 0
    reasons = []

    for word in POSITIVE:
        if word.lower() in text:
            score += 2
            reasons.append("+" + word)

    for word in NEGATIVE:
        if word.lower() in text:
            score -= 4
            reasons.append("-" + word)

    domain = urlparse(url).netloc.lower()
    if domain.endswith(".ir"):
        score += 3
        reasons.append("+دامنه ایران")

    if any(d in domain for d in TARGET_DOMAINS):
        score += 3
        reasons.append("+منبع هدف")

    return score, ",".join(reasons[:12]), domain

def add_column(con, table, column, definition):
    existing = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    if column not in existing:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

DB.parent.mkdir(parents=True, exist_ok=True)
# Initialize/migrate the shared schema before the legacy collector touches it.
# This keeps direct runs safe even when the scheduled workflow was not used.
con = initialize_database(DB)
con.execute("PRAGMA busy_timeout=30000")

add_column(con, "search_results", "relevance_score", "INTEGER DEFAULT 0")
add_column(con, "search_results", "relevance_reason", "TEXT")
add_column(con, "search_results", "domain", "TEXT")
con.commit()

queries = [
    x.strip() for x in QUERY_FILE.read_text(encoding="utf-8").splitlines()
    if x.strip() and not x.startswith("#")
]
queries = [q for q in queries if detect_product_category(q) in ACTIVE_PRODUCTS]

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
})

total = 0
errors = 0

print("FOOD RADAR - IRAN SEARCH ENGINE")
print("عبارت‌های جست‌وجو:", len(queries))
print("نتایج قبلی حفظ می‌شوند.")
print("=" * 45)

for i, query in enumerate(queries, 1):
    print(f"\n[{i}/{len(queries)}] {query}")
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    count = 0
    high = 0
    error_note = ""

    try:
        response = None
        for attempt in range(2):
            try:
                response = session.get(
                    "https://www.bing.com/search",
                    params={
                        "q": query,
                        "format": "rss",
                        "cc": "IR",
                        "setlang": "fa-IR",
                        "mkt": "fa-IR"
                    },
                    timeout=30
                )
                response.raise_for_status()
                break
            except Exception:
                if attempt == 1:
                    raise
                time.sleep(4)

        feed = feedparser.parse(response.content)

        for item in feed.entries:
            link = item.get("link", "").strip()
            if not link:
                continue

            host = urlparse(link).netloc.lower().split(":")[0]
            if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
                print("رد منبع یوتیوب:", link)
                continue

            title = item.get("title", "").strip()
            snippet = item.get("summary", "").strip()
            points, reason, domain = score_result(title, snippet, link)

            con.execute("""
                INSERT OR IGNORE INTO search_results
                (query,title,url,snippet,engine,relevance_score,relevance_reason,domain)
                VALUES (?,?,?,?,?,?,?,?)
            """, (
                query, title, link, snippet, "Bing RSS - Iran",
                points, reason, domain
            ))

            con.execute("""
                INSERT OR IGNORE INTO sources
                (url,source_type,source_name,status)
                VALUES (?,?,?,?)
            """, (link, "search_result", "Bing RSS Iran", "pending"))

            count += 1
            if points >= 5:
                high += 1

        con.execute("""
            INSERT INTO search_runs
            (query,source,results_count,notes)
            VALUES (?,?,?,?)
        """, (
            query, "Bing RSS - Iran",
            count,
            f"high_score={high}; started={started}; region=IR; language=fa-IR"
        ))

        con.commit()
        total += count
        print(f"نتیجه: {count} | سرنخ با امتیاز بالا: {high}")

    except Exception as e:
        errors += 1
        error_note = str(e)[:250]
        con.execute("""
            INSERT INTO search_runs
            (query,source,results_count,notes)
            VALUES (?,?,?,?)
        """, (query, "Bing RSS - Iran", 0, "ERROR: " + error_note))
        con.commit()
        print("خطا:", error_note)

    time.sleep(2)

print("\n" + "=" * 45)
print("پایان جست‌وجو")
print("نتایج دریافتی در این اجرا:", total)
print("خطاها:", errors)

print("\n۱۵ نتیجه با بالاترین امتیاز:")
for row in con.execute("""
    SELECT relevance_score,title,url
    FROM search_results
    ORDER BY relevance_score DESC, found_at DESC
    LIMIT 15
"""):
    print(f"\nامتیاز: {row[0]}\nعنوان: {row[1]}\nآدرس: {row[2]}")

print("\nکل نتایج دیتابیس:",
      con.execute("SELECT COUNT(*) FROM search_results").fetchone()[0])
print("کل اجراهای ثبت‌شده:",
      con.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0])

con.close()

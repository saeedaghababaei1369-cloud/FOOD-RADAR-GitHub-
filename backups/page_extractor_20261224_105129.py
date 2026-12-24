import requests, sqlite3, re, time, json
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup

BASE = Path.home() / "food_radar"
DB = BASE / "data" / "radar.db"

con = sqlite3.connect(DB)
con.execute("""
CREATE TABLE IF NOT EXISTS page_fetches (
 id INTEGER PRIMARY KEY,
 url TEXT UNIQUE,
 domain TEXT,
 title TEXT,
 prices TEXT,
 phones TEXT,
 keywords TEXT,
 excerpt TEXT,
 status TEXT,
 fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
)
""")
con.commit()

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (compatible; FoodRadar/1.0)"
})

def digits(s):
    return s.translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789"
    ))

def allowed(url):
    try:
        p = urlparse(url)
        rp = RobotFileParser()
        rp.set_url(f"{p.scheme}://{p.netloc}/robots.txt")
        rp.read()
        return rp.can_fetch(session.headers["User-Agent"], url)
    except Exception:
        return False

rows = con.execute("""
SELECT url FROM search_results
ORDER BY id
LIMIT 20
""").fetchall()

for i, (url,) in enumerate(rows, 1):
    print(f"\n[{i}/{len(rows)}] {url}")

    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            print("رد شد: آدرس نامعتبر")
            continue

        if not allowed(url):
            print("رد شد: محدودیت robots.txt یا عدم امکان بررسی")
            continue

        r = session.get(url, timeout=20)
        r.raise_for_status()

        if "text/html" not in r.headers.get("Content-Type", ""):
            print("رد شد: صفحه HTML نیست")
            continue

        r.encoding = r.apparent_encoding
        soup = BeautifulSoup(r.text, "html.parser")

        title = soup.title.get_text(" ", strip=True) if soup.title else ""

        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        clean = digits(text)

        price_pattern = (
            r"\d[\d٬,.\s]{2,}"
            r"\s*(?:تومان|تومن|ریال|دلار)"
            r"(?:\s*(?:هر\s*)?(?:کیلو|کیلوگرم|تن|کارتن))?"
        )
        prices = list(dict.fromkeys(
            re.findall(price_pattern, clean, re.I)
        ))[:50]

        phones = list(dict.fromkeys(re.findall(
            r"(?<!\d)(?:\+98|0098|0)?9\d{9}(?!\d)|"
            r"(?<!\d)0\d{2,3}[- ]?\d{7,8}(?!\d)",
            clean
        )))[:30]

        terms = [
            "عمده", "تناژ", "کارخانه", "انبار", "فروش فوری",
            "موجودی", "بدون واسطه", "تحویل", "قیمت همکاری"
        ]
        found = [x for x in terms if x in text]

        con.execute("""
        INSERT OR REPLACE INTO page_fetches
        (url,domain,title,prices,phones,keywords,excerpt,status)
        VALUES (?,?,?,?,?,?,?,?,?)
        """, (
            url, p.netloc, title,
            json.dumps(prices, ensure_ascii=False),
            json.dumps(phones, ensure_ascii=False),
            json.dumps(found, ensure_ascii=False),
            text[:5000], str(r.status_code)
        ))
        con.commit()

        print("صفحه خوانده شد | قیمت احتمالی:", len(prices),
              "| تلفن احتمالی:", len(phones))

    except Exception as e:
        print("خطا:", str(e)[:180])

    time.sleep(3)

count = con.execute(
    "SELECT COUNT(*) FROM page_fetches"
).fetchone()[0]

print("\nتعداد صفحات ذخیره‌شده:", count)
print("پایگاه داده:", DB)
con.close()

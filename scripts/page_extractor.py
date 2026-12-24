import json
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
USER_AGENT = "FoodRadar/1.0 (+public-page research)"
TIMEOUT = 15
BATCH_SIZE = 50


def digits(value):
    return value.translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789"
    ))


def robots_allowed(url, session):
    """Fail closed: do not fetch a page when robots policy cannot be checked."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        response = session.get(robots_url, timeout=TIMEOUT)
        if response.status_code in (401, 403):
            return False
        if response.status_code == 404:
            return True
        response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        return parser.can_fetch(USER_AGENT, url)
    except requests.RequestException:
        return False


def ensure_schema(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS page_fetches (
            id INTEGER PRIMARY KEY,
            url TEXT UNIQUE NOT NULL,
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


def extract_page(url, session):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None, "invalid_url"
    if not robots_allowed(url, session):
        return None, "robots_disallowed_or_unavailable"

    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "").lower()
    if "text/html" not in content_type:
        return None, "not_html"

    response.encoding = response.apparent_encoding
    soup = BeautifulSoup(response.text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    clean = digits(page_text)

    price_pattern = (
        r"\d[\d٬,.\s]{2,}\s*(?:تومان|تومن|ریال|دلار)"
        r"(?:\s*(?:هر\s*)?(?:کیلو|کیلوگرم|تن|کارتن))?"
    )
    prices = list(dict.fromkeys(re.findall(price_pattern, clean, re.I)))[:50]
    phones = list(dict.fromkeys(re.findall(
        r"(?<!\d)(?:\+98|0098|0)?9\d{9}(?!\d)|"
        r"(?<!\d)0\d{2,3}[- ]?\d{7,8}(?!\d)", clean
    )))[:30]
    keywords = [
        word for word in (
            "عمده", "تناژ", "کارخانه", "انبار", "فروش فوری",
            "موجودی", "بدون واسطه", "تحویل", "قیمت همکاری"
        ) if word in page_text
    ]
    return {
        "url": url,
        "domain": parsed.netloc,
        "title": title,
        "prices": prices,
        "phones": phones,
        "keywords": keywords,
        "excerpt": page_text[:5000],
        "status": str(response.status_code),
    }, None


def main():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    ensure_schema(con)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    rows = con.execute("""
        SELECT s.url
        FROM search_results AS s
        LEFT JOIN page_fetches AS p ON p.url = s.url
        WHERE p.url IS NULL
        ORDER BY s.id DESC
        LIMIT ?
    """, (BATCH_SIZE,)).fetchall()

    print(f"صفحات جدید برای بررسی: {len(rows)}")
    for index, (url,) in enumerate(rows, 1):
        print(f"[{index}/{len(rows)}] {url}")
        try:
            result, reason = extract_page(url, session)
            if result:
                con.execute("""
                    INSERT OR REPLACE INTO page_fetches
                    (url,domain,title,prices,phones,keywords,excerpt,status)
                    VALUES (?,?,?,?,?,?,?,?)
                """, (
                    result["url"], result["domain"], result["title"],
                    json.dumps(result["prices"], ensure_ascii=False),
                    json.dumps(result["phones"], ensure_ascii=False),
                    json.dumps(result["keywords"], ensure_ascii=False),
                    result["excerpt"], result["status"]
                ))
                con.commit()
                print("ذخیره شد؛ قیمت احتمالی:", len(result["prices"]),
                      "| تلفن احتمالی:", len(result["phones"]))
            else:
                print("رد شد:", reason)
        except requests.RequestException as exc:
            print("خطای شبکه:", str(exc)[:180])
        except Exception as exc:
            print("خطا:", str(exc)[:180])
        time.sleep(2)

    total = con.execute("SELECT COUNT(*) FROM page_fetches").fetchone()[0]
    print("تعداد صفحات ذخیره‌شده:", total)
    print("پایگاه داده:", DB)
    con.close()


if __name__ == "__main__":
    main()

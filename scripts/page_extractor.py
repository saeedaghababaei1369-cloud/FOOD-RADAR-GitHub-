import ipaddress
import json
import re
import socket
import sqlite3
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
USER_AGENT = "FoodRadar/1.0 (+public-page research)"
TIMEOUT = 15
BATCH_SIZE = 50
MAX_REDIRECTS = 5


def digits(value):
    return value.translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789"
    ))


def public_http_url(url):
    """Reject non-HTTP, localhost, private, reserved and non-public destinations."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
            return False
        try:
            addresses = {ipaddress.ip_address(host)}
        except ValueError:
            try:
                addresses = {
                    ipaddress.ip_address(item[4][0])
                    for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
                }
            except (OSError, ValueError):
                return False
        return bool(addresses) and all(address.is_global for address in addresses)
    except (TypeError, ValueError):
        return False


def safe_get(url, session):
    """Follow a small number of redirects, validating every destination first."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not public_http_url(current):
            raise ValueError("blocked_non_public_or_invalid_url")
        response = session.get(
            current, timeout=TIMEOUT, allow_redirects=False
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise requests.RequestException("redirect_without_location")
        current = urljoin(current, location)
    raise requests.RequestException("too_many_redirects")


def robots_allowed(url, session):
    """Fail closed: do not fetch a page when robots policy cannot be checked."""
    parsed = urlparse(url)
    if not public_http_url(url):
        return False
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        response = safe_get(robots_url, session)
        if response.status_code in (401, 403):
            return False
        if response.status_code == 404:
            return True
        response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        return parser.can_fetch(USER_AGENT, url)
    except (requests.RequestException, ValueError):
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


def store_fetch(con, url, status, result=None):
    parsed = urlparse(url)
    con.execute("""
        INSERT OR REPLACE INTO page_fetches
        (url,domain,title,prices,phones,keywords,excerpt,status,fetched_at)
        VALUES (?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
    """, (
        url,
        parsed.netloc,
        (result or {}).get("title", ""),
        json.dumps((result or {}).get("prices", []), ensure_ascii=False),
        json.dumps((result or {}).get("phones", []), ensure_ascii=False),
        json.dumps((result or {}).get("keywords", []), ensure_ascii=False),
        (result or {}).get("excerpt", ""),
        status,
    ))
    con.commit()


def extract_page(url, session):
    parsed = urlparse(url)
    if not public_http_url(url):
        return None, "blocked_non_public_or_invalid_url"
    if not robots_allowed(url, session):
        return None, "robots_disallowed_or_unavailable"

    response = safe_get(url, session)
    response.raise_for_status()
    final_url = response.url or url
    if final_url != url and not robots_allowed(final_url, session):
        return None, "redirect_target_robots_disallowed"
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
        r"\d[\d٬,.\s]{2,}\s*(?:تومان|تومن|ریال|دلار|USD|IRR)"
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
        "url": final_url,
        "domain": urlparse(final_url).netloc,
        "title": title,
        "prices": prices,
        "phones": phones,
        "keywords": keywords,
        "excerpt": page_text[:5000],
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
           OR (p.status NOT LIKE 'robots_%'
               AND p.fetched_at < datetime('now','-7 days'))
           OR (p.status LIKE 'robots_%'
               AND p.fetched_at < datetime('now','-30 days'))
        ORDER BY s.id DESC
        LIMIT ?
    """, (BATCH_SIZE,)).fetchall()

    print(f"صفحات جدید یا نیازمند بازبینی: {len(rows)}")
    for index, (url,) in enumerate(rows, 1):
        print(f"[{index}/{len(rows)}] {url}")
        try:
            result, reason = extract_page(url, session)
            if result:
                store_fetch(con, url, "http_200", result)
                print("ذخیره شد؛ قیمت احتمالی:", len(result["prices"]),
                      "| تلفن احتمالی:", len(result["phones"]))
            else:
                store_fetch(con, url, reason)
                print("ثبت وضعیت:", reason)
        except requests.RequestException as exc:
            status = f"error_{type(exc).__name__}"
            store_fetch(con, url, status)
            print("خطای شبکه:", str(exc)[:180])
        except Exception as exc:
            status = f"error_{type(exc).__name__}"
            store_fetch(con, url, status)
            print("خطا:", str(exc)[:180])
        time.sleep(2)

    total = con.execute("SELECT COUNT(*) FROM page_fetches").fetchone()[0]
    print("تعداد URLهای ثبت‌شده در مرحله استخراج:", total)
    print("پایگاه داده:", DB)
    con.close()


if __name__ == "__main__":
    main()

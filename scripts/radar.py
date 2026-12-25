import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parents[1]
URL_FILE = BASE / "data" / "urls.txt"
OUT_FILE = BASE / "data" / "results.jsonl"
USER_AGENT = "FoodRadar/1.0 (+public-page research)"
TIMEOUT = 15


def normalize(value):
    table = str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789"
    )
    return value.translate(table).replace("٬", "").replace(",", "")


def robots_allowed(url, session):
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


def extract(url, session):
    if not robots_allowed(url, session):
        return {"url": url, "status": "robots_disallowed_or_unavailable"}

    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    if "text/html" not in response.headers.get("Content-Type", "").lower():
        return {"url": url, "status": "not_html"}

    response.encoding = response.apparent_encoding
    soup = BeautifulSoup(response.text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    clean = normalize(page_text)

    prices = re.findall(
        r"\d[\d. ]{2,}(?:\s*(?:تومان|ریال|دلار|USD|تومن))?"
        r"(?:\s*(?:هر\s*)?(?:کیلو|کیلوگرم|تن|گرم))?",
        clean, re.I
    )
    phones = re.findall(
        r"(?<!\d)(?:\+98|0098|0)?9\d{9}(?!\d)|"
        r"(?<!\d)0\d{2,3}[- ]?\d{7,8}(?!\d)",
        clean
    )
    return {
        "time": datetime.now().astimezone().isoformat(),
        "url": url,
        "http_status": response.status_code,
        "title": title,
        "prices_found": list(dict.fromkeys(prices))[:100],
        "public_phones_found": list(dict.fromkeys(phones))[:30],
        "text_excerpt": page_text[:5000],
    }


def main():
    try:
        from scripts.product_config import load_active_products
    except ModuleNotFoundError:
        from product_config import load_active_products
    if not load_active_products():
        print("خزنده قدیمی نیز قفل است: هیچ کالایی فعال نشده و هیچ URL واکشی نمی‌شود.")
        return
    URL_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not URL_FILE.exists():
        URL_FILE.write_text("", encoding="utf-8")
    urls = [
        line.strip()
        for line in URL_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not urls:
        print("فهرست آدرس‌ها خالی است:", URL_FILE)
        return

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    for url in urls:
        print("در حال بررسی:", url)
        try:
            result = extract(url, session)
        except requests.RequestException as exc:
            result = {"time": datetime.now().astimezone().isoformat(),
                      "url": url, "error": str(exc)}
        with OUT_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        print("ثبت شد:", result.get("status", result.get("http_status", "error")))
        time.sleep(2)
    print("پایان. فایل نتایج:", OUT_FILE)


if __name__ == "__main__":
    main()

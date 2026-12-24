import requests, re, json
from bs4 import BeautifulSoup
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

BASE = Path.home() / "food_radar"
URL_FILE = BASE / "data" / "urls.txt"
OUT_FILE = BASE / "data" / "results.jsonl"

def normalize(s):
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return s.translate(table).replace("٬", "").replace(",", "")

def extract(url):
    if urlparse(url).scheme not in ("http", "https"):
        return None

    headers = {"User-Agent": "FoodRadar/0.1 (public-page research)"}
    try:
        r = requests.get(url, headers=headers, timeout=25)
        r.raise_for_status()
        r.encoding = r.apparent_encoding

        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        text = soup.get_text(" ", strip=True)
        text = re.sub(r"\s+", " ", text)[:30000]
        clean = normalize(text)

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
            "status": r.status_code,
            "title": title,
            "prices_found": list(dict.fromkeys(prices))[:100],
            "public_phones_found": list(dict.fromkeys(phones))[:30],
            "text_excerpt": text[:5000]
        }

    except Exception as e:
        return {"time": datetime.now().astimezone().isoformat(),
                "url": url, "error": str(e)}

def main():
    if not URL_FILE.exists():
        URL_FILE.write_text("", encoding="utf-8")
    urls = [x.strip() for x in URL_FILE.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.strip().startswith("#")]

    if not urls:
        print("فهرست آدرس‌ها خالی است:", URL_FILE)
        return

    for url in urls:
        print("در حال بررسی:", url)
        result = extract(url)
        if result:
            with OUT_FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
            print("ذخیره شد.")
    print("پایان. فایل نتایج:", OUT_FILE)

if __name__ == "__main__":
    main()

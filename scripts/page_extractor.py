import ipaddress
import json
from io import BytesIO
import re
import socket
import sqlite3
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

try:
    from scripts.price_normalizer import normalize_price_evidence
except ImportError:  # direct script execution from scripts/
    from price_normalizer import normalize_price_evidence

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
USER_AGENT = "FoodRadar/1.0 (+public-page research)"
TIMEOUT = 15
BATCH_SIZE = 25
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
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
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
        response = session.get(current, timeout=TIMEOUT, allow_redirects=False)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise requests.RequestException("redirect_without_location")
        current = urljoin(current, location)
    raise requests.RequestException("too_many_redirects")


def robots_allowed(url, session):
    """Fail closed and cache one robots policy per origin for this run."""
    parsed = urlparse(url)
    if not public_http_url(url):
        return False
    origin = (parsed.scheme.lower(), parsed.netloc.lower())
    cache = getattr(session, "_food_radar_robots_cache", None)
    if cache is None:
        cache = {}
        session._food_radar_robots_cache = cache
    cached = cache.get(origin)
    if cached is False:
        return False
    if cached is True:
        return True
    if isinstance(cached, RobotFileParser):
        return cached.can_fetch(USER_AGENT, url)

    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        response = safe_get(robots_url, session)
        if response.status_code in (401, 403):
            cache[origin] = False
            return False
        if response.status_code == 404:
            cache[origin] = True
            return True
        response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        cache[origin] = parser
        return parser.can_fetch(USER_AGENT, url)
    except (requests.RequestException, ValueError):
        cache[origin] = False
        return False



def ocr_image_text(content, language="eng+fas+por+ara", max_side=2400):
    """OCR a public image with bounded dimensions; requires local Tesseract."""
    from PIL import Image, ImageOps
    import pytesseract
    image = Image.open(BytesIO(content))
    image = ImageOps.exif_transpose(image).convert("L")
    image.thumbnail((max_side, max_side))
    return pytesseract.image_to_string(
        image, lang=language, config="--oem 1 --psm 6"
    ).strip()


def _pil_png_bytes(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def extract_pdf_text(content, max_pages=100, max_ocr_pages=20):
    """Extract selectable PDF text and OCR otherwise-empty pages, up to a safe cap."""
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(content), strict=False)
    output = []
    scanned_pages = 0
    for index, page in enumerate(reader.pages[:max_pages]):
        text = (page.extract_text() or "").strip()
        if not text and scanned_pages < max_ocr_pages:
            scanned_pages += 1
            try:
                import pypdfium2 as pdfium
                document = pdfium.PdfDocument(content)
                bitmap = document[index].render(scale=1.5, rev_byteorder=True)
                text = ocr_image_text(_pil_png_bytes(bitmap.to_pil()))
                document.close()
            except ImportError as exc:
                raise RuntimeError("pdf_ocr_dependency_unavailable") from exc
        output.append(text)
    return "\n".join(output)


def extract_structured_data(soup):
    """Read public Product, Offer and Organization facts from JSON-LD markup."""
    products, sellers, offers = [], [], []

    def add_unique(target, value):
        value = str(value).strip() if value is not None else ""
        if value and value not in target:
            target.append(value)

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return

        types = node.get("@type", [])
        if isinstance(types, str):
            types = [types]
        types = {str(item).lower() for item in types}

        if "product" in types:
            add_unique(products, node.get("name"))
        if types.intersection({
            "organization", "localbusiness", "store", "corporation",
            "wholesalestore", "foodestablishment"
        }):
            add_unique(sellers, node.get("name"))

        seller = node.get("seller")
        if isinstance(seller, dict):
            add_unique(sellers, seller.get("name"))
        elif isinstance(seller, str):
            add_unique(sellers, seller)

        if "offer" in types or "aggregateoffer" in types:
            price = node.get("price", node.get("lowPrice"))
            if price is not None:
                offers.append({
                    "price": str(price),
                    "currency": node.get("priceCurrency", ""),
                    "availability": node.get("availability", ""),
                    "seller": (
                        seller.get("name", "") if isinstance(seller, dict)
                        else seller or ""
                    ),
                })

        for value in node.values():
            if isinstance(value, (dict, list)):
                walk(value)

    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text()
        try:
            walk(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            continue

    return {
        "products": products[:30],
        "sellers": sellers[:30],
        "offers": offers[:50],
    }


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
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            seller TEXT,
            products TEXT,
            structured_offers TEXT,
            normalized_prices TEXT,
            commercial_terms TEXT
        )
    """)
    columns = {row[1] for row in con.execute("PRAGMA table_info(page_fetches)")}
    for name in ("seller", "products", "structured_offers", "normalized_prices", "commercial_terms"):
        if name not in columns:
            con.execute(f"ALTER TABLE page_fetches ADD COLUMN {name} TEXT")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS price_evidence (
            id INTEGER PRIMARY KEY,
            url TEXT NOT NULL,
            seller TEXT,
            product TEXT,
            amount REAL NOT NULL,
            currency TEXT NOT NULL,
            unit TEXT,
            packaging TEXT,
            raw_evidence TEXT NOT NULL,
            confidence REAL,
            observed_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(url, amount, currency, unit, packaging, raw_evidence)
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
    con.commit()


def store_fetch(con, url, status, result=None):
    parsed = urlparse(url)
    result = result or {}
    final_url = result.get("url") or url
    final_domain = result.get("domain") or parsed.netloc
    con.execute("""
        INSERT OR REPLACE INTO page_fetches
        (url,domain,title,prices,phones,keywords,excerpt,status,fetched_at,
         seller,products,structured_offers,normalized_prices,commercial_terms)
        VALUES (?,?,?,?,?,?,?, ?,CURRENT_TIMESTAMP,?,?,?,?,?)
    """, (
        url,
        final_domain,
        result.get("title", ""),
        json.dumps(result.get("prices", []), ensure_ascii=False),
        json.dumps(result.get("phones", []), ensure_ascii=False),
        json.dumps(result.get("keywords", []), ensure_ascii=False),
        result.get("excerpt", ""),
        status,
        result.get("seller", ""),
        json.dumps(result.get("products", []), ensure_ascii=False),
        json.dumps(result.get("structured_offers", []), ensure_ascii=False),
        json.dumps(result.get("normalized_prices", []), ensure_ascii=False),
        json.dumps(result.get("commercial_terms", {}), ensure_ascii=False),
    ))
    for item in result.get("normalized_prices", []):
        amount = item.get("amount")
        currency = item.get("currency")
        raw_evidence = item.get("raw_evidence") or ""
        if amount is None or not currency or not raw_evidence:
            continue
        product = (result.get("products") or [result.get("title", "")])[0]
        seller = result.get("seller", "")
        con.execute("""
            INSERT OR IGNORE INTO price_evidence
            (url,seller,product,amount,currency,unit,packaging,raw_evidence,confidence)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (
            final_url, seller, product, amount, currency, item.get("unit") or "",
            item.get("packaging") or "", raw_evidence, item.get("confidence")
        ))
        if product and item.get("unit"):
            con.execute("""
                INSERT INTO price_history(product,seller,price,currency,unit,source_url)
                SELECT ?,?,?,?,?,?
                WHERE NOT EXISTS (
                    SELECT 1 FROM price_history
                    WHERE source_url=? AND product=? AND price=? AND currency=?
                      AND COALESCE(unit,'')=COALESCE(?,'')
                )
            """, (
                product, seller, amount, currency, item.get("unit"), final_url,
                final_url, product, amount, currency, item.get("unit")
            ))
    con.commit()



def extract_commercial_terms(text):
    """Extract explicit trade conditions without inferring missing contract terms."""
    clean = digits(text or "")
    upper = clean.upper()
    incoterms = sorted(set(re.findall(
        r"\b(FOB|CIF|CFR|CPT|CIP|EXW|FCA|DAP|DPU|DDP)\b", upper
    )))
    minimum_orders = []
    patterns = [
        re.compile(
            r"\b(?:MOQ|MINIMUM ORDER(?: QUANTITY)?)\s*[:=-]?\s*"
            r"([0-9][0-9, .]*)\s*(METRIC TONS?|MT|TONS?|KG|BAGS?|CONTAINERS?)\b",
            re.I
        ),
        re.compile(
            r"حداقل سفارش\s*[:=-]?\s*([0-9][0-9, .]*)\s*"
            r"(تن|کیلو(?:گرم)?|کیسه|کانتینر)"
        ),
    ]
    for pattern in patterns:
        for match in pattern.finditer(clean):
            amount = re.sub(r"[, ]", "", match.group(1).strip())
            try:
                value = float(amount)
            except ValueError:
                continue
            minimum_orders.append({
                "quantity": value,
                "unit": match.group(2).lower(),
                "raw_evidence": match.group(0),
            })
    ports = [
        name for name in (
            "Santos", "Paranagua", "Rio Grande", "Bandar Abbas",
            "Jebel Ali", "Mundra", "Kandla", "Chittagong",
            "Karachi", "Port Klang", "Shanghai", "Rotterdam",
            "Antwerp", "Dubai"
        ) if re.search(r"\b" + re.escape(name) + r"\b", clean, re.I)
    ]
    countries = [
        name for name in (
            "Brazil", "India", "Pakistan", "Thailand", "Russia",
            "Turkey", "Ukraine", "Argentina", "Australia", "Germany",
            "Iran", "United Arab Emirates"
        ) if re.search(r"\b" + re.escape(name) + r"\b", clean, re.I)
    ]
    result = {
        "incoterms": incoterms,
        "minimum_orders": minimum_orders[:20],
        "ports": ports,
        "origin_country_mentions": countries,
    }
    return result if any(result.values()) else {}


def extract_page(url, session):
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
    is_pdf = "application/pdf" in content_type or final_url.lower().endswith(".pdf")
    is_image = content_type.startswith("image/")
    structured = {"products": [], "sellers": [], "offers": []}
    seller = ""

    if is_pdf:
        try:
            page_text = extract_pdf_text(response.content)
        except RuntimeError as exc:
            if "pdf_ocr_dependency_unavailable" in str(exc):
                return None, "pdf_scanned_ocr_unavailable"
            return None, f"pdf_parse_error_{type(exc).__name__}"
        except Exception as exc:
            return None, f"pdf_parse_error_{type(exc).__name__}"
        if not page_text.strip():
            return None, "pdf_scanned_or_empty_ocr"
        title = urlparse(final_url).path.rsplit("/", 1)[-1] or "public_pdf"
    elif is_image:
        try:
            page_text = ocr_image_text(response.content)
        except Exception as exc:
            return None, f"image_ocr_error_{type(exc).__name__}"
        if not page_text.strip():
            return None, "image_ocr_no_text"
        title = urlparse(final_url).path.rsplit("/", 1)[-1] or "public_image"
    elif content_type.startswith(("audio/", "video/")):
        return None, "media_transcription_required"
    elif "text/html" in content_type:
        response.encoding = response.apparent_encoding
        soup = BeautifulSoup(response.text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        structured = extract_structured_data(soup)
        site_name = ""
        for selector in (
            'meta[property="og:site_name"]',
            'meta[name="application-name"]',
            'meta[name="author"]',
        ):
            tag = soup.select_one(selector)
            if tag and tag.get("content"):
                site_name = tag["content"].strip()
                if site_name:
                    break
        seller = structured["sellers"][0] if structured["sellers"] else site_name
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    else:
        return None, "not_html_pdf_or_image"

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
        "seller": seller,
        "products": structured["products"],
        "structured_offers": structured["offers"],
        "prices": prices,
        "commercial_terms": extract_commercial_terms(page_text),
        "normalized_prices": normalize_price_evidence(clean) + [
            item for offer in structured["offers"]
            for item in normalize_price_evidence(
                f"{offer.get('currency', '')} {offer.get('price', '')}"
            )
        ],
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
        WHERE s.domain <> 'news.google.com'
          AND s.quality_status IN ('high_potential','review','low_relevance')
          AND (p.url IS NULL
           OR (p.status NOT LIKE 'robots_%'
               AND p.fetched_at < datetime('now','-7 days'))
           OR (p.status LIKE 'robots_%'
               AND p.fetched_at < datetime('now','-30 days')))
        ORDER BY CASE s.quality_status
                     WHEN 'high_potential' THEN 0
                     WHEN 'review' THEN 1
                     WHEN 'low_relevance' THEN 2
                     ELSE 3
                 END, s.id DESC
        LIMIT ?
    """, (BATCH_SIZE,)).fetchall()

    print(f"صفحات جدید یا نیازمند بازبینی: {len(rows)}")
    for index, (url,) in enumerate(rows, 1):
        print(f"[{index}/{len(rows)}] {url}")
        try:
            result, reason = extract_page(url, session)
            if result:
                store_fetch(con, url, "http_200", result)
                print(
                    "ذخیره شد؛ فروشنده:", result["seller"] or "نامشخص",
                    "| محصول ساختاریافته:", len(result["products"]),
                    "| قیمت متنی:", len(result["prices"]),
                    "| تلفن احتمالی:", len(result["phones"])
                )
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

import ipaddress
import json
import os
from io import BytesIO
import re
import socket
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

try:
    from scripts.price_normalizer import normalize_price_evidence, normalize_commercial_price
    from scripts.market_taxonomy import PRODUCT_CATEGORIES
    from scripts.product_config import load_active_products
    from scripts.media_evidence import extract_semantic_trade_evidence
except ImportError:  # direct script execution from scripts/
    from price_normalizer import normalize_price_evidence, normalize_commercial_price
    from market_taxonomy import PRODUCT_CATEGORIES
    from product_config import load_active_products
    from media_evidence import extract_semantic_trade_evidence

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
USER_AGENT = "FoodRadar/1.0 (+public-page research)"
TIMEOUT = 10
BATCH_SIZE = 100
MAX_REDIRECTS = 5


MAX_IMAGES_PER_PAGE = 4
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_HINTS = (
    "sugar", "shakar", "شکر", "قند", "bag", "sack", "گونی",
    "warehouse", "انبار", "truck", "تریلی", "factory", "کارخانه",
    "product", "محصول", "pack", "بسته", "manufacturer", "plant",
    "mill", "refinery", "گواهی کارخانه", "خط تولید", "تولیدکننده"
)
IMAGE_SKIP_HINTS = ("avatar", "icon", "favicon", "tracking", "pixel", "spacer")


def product_local_context(text, product_terms=None, radius=220):
    value = (text or "").lower()
    if not product_terms:
        return value
    spans = []
    for term in product_terms:
        term = (term or "").lower().strip()
        if not term:
            continue
        if re.search(r"[a-z]", term):
            pattern = re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.I)
        else:
            pattern = re.compile(re.escape(term), re.I)
        for match in pattern.finditer(value):
            spans.append(value[max(0, match.start() - radius):min(len(value), match.end() + radius)])
    return " ".join(dict.fromkeys(spans))


GLOBAL_PRICE_REFERENCE_TERMS = (
    "بازار جهانی", "قیمت جهانی", "قیمت بین المللی", "قیمت بین‌المللی",
    "در سال های اخیر", "در سال‌های اخیر", "به طور کلی", "به‌طور کلی",
    "بازارهای جهانی", "international market", "world market", "global market",
    "historical price", "in recent years", "indicative price", "benchmark price",
    "typically", "historically", "fob ", "cif ", "cfr ", "exw "
)


def jalali_to_gregorian_date(year, month, day):
    year += 1595
    days = (
        -355668 + (365 * year) + ((year // 33) * 8)
        + (((year % 33) + 3) // 4) + day
    )
    days += (month - 1) * 31 if month < 7 else ((month - 7) * 30) + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        gy += 100 * ((days - 1) // 36524)
        days = (days - 1) % 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0
    month_days = [0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 1
    while gm <= 12 and gd > month_days[gm]:
        gd -= month_days[gm]
        gm += 1
    return date(gy, gm, gd)


def is_stale_price_reference(text, now=None, max_age_days=90):
    value = digits(text or "")
    today = now or datetime.now(timezone.utc).date()
    cutoff = today - timedelta(days=max_age_days)
    date_patterns = (
        (r"(?<!\d)(13\d{2}|14\d{2})[/-](\d{1,2})[/-](\d{1,2})(?!\d)", True),
        (r"(?<!\d)(20\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)", False),
    )
    for pattern, jalali in date_patterns:
        for match in re.finditer(pattern, value):
            try:
                year, month, day = map(int, match.groups())
                observed = (
                    jalali_to_gregorian_date(year, month, day)
                    if jalali else date(year, month, day)
                )
            except (ValueError, OverflowError):
                continue
            if observed < cutoff:
                return True
    return False


def is_global_price_reference(text):
    value = (text or "").casefold()
    return any(term.casefold() in value for term in GLOBAL_PRICE_REFERENCE_TERMS)


def apply_price_evidence_quality_rules(prices, commercial_signals):
    """Keep foreign, global-reference, and unlocated prices auditable but untrusted."""
    for item in prices:
        reasons = list(item.get("review_reasons") or [])
        if (
            item.get("currency") == "IRR_TOMAN"
            and item.get("unit") == "kg"
            and item.get("amount") is not None
            and item.get("amount") <= 1000
        ):
            reasons.append("implausibly_low_toman_per_kg")
        if item.get("currency") != "IRR_TOMAN":
            reasons.append("non_toman_price_not_domestic_comparable")
        if not commercial_signals.get("iran_local_presence"):
            reasons.append("seller_locality_not_verified")
        if commercial_signals.get("source_is_not_supplier"):
            reasons.append("source_is_not_supplier")
        if not commercial_signals.get("seller_identity_verified"):
            reasons.append("seller_identity_unverified")
        if is_global_price_reference(item.get("raw_evidence")):
            reasons.append("global_or_historical_market_reference")
        if is_stale_price_reference(item.get("raw_evidence")):
            reasons.append("stale_price_reference_older_than_90_days")
        reasons = list(dict.fromkeys(reasons))
        item["review_reasons"] = reasons
        item["review_required"] = bool(reasons)
        if reasons:
            item["confidence"] = min(float(item.get("confidence") or 0.5), 0.45)


def extract_commercial_signals(text, normalized_prices=None, soup=None, page_url=None, product_terms=None):
    """Extract factory/RFQ leads even when public prices are intentionally absent."""
    clean = digits(text or "").lower()
    claim_text = product_local_context(clean, product_terms)
    prices = normalized_prices or []
    manufacturer_claim = any(term in claim_text for term in (
        "تولیدکننده", "تولید کننده", "کارخانه تولید", "کارخانه قند",
        "کارخانه شکر", "تولید مستقیم", "تولید و بسته بندی",
        "manufacturer", "manufacturer direct", "producer", "sugar mill",
        "refinery", "processing plant", "manufacturing facility",
        "fábrica", "fabricante", "usina", "raffinerie", "producent",
        "üretici", "şeker fabrikası", "производитель", "завод"
    ))
    capacity_patterns = (
        r"(?:ظرفیت(?:\s+تولید)?|تولید سالانه)\s*[:：-]?\s*([0-9][0-9,.\s]*)\s*(تن|کیلوگرم|کیلو|tonnes?|tons?|mt)\s*(?:در\s*سال|سالانه|/\s*year|per\s+year|annually)?",
        r"(?:annual\s+capacity|production\s+capacity|capacity)\s*[:：-]?\s*([0-9][0-9,.\s]*)\s*(metric\s+tons?|tonnes?|tons?|mt|kg)\s*(?:/\s*year|per\s+year|annually)?"
    )
    capacity_claims = []
    for pattern in capacity_patterns:
        for match in re.finditer(pattern, claim_text, re.I):
            capacity_claims.append({"value": re.sub(r"[, ]", "", match.group(1)),
                                    "unit": match.group(2), "raw_evidence": match.group(0)})
    email_candidates = re.findall(
        r"(?<![A-Z0-9._%+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![A-Z0-9.-])",
        text or "", re.I
    )
    rfq_links = []
    phone_candidates = []
    if soup is not None and page_url:
        for anchor in soup.find_all("a", href=True):
            label = " ".join((anchor.get_text(" ", strip=True), anchor.get("title", ""),
                              anchor.get("aria-label", ""))).strip()
            raw_href = anchor["href"].strip()
            if raw_href.lower().startswith("mailto:"):
                email_candidates.extend(re.findall(
                    r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", raw_href, re.I
                ))
                continue
            if raw_href.lower().startswith("tel:"):
                phone_candidates.append(raw_href[4:].split("?", 1)[0].strip())
                continue
            href = urljoin(page_url, raw_href)
            hint = f"{label} {href}".lower()
            if any(term in hint for term in (
                "request a quote", "request quote", "get a quote", "rfq",
                "quotation", "enquiry", "inquiry", "استعلام قیمت", "درخواست قیمت",
                "تماس با ما", "contact", "sales"
            )):
                if urlparse(href).scheme in ("http", "https") and href not in rfq_links:
                    rfq_links.append(href)
        for form in soup.find_all("form", action=True):
            action = urljoin(page_url, form["action"].strip())
            hint = f"{form.get('id', '')} {form.get('class', '')} {action}".lower()
            if any(term in hint for term in ("rfq", "quote", "quotation", "inquiry", "enquiry", "contact", "sales")):
                if urlparse(action).scheme in ("http", "https") and action not in rfq_links:
                    rfq_links.append(action)
    emails = sorted(set(email_candidates))[:30]
    phones_from_links = sorted(set(phone_candidates))[:30]
    local_evidence = []
    host = (urlparse(page_url).hostname or "").lower() if page_url else ""
    source_kind = source_type_for_url(page_url) if page_url else "unknown"
    publisher_source = source_kind in ("news_publisher", "research_publisher")
    source_is_not_supplier = publisher_source or source_kind == "price_aggregator"
    if host.endswith(".ir") and source_kind == "business_website":
        local_evidence.append("iranian_business_domain")
    iran_phone_pattern = (
        r"(?<!\d)(?:(?:\+98|0098)[\s().-]*9\d{9}|09\d{9}|"
        r"(?:\+98|0098)[\s().-]*\d{2,3}[\s().-]*\d{7,8})(?!\d)"
    )
    if re.search(iran_phone_pattern, clean) or any(
        re.search(iran_phone_pattern, phone) for phone in phones_from_links
    ):
        local_evidence.append("iranian_phone_number")
    if re.search(r"(?:آدرس|نشانی|دفتر مرکزی|کارخانه در|مستقر در|واقع در).{0,60}(?:ایران|تهران|اصفهان|تبریز|مشهد|شیراز|کرج|اهواز|اراک|قم|یزد|قزوین|بندرعباس|رشت)", clean):
        local_evidence.append("iranian_address_or_location_text")
    if re.search(
        r"(?:located|based|head office|factory)\s+(?:in|at)\s+"
        r"(?:iran|tehran|isfahan|tabriz|mashhad|shiraz|karaj|ahvaz|arak|qom|yazd|qazvin|bandar\s+abbas|rasht)",
        clean
    ):
        local_evidence.append("iran_business_location_text")
    # Publisher locations describe the publisher/article, not the underlying seller.
    if source_is_not_supplier:
        local_evidence = []
    iran_local_presence = bool(local_evidence)
    role_terms = {
        "manufacturer": ("تولیدکننده", "تولید کننده", "کارخانه", "تولید مستقیم", "manufacturer", "producer", "factory", "mill", "refinery"),
        "importer": ("واردکننده", "وارد کننده", "شرکت واردات", "importer", "import company"),
        "distributor": ("پخش کننده", "پخش‌کننده", "شرکت پخش", "توزیع کننده", "توزیع‌کننده", "distributor", "distribution company"),
        "wholesaler": ("عمده فروش", "عمده‌فروش", "بنکدار", "بنک‌دار", "wholesaler", "wholesale"),
        "retailer": ("خرده فروش", "خرده‌فروش", "فروشگاه", "retailer", "retail shop"),
        "exporter": ("صادرکننده", "صادر کننده", "exporter", "export company"),
    }
    supplier_role_evidence = {}
    for role, terms in role_terms.items():
        matches = []
        for term in terms:
            for match in re.finditer(re.escape(term), claim_text, re.I):
                matches.append({
                    "term": term,
                    "excerpt": claim_text[max(0, match.start() - 70):min(len(claim_text), match.end() + 70)]
                })
                if len(matches) >= 5:
                    break
            if len(matches) >= 5:
                break
        if matches:
            supplier_role_evidence[role] = matches
    supplier_roles = list(supplier_role_evidence)
    # A publisher's own newsroom, research portal, or site metadata is not the seller.
    if source_is_not_supplier:
        supplier_roles = []
        supplier_role_evidence = {}
        manufacturer_claim = False
    signals = {
        "source_role": source_kind,
        "publisher_is_not_supplier": publisher_source,
        "source_is_not_supplier": source_is_not_supplier,
        "manufacturer_or_factory_claim": manufacturer_claim,
        "supplier_roles": supplier_roles,
        "supplier_role_evidence": supplier_role_evidence,
        "role_evidence_is_claim_only": True,
        "iran_local_presence": iran_local_presence,
        "iran_local_presence_evidence": local_evidence,
        "capacity_claims": capacity_claims[:20],
        "contact_emails": emails,
        "contact_phones": phones_from_links,
        "rfq_or_sales_links": rfq_links[:30],
        "bulk_or_tonnage_claim": any(term in claim_text for term in (
            "تناژ", "تناژ بالا", "تن در", "هر تن", "محموله", "بار عمده",
            "metric ton", "tonnes", "tons", "bulk", "full truckload", "fcl"
        )),
        "factory_or_direct_claim": manufacturer_claim or any(term in claim_text for term in (
            "زیر قیمت کارخانه", "قیمت کارخانه", "درب کارخانه",
            "مستقیم کارخانه", "بدون واسطه", "factory direct", "mill direct"
        )),
        "price_on_contact_claim": any(term in claim_text for term in (
            "تماس بگیرید", "جهت استعلام", "استعلام قیمت", "قیمت توافقی",
            "قیمت روز", "قیمت لحظه ای", "تماس جهت قیمت", "call for price",
            "price on request", "quotation on request", "request a quote",
            "request quotation", "contact sales", "get a quote", "rfq"
        )),
        "price_missing": not bool([
            item for item in prices
            if item.get("currency") == "IRR_TOMAN"
            and item.get("unit")
            and not item.get("review_required")
            and not (
                item.get("currency") == "IRR_TOMAN"
                and item.get("unit") == "kg"
                and item.get("amount") is not None
                and item.get("amount") <= 1000
            )
            and iran_local_presence
            and not source_is_not_supplier
            and not is_global_price_reference(item.get("raw_evidence"))
            and not is_stale_price_reference(item.get("raw_evidence"))
        ]),
        "price_placeholder_or_outlier_review": False,
        "price_review_reasons": [],
    }
    for item in prices:
        amount = item.get("amount")
        if (item.get("currency") == "IRR_TOMAN" and item.get("unit") == "kg"
                and amount is not None and amount <= 1000):
            signals["price_placeholder_or_outlier_review"] = True
            signals["price_review_reasons"].append(
                "very_low_toman_per_kg_requires_manual_validation"
            )
    primary_roles = {"manufacturer", "importer", "distributor", "wholesaler"}
    signals["primary_supply_chain_candidate"] = bool(
        signals["iran_local_presence"] and primary_roles.intersection(supplier_roles)
    )
    signals["commercial_offer_without_public_price"] = bool(
        not source_is_not_supplier and signals["price_missing"] and (
            signals["bulk_or_tonnage_claim"]
            or signals["factory_or_direct_claim"]
            or signals["price_on_contact_claim"]
            or primary_roles.intersection(supplier_roles)
        )
    )
    # A missing .ir domain, phone or address is unknown evidence, not evidence
    # that the supplier is foreign. Keep factory claims for follow-up verification.
    signals["locality_verification_status"] = (
        "evidence_found" if signals["iran_local_presence"]
        else "not_established_from_this_page"
    )
    signals["factory_lead_without_public_price"] = bool(
        not source_is_not_supplier and signals["price_missing"] and signals["manufacturer_or_factory_claim"]
    )
    signals["factory_lead_location_needs_verification"] = bool(
        signals["manufacturer_or_factory_claim"] and not signals["iran_local_presence"]
    )
    signals["rfq_link_available"] = bool(signals["rfq_or_sales_links"])
    signals["public_contact_available"] = bool(
        signals["contact_emails"] or signals["contact_phones"]
    )
    signals["quote_required"] = bool(
        not source_is_not_supplier and signals["iran_local_presence"] and signals["price_missing"] and (
            signals["manufacturer_or_factory_claim"] or signals["price_on_contact_claim"]
            or any(role in supplier_roles for role in ("importer", "distributor", "wholesaler"))
        )
    )

    # Rank leads for human follow-up; this is never a deletion or seller-verification rule.
    # A claim about capacity, volume or role remains a claim until independently checked.
    lead_score = 0
    lead_reasons = []
    if signals["iran_local_presence"]:
        lead_score += 20
        lead_reasons.append("iran_presence_evidence")
    if "manufacturer" in supplier_roles or signals["manufacturer_or_factory_claim"]:
        lead_score += 25
        lead_reasons.append("manufacturer_or_factory_claim")
    if "distributor" in supplier_roles:
        lead_score += 20
        lead_reasons.append("distributor_role_claim")
    if "importer" in supplier_roles:
        lead_score += 15
        lead_reasons.append("importer_role_claim")
    if "wholesaler" in supplier_roles:
        lead_score += 15
        lead_reasons.append("wholesaler_role_claim")
    if signals["bulk_or_tonnage_claim"]:
        lead_score += 10
        lead_reasons.append("bulk_or_tonnage_claim")
    if signals["capacity_claims"]:
        lead_score += 10
        lead_reasons.append("capacity_claim_found")
    if signals["public_contact_available"]:
        lead_score += 5
        lead_reasons.append("public_contact_found")
    if signals["rfq_link_available"] or signals["price_on_contact_claim"]:
        lead_score += 5
        lead_reasons.append("quote_or_sales_contact_path")
    signals["supplier_lead_priority_score"] = min(100, lead_score)
    signals["supplier_lead_priority_reasons"] = lead_reasons
    if signals["manufacturer_or_factory_claim"]:
        signals["supplier_channel_candidate"] = "factory_or_manufacturer"
    elif "distributor" in supplier_roles or "importer" in supplier_roles:
        signals["supplier_channel_candidate"] = "distributor_or_importer"
    elif "wholesaler" in supplier_roles or signals["bulk_or_tonnage_claim"]:
        signals["supplier_channel_candidate"] = "bulk_wholesaler"
    elif "retailer" in supplier_roles:
        signals["supplier_channel_candidate"] = "retailer"
    else:
        signals["supplier_channel_candidate"] = "unclassified_lead"
    signals["supplier_lead_priority"] = (
        "high_follow_up" if lead_score >= 65
        else "medium_follow_up" if lead_score >= 40
        else "retain_for_review"
    )
    signals["contact_identity_status"] = (
        "source_is_not_supplier" if source_is_not_supplier
        else "seller_identity_verified" if signals.get("seller_identity_verified")
        else "contact_not_yet_linked_to_verified_seller"
    )
    signals["procurement_next_step"] = (
        "request_current_quote" if signals["quote_required"]
        else "compare_public_price" if not signals["price_missing"]
        else "verify_supplier_and_request_quote"
    )
    return signals


def _image_candidates(soup, page_url, max_images=MAX_IMAGES_PER_PAGE):
    """Rank public page images for OCR; prioritize packaging, stock and logistics clues."""
    candidates, seen = [], set()
    for tag in soup.find_all("img"):
        raw = tag.get("src") or tag.get("data-src") or tag.get("data-lazy-src")
        if not raw:
            continue
        image_url = urljoin(page_url, raw.strip())
        parsed = urlparse(image_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        key = image_url.split("#", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        alt = " ".join((tag.get("alt") or "", tag.get("title") or "")).strip()
        hint_text = f"{alt} {parsed.path}".lower()
        if any(term in hint_text for term in IMAGE_SKIP_HINTS):
            continue
        width, height = tag.get("width"), tag.get("height")
        try:
            if width and height and int(width) < 120 and int(height) < 80:
                continue
        except (TypeError, ValueError):
            pass
        score = sum(2 for term in IMAGE_HINTS if term in hint_text)
        candidates.append((score, image_url, alt))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [{"url": url, "alt": alt} for _, url, alt in candidates[:max_images]]


def extract_image_evidence(soup, page_url, session, max_images=MAX_IMAGES_PER_PAGE):
    """OCR a bounded number of relevant public images embedded in a public listing page."""
    evidence = []
    for candidate in _image_candidates(soup, page_url, max_images):
        item = {"image_url": candidate["url"], "alt": candidate["alt"],
                "ocr_text": "", "status": "pending"}
        response = None
        try:
            if not public_http_url(candidate["url"]):
                item["status"] = "blocked_non_public_or_invalid_url"
            elif not robots_allowed(candidate["url"], session):
                item["status"] = "robots_disallowed_or_unavailable"
            else:
                response = safe_get(candidate["url"], session, stream=True)
                final_url = response.url or candidate["url"]
                if final_url != candidate["url"] and not robots_allowed(final_url, session):
                    item["status"] = "redirect_target_robots_disallowed"
                elif response.status_code >= 400:
                    item["status"] = f"http_{response.status_code}"
                elif not response.headers.get("Content-Type", "").lower().startswith("image/"):
                    item["status"] = "not_image_content"
                else:
                    declared = response.headers.get("Content-Length")
                    if declared and int(declared) > MAX_IMAGE_BYTES:
                        item["status"] = "image_too_large"
                    else:
                        chunks, size = [], 0
                        for chunk in response.iter_content(chunk_size=65536):
                            if not chunk:
                                continue
                            size += len(chunk)
                            if size > MAX_IMAGE_BYTES:
                                break
                            chunks.append(chunk)
                        if size > MAX_IMAGE_BYTES:
                            item["status"] = "image_too_large"
                        else:
                            item["ocr_text"] = ocr_image_text(b"".join(chunks))
                            item["status"] = "ocr_text_found" if item["ocr_text"] else "ocr_no_text"
                            item["image_url"] = final_url
        except Exception as exc:
            item["status"] = f"image_error_{type(exc).__name__}"
        finally:
            if response is not None:
                response.close()
        evidence.append(item)
    return evidence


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


def safe_get(url, session, stream=False):
    """Follow a small number of redirects, validating every destination first."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not public_http_url(current):
            raise ValueError("blocked_non_public_or_invalid_url")
        response = session.get(current, timeout=TIMEOUT, allow_redirects=False, stream=stream)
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
    status_cache = getattr(session, "_food_radar_robots_status", None)
    if status_cache is None:
        status_cache = {}
        session._food_radar_robots_status = status_cache
    cached = cache.get(origin)
    if cached is False:
        return False
    if cached is True:
        return True
    if isinstance(cached, RobotFileParser):
        return cached.can_fetch(USER_AGENT, url)

    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    response = None
    try:
        response = safe_get(robots_url, session)
        if response.status_code in (401, 403):
            cache[origin] = False
            status_cache[origin] = f"robots_disallowed_http_{response.status_code}"
            return False
        if response.status_code == 404:
            cache[origin] = True
            status_cache[origin] = "robots_missing_allowed"
            return True
        response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        cache[origin] = parser
        allowed = parser.can_fetch(USER_AGENT, url)
        status_cache[origin] = "robots_allowed" if allowed else "robots_disallowed_by_policy"
        return allowed
    except (requests.RequestException, ValueError) as exc:
        cache[origin] = False
        status_cache[origin] = (
            "robots_temporarily_unavailable"
            if isinstance(exc, requests.RequestException)
            else "robots_parse_error"
        )
        return False
    finally:
        if response is not None:
            response.close()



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
        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY,
            url TEXT UNIQUE NOT NULL,
            source_type TEXT,
            source_name TEXT,
            added_at TEXT DEFAULT CURRENT_TIMESTAMP,
            last_checked TEXT,
            status TEXT DEFAULT 'pending'
        )
    """)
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
            commercial_terms TEXT,
            visual_evidence TEXT,
            commercial_signals TEXT,
            run_id TEXT,
            run_attempt TEXT
        )
    """)
    columns = {row[1] for row in con.execute("PRAGMA table_info(page_fetches)")}
    for name in ("seller", "products", "structured_offers", "normalized_prices", "commercial_terms", "visual_evidence", "commercial_signals", "run_id", "run_attempt"):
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
            review_required INTEGER DEFAULT 0,
            review_reasons TEXT,
            sale_unit TEXT,
            package_count INTEGER,
            net_weight_per_package_kg REAL,
            total_net_weight_kg REAL,
            package_price_per_kg REAL,
            package_normalization_confidence REAL,
            package_normalization_status TEXT,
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
            observed_at TEXT DEFAULT CURRENT_TIMESTAMP,
            quality_status TEXT DEFAULT 'unreviewed',
            quality_reason TEXT
        );
    """)
    evidence_columns = {row[1] for row in con.execute("PRAGMA table_info(price_evidence)")}
    for name, definition in (
        ("review_required", "INTEGER DEFAULT 0"),
        ("review_reasons", "TEXT"),
        ("sale_unit", "TEXT"),
        ("package_count", "INTEGER"),
        ("net_weight_per_package_kg", "REAL"),
        ("total_net_weight_kg", "REAL"),
        ("package_price_per_kg", "REAL"),
        ("package_normalization_confidence", "REAL"),
        ("package_normalization_status", "TEXT"),
    ):
        if name not in evidence_columns:
            con.execute(f"ALTER TABLE price_evidence ADD COLUMN {name} {definition}")
    history_columns = {row[1] for row in con.execute("PRAGMA table_info(price_history)")}
    for name, definition in (
        ("quality_status", "TEXT DEFAULT 'unreviewed'"),
        ("quality_reason", "TEXT"),
    ):
        if name not in history_columns:
            con.execute(f"ALTER TABLE price_history ADD COLUMN {name} {definition}")
    migrate_non_supplier_page_records(con)
    quarantine_legacy_price_evidence(con)
    con.commit()


def migrate_non_supplier_page_records(con):
    """Correct legacy records that treated publisher/aggregator/platform brands as sellers."""
    rows = con.execute("""
        SELECT url,seller,normalized_prices,commercial_signals
        FROM page_fetches
    """).fetchall()
    for row in rows:
        url, seller, raw_prices, raw_signals = row
        source_kind = source_type_for_url(url)
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        try:
            signals = json.loads(raw_signals or "{}")
        except (TypeError, json.JSONDecodeError):
            signals = {}
        try:
            prices = json.loads(raw_prices or "[]")
        except (TypeError, json.JSONDecodeError):
            prices = []

        changed = False
        if source_kind in ("news_publisher", "research_publisher", "price_aggregator"):
            seller = ""
            signals.update({
                "source_role": source_kind,
                "publisher_is_not_supplier": source_kind in ("news_publisher", "research_publisher"),
                "source_is_not_supplier": True,
                "supplier_roles": [],
                "supplier_role_evidence": {},
                "seller_identity_verified": False,
                "seller_identity_status": "not_established_from_checked_pages",
                "manufacturer_or_factory_claim": False,
                "iran_local_presence": False,
                "iran_local_presence_evidence": [],
                "primary_supply_chain_candidate": False,
                "commercial_offer_without_public_price": False,
                "factory_lead_without_public_price": False,
                "factory_lead_location_needs_verification": False,
                "quote_required": False,
                "locality_verification_status": "not_applicable_non_supplier_source",
            })
            for item in prices:
                reasons = list(item.get("review_reasons") or [])
                reasons.append("legacy_source_is_not_supplier")
                item["review_reasons"] = list(dict.fromkeys(reasons))
                item["review_required"] = True
                item["confidence"] = min(float(item.get("confidence") or 0.5), 0.45)
            changed = True
        elif source_kind in ("marketplace_or_directory", "social_platform"):
            # A platform's own .ir domain is not evidence that the listing seller is in Iran.
            evidence = [
                item for item in (signals.get("iran_local_presence_evidence") or [])
                if item not in ("iranian_country_domain", "iranian_business_domain")
            ]
            signals["iran_local_presence_evidence"] = evidence
            signals["iran_local_presence"] = bool(evidence)
            signals["source_role"] = source_kind
            signals["source_is_not_supplier"] = False
            if not is_valid_seller_identity(url, seller):
                seller = ""
            signals["seller_identity_verified"] = bool(seller)
            signals["seller_identity_status"] = (
                "identified" if seller else "not_established_from_checked_pages"
            )
            changed = True
        if changed:
            con.execute("""
                UPDATE page_fetches SET seller=?,normalized_prices=?,commercial_signals=?
                WHERE url=?
            """, (
                seller, json.dumps(prices, ensure_ascii=False),
                json.dumps(signals, ensure_ascii=False), url
            ))
        con.execute("""
            UPDATE sources SET source_type=?
            WHERE url=?
        """, (source_kind, url))


def _contains_product_term(text, term):
    value = (text or "").casefold()
    term = (term or "").casefold().strip()
    if not term:
        return False
    if re.search(r"[a-z]", term):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", value, re.I))
    return term in value


def quarantine_legacy_price_evidence(con):
    """Recheck old price rows against their local product and explicit unit evidence."""
    rows = con.execute("""
        SELECT id,url,product,amount,currency,unit,raw_evidence,review_required,review_reasons
        FROM price_evidence
    """).fetchall()
    for row in rows:
        product_text = row[2] or ""
        raw = digits(row[6] or "")
        category_matches = []
        for category, terms in PRODUCT_CATEGORIES.items():
            hits = [term for term in terms if _contains_product_term(product_text, term)]
            if hits:
                category_matches.append((max(map(len, hits)), len(hits), category, terms))
        reasons = []
        if not category_matches:
            reasons.append("legacy_product_category_unverified")
            terms = []
        else:
            _, _, category, terms = max(category_matches, key=lambda item: (item[0], item[1]))
            if not any(_contains_product_term(raw, term) for term in terms):
                reasons.append("legacy_price_not_locally_linked_to_product")
            if category == "sugar" and any(term in raw.casefold() for term in (
                "شکر رژیمی", "قند رژیمی", "بدون شکر", "بدون قند",
                "شیرین کننده", "شیرین‌کننده", "استویا", "sugar-free",
                "sugar free", "stevia", "sweetener"
            )):
                reasons.append("sugar_substitute_not_commodity_sugar")

        currency = row[4] or ""
        if currency != "IRR_TOMAN":
            reasons.append("legacy_non_toman_price_not_domestic_comparable")
        if is_global_price_reference(raw):
            reasons.append("legacy_global_or_historical_market_reference")
        if is_stale_price_reference(raw):
            reasons.append("legacy_stale_price_reference")
        source_kind = source_type_for_url(row[1])
        if source_kind in ("news_publisher", "research_publisher", "price_aggregator"):
            reasons.append("legacy_source_is_not_supplier")
        page_signal_row = con.execute(
            "SELECT seller,commercial_signals FROM page_fetches WHERE url=?",
            (row[1],)
        ).fetchone()
        if page_signal_row:
            if not is_valid_seller_identity(row[1], page_signal_row[0]):
                reasons.append("legacy_seller_identity_unverified")
            try:
                page_signals = json.loads(page_signal_row[1] or "{}")
            except (TypeError, json.JSONDecodeError):
                page_signals = {}
            if not page_signals.get("iran_local_presence"):
                reasons.append("legacy_seller_locality_unverified")
            if page_signals.get("source_is_not_supplier") or page_signals.get("publisher_is_not_supplier"):
                reasons.append("legacy_source_is_not_supplier")
        unit = row[5] or ""
        if not unit:
            reasons.append("legacy_missing_explicit_unit")
        if unit == "kg":
            bag = re.search(r"(?:کیسه|گونی)\s*(50|25)\s*کیلویی|\b(50|25)\s*kg\s*(?:bag|bags|sack)\b", raw, re.I)
            explicit_per_kg = re.search(
                r"(?:هر\s*کیلو(?:گرم)?|قیمت\s*(?:هر\s*)?کیلو(?:گرم)?|/\s*kg\b|\bper\s+kg\b|\bper\s+kilogram\b)",
                raw, re.I
            )
            if bag:
                weight = bag.group(1) or bag.group(2)
                corrected = f"{weight}kg_bag"
                con.execute("UPDATE price_evidence SET unit=?,packaging=? WHERE id=?",
                            (corrected, f"{weight}kg", row[0]))
                con.execute("""
                    UPDATE price_history SET unit=?
                    WHERE source_url=? AND price=? AND unit='kg'
                """, (corrected, row[1], row[3]))
                unit = corrected
            elif not explicit_per_kg:
                reasons.append("legacy_unit_ambiguous_package_weight")
        if reasons:
            old_reasons = []
            try:
                old_reasons = json.loads(row[8] or "[]")
            except (TypeError, json.JSONDecodeError):
                old_reasons = []
            merged = list(dict.fromkeys(old_reasons + reasons))
            con.execute("""
                UPDATE price_evidence SET review_required=1,review_reasons=?
                WHERE id=?
            """, (json.dumps(merged, ensure_ascii=False), row[0]))

    history_rows = con.execute("""
        SELECT id,source_url,price,unit FROM price_history
    """).fetchall()
    for history in history_rows:
        matches = con.execute("""
            SELECT review_required FROM price_evidence
            WHERE url=? AND amount=? AND unit=?
        """, (history[1], history[2], history[3])).fetchall()
        if not matches or all(bool(item[0]) for item in matches):
            con.execute("""
                UPDATE price_history SET quality_status='needs_review',
                    quality_reason='no_matching_trusted_product_price_evidence'
                WHERE id=?
            """, (history[0],))
        else:
            con.execute("""
                UPDATE price_history SET quality_status='trusted',quality_reason=NULL
                WHERE id=?
            """, (history[0],))


PLATFORM_BRAND_NAMES = {
    "buskool.com": ("باسکول", "buskool"),
    "divar.ir": ("دیوار", "divar"),
    "sheypoor.com": ("شیپور", "sheypoor"),
    "torob.com": ("ترب", "torob"),
    "basalam.com": ("باسلام", "basalam"),
    "parscenter.com": ("پارس سنتر", "پارس‌سنتر", "parscenter"),
    "jooyeshgar.com": ("جویشگر", "jooyeshgar"),
    "panikad.com": ("پانیکاد", "panikad"),
    "digikala.com": ("دیجی کالا", "دیجی‌کالا", "digikala"),
    "parsiano.ir": ("پارسیانو", "parsiano"),
    "shahr24.com": ("شهر۲۴", "شهر24", "shahr24"),
    "eforosh.com": ("ایفروش", "eforosh"),
}


def normalize_identity_text(value):
    value = (value or "").casefold().replace("\u200c", "").replace("\u200f", "")
    return re.sub(r"\s+", "", value)


def is_platform_brand_seller(url_or_host, seller):
    host = (
        (urlparse(url_or_host).hostname or "").lower()
        if "://" in (url_or_host or "") else (url_or_host or "").lower()
    ).removeprefix("www.")
    normalized_seller = normalize_identity_text(seller)
    return bool(normalized_seller) and any(
        normalize_identity_text(name) in normalized_seller
        for name in PLATFORM_BRAND_NAMES.get(host, ())
    )


def is_valid_seller_identity(url_or_host, seller):
    if not seller or not str(seller).strip():
        return False
    normalized = normalize_identity_text(seller)
    placeholders = {
        "unknown", "none", "null", "n/a", "na", "admin", "administrator",
        "seller", "shop", "unknownseller", "نامشخص", "ناشناس", "بدوننام",
        "مدیرسایت", "مدیر", "پشتیبانی", "تیمپشتیبانی", "فروشگاه", "سایت"
    }
    # These are institution/service identities, not commercial sugar suppliers.
    # Keep their pages and contact details as raw leads; do not verify them as sellers.
    non_supplier_entities = (
        "بیمارستان", "درمانگاه", "کلینیک", "مطب", "اورژانس",
        "داروخانه", "آزمایشگاه پزشکی", "دانشگاه علوم پزشکی",
        "hospital", "clinic", "medical center", "medical centre",
        "emergency department", "pharmacy", "healthcare center",
        "health care center", "university hospital",
    )
    is_non_supplier_entity = any(
        normalize_identity_text(term) in normalized
        for term in non_supplier_entities
    )
    return (
        normalized not in placeholders
        and len(normalized) >= 2
        and not is_non_supplier_entity
        and not is_platform_brand_seller(url_or_host, seller)
    )


def source_type_for_url(url):
    """Classify the public origin, not the seller named inside its content."""
    host = (urlparse(url).hostname or "").lower()
    social = (
        "t.me", "telegram.me", "instagram.com", "whatsapp.com", "wa.me",
        "youtube.com", "youtu.be", "facebook.com", "tiktok.com", "x.com",
        "twitter.com", "linkedin.com", "rubika.ir", "eitaa.com", "bale.ai",
        "ble.ir", "splus.ir", "gap.im", "igap.net"
    )
    marketplaces = (
        "buskool.com", "divar.ir", "sheypoor.com", "torob.com",
        "basalam.com", "parscenter.com", "jooyeshgar.com",
        "panikad.com", "eforosh.com", "iran-tejarat.com",
        "digikala.com", "parsiano.ir", "shahr24.com"
    )
    price_aggregators = ("alanchand.com",)
    news = (
        "news.google.com", "tejaratnews.com", "tasnimnews.com",
        "tasnimnews.ir", "mehrnews.com", "irna.ir", "isna.ir",
        "khabaronline.ir", "bourse24.ir", "tahlilbazaar.com",
        "yjc.ir", "ilna.ir", "hamshahrionline.ir", "snn.ir",
        "gostaresh.news", "eghtesadeirani.ir", "nabzebourse.com",
        "farsnews.com", "farsnews.ir", "iribnews.ir", "iribnews.com",
        "khabarfoori.com", "dolat.ir", "shahrekhabar.com", "asriran.com",
        "entekhab.ir", "donya-e-eqtesad.com", "eghtesadnews.com",
        "eghtesadonline.com", "eghtesad24.com", "ana.ir",
        "sharghdaily.com", "fararu.com", "tabnak.ir", "aftabnews.ir",
        "fardanews.com", "jamejamonline.ir"
    )
    research = ("ensani.ir", "sid.ir", "noormags.ir")
    if any(host == d or host.endswith("." + d) for d in social):
        return "social_platform"
    if any(host == d or host.endswith("." + d) for d in marketplaces):
        return "marketplace_or_directory"
    if any(host == d or host.endswith("." + d) for d in price_aggregators):
        return "price_aggregator"
    if any(host == d or host.endswith("." + d) for d in news):
        return "news_publisher"
    if any(host == d or host.endswith("." + d) for d in research):
        return "research_publisher"
    if host:
        return "business_website"
    return "unknown"


def store_fetch(con, url, status, result=None):
    parsed = urlparse(url)
    result = result or {}
    result_prices = result.get("normalized_prices", [])
    result_signals = result.get("commercial_signals", {})
    final_url = result.get("url") or url
    final_domain = result.get("domain") or parsed.netloc
    source_kind = source_type_for_url(final_url)
    seller_name = result.get("seller", "")
    if source_kind in ("news_publisher", "research_publisher", "price_aggregator"):
        result_signals["source_is_not_supplier"] = True
        result_signals["source_role"] = source_kind
    seller_identity_verified = is_valid_seller_identity(final_url, seller_name)
    result_signals["seller_identity_verified"] = seller_identity_verified
    supplier_role_evidence = result_signals.get("supplier_roles") or []
    supplier_contact_eligible = bool(
        seller_identity_verified
        and not result_signals.get("source_is_not_supplier")
        and (
            supplier_role_evidence
            or result_signals.get("manufacturer_or_factory_claim")
            or result_signals.get("commercial_offer_without_public_price")
            or result_signals.get("bulk_or_tonnage_claim")
        )
    )
    # Retain every discovered phone/email as raw evidence, but expose it as a
    # supplier contact only after both seller identity and product-market role checks.
    result_signals["supplier_contact_eligible"] = supplier_contact_eligible
    result_signals["contact_identity_status"] = (
        "verified_supplier_contact" if supplier_contact_eligible
        else "not_verified_as_supplier_contact"
    )
    apply_price_evidence_quality_rules(result_prices, result_signals)
    for item in result_prices:
        reasons = list(item.get("review_reasons") or [])
        if source_kind in ("news_publisher", "research_publisher", "price_aggregator"):
            reasons.append("source_is_not_supplier")
        if not is_valid_seller_identity(final_url, seller_name):
            reasons.append("seller_identity_unverified")
        item["review_reasons"] = list(dict.fromkeys(reasons))
        item["review_required"] = bool(item["review_reasons"])
        if item["review_required"]:
            item["confidence"] = min(float(item.get("confidence") or 0.5), 0.45)
    con.execute("""
        INSERT INTO sources(url,source_type,source_name,last_checked,status)
        VALUES(?,?,?,CURRENT_TIMESTAMP,?)
        ON CONFLICT(url) DO UPDATE SET
            source_type=excluded.source_type,
            source_name=CASE
                WHEN excluded.source_name IS NOT NULL AND excluded.source_name <> ''
                THEN excluded.source_name ELSE sources.source_name END,
            last_checked=CURRENT_TIMESTAMP,
            status=excluded.status
    """, (
        final_url, source_type_for_url(final_url),
        (urlparse(final_url).hostname or final_domain or "").lower(),
        status
    ))
    con.execute("""
        INSERT OR REPLACE INTO page_fetches
        (url,domain,title,prices,phones,keywords,excerpt,status,fetched_at,
         seller,products,structured_offers,normalized_prices,commercial_terms,
         visual_evidence,commercial_signals,run_id,run_attempt)
        VALUES (?,?,?,?,?,?,?, ?,CURRENT_TIMESTAMP,?,?,?,?,?,?,?,?,?)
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
        json.dumps(result_prices, ensure_ascii=False),
        json.dumps(result.get("commercial_terms", {}), ensure_ascii=False),
        json.dumps(result.get("visual_evidence", []), ensure_ascii=False),
        json.dumps(result.get("commercial_signals", {}), ensure_ascii=False),
        os.environ.get("GITHUB_RUN_ID", "local"),
        os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
    ))
    page_product = (result.get("products") or [result.get("title", "")])[0]
    for item in result_prices:
        amount = item.get("amount")
        currency = item.get("currency")
        raw_evidence = item.get("raw_evidence") or ""
        if amount is None or not currency or not raw_evidence:
            continue
        # Do not attach an unrelated page title/product to a price whose
        # local context did not match the active product query.
        product = item.get("product_label")
        if product is None and item.get("product_match_status") not in ("unmatched", "excluded_context"):
            product = page_product
        product = product or ""
        seller = result.get("seller", "")
        con.execute("""
            INSERT OR IGNORE INTO price_evidence
            (url,seller,product,amount,currency,unit,packaging,raw_evidence,confidence,
             review_required,review_reasons,sale_unit,package_count,
             net_weight_per_package_kg,total_net_weight_kg,package_price_per_kg,
             package_normalization_confidence,package_normalization_status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            final_url, seller, product, amount, currency, item.get("unit") or "",
            item.get("packaging") or "", raw_evidence, item.get("confidence"),
            int(bool(item.get("review_required"))),
            json.dumps(item.get("review_reasons", []), ensure_ascii=False),
            (item.get("package_normalization") or {}).get("sale_unit"),
            (item.get("package_normalization") or {}).get("package_count"),
            (item.get("package_normalization") or {}).get("net_weight_per_package_kg"),
            (item.get("package_normalization") or {}).get("total_net_weight_kg"),
            (item.get("package_normalization") or {}).get("price_per_kg"),
            (item.get("package_normalization") or {}).get("confidence"),
            (item.get("package_normalization") or {}).get("normalization_status")
        ))
        # Keep questionable evidence auditable, but do not pollute trusted price history.
        signals = result.get("commercial_signals", {})
        if (
            product and item.get("unit") and not item.get("review_required")
            and currency == "IRR_TOMAN"
            and signals.get("iran_local_presence")
            and signals.get("seller_identity_verified")
            and seller
            and not signals.get("source_is_not_supplier")
            and not is_global_price_reference(raw_evidence)
        ):
            con.execute("""
                INSERT INTO price_history(product,seller,price,currency,unit,source_url,quality_status)
                SELECT ?,?,?,?,?,?,'trusted'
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



CONTACT_PAGE_HINTS = (
    "تماس با ما", "ارتباط با ما", "راه های ارتباطی", "راه‌های ارتباطی",
    "واحد فروش", "فروش", "درباره ما", "درباره شرکت", "ارتباط",
    "contact", "contact-us", "contacts", "about", "about-us",
    "sales", "our-company", "company-profile", "branches"
)


def discover_contact_pages(soup, page_url, max_pages=3):
    """Find a few high-value contact/about/sales pages on the same website."""
    base = urlparse(page_url)
    candidates, seen = [], {page_url.split("#", 1)[0]}
    for anchor in soup.find_all("a", href=True):
        raw = anchor.get("href", "").strip()
        if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        href = urljoin(page_url, raw)
        parsed = urlparse(href)
        if parsed.scheme not in ("http", "https") or parsed.hostname != base.hostname:
            continue
        label = " ".join((anchor.get_text(" ", strip=True), anchor.get("title", ""),
                          anchor.get("aria-label", ""), parsed.path)).lower()
        score = sum(2 if hint in label else 0 for hint in CONTACT_PAGE_HINTS)
        if score and href.split("#", 1)[0] not in seen:
            seen.add(href.split("#", 1)[0])
            candidates.append((score, href))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [href for _, href in candidates[:max_pages]]


def extract_linked_contact_pages(soup, page_url, session, max_pages=3):
    """Read only a small number of public same-site contact/sales/about pages."""
    pages, combined_soup = [], BeautifulSoup("<div></div>", "html.parser")
    for href in discover_contact_pages(soup, page_url, max_pages=max_pages):
        response = None
        try:
            if not public_http_url(href) or not robots_allowed(href, session):
                pages.append({"url": href, "status": "robots_or_public_url_blocked"})
                continue
            response = safe_get(href, session)
            final_url = response.url or href
            if final_url != href and urlparse(final_url).hostname != urlparse(page_url).hostname:
                pages.append({"url": href, "status": "cross_domain_redirect_blocked"})
                continue
            if response.status_code >= 400 or "text/html" not in response.headers.get("Content-Type", "").lower():
                pages.append({"url": href, "status": f"not_html_or_http_{response.status_code}"})
                continue
            response.encoding = response.apparent_encoding
            linked_soup = BeautifulSoup(response.text, "html.parser")
            linked_title = linked_soup.title.get_text(" ", strip=True) if linked_soup.title else ""
            for anchor in linked_soup.find_all("a", href=True):
                combined_soup.append(anchor)
            for form in linked_soup.find_all("form", action=True):
                combined_soup.append(form)
            for tag in linked_soup(["script", "style", "noscript", "svg"]):
                tag.decompose()
            linked_text = re.sub(r"\s+", " ", linked_soup.get_text(" ", strip=True))
            pages.append({
                "url": final_url, "title": linked_title,
                "status": "read", "text": linked_text[:12000]
            })
        except Exception as exc:
            pages.append({"url": href, "status": f"error_{type(exc).__name__}"})
        finally:
            if response is not None:
                response.close()
    return pages, combined_soup


def seller_name_from_title(title):
    """Extract only explicit company/brand labels, not generic page headlines."""
    value = re.sub(r"\s+", " ", title or "").strip()
    if not value:
        return ""
    match = re.search(
        r"((?:شرکت|گروه صنعتی|بازرگانی|کارخانه قند|کارخانه شکر)\s+[^|،,؛-]{2,60})",
        value
    )
    if match:
        return match.group(1).strip(" -|،,؛")
    parts = re.split(r"[|–—-]", value)
    if len(parts) > 1:
        suffix = parts[-1].strip(" -|،,؛")
        generic = (
            "قیمت", "شکر", "قند", "خرید", "فروش", "عمده", "بازار",
            "محصول", "تولید", "وارد", "پخش", "سفارش", "آنلاین",
            "فروشگاه", "خدمات", "کالا", "مواد غذایی", "ایران",
            "امروز", "روز", "نرخ", "مرکز", "جدیدترین", "فوری"
        )
        if 2 <= len(suffix) <= 35 and not any(term in suffix for term in generic):
            return suffix
    return ""


def extract_page(url, session, product_terms=None):
    if not public_http_url(url):
        return None, "blocked_non_public_or_invalid_url"
    if not robots_allowed(url, session):
        parsed = urlparse(url)
        origin = (parsed.scheme.lower(), parsed.netloc.lower())
        status = getattr(session, "_food_radar_robots_status", {}).get(
            origin, "robots_disallowed_by_policy"
        )
        return None, status

    response = safe_get(url, session)
    try:
        response.raise_for_status()
        final_url = response.url or url
        if final_url != url and not robots_allowed(final_url, session):
            return None, "redirect_target_robots_disallowed"
        content_type = response.headers.get("Content-Type", "").lower()
        source_kind = source_type_for_url(final_url)
        is_pdf = "application/pdf" in content_type or final_url.lower().endswith(".pdf")
        is_image = content_type.startswith("image/")
        structured = {"products": [], "sellers": [], "offers": []}
        seller = ""
        visual_evidence = []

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
            ):
                tag = soup.select_one(selector)
                if tag and tag.get("content"):
                    site_name = tag["content"].strip()
                    if site_name:
                        break
            seller = structured["sellers"][0] if structured["sellers"] else (
                (site_name or seller_name_from_title(title))
                if source_kind == "business_website" else ""
            )
            if (
                source_kind in ("news_publisher", "research_publisher", "price_aggregator")
                or not is_valid_seller_identity(final_url, seller)
            ):
                seller = ""
            for tag in soup(["script", "style", "noscript", "svg"]):
                tag.decompose()
            page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
            # Publisher and research pages are evidence sources, not supplier websites.
            # Do not spend crawler/OCR requests on their generic images or contact pages.
            visual_evidence = (
                [] if source_kind in ("news_publisher", "research_publisher", "price_aggregator")
                else extract_image_evidence(soup, final_url, session)
            )
            if source_kind == "business_website":
                contact_pages, contact_soup = extract_linked_contact_pages(
                    soup, final_url, session, max_pages=2
                )
            else:
                contact_pages = []
                contact_soup = BeautifulSoup("<div></div>", "html.parser")
            contact_text = " ".join(
                item.get("text", "") for item in contact_pages if item.get("status") == "read"
            )
            if contact_text:
                page_text = f"{page_text} {contact_text}"
            visual_text = " ".join(item.get("ocr_text", "") for item in visual_evidence if item.get("ocr_text"))
            if visual_text:
                page_text = f"{page_text} {visual_text}"
            # Keep contact-page anchors/forms available to the same contact extractor.
            for anchor in contact_soup.find_all("a"):
                soup.append(anchor)
            for form in contact_soup.find_all("form"):
                soup.append(form)
        else:
            return None, "not_html_pdf_or_image"

        clean = digits(page_text)
        normalized_prices = normalize_price_evidence(clean, product_terms=product_terms)
        for offer in structured["offers"]:
            offer_label = offer.get("name") or offer.get("product") or ""
            offer_text = f"{offer_label} {offer.get('currency', '')} {offer.get('price', '')}"
            normalized_prices.extend(
                normalize_price_evidence(offer_text, product_terms=product_terms)
            )
        # Keep raw price strings aligned with product-specific normalized evidence.
        prices = list(dict.fromkeys(item["raw_evidence"] for item in normalized_prices))[:50]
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
        commercial_signals = extract_commercial_signals(
            page_text, normalized_prices,
            soup if "soup" in locals() else None, final_url,
            product_terms=product_terms
        )
        # One semantic layer for ordinary text, OCR text and later ASR transcripts.
        commercial_signals["semantic_trade_evidence"] = extract_semantic_trade_evidence(
            page_text,
            modality=("image_ocr" if is_image else "pdf_text_or_ocr" if is_pdf else "webpage_text"),
            source_ref=final_url,
            extractor=("tesseract" if is_image or is_pdf else "html_text")
        )
        visual_semantics = []
        for visual_item in visual_evidence:
            ocr_text = visual_item.get("ocr_text") or ""
            if ocr_text.strip():
                visual_semantics.append(extract_semantic_trade_evidence(
                    ocr_text, modality="embedded_image_ocr",
                    source_ref=visual_item.get("image_url") or final_url,
                    extractor="tesseract"
                ))
        commercial_signals["visual_semantic_trade_evidence"] = visual_semantics
        commercial_signals["seller_identity_verified"] = is_valid_seller_identity(final_url, seller)
        commercial_signals["seller_identity_status"] = (
            "identified" if seller else "not_established_from_checked_pages"
        )
        for price_item in normalized_prices:
            package_data = normalize_commercial_price(
                price_item.get("raw_evidence", "")
            )
            price_item["package_normalization"] = package_data
        apply_price_evidence_quality_rules(normalized_prices, commercial_signals)
        commercial_signals["price_missing"] = not any(
            item.get("currency") == "IRR_TOMAN"
            and item.get("unit")
            and not item.get("review_required")
            and commercial_signals.get("iran_local_presence")
            and commercial_signals.get("seller_identity_verified")
            and not commercial_signals.get("source_is_not_supplier")
            and not is_global_price_reference(item.get("raw_evidence"))
            for item in normalized_prices
        )
        return {
            "url": final_url,
            "domain": urlparse(final_url).netloc,
            "title": title,
            "seller": seller,
            "products": structured["products"],
            "structured_offers": structured["offers"],
            "prices": prices,
            "commercial_terms": extract_commercial_terms(page_text),
            "visual_evidence": visual_evidence,
            "commercial_signals": {
                **commercial_signals,
                "contact_pages_checked": [
                    {key: value for key, value in item.items() if key != "text"}
                    for item in (contact_pages if "contact_pages" in locals() else [])
                ],
                "iranian_location_not_found_on_homepage_is_not_negative": True,
                "locality_verification_status": (
                    "evidence_found" if commercial_signals.get("iran_local_presence")
                    else "not_established_from_checked_pages"
                ),
            },
            "normalized_prices": normalized_prices,
            "phones": phones,
            "keywords": keywords,
            "excerpt": page_text[:5000],
        }, None
    finally:
        response.close()


def main():
    active_products = load_active_products()
    if not active_products:
        print("استخراج صفحات متوقف است: هنوز هیچ کالایی توسط کاربر فعال نشده؛ هیچ درخواست شبکه‌ای ارسال نشد.")
        return
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    ensure_schema(con)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    product_terms = [
        term for category in active_products
        for term in PRODUCT_CATEGORIES.get(category, [])
    ]
    rows = con.execute("""
        SELECT s.url
        FROM search_results AS s
        LEFT JOIN page_fetches AS p ON p.url = s.url
        WHERE s.domain <> 'news.google.com'
          AND s.quality_status IN ('high_potential','review')
          AND (p.url IS NULL
           OR (p.status NOT LIKE 'robots_%'
               AND p.fetched_at < datetime('now','-7 days'))
           OR (p.status='robots_temporarily_unavailable'
               AND p.fetched_at < datetime('now','-1 day'))
           OR (p.status='robots_parse_error'
               AND p.fetched_at < datetime('now','-3 days'))
           OR (p.status LIKE 'robots_%'
               AND p.status NOT IN ('robots_temporarily_unavailable','robots_parse_error')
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
            result, reason = extract_page(url, session, product_terms=product_terms)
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
        time.sleep(1)

    total = con.execute("SELECT COUNT(*) FROM page_fetches").fetchone()[0]
    print("تعداد URLهای ثبت‌شده در مرحله استخراج:", total)
    print("پایگاه داده:", DB)
    con.close()


if __name__ == "__main__":
    main()

import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import (
    urlparse, urlunparse, parse_qsl, urlencode
)

import feedparser
import requests

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
QUERY_FILE = BASE / "data" / "queries.txt"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
        "Chrome/120.0 Mobile Safari/537.36"
    )
}
TIMEOUT = 15
TRACKING_KEYS = {
    "fbclid", "gclid", "dclid", "msclkid", "yclid",
    "ref_src"
}

try:
    from scripts.market_taxonomy import PRODUCT_CATEGORIES, PRODUCT_CHANNELS, COMPETITIVE_DISTRIBUTION_SIGNALS
    from scripts.product_config import load_active_products
except ModuleNotFoundError:  # direct execution: python scripts/search_engine_v2.py
    from market_taxonomy import PRODUCT_CATEGORIES, PRODUCT_CHANNELS, COMPETITIVE_DISTRIBUTION_SIGNALS
    from product_config import load_active_products

PRODUCT_TERMS = list(dict.fromkeys(
    term for terms in PRODUCT_CATEGORIES.values() for term in terms
))

def detect_product_category(text):
    text = (text or "").lower()
    matches = []
    for category, terms in PRODUCT_CATEGORIES.items():
        hits = [term for term in terms if _term_present(text, term)]
        if hits:
            # Prefer the most specific matching phrase before raw hit count.
            # This keeps "تخم مرغ" in eggs rather than poultry because "مرغ"
            # is a shorter overlapping token.
            matches.append((max(len(term) for term in hits), len(hits), category))
    return max(matches)[2] if matches else None


def is_domestic_scope_query(query):
    """Reject only empty queries; commodity/origin/trade words are not exclusion rules.

    Domestic relevance is assessed from seller location and offer evidence after retrieval.
    Terms such as imported, exporter, Brazil, India, FOB or CIF may describe an Iranian
    seller's stock, a domestic producer's export-grade product, or just a product origin.
    """
    return bool((query or "").strip())

def select_daily_queries(queries, day=None, daily_limit=None):
    """Rotate a balanced mix of broad, supplier, and channel discovery queries."""
    if daily_limit is None:
        daily_limit = max(50, len(PRODUCT_CATEGORIES))
    unique = list(dict.fromkeys(
        q.strip() for q in queries
        if q and q.strip() and is_domestic_scope_query(q)
    ))
    if len(unique) <= daily_limit:
        return unique
    if day is None:
        day = datetime.now(timezone.utc).date()
    day_index = day.toordinal()
    categories = list(PRODUCT_CATEGORIES)
    buckets = {
        category: [q for q in unique if detect_product_category(q) == category]
        for category in categories
    }

    # When the budget can cover all categories, preserve full category coverage first.
    if daily_limit >= len(categories):
        selected = []
        selected_set = set()
        for category in categories:
            bucket = buckets[category]
            if bucket and len(selected) < daily_limit:
                query = bucket[day_index % len(bucket)]
                if query not in selected_set:
                    selected.append(query)
                    selected_set.add(query)
        if len(selected) < daily_limit and categories:
            offset = day_index % len(categories)
            for category in categories[offset:] + categories[:offset]:
                candidates = [q for q in buckets[category] if q not in selected_set]
                if candidates and len(selected) < daily_limit:
                    query = candidates[(day_index // max(1, len(categories))) % len(candidates)]
                    selected.append(query)
                    selected_set.add(query)
        remaining = [q for q in unique if q not in selected_set]
        needed = max(0, daily_limit - len(selected))
        if remaining and needed:
            start = (day_index * needed) % len(remaining)
            selected.extend(
                remaining[(start + offset) % len(remaining)]
                for offset in range(min(needed, len(remaining)))
            )
        return list(dict.fromkeys(selected))[:daily_limit]

    # Avoid spending a small daily budget on only narrow social-site or exact-phrase queries.
    # One broad commercial query, one supply-chain query, and one channel query
    # provide complementary discovery paths for each active product.
    channel_terms = (
        "site:", "telegram", "instagram", "divar", "buskool", "sheypoor",
        "rubika", "eitaa", "bale", "ble.ir", "facebook", "linkedin"
    )
    supply_terms = (
        "کارخانه", "تولیدکننده", "واردکننده", "شرکت پخش", "پخش کننده",
        "پخش‌کننده", "توزیع کننده", "توزیع‌کننده", "بنکدار", "بنکداری",
        "بازرگانی", "شرکت بازرگانی", "تأمین کننده", "تامین کننده",
        "تناژ", "انبار", "محموله", "warehouse", "manufacturer",
        "distributor", "importer", "wholesaler", "bulk supplier",
        "pakhsh", "pakhshi", "tozi", "tozie", "bonakdar", "bonakdari",
        "bazargani", "bazargan", "tejarat", "tejarati"
    )
    lanes = {"broad": [], "supply": [], "channel": []}
    for query in unique:
        q = query.lower()
        if any(term in q for term in channel_terms):
            lanes["channel"].append(query)
        elif any(term in q for term in supply_terms):
            lanes["supply"].append(query)
        else:
            lanes["broad"].append(query)

    selected = []
    for lane in ("broad", "supply", "channel"):
        candidates = lanes[lane]
        if candidates and len(selected) < daily_limit:
            selected.append(candidates[day_index % len(candidates)])

    remaining = [q for q in unique if q not in selected]
    needed = max(0, daily_limit - len(selected))
    if remaining and needed:
        start = (day_index * max(1, needed)) % len(remaining)
        selected.extend(
            remaining[(start + offset) % len(remaining)]
            for offset in range(min(needed, len(remaining)))
        )
    return list(dict.fromkeys(selected))[:daily_limit]

NEWS_PUBLISHER_DOMAINS = (
    "ilna.ir", "irna.ir", "isna.ir", "snn.ir", "gostaresh.news",
    "eghtesadeirani.ir", "nabzebourse.com", "farsnews.com",
    "farsnews.ir", "tasnimnews.com", "tasnimnews.ir", "mehrnews.com",
    "yjc.ir", "khabaronline.ir", "tejaratnews.com", "hamshahrionline.ir",
    "iribnews.ir", "iribnews.com", "khabarfoori.com", "dolat.ir",
    "shahrekhabar.com", "asriran.com", "entekhab.ir", "donya-e-eqtesad.com",
    "eghtesadnews.com", "eghtesadonline.com", "eghtesad24.com",
    "ana.ir", "sharghdaily.com", "fararu.com", "tabnak.ir",
    "aftabnews.ir", "fardanews.com", "jamejamonline.ir"
)
RESEARCH_PUBLISHER_DOMAINS = ("ensani.ir", "sid.ir", "noormags.ir")
MARKETPLACE_DOMAINS = (
    "buskool.com", "divar.ir", "sheypoor.com", "torob.com", "basalam.com",
    "parscenter.com", "jooyeshgar.com", "panikad.com", "eforosh.com",
    "iran-tejarat.com", "digikala.com", "parsiano.ir", "shahr24.com"
)


TRADE_TERMS = [
    "فروش", "خرید", "قیمت", "عمده", "تناژ", "هر تن", "تن در",
    "کیلو", "بارگیری", "انبار", "کارخانه", "واردات", "تامین",
    "تأمین", "پخش", "پخش کننده", "پخش‌کننده", "توزیع", "توزیع کننده",
    "توزیع‌کننده", "بنکدار", "بنکداری", "بازرگانی", "شرکت بازرگانی",
    "تجارت", "تجاری", "فروشنده", "واردکننده", "صادرکننده",
    "قیمت همکاری", "مستقیم", "بدون واسطه", "موجودی", "عرضه",
    "pakhsh", "pakhshi", "tozi", "tozie", "tozi konande",
    "bonakdar", "bonakdari", "bonakdari", "bazargani", "bazargan",
    "tejarat", "tejarati",
    "supplier", "wholesale", "bulk", "refinery", "exporter",
    "importer", "mill direct", "metric ton", "mt", "fob", "cif",
    "quotation", "offer", "stock", "distributor", "manufacturer",
    "atacado", "fornecedor", "exportação", "preço", "tonelada",
    "مورد", "جملة", "تصدير", "سعر الطن"
]
# Logistics clues help discover quiet distribution nodes. They must never
# establish seller identity or upgrade a lead to verified/high-potential alone.
LOGISTICS_TERMS = [
    "باربری", "بارانداز", "تخلیه بار", "بارگیری", "کامیون", "کامیوندار",
    "ناوگان", "حمل بار", "حمل و نقل", "باسکول", "انبار پخش", "مرکز پخش",
    "مرکز توزیع", "توزیع مویرگی", "بارنامه", "تناژ ورودی", "ورودی انبار",
    "خروج بار", "تخلیه کامیون", "بار فله", "بار کیسه ای", "بارگیری فله",
    "warehouse", "distribution center", "distribution centre", "truck unloading",
    "truck fleet", "freight forwarder", "weighbridge", "loading bay",
    "bulk terminal", "warehouse dispatch", "cargo handling", "palletized cargo",
    "armazém", "distribuição", "caminhão", "descarga de caminhão",
    "مستودع", "شاحنات", "تفريغ الشاحنات", "مركز توزيع"
]

NEGATIVE = [
    "basketball", "football", "carmax", "lexus", "gym",
    "domain reselling", "university", "soapbox", "gaming",
    "بازی", "ورزش", "دانشگاه", "خودرو", "دستور پخت", "طرز تهیه"
]
TARGET_DOMAINS = [
    "buskool.com", "divar.ir", "sheypoor.com",
    "telegram.me", "t.me", "instagram.com", "rubika.ir",
    "eitaa.com", "bale.ai", "ble.ir", "splus.ir", "gap.im", "igap.net"
]


def _term_present(text, term):
    """Avoid short-token substring noise while supporting Persian/Arabic scripts."""
    term = term.lower().strip()
    if not term:
        return False
    if all(ord(ch) < 128 for ch in term):
        import re
        return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None
    return term in text


def iran_locality_evidence(text, url=""):
    """Return observable Iran-locality clues; never infer locality from commodity origin."""
    import re
    value = (text or "").lower()
    host = (urlparse(url).hostname or "").lower() if url else ""
    evidence = []
    platform_hosts = (
        "divar.ir", "sheypoor.com", "torob.com", "basalam.com",
        "buskool.com", "parscenter.com", "divar.ir", "sheypoor.com",
        "torob.com", "basalam.com", "jooyeshgar.com", "panikad.com",
        "eforosh.com", "iran-tejarat.com", "digikala.com", "parsiano.ir",
        "shahr24.com", "t.me", "telegram.me",
        "instagram.com", "facebook.com", "linkedin.com", "whatsapp.com",
        "wa.me", "tiktok.com", "x.com", "twitter.com", "youtube.com",
        "youtu.be", "rubika.ir", "eitaa.com", "bale.ai", "ble.ir",
        "splus.ir", "gap.im", "igap.net", "soroushplus.com",
        "ilna.ir", "irna.ir", "isna.ir", "tasnimnews.com", "tasnimnews.ir",
        "gostaresh.news", "eghtesadeirani.ir", "nabzebourse.com", "mehrnews.com", "tejaratnews.com", "khabaronline.ir", "yjc.ir",
        "hamshahrionline.ir", "ensani.ir", "sid.ir", "noormags.ir"
    )
    is_platform = any(host == item or host.endswith("." + item) for item in platform_hosts)
    if host.endswith(".ir") and not is_platform:
        evidence.append("iranian_business_domain")
    iran_phone_pattern = (
        r"(?<!\d)(?:(?:\+98|0098)[\s().-]*9\d{9}|09\d{9}|"
        r"(?:\+98|0098)[\s().-]*\d{2,3}[\s().-]*\d{7,8})(?!\d)"
    )
    if re.search(iran_phone_pattern, value):
        evidence.append("iranian_phone")
    persian_location = (
        r"(?:آدرس|نشانی|دفتر\s+(?:مرکزی|فروش)|کارخانه|مستقر|واقع)\s*"
        r"(?:در|:|：)?\s*.{0,45}(?:ایران|تهران|اصفهان|تبریز|مشهد|شیراز|کرج|"
        r"اهواز|اراک|قم|یزد|قزوین|بندرعباس|رشت)"
    )
    english_location = (
        r"(?:based|located|head\s+office|factory|registered)\s+"
        r"(?:in|at)\s+(?:iran|tehran|isfahan|tabriz|mashhad|shiraz|karaj|"
        r"ahvaz|arak|qom|yazd|qazvin|bandar\s+abbas|rasht)"
    )
    if re.search(persian_location, value) or re.search(english_location, value):
        evidence.append("iran_business_location_context")
    return evidence


def score_result(title, snippet, url, expected_category=None):
    """Score product identity, trade intent, source quality and evidence separately."""
    title_text = (title or "").lower()
    body_text = f"{snippet or ''} {url or ''}".lower()
    all_text = f"{title_text} {body_text}"
    score = 0
    reasons = []
    expected_terms = PRODUCT_CATEGORIES.get(expected_category, []) if expected_category else PRODUCT_TERMS
    title_products = [w for w in expected_terms if _term_present(title_text, w)]
    body_products = [w for w in expected_terms if _term_present(body_text, w)]
    if expected_category and not (title_products or body_products):
        return 0, f"query_product_mismatch_expected_{expected_category}", (urlparse(url).hostname or "").lower()
    title_trade = [w for w in TRADE_TERMS if _term_present(title_text, w)]
    body_trade = [w for w in TRADE_TERMS if _term_present(body_text, w)]
    logistics_hits = [w for w in LOGISTICS_TERMS if _term_present(all_text, w)]
    focused_scale_hits = [w for w in COMPETITIVE_DISTRIBUTION_SIGNALS if _term_present(all_text, w)]
    score += min(15, len(title_products) * 4)
    score += min(8, len(body_products) * 2)
    score += min(12, len(title_trade) * 3)
    score += min(8, len(body_trade) * 2)
    # Distribution/logistics is a discovery clue, not proof of seller identity.
    score += min(8, len(logistics_hits) * 2)
    # High-volume/focused assortment claims are useful discovery clues, not proof of capital.
    score += min(8, len(focused_scale_hits) * 2)
    local_evidence = iran_locality_evidence(all_text, url)
    if local_evidence:
        score += min(5, len(local_evidence) * 2)
        reasons.append("+iran_locality_evidence:" + ",".join(local_evidence[:3]))
    if title_products:
        reasons.append("+title_product:" + ",".join(title_products[:5]))
    if body_products:
        reasons.append("+body_product:" + ",".join(body_products[:5]))
    if title_trade:
        reasons.append("+title_trade:" + ",".join(title_trade[:5]))
    if body_trade:
        reasons.append("+body_trade:" + ",".join(body_trade[:5]))
    if logistics_hits:
        reasons.append("+distribution_logistics_clue:" + ",".join(logistics_hits[:6]))
    if focused_scale_hits:
        reasons.append("+focused_high_volume_distribution_signal:" + ",".join(focused_scale_hits[:6]))
    negative_hits = [w for w in NEGATIVE if _term_present(all_text, w)]
    if negative_hits:
        score -= min(12, len(negative_hits) * 6)
        reasons.append("-noise:" + ",".join(negative_hits[:4]))
    domain = (urlparse(url).hostname or "").lower()
    if any(domain == item or domain.endswith("." + item) for item in TARGET_DOMAINS):
        score += 2
        reasons.append("+marketplace_domain")
    if domain.endswith(".ir"):
        score += 1
        reasons.append("+iran_domain")
    return score, ",".join(reasons[:16]), domain


def supplier_profile_evidence(title, snippet, url, product_category=None):
    """Prioritize supplier leads using observable evidence, not assumed capital."""
    text = f"{title or ''} {snippet or ''} {url or ''}".lower()
    role_terms = [
        "تولیدکننده", "کارخانه", "واردکننده", "شرکت پخش", "پخش سراسری",
        "پخش کننده", "پخش‌کننده", "بنکدار", "بنکداری", "بنکداری مواد غذایی",
        "بازرگانی", "شرکت بازرگانی", "عمده فروش", "نمایندگی فروش",
        "توزیع کننده", "توزیع‌کننده", "pakhsh", "pakhshi", "tozi",
        "tozie", "bonakdar", "bonakdari", "bazargani", "bazargan",
        "manufacturer", "factory", "importer", "distributor", "wholesaler", "supplier"
    ]
    role_hits = [term for term in role_terms if _term_present(text, term)]
    scale_hits = [term for term in COMPETITIVE_DISTRIBUTION_SIGNALS if _term_present(text, term)]
    contact_hits = [term for term in ["تلفن", "تماس", "واتساپ", "شماره فروش", "sales@", "contact", "whatsapp", "rfq"] if _term_present(text, term)]
    stock_hits = [term for term in ["موجودی انبار", "آماده بارگیری", "تحویل فوری", "موجود", "warehouse stock", "ready to ship", "available stock"] if _term_present(text, term)]
    local_hits = iran_locality_evidence(text, url)
    score = min(25, len(role_hits) * 8) + min(30, len(scale_hits) * 6)
    score += min(12, len(contact_hits) * 4) + min(12, len(stock_hits) * 4)
    score += min(15, len(local_hits) * 5) + (6 if product_category else 0)
    reasons = []
    for label, hits in [
        ("seller_role", role_hits), ("scale_or_price_claim", scale_hits),
        ("sales_contact", contact_hits), ("stock_or_delivery", stock_hits),
        ("iran_presence", local_hits)
    ]:
        if hits:
            reasons.append(label + ":" + ",".join(hits[:5]))
    if product_category:
        reasons.append("product_identified:" + product_category)
    return min(score, 100), ";".join(reasons) if reasons else "insufficient_supplier_profile_evidence"


def classify_result(title, snippet, url, score, expected_category=None):
    """Retain all results; label leads using independent product and trade evidence."""
    text = f"{title or ''} {snippet or ''} {url or ''}".lower()
    expected_terms = PRODUCT_CATEGORIES.get(expected_category, []) if expected_category else PRODUCT_TERMS
    products = [w for w in expected_terms if _term_present(text, w)]
    if expected_category and not products:
        return "low_relevance", f"query_product_mismatch_expected_{expected_category}"
    trade = [w for w in TRADE_TERMS if _term_present(text, w)]
    logistics = [w for w in LOGISTICS_TERMS if _term_present(text, w)]
    # Generic stock/warehouse/dispatch words are not independent proof of a sale.
    distribution_only = {
        "انبار", "پخش", "بارگیری", "تناژ", "موجودی", "عرضه",
        "بار فله", "بار کیسه ای", "حمل بار", "باربری", "بارانداز",
        "warehouse", "distribution center", "distribution centre",
        "truck unloading", "truck fleet", "weighbridge", "loading bay",
        "bulk terminal", "warehouse dispatch", "cargo handling",
        "armazém", "distribuição", "caminhão", "descarga de caminhão",
        "مستودع", "شاحنات", "تفريغ الشاحنات", "مركز توزيع"
    }
    direct_trade = [w for w in trade if w not in distribution_only]
    negatives = [w for w in NEGATIVE if _term_present(text, w)]
    if negatives and not products:
        return "irrelevant", "unrelated_topic:" + ",".join(negatives[:3])
    domain = (urlparse(url).hostname or "").lower()
    if domain == "news.google.com" and products:
        return "review", "news_aggregator_requires_original_source"
    if any(domain == item or domain.endswith("." + item) for item in NEWS_PUBLISHER_DOMAINS):
        return "review", "news_publisher_not_supplier"
    if any(domain == item or domain.endswith("." + item) for item in RESEARCH_PUBLISHER_DOMAINS):
        return "review", "research_publisher_not_supplier"
    if domain == "alanchand.com" or domain.endswith(".alanchand.com"):
        return "review", "price_aggregator_not_supplier"
    if any(domain == item or domain.endswith("." + item) for item in MARKETPLACE_DOMAINS):
        return "review", "marketplace_listing_requires_vendor_identity"
    if products and logistics and not direct_trade:
        return "review", "product_and_distribution_logistics_clue"
    if products and direct_trade and score >= 12:
        local_evidence = iran_locality_evidence(text, url)
        if local_evidence:
            return "high_potential", "product_trade_and_iran_locality_evidence:" + ",".join(local_evidence[:3])
        return "review", "supplier_candidate_location_requires_verification"
    if products and score >= 5:
        return "review", "product_match_requires_supplier_verification"
    if products:
        return "low_relevance", "product_mention_without_trade_evidence"
    return "low_relevance", "no_reliable_product_match"


def canonical(url):
    """Normalize URLs without discarding meaningful product/listing IDs."""
    try:
        url = (url or "").strip()
        if not url:
            return ""
        p = urlparse(url)

        # Unwrap common search-engine redirect URLs.
        host = (p.hostname or "").lower()
        if host.endswith("duckduckgo.com"):
            from urllib.parse import parse_qs
            target = parse_qs(p.query).get("uddg", [None])[0]
            if target:
                p = urlparse(target)
        elif host.endswith("google.com") and p.path == "/url":
            from urllib.parse import parse_qs
            target = parse_qs(p.query).get("q", [None])[0]
            if target:
                p = urlparse(target)

        if p.scheme.lower() not in ("http", "https") or not p.hostname:
            return ""
        scheme = p.scheme.lower()
        hostname = p.hostname.lower()
        port = p.port
        netloc = hostname
        if port and not ((scheme == "http" and port == 80) or
                         (scheme == "https" and port == 443)):
            netloc = f"{hostname}:{port}"

        kept = []
        for key, value in parse_qsl(p.query, keep_blank_values=True):
            low = key.lower()
            if low.startswith("utm_") or low in TRACKING_KEYS:
                continue
            kept.append((key, value))
        query = urlencode(kept, doseq=True)
        path = p.path or "/"
        if path != "/":
            path = path.rstrip("/") or "/"
        return urlunparse((scheme, netloc, path, "", query, ""))
    except (TypeError, ValueError):
        return ""


def _ensure_column(con, table, column, definition):
    columns = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""
        CREATE TABLE IF NOT EXISTS search_results (
            id INTEGER PRIMARY KEY,
            query TEXT,
            title TEXT,
            url TEXT NOT NULL,
            snippet TEXT,
            engine TEXT,
            domain TEXT,
            relevance_score INTEGER DEFAULT 0,
            relevance_reason TEXT,
            found_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS search_runs (
            id INTEGER PRIMARY KEY,
            query TEXT,
            source TEXT,
            results_count INTEGER DEFAULT 0,
            started_at TEXT DEFAULT CURRENT_TIMESTAMP,
            notes TEXT
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS result_sources (
            id INTEGER PRIMARY KEY,
            result_id INTEGER NOT NULL,
            engine TEXT NOT NULL,
            query TEXT NOT NULL,
            discovered_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(result_id, engine, query),
            FOREIGN KEY(result_id) REFERENCES search_results(id)
        )
    """)
    for column, definition in (
        ("query", "TEXT"), ("title", "TEXT"), ("url", "TEXT"),
        ("snippet", "TEXT"), ("engine", "TEXT"), ("domain", "TEXT"),
        ("relevance_score", "INTEGER DEFAULT 0"),
        ("relevance_reason", "TEXT"), ("found_at", "TEXT"),
        ("quality_status", "TEXT DEFAULT 'unreviewed'"),
        ("product_category", "TEXT"),
        ("quality_reason", "TEXT"),
        ("market_channels", "TEXT"),
        ("supplier_profile_score", "INTEGER DEFAULT 0"),
        ("supplier_profile_reason", "TEXT")
    ):
        _ensure_column(con, "search_results", column, definition)
    for column, definition in (("run_id", "TEXT"), ("run_attempt", "TEXT")):
        _ensure_column(con, "search_runs", column, definition)
    for column, definition in (
        ("query", "TEXT"), ("source", "TEXT"),
        ("results_count", "INTEGER DEFAULT 0"),
        ("started_at", "TEXT"), ("notes", "TEXT")
    ):
        _ensure_column(con, "search_runs", column, definition)
    con.execute("""
        UPDATE search_results SET found_at = CURRENT_TIMESTAMP
        WHERE found_at IS NULL OR found_at = ''
    """)
    con.execute("""
        UPDATE search_runs SET started_at = CURRENT_TIMESTAMP
        WHERE started_at IS NULL OR started_at = ''
    """)
    con.execute("""
        UPDATE search_results
        SET quality_status='review',
            quality_reason='news_aggregator_requires_original_source'
        WHERE lower(COALESCE(domain,''))='news.google.com'
          AND quality_status='high_potential'
    """)
    con.commit()
    return con

def save(query, title, url, snippet, engine):
    normalized = canonical(url)
    if not normalized:
        return False
    con = connect()
    try:
        # Serialize the check-and-insert so repeated URLs are not counted as new.
        con.execute("BEGIN IMMEDIATE")
        cur = con.cursor()
        query_category = detect_product_category(query)
        score, reason, domain = score_result(
            title, snippet, normalized, expected_category=query_category
        )
        row = cur.execute(
            "SELECT id, relevance_score, title, snippet FROM search_results WHERE url=?", (normalized,)
        ).fetchone()
        is_new = row is None
        if is_new:
            cur.execute("""
                INSERT INTO search_results
                (query,title,url,snippet,engine,domain,relevance_score,relevance_reason)
                VALUES(?,?,?,?,?,?,?,?)
            """, (query, title, normalized, snippet, engine, domain, score, reason))
            result_id = cur.lastrowid
        else:
            result_id = row[0]
            if score > (row[1] or 0):
                cur.execute("""
                    UPDATE search_results
                    SET relevance_score=?, relevance_reason=?, title=?, snippet=?, query=?, engine=?, domain=?
                    WHERE id=?
                """, (score, reason, title, snippet, query, engine, domain, result_id))

        effective_score = max(score, row[1] or 0) if row else score
        # Classify the evidence that actually owns the best score, not a weaker
        # duplicate that happened to be discovered later.
        best_title = title if row is None or score > (row[1] or 0) else row[2]
        best_snippet = snippet if row is None or score > (row[1] or 0) else row[3]
        best_text = f"{best_title or ''} {best_snippet or ''} {normalized}"
        detected_category = detect_product_category(best_text)
        expected_terms = PRODUCT_CATEGORIES.get(query_category, []) if query_category else []
        product_category = (
            query_category
            if expected_terms and any(_term_present(best_text.lower(), term) for term in expected_terms)
            else detected_category
        )
        market_channels = PRODUCT_CHANNELS.get(product_category, []) if product_category else []
        supplier_profile_score, supplier_profile_reason = supplier_profile_evidence(
            best_title, best_snippet, normalized, product_category
        )
        quality, category = classify_result(
            best_title, best_snippet, normalized, effective_score,
            expected_category=query_category
        )
        cur.execute("""
            UPDATE search_results
            SET quality_status=?, product_category=?, quality_reason=?, market_channels=?,
                supplier_profile_score=?, supplier_profile_reason=?
            WHERE id=?
        """, (quality, product_category, category, ",".join(market_channels),
              supplier_profile_score, supplier_profile_reason, result_id))

        cur.execute("""
            INSERT OR IGNORE INTO result_sources(result_id,engine,query)
            VALUES(?,?,?)
        """, (result_id, engine, query))
        con.commit()
        return is_new
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def parse_feed(response):
    feed = feedparser.parse(response.content)
    entries = []
    for item in feed.entries:
        entries.append((
            item.get("title", "").strip(),
            item.get("link", "").strip(),
            item.get("summary", "").strip()
        ))
    return entries


def provider_challenge_reason(body):
    text = (body or "").lower()
    markers = (
        "unfortunately, bots use",
        "complete the following challenge",
        "anubis could not load its javascript",
        "verifying your request",
        "select all squares containing",
        "verify you are human",
    )
    return next((marker for marker in markers if marker in text), "")


def bing_html(response):
    from bs4 import BeautifulSoup
    from urllib.parse import parse_qs, unquote, urljoin
    import base64

    def unwrap_bing_url(raw_href):
        """Resolve Bing /ck/a redirects to the actual public destination URL."""
        href = urljoin("https://www.bing.com/", (raw_href or "").strip())
        parsed = urlparse(href)
        if (parsed.hostname or "").lower().endswith("bing.com"):
            params = parse_qs(parsed.query)
            for key in ("u", "url", "r"):
                values = params.get(key) or []
                if not values:
                    continue
                candidate = unquote(values[0]).strip()
                if key == "u" and candidate.startswith("a1"):
                    token = candidate[2:]
                    try:
                        padding = "=" * (-len(token) % 4)
                        candidate = base64.urlsafe_b64decode(token + padding).decode("utf-8", "ignore")
                    except (ValueError, UnicodeError):
                        candidate = ""
                if candidate.startswith(("http://", "https://")):
                    return candidate
        return href

    soup = BeautifulSoup(response.text, "html.parser")
    output = []

    # Standard Bing result cards.
    for item in soup.select("li.b_algo"):
        anchor = item.select_one("h2 a")
        if not anchor:
            continue
        snippet = item.select_one(".b_caption p") or item.select_one("p")
        output.append((
            anchor.get_text(" ", strip=True),
            anchor.get("href", ""),
            snippet.get_text(" ", strip=True) if snippet else ""
        ))

    # Fallback for markup variants where result cards no longer use b_algo.
    if not output:
        for heading in soup.find_all("h2"):
            anchor = heading.find("a", href=True)
            if not anchor:
                continue
            href = unwrap_bing_url(anchor.get("href", ""))
            parsed = urlparse(href)
            if parsed.scheme not in ("http", "https"):
                continue
            host = (parsed.hostname or "").lower()
            if host.endswith(("bing.com", "microsoft.com")):
                continue
            parent = heading.parent.parent if heading.parent else heading
            snippet = parent.get_text(" ", strip=True)
            output.append((
                anchor.get_text(" ", strip=True),
                href,
                snippet[:500]
            ))

    # Last-resort extraction for Bing markup variants without h2/b_algo.
    # Keep only visible external anchors with meaningful surrounding text;
    # relevance classification downstream decides whether they are leads.
    if not output:
        seen = set()
        for anchor in soup.find_all("a", href=True):
            href = unwrap_bing_url(anchor.get("href", "").strip())
            parsed = urlparse(href)
            host = (parsed.hostname or "").lower()
            label = anchor.get_text(" ", strip=True)
            if (parsed.scheme not in ("http", "https") or not host
                    or host == "bing.com" or host.endswith((".bing.com", ".microsoft.com", ".msn.com"))):
                continue
            if href in seen:
                continue
            parent = anchor.parent
            context = parent.parent if parent and parent.parent else parent
            snippet = context.get_text(" ", strip=True) if context else label
            # Bing's newer layouts sometimes use short/empty anchor labels while
            # placing the result title and description in adjacent elements.
            if len(label) < 4 and len(snippet) < 30:
                continue
            title = label or host
            seen.add(href)
            output.append((title, href, snippet[:500]))
            if len(output) >= 30:
                break

    if not output:
        page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        body_text = soup.get_text(" ", strip=True)
        anchor_samples = [
            (a.get("href", "") or "")[:180]
            for a in soup.find_all("a", href=True)[:8]
        ]
        print(
            "BING_HTML_DIAGNOSTIC:",
            f"http={response.status_code}",
            f"content_type={response.headers.get('Content-Type','')}",
            f"title={page_title[:120]!r}",
            f"b_algo={len(soup.select('li.b_algo'))}",
            f"h2={len(soup.find_all('h2'))}",
            f"anchor_samples={anchor_samples!r}",
            f"body_excerpt={body_text[:350]!r}",
            f"html_bytes={len(response.content)}"
        )
    return output


def bing(query):
    params = {
        "q": query, "format": "rss", "cc": "IR",
        "setlang": "fa-IR", "mkt": "fa-IR"
    }
    response = requests.get(
        "https://www.bing.com/search",
        params=params, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    entries = parse_feed(response)
    if entries:
        return entries

    # Bing sometimes returns an empty/non-RSS response to the RSS endpoint.
    # Retry once as ordinary HTML and parse the standard result cards.
    html_params = {key: value for key, value in params.items() if key != "format"}
    html_response = requests.get(
        "https://www.bing.com/search",
        params=html_params, headers=HEADERS, timeout=TIMEOUT
    )
    html_response.raise_for_status()
    return bing_html(html_response)


def google_news(query):
    response = requests.get(
        "https://news.google.com/rss/search",
        params={"q": query, "hl": "fa", "gl": "IR", "ceid": "IR:fa"},
        headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    return parse_feed(response)


def duckduckgo(query):
    from bs4 import BeautifulSoup
    response = requests.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query}, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    challenge = provider_challenge_reason(response.text)
    if challenge:
        raise RuntimeError(f"provider_challenge:duckduckgo:{challenge}")
    soup = BeautifulSoup(response.text, "html.parser")
    output = []
    for anchor in soup.select("a.result__a"):
        box = anchor.find_parent(class_="result")
        snippet = box.select_one(".result__snippet") if box else None
        output.append((
            anchor.get_text(" ", strip=True),
            anchor.get("href", ""),
            snippet.get_text(" ", strip=True) if snippet else ""
        ))
    if not output:
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        print(
            "DUCKDUCKGO_DIAGNOSTIC:",
            f"http={response.status_code}",
            f"content_type={response.headers.get('Content-Type','')}",
            f"title={title[:100]!r}",
            f"result_links={len(soup.select('a.result__a'))}",
            f"external_links={sum(1 for a in soup.find_all('a', href=True) if (urlparse(a.get('href','')).hostname or '').lower() not in ('duckduckgo.com','html.duckduckgo.com'))}",
            f"body_excerpt={soup.get_text(' ', strip=True)[:300]!r}",
            f"html_bytes={len(response.content)}"
        )
    return output


def mojeek(query):
    from bs4 import BeautifulSoup
    response = requests.get(
        "https://www.mojeek.com/search",
        params={"q": query}, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    output = []
    for anchor in soup.select("a.ob"):
        box = anchor.find_parent()
        output.append((
            anchor.get_text(" ", strip=True),
            anchor.get("href", ""),
            box.get_text(" ", strip=True)[:500] if box else ""
        ))
    return output


def _external_anchor_results(response, blocked_domains, selectors=()):
    from bs4 import BeautifulSoup
    challenge = provider_challenge_reason(response.text)
    if challenge:
        raise RuntimeError(f"provider_challenge:html_provider:{challenge}")
    soup = BeautifulSoup(response.text, "html.parser")
    output, seen = [], set()
    anchors = []
    for selector in selectors:
        anchors.extend(soup.select(selector))
    if not anchors:
        anchors = soup.find_all("a", href=True)
    for anchor in anchors:
        href = anchor.get("href", "").strip()
        parsed = urlparse(href)
        host = (parsed.hostname or "").lower()
        title = anchor.get_text(" ", strip=True)
        if (parsed.scheme not in ("http", "https") or not host
                or len(title) < 12
                or any(host == d or host.endswith("." + d) for d in blocked_domains)
                or href in seen):
            continue
        seen.add(href)
        parent = anchor.find_parent()
        context = parent.parent if parent and parent.parent else parent
        snippet = context.get_text(" ", strip=True) if context else title
        output.append((title, href, snippet[:500]))
        if len(output) >= 30:
            break
    if not output:
        title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
        print(
            "SEARCH_PROVIDER_PARSE_DIAGNOSTIC:",
            f"http={response.status_code}",
            f"content_type={response.headers.get('Content-Type','')}",
            f"title={title_text[:100]!r}",
            f"selected_anchors={len(anchors)}",
            f"all_anchors={len(soup.find_all('a', href=True))}",
            f"body_excerpt={soup.get_text(' ', strip=True)[:300]!r}",
            f"html_bytes={len(response.content)}"
        )
    return output


def yahoo(query):
    response = requests.get(
        "https://search.yahoo.com/search",
        params={"p": query}, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    return _external_anchor_results(
        response, {"yahoo.com", "yimg.com", "bing.com", "microsoft.com"},
        ("div.dd.algo h3 a", "h3 a")
    )


def startpage(query):
    response = requests.get(
        "https://www.startpage.com/sp/search",
        params={"query": query}, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    return _external_anchor_results(
        response, {"startpage.com"},
        ("a.w-gl__result-title", "a[data-testid='webResult-title']")
    )


def ecosia(query):
    response = requests.get(
        "https://www.ecosia.org/search",
        params={"q": query}, headers=HEADERS, timeout=TIMEOUT
    )
    response.raise_for_status()
    return _external_anchor_results(
        response, {"ecosia.org", "ecosia.de"},
        ("a.result-title", "a[data-test-id='result-title']")
    )


# Mojeek currently returns HTTP 403 from the GitHub-hosted runner.
# Keep it in diagnostics, but do not waste every production query on a blocked endpoint.
ENGINES = {
    "bing": bing,
    "google_news": google_news,
    "duckduckgo": duckduckgo,
    "mojeek": mojeek,
    "yahoo": yahoo,
    "startpage": startpage,
    "ecosia": ecosia,
}
ACTIVE_ENGINES = {
    "bing": bing,
    "google_news": google_news,
    "duckduckgo": duckduckgo,
    "yahoo": yahoo,
    "startpage": startpage,
    "ecosia": ecosia,
}


def record_run(query, engine, received, new, error, elapsed, empty_results=False):
    con = connect()
    try:
        con.execute("""
            INSERT INTO search_runs(query,source,results_count,notes,run_id,run_attempt)
            VALUES(?,?,?,?,?,?)
        """, (
            query, engine, received,
            f"received={received}; new_unique_urls={new}; "
            f"errors={1 if error else 0}; empty_results={1 if empty_results else 0}; "
            f"seconds={elapsed:.1f}; error_detail={error[:300] if error else ''}",
            os.environ.get("GITHUB_RUN_ID", "local"),
            os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        ))
        con.commit()
    finally:
        con.close()


def reclassify_known_non_supplier_results(con):
    """Downgrade legacy publisher/price-aggregator rows without issuing network requests."""
    columns = {row[1] for row in con.execute("PRAGMA table_info(search_results)")}
    required = {
        "id", "title", "snippet", "url", "relevance_score",
        "product_category", "quality_status", "quality_reason", "relevance_reason"
    }
    if not required.issubset(columns):
        return 0
    rows = con.execute("""
        SELECT id,title,snippet,url,relevance_score,product_category,
               quality_status,quality_reason
        FROM search_results
    """).fetchall()
    changed = 0
    for row in rows:
        domain = (urlparse(row[3]).hostname or "").lower()
        is_news = (
            domain == "news.google.com"
            or any(domain == item or domain.endswith("." + item) for item in NEWS_PUBLISHER_DOMAINS)
            or any(domain == item or domain.endswith("." + item) for item in RESEARCH_PUBLISHER_DOMAINS)
        )
        is_price_aggregator = domain == "alanchand.com" or domain.endswith(".alanchand.com")
        is_marketplace = any(
            domain == item or domain.endswith("." + item)
            for item in MARKETPLACE_DOMAINS
        )
        if not (is_news or is_price_aggregator or is_marketplace):
            continue
        quality, reason = classify_result(
            row[1] or "", row[2] or "", row[3] or "",
            int(row[4] or 0), expected_category=row[5] or None
        )
        if quality != row[6] or reason != row[7]:
            con.execute("""
                UPDATE search_results
                SET quality_status=?,quality_reason=?,relevance_reason=?
                WHERE id=?
            """, (quality, reason, reason, row[0]))
            changed += 1
    return changed


QUERIES_PER_PRODUCT_PER_RUN = 53
DAILY_QUERIES_PER_PRODUCT = 53
MAX_DAILY_QUERIES = 53


def daily_query_limit(active_products):
    """Allow broad daily coverage while retaining a hard cap across products."""
    count = len(active_products or ())
    if count <= 0:
        return 0
    return max(count, min(DAILY_QUERIES_PER_PRODUCT * count, MAX_DAILY_QUERIES))


def limit_queries_per_run(queries, active_products):
    """Use one shared hard cap across all active products in the daily run."""
    product_count = len(active_products or ())
    if product_count <= 0:
        return []
    run_limit = min(
        QUERIES_PER_PRODUCT_PER_RUN * product_count,
        MAX_DAILY_QUERIES
    )
    return list(queries or [])[:run_limit]


def apply_daily_query_budget(queries, executed_queries, daily_limit):
    """Apply a shared daily query cap across repeated workflow runs."""
    executed = set(executed_queries or [])
    remaining = max(0, int(daily_limit) - len(executed))
    return [query for query in dict.fromkeys(queries) if query not in executed][:remaining]


def run(queries):
    active_products = load_active_products()
    if not active_products:
        print("جست‌وجو متوقف است: هنوز هیچ کالایی توسط کاربر فعال نشده؛ هیچ درخواست شبکه‌ای ارسال نشد.")
        return
    queries = [
        query for query in queries
        if detect_product_category(query) in active_products
    ]
    if not queries:
        print("جست‌وجو متوقف است: برای کالاهای فعال عبارت جست‌وجوی متناظر تعریف نشده؛ هیچ درخواست شبکه‌ای ارسال نشد.")
        return
    daily_limit = daily_query_limit(active_products)
    con = connect()
    try:
        reclassified = reclassify_known_non_supplier_results(con)
        if reclassified:
            print(f"بازطبقه‌بندی منابع خبری و تجمیع‌گر قیمت: {reclassified} مورد")
            con.commit()
        today = datetime.now(timezone.utc).date().isoformat()
        executed_queries = {
            row[0] for row in con.execute("""
                SELECT DISTINCT query FROM search_runs
                WHERE date(started_at)=? AND COALESCE(query,'') <> ''
            """, (today,))
            if detect_product_category(row[0]) in active_products
        }
    finally:
        con.close()
    remaining_queries = apply_daily_query_budget(
        queries, executed_queries, daily_limit
    )
    if not remaining_queries:
        print(
            f"سقف روزانه جست‌وجو مصرف شده است: {len(executed_queries)} "
            f"عبارت از {daily_limit}؛ هیچ درخواست جدیدی ارسال نشد."
        )
        return
    queries = limit_queries_per_run(remaining_queries, active_products)
    print(
        f"این نوبت: {len(queries)} عبارت؛ "
        f"بودجه روزانه: {daily_limit}؛ "
        f"مصرف‌شده پیش از این نوبت: {len(executed_queries)}"
    )
    connect().close()
    disabled = {}
    for query in queries:
        for name, function in ACTIVE_ENGINES.items():
            started = time.time()
            received = new = 0
            error = ""
            empty_results = False
            if name in disabled:
                error = f"skipped_after_provider_block: {disabled[name]}"
            else:
                try:
                    results = function(query)
                    received = len(results)
                    empty_results = not bool(results)
                    for title, url, snippet in results:
                        if save(query, title, url, snippet, name):
                            new += 1
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    status_code = getattr(getattr(exc, "response", None), "status_code", None)
                    if status_code in (403, 429):
                        disabled[name] = f"HTTP {status_code}"
                    elif status_code is not None and status_code >= 500:
                        disabled[name] = f"temporary_http_{status_code}"
                    elif "provider_challenge:" in error:
                        disabled[name] = "anti_bot_challenge"
            elapsed = time.time() - started
            record_run(query, name, received, new, error, elapsed, empty_results)
            print(
                f"{name}: received={received}, new={new}, "
                f"errors={1 if error else 0}, empty_results={1 if empty_results else 0}, "
                f"seconds={elapsed:.1f}"
            )
            if error:
                print("  ERROR:", error[:250])
            if name not in disabled:
                time.sleep(2)
    if disabled:
        print("Providers paused for this run:", disabled)


if __name__ == "__main__":
    active_products = load_active_products()
    if not active_products:
        print("FOOD RADAR در حالت آماده‌باش است؛ فهرست کالاهای فعال خالی است.")
        print("هیچ موتور جست‌وجو یا منبع اینترنتی فراخوانی نشد.")
        raise SystemExit(0)

    query_source = QUERY_FILE
    if not query_source.exists():
        query_source = BASE / "data" / "queries.example.txt"
    if not query_source.exists():
        raise SystemExit(
            "فایل عبارت‌ها پیدا نشد؛ data/queries.txt یا data/queries.example.txt لازم است."
        )
    raw_queries = [
        line.strip()
        for line in query_source.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    queries = [q for q in raw_queries if is_domestic_scope_query(q) and detect_product_category(q) in active_products]
    print("کالاهای فعال:", ", ".join(sorted(active_products)))
    print("دامنه جغرافیایی با شواهد محل فروشنده/موجودی پس از بازیابی ارزیابی می‌شود؛ واژه‌های واردات/صادرات فیلتر حذف نیستند.")
    if not queries:
        raise SystemExit("فایل queries.txt خالی است؛ عبارتی برای جست‌وجو وجود ندارد.")
    # Broad discovery budget: 24 distinct queries per active product/day,
    # shared across scheduled/manual workflow runs; hard cap remains 53.
    daily_limit = daily_query_limit(active_products)
    selected_queries = select_daily_queries(queries, daily_limit=daily_limit)
    print(
        f"FOOD RADAR | queries_total={len(queries)} | "
        f"queries_today={len(selected_queries)} | "
        f"max_provider_calls={len(selected_queries) * len(ACTIVE_ENGINES)}"
    )
    print("Database:", DB)
    run(selected_queries)

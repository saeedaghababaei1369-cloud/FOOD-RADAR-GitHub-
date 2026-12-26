"""Semantic extraction of Iranian wholesale, packaging and logistics clues.

This module is deliberately modality-agnostic: OCR text, captions, page text and
human/ASR transcripts all enter the same extractor, while provenance stays attached.
It extracts claims, never treats a keyword as proof of seller identity or quantity.
"""
import re
import unicodedata

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
CHAR_MAP = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه", "أ": "ا", "إ": "ا", "ؤ": "و"})
SPACE_RE = re.compile(r"\s+")

# Concept -> expressions used in Iranian listings, speech and trade documents.
VOCABULARY = {
    "wholesale_intent": ("عمده", "فروش عمده", "قیمت همکاری", "همکار", "بنکداری", "بنکدار", "wholesale", "wholesaler", "bulk"),
    "tonnage": ("تناژ", "تناژی", "تناژ بالا", "تن", "تنی", "تن در", "هر تن", "متریک تن", "metric ton", "tonne", "ton"),
    "truckload": ("تریلی", "تریلری", "کامیون", "کامیونی", "بار تریلی", "کف تریلی", "خاور", "نیسان", "کامیونت", "بار کامل", "truckload", "full truck"),
    "carton": ("کارتن", "کارتنی", "کارتون", "کارتونی", "carton", "case"),
    "box": ("باکس", "باکسی", "جعبه", "جعبه ای", "box", "boxes"),
    "pallet": ("پالت", "پالتی", "پالت بندی", "pallet", "palletized"),
    "sack_bag": ("گونی", "گونی ای", "کیسه", "کیسه ای", "کیسه‌ای", "bag", "sack"),
    "shrink_wrap": ("شیرینگ", "شرینک", "سلفون", "وکیوم", "shrink wrap", "shrink-wrapped"),
    "packaging_count": ("عدد در کارتن", "تعداد در کارتن", "تایی", "عددی", "بسته", "پک", "pack", "package"),
    "warehouse_stock": ("موجودی انبار", "انبار", "دپو", "آماده بارگیری", "موجود", "warehouse stock", "stock"),
    "loading_delivery": ("بارگیری", "تخلیه", "ارسال بار", "تحویل", "ارسال فوری", "بارنامه", "loading", "unloading", "delivery"),
    "factory_direct": ("درب کارخانه", "زیر قیمت کارخانه", "مستقیم کارخانه", "کارخانه", "بدون واسطه", "factory direct", "mill direct"),
    "distribution": ("پخش", "پخش کننده", "پخش‌کننده", "توزیع", "توزیع کننده", "توزیع‌کننده", "pakhsh", "pakhshi", "tozi", "distributor"),
    "trade_company": ("بازرگانی", "شرکت بازرگانی", "تجارت", "تجاری", "bazargani", "bazargan", "tejarat"),
    "price_on_request": ("قیمت توافقی", "تماس بگیرید", "جهت استعلام", "استعلام قیمت", "قیمت روز", "call for price", "price on request", "rfq"),
}

def normalize_text(value):
    value = unicodedata.normalize("NFKC", str(value or "")).translate(CHAR_MAP).translate(DIGITS).lower()
    value = value.replace("\u200c", " ").replace("\u200f", " ").replace("\u0640", "")
    return SPACE_RE.sub(" ", value).strip()

def extract_semantic_trade_evidence(text, modality="text", source_ref=None,
                                    timestamp_start=None, timestamp_end=None,
                                    extractor=None, extractor_confidence=None):
    """Return exact matched spans plus concept labels and source provenance."""
    raw = str(text or "")
    normalized = normalize_text(raw)
    evidence = []
    for concept, terms in VOCABULARY.items():
        for term in terms:
            needle = normalize_text(term)
            if not needle:
                continue
            if needle.isascii() and any(ch.isalnum() for ch in needle):
                pattern = re.compile(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", re.I)
            else:
                pattern = re.compile(re.escape(needle), re.I)
            for match in pattern.finditer(normalized):
                # The normalized offsets are not guaranteed to align after Unicode folding;
                # preserve the matched normalized span as evidence, never fabricate offsets.
                evidence.append({
                    "concept": concept,
                    "matched_term": match.group(0),
                    "normalized_span": [match.start(), match.end()],
                    "modality": modality,
                    "source_ref": source_ref,
                    "timestamp_start": timestamp_start,
                    "timestamp_end": timestamp_end,
                    "extractor": extractor,
                    "extractor_confidence": extractor_confidence,
                    "claim_only": True,
                })
    # Deduplicate repeated matches while preserving independent concepts and provenance.
    unique, seen = [], set()
    for item in evidence:
        key = (item["concept"], item["matched_term"], item["normalized_span"], item["modality"], item["source_ref"], item["timestamp_start"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return {
        "normalized_text": normalized,
        "concepts": sorted({item["concept"] for item in unique}),
        "evidence": unique,
        "evidence_count": len(unique),
        "interpretation_status": "claims_extracted_not_verified" if unique else "no_semantic_trade_clue_found",
    }

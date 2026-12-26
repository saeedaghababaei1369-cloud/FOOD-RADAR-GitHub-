"""Conservative extraction of explicit public food-price evidence.

Persian compound thousands (for example, ۶۷ هزار و ۶۹۰ تومان) are parsed
as a single amount. Suspicious low toman/kg values are retained as evidence
but explicitly withheld from trusted price history.
"""
import re

DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
NUMBER = r"(?:\d{1,3}(?:[,٬. ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
# A Persian "thousand" expression is one amount, not two unrelated numbers.
AMOUNT = rf"(?:{NUMBER})(?:\s*هزار(?:\s*و\s*{NUMBER})?)?"
CURRENCY = {
    "$": "USD", "US$": "USD", "USD": "USD",
    "€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP",
    "R$": "BRL", "BRL": "BRL", "CNY": "CNY", "RMB": "CNY",
    "INR": "INR", "AED": "AED", "SAR": "SAR", "TRY": "TRY",
    "RUB": "RUB",
    "تومان": "IRR_TOMAN", "تومن": "IRR_TOMAN",
    "ریال": "IRR", "دلار": "USD",
}
UNIT_PATTERNS = [
    (r"(?:\b50\s*kg\s*(?:bag|bags|sack)\b|(?:کیسه|گونی)\s*50\s*کیلویی)", "50kg_bag"),
    (r"(?:\b25\s*kg\s*(?:bag|bags|sack)\b|(?:کیسه|گونی)\s*25\s*کیلویی)", "25kg_bag"),
    (r"(?:/\s*mt\b|\bper\s+metric\s+ton\b|\bmetric\s+ton(?:ne)?\b|\bpor\s+tonelada\b|هر\s*تن|/\s*ton\b)", "metric_ton"),
    (r"(?:/\s*kg\b|\bper\s+kg\b|\bper\s+kilogram\b|\bpor\s+kg\b|\bpor\s+quilo\b|هر\s*کیلو(?:گرم)?|قیمت\s*(?:هر\s*)?کیلو(?:گرم)?|/\s*کیلو(?:گرم)?)", "kg"),
    (r"(?:\bper\s+liter\b|\bpor\s+litro\b|/\s*l\b|هر\s*لیتر)", "liter"),
]

PRODUCT_CONTAINER = r"(?:کیسه|گونی|بسته|کارتن|گالن|سطل|bag|bags|sack|pack|carton|drum)"
PRODUCT_WEIGHT = r"(\d{1,4})\s*(?:کیلویی|کیلو(?:گرم)?|kg)"
EXCLUDED_PRODUCT_CONTEXTS = (
    "شکر رژیمی", "قند رژیمی", "بدون شکر", "بدون قند",
    "شیرین کننده", "شیرین‌کننده", "استویا", "sugar-free",
    "sugar free", "stevia", "sweetener"
)



def _plain_number(raw):
    value = raw.replace(" ", "").replace("٬", "")
    if "," in value and "." in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif "," in value:
        tail = value.rsplit(",", 1)[1]
        value = value.replace(",", ".") if len(tail) in (1, 2) else value.replace(",", "")
    elif "." in value:
        tail = value.rsplit(".", 1)[1]
        if len(tail) == 3:
            value = value.replace(".", "")
    try:
        return float(value)
    except ValueError:
        return None


def _amount(raw):
    """Parse ordinary numbers and Persian 'N thousand [and M]' amounts."""
    compound = re.fullmatch(r"\s*(.+?)\s*هزار(?:\s*و\s*(.+?))?\s*", raw)
    if compound:
        major = _plain_number(compound.group(1))
        minor = _plain_number(compound.group(2)) if compound.group(2) else 0
        if major is None or minor is None:
            return None
        return major * 1000 + minor
    return _plain_number(raw)


def normalize_price_evidence(raw_text, product_terms=None):
    """Return explicit price observations with product-local and unit-local context."""
    text = (raw_text or "").translate(DIGIT_MAP)
    results = []
    currency_tokens = sorted(CURRENCY, key=len, reverse=True)
    prefix_currency_tokens = [
        token for token in currency_tokens
        if CURRENCY[token] not in ("IRR_TOMAN", "IRR")
    ]
    prefix_currency_re = "|".join(re.escape(x) for x in prefix_currency_tokens)
    suffix_currency_re = "|".join(re.escape(x) for x in currency_tokens)
    patterns = [
        re.compile(rf"(?P<currency>{prefix_currency_re})\s*(?P<amount>{AMOUNT})", re.I),
        re.compile(rf"(?P<amount>{AMOUNT})\s*(?P<currency>{suffix_currency_re})", re.I),
    ]
    matches = sorted(
        (match for pattern in patterns for match in pattern.finditer(text)),
        key=lambda match: match.start()
    )
    previous_end = 0
    for match in matches:
        prior_end = previous_end
        gap = text[prior_end:match.start()] if prior_end else ""
        range_continuation = bool(
            prior_end and len(gap) <= 30
            and re.search(r"(?:\bto\b|\bthrough\b|تا|الی|به)", gap, re.I)
        )
        amount = _amount(match.group("amount"))
        token = match.group("currency")
        currency = CURRENCY.get(token, CURRENCY.get(token.upper()))
        if amount is None or amount <= 0 or not currency:
            continue
        start, end = match.span()
        # Associate this amount only with the product text after the prior price.
        context_start = max(0, start - 160) if range_continuation or not prior_end else max(prior_end, start - 160)
        context_end = min(len(text), end + 55)
        context = text[context_start:context_end]
        unit_start = (
            max(0, start - 140) if range_continuation
            else max(prior_end, start - 55)
        )
        unit_context = text[unit_start:min(len(text), end + 55)].strip()
        previous_end = max(previous_end, end)

        folded_context = context.casefold()
        excluded_product_context = any(
            term.casefold() in folded_context for term in EXCLUDED_PRODUCT_CONTEXTS
        )
        matched_product_term = None
        product_context_mismatch = False
        if product_terms:
            for term in product_terms:
                original_term = (term or "").strip()
                normalized_term = original_term.casefold()
                if not normalized_term:
                    continue
                if re.search(r"[a-z]", normalized_term):
                    matched = bool(re.search(
                        rf"(?<![a-z0-9]){re.escape(normalized_term)}(?![a-z0-9])",
                        folded_context, re.I
                    ))
                else:
                    matched = normalized_term in folded_context
                if matched and (
                    matched_product_term is None
                    or len(original_term) > len(matched_product_term)
                ):
                    matched_product_term = original_term
            product_context_mismatch = matched_product_term is None

        unit_candidates = []
        for unit_pattern, unit_name in UNIT_PATTERNS:
            for unit_match in re.finditer(unit_pattern, unit_context, re.I):
                absolute_start = unit_start + unit_match.start()
                absolute_end = unit_start + unit_match.end()
                if absolute_end <= start:
                    distance = start - absolute_end
                elif absolute_start >= end:
                    distance = absolute_start - end
                else:
                    distance = 0
                unit_candidates.append((distance, unit_name))
        unit = min(unit_candidates, default=(None, None), key=lambda item: item[0])[1]

        packaging = None
        pack_pattern = (
            rf"(?:{PRODUCT_CONTAINER}\s*{PRODUCT_WEIGHT}|"
            rf"{PRODUCT_WEIGHT}\s*{PRODUCT_CONTAINER})"
        )
        pack_matches = list(re.finditer(pack_pattern, unit_context, re.I))
        pack = min(
            pack_matches,
            key=lambda item: (
                0 if unit_start + item.start() <= end and unit_start + item.end() >= start
                else min(abs(unit_start + item.start() - end), abs(start - (unit_start + item.end())))
            ),
            default=None
        )
        if pack:
            weight = next((group for group in pack.groups() if group and group.isdigit()), None)
            if weight:
                packaging = f"{weight}kg"
                container = pack.group(0).lower()
                if unit is None:
                    if int(weight) == 50 and re.search(r"کیسه|گونی|bag|sack", container, re.I):
                        unit = "50kg_bag"
                    elif int(weight) == 25 and re.search(r"کیسه|گونی|bag|sack", container, re.I):
                        unit = "25kg_bag"
                    else:
                        unit = f"{weight}kg_pack"

        review_reasons = []
        if currency == "IRR_TOMAN" and unit == "kg" and amount <= 1000:
            review_reasons.append("implausibly_low_toman_per_kg")
        if excluded_product_context:
            review_reasons.append("product_context_excluded_from_active_category")
        if product_context_mismatch:
            review_reasons.append("price_product_context_not_matched")

        # Keep adjacent-product prices as evidence, but do not silently treat
        # rock-candy prices as commodity sugar prices.
        adjacent_product_terms = ("نبات", "rock candy")
        if any(term in folded_context for term in adjacent_product_terms):
            review_reasons.append("adjacent_product_context_requires_review")

        # Comparative/news statements are useful market evidence, but are not
        # necessarily a seller's current offer. Retain them outside trusted history.
        comparative_terms = (
            "افزایش یافت", "افزایش داشته", "کاهش یافت", "کاهش داشته",
            "اختلاف قیمت", "تفاوت قیمت", "نسبت به", "در مقایسه با",
            "افزایش قیمت", "کاهش قیمت", "price difference", "increased from",
            "decreased from", "compared with", "compared to", "price rose",
            "price fell", "up from", "down from"
        )
        if any(term in folded_context for term in comparative_terms):
            review_reasons.append("comparative_or_historical_price_context")
        if unit is None:
            review_reasons.append("missing_explicit_unit_or_packaging")
        confidence = 0.92 if unit else 0.55
        item = {
            "amount": amount,
            "currency": currency,
            "unit": unit,
            "packaging": packaging,
            "raw_evidence": context.strip(),
            "confidence": confidence,
            "review_required": bool(review_reasons),
            "review_reasons": review_reasons,
            "product_label": matched_product_term,
            "product_match_status": (
                "excluded_context" if excluded_product_context
                else "matched" if matched_product_term
                else "unmatched" if product_terms else "not_requested"
            ),
        }
        if item not in results:
            results.append(item)
    return results[:50]


def normalize_commercial_price(text, currency="تومان"):
    """Normalize explicit package prices; never infer missing package weights."""
    raw = (text or "").translate(DIGIT_MAP).replace("×", "x")
    result = {
        "source_text": text or "", "currency": currency, "total_price": None,
        "sale_unit": None, "package_count": None,
        "net_weight_per_package_kg": None, "total_net_weight_kg": None,
        "price_per_kg": None, "normalization_status": "ambiguous",
        "confidence": 0.0, "evidence": []
    }

    def number(value):
        return _plain_number(value.replace("،", ",").strip())

    price_patterns = (
        r"(?:قیمت|مبلغ|جمع\s*کل)\s*[:：]?\s*([0-9][0-9,٬.]{2,})",
        r"([0-9][0-9,٬.]{3,})\s*(?:تومان|تومن|ریال)\b"
    )
    for pattern in price_patterns:
        match = re.search(pattern, raw, re.I)
        if match:
            amount = number(match.group(1))
            if amount is not None:
                result["total_price"] = amount
                result["evidence"].append("explicit_price:" + match.group(0))
                break

    for pattern, unit in (
        (r"پالت|pallet", "pallet"), (r"باکس|جعبه|box", "box"),
        (r"کارتن|carton", "carton"), (r"گونی|sack", "sack"),
        (r"کیسه|bag", "bag"), (r"\bتن\b|\bton(?:ne)?\b", "ton"),
        (r"بسته|pack|package", "pack")
    ):
        if re.search(pattern, raw, re.I):
            result["sale_unit"] = unit
            break

    count = re.search(
        r"([0-9]+)\s*(?:عدد|بسته|پاکت|کیسه|گونی|کارتن|باکس|جعبه|پالت|قوطی|بطری|"
        r"bags?|sacks?|packs?|cartons?|boxes?|pallets?|drums?)",
        raw, re.I
    )
    if count:
        result["package_count"] = int(count.group(1))
        result["evidence"].append("explicit_package_count:" + count.group(0))

    weight = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(کیلوگرمی|کیلویی|کیلو|kg|گرمی|گرم|g)(?![a-z])",
        raw, re.I
    )
    if weight:
        amount = float(weight.group(1))
        unit = weight.group(2).lower()
        result["net_weight_per_package_kg"] = (
            amount / 1000 if unit in ("گرمی", "گرم", "g") else amount
        )
        result["evidence"].append("explicit_net_weight:" + weight.group(0))

    # A singular, explicitly named sale unit (e.g. "گونی ۵۰ کیلویی")
    # represents one package; do not generalize this to an unspecified sack/bag.
    if (result["package_count"] is None and weight
            and re.search(r"(?:گونی|کیسه|sack|bag)\s*"
                          r"[0-9]+(?:\.[0-9]+)?\s*"
                          r"(?:کیلویی|کیلوگرمی|کیلو|kg)\b", raw, re.I)
            and not re.search(r"برای\s*(?:گونی|کیسه|sack|bag)", raw, re.I)):
        result["package_count"] = 1
        result["evidence"].append("explicit_single_sale_unit")

    lot_weight = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:تن|metric\s*tons?)\b",
        raw, re.I
    )
    if (lot_weight and result["net_weight_per_package_kg"] is None
            and result["package_count"] is None):
        result["total_net_weight_kg"] = float(lot_weight.group(1)) * 1000
        result["evidence"].append("explicit_lot_weight:" + lot_weight.group(0))
    elif lot_weight and result["package_count"] is not None:
        result["evidence"].append("lot_weight_with_package_count_ambiguous:" + lot_weight.group(0))

    if (result["net_weight_per_package_kg"] is not None
            and result["package_count"] is not None):
        result["total_net_weight_kg"] = (
            result["net_weight_per_package_kg"] * result["package_count"]
        )

    if result["total_net_weight_kg"] and result["total_price"] is not None:
        result["price_per_kg"] = round(
            result["total_price"] / result["total_net_weight_kg"], 2
        )
        result["normalization_status"] = "normalized"
        result["confidence"] = 0.98 if result["package_count"] is not None else 0.93
        result["evidence"].append("calculated_price_per_kg")
    elif result["total_price"] is not None:
        result["normalization_status"] = "price_found_weight_ambiguous"
        result["confidence"] = 0.55
    elif result["total_net_weight_kg"] is not None:
        result["normalization_status"] = "weight_found_price_missing"
        result["confidence"] = 0.65
    return result
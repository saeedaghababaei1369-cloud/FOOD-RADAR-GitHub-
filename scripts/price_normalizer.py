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
PRODUCT_WEIGHT = r"(\d{1,4})\s*(?:کیلو(?:گرم)?|kg)"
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
        if any(term.casefold() in folded_context for term in EXCLUDED_PRODUCT_CONTEXTS):
            continue
        if product_terms:
            matched_product = False
            for term in product_terms:
                term = (term or "").casefold().strip()
                if not term:
                    continue
                if re.search(r"[a-z]", term):
                    matched_product = bool(re.search(
                        rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])",
                        folded_context, re.I
                    ))
                else:
                    matched_product = term in folded_context
                if matched_product:
                    break
            if not matched_product:
                continue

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
        }
        if item not in results:
            results.append(item)
    return results[:50]

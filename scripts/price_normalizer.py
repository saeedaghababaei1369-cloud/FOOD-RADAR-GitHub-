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
    (r"(?:/\s*mt\b|\bper\s+metric\s+ton\b|\bmetric\s+ton(?:ne)?\b|\bpor\s+tonelada\b|هر\s*تن|/\s*ton\b)", "metric_ton"),
    (r"(?:/\s*kg\b|\bper\s+kg\b|\bper\s+kilogram\b|\bpor\s+kg\b|\bpor\s+quilo\b|هر\s*کیلو(?:گرم)?|کیلو(?:گرم)?|کیلویی|/\s*کیلو(?:گرم)?)", "kg"),
    (r"(?:\b50\s*kg\s*(?:bag|bags|sack)\b|کیسه\s*50\s*کیلویی)", "50kg_bag"),
    (r"(?:\b25\s*kg\s*(?:bag|bags|sack)\b|کیسه\s*25\s*کیلویی)", "25kg_bag"),
    (r"(?:\bper\s+liter\b|\bpor\s+litro\b|/\s*l\b|هر\s*لیتر)", "liter"),
]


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


def normalize_price_evidence(raw_text):
    """Return explicit price observations; preserve source wording and uncertainty."""
    text = (raw_text or "").translate(DIGIT_MAP)
    results = []
    currency_tokens = sorted(CURRENCY, key=len, reverse=True)
    currency_re = "|".join(re.escape(x) for x in currency_tokens)
    patterns = [
        re.compile(rf"(?P<currency>{currency_re})\s*(?P<amount>{AMOUNT})", re.I),
        re.compile(rf"(?P<amount>{AMOUNT})\s*(?P<currency>{currency_re})", re.I),
    ]
    for pattern in patterns:
        for match in pattern.finditer(text):
            amount = _amount(match.group("amount"))
            token = match.group("currency")
            currency = CURRENCY.get(token, CURRENCY.get(token.upper()))
            if amount is None or amount <= 0 or not currency:
                continue
            start, end = match.span()
            evidence = text[max(0, start - 45):min(len(text), end + 65)].strip()
            unit_candidates = []
            for unit_pattern, unit_name in UNIT_PATTERNS:
                for unit_match in re.finditer(unit_pattern, evidence, re.I):
                    absolute_start = max(0, start - 45) + unit_match.start()
                    absolute_end = max(0, start - 45) + unit_match.end()
                    distance = 0 if absolute_start <= end and absolute_end >= start else min(
                        abs(absolute_start - end), abs(start - absolute_end)
                    )
                    unit_candidates.append((distance, unit_name))
            unit = min(unit_candidates, default=(None, None), key=lambda item: item[0])[1]
            packaging = None
            pack = re.search(
                r"\b(\d{1,4})\s*(kg|公斤)\s*(?:bag|bags|sack)?\b|کیسه\s*(\d{1,4})\s*کیلویی",
                evidence, re.I
            )
            if pack:
                packaging = f"{pack.group(1) or pack.group(3)}kg"
            review_reasons = []
            if currency == "IRR_TOMAN" and unit == "kg" and amount <= 1000:
                review_reasons.append("implausibly_low_toman_per_kg")
            if unit is None and packaging is None:
                review_reasons.append("missing_explicit_unit_or_packaging")
            confidence = 0.92 if unit or packaging else 0.55
            item = {
                "amount": amount,
                "currency": currency,
                "unit": unit,
                "packaging": packaging,
                "raw_evidence": evidence,
                "confidence": confidence,
                "review_required": bool(review_reasons),
                "review_reasons": review_reasons,
            }
            if item not in results:
                results.append(item)
    return results[:50]

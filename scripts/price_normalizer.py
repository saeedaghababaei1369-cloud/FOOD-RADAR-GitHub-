            "confidence": confidence,
            "review_required": bool(review_reasons),
            "review_reasons": review_reasons,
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

    if result["net_weight_per_package_kg"] is not None:
        if result["package_count"] is not None:
            result["total_net_weight_kg"] = (
                result["net_weight_per_package_kg"] * result["package_count"]
            )
        elif result["sale_unit"] in ("sack", "bag"):
            result["total_net_weight_kg"] = result["net_weight_per_package_kg"]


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
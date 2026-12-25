"""Explicit user-controlled product activation gate for all network collection."""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
CONFIG_PATH = BASE / "data" / "active_products.json"


def load_active_products(path=None):
    """Return enabled product IDs; an absent, empty or disabled config fails closed."""
    config_path = Path(path) if path is not None else CONFIG_PATH
    if not config_path.exists():
        return set()
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid product activation config: {exc}") from exc
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return set()
    products = config.get("active_products", [])
    if not isinstance(products, list):
        raise ValueError("active_products must be a JSON array")
    if not products:
        return set()
    try:
        from scripts.market_taxonomy import PRODUCT_CATEGORIES
    except ModuleNotFoundError:
        from market_taxonomy import PRODUCT_CATEGORIES
    unknown = sorted({str(item) for item in products if item not in PRODUCT_CATEGORIES})
    if unknown:
        raise ValueError("Unknown product IDs: " + ", ".join(unknown))
    return set(products)

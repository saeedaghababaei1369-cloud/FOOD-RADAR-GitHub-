from search_engine_v2 import ENGINES

QUERY = "sugar wholesale supplier Iran"


def main():
    try:
        from scripts.product_config import load_active_products
    except ModuleNotFoundError:
        from product_config import load_active_products
    if "sugar" not in load_active_products():
        print("آزمون زنده provider فقط با فعال‌سازی صریح کالای شکر مجاز است؛ بدون درخواست اینترنتی متوقف شد.")
        return
    print("FOOD RADAR provider smoke test")
    print("Query:", QUERY)
    for name, search in ENGINES.items():
        try:
            results = search(QUERY)
            print(f"{name}: HTTP_OK parsed_results={len(results)}")
            for title, url, _ in results[:2]:
                print("  -", title[:120], "|", url[:180])
        except Exception as exc:
            print(f"{name}: FAILED {type(exc).__name__}: {str(exc)[:240]}")


if __name__ == "__main__":
    main()

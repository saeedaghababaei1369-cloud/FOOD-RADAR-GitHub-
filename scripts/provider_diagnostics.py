from scripts.search_engine_v2 import ENGINES

QUERY = "sugar wholesale supplier Iran"


def main():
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

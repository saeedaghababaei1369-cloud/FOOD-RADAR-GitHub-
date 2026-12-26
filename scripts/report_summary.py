import json
import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DB = BASE / "data" / "radar.db"
OUT = BASE / "data" / "run_summary.json"

try:
    from scripts.product_config import load_active_products
except ModuleNotFoundError:
    from product_config import load_active_products


def main():
    active_products = load_active_products()
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    total = con.execute("SELECT COUNT(*) FROM search_results").fetchone()[0]
    run_total = con.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0]
    source_total = con.execute("SELECT COUNT(*) FROM result_sources").fetchone()[0]
    current_run_id = os.environ.get("GITHUB_RUN_ID", "local")
    current_run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    run_columns = {row[1] for row in con.execute("PRAGMA table_info(search_runs)")}
    has_run_identity = {"run_id", "run_attempt"}.issubset(run_columns)
    engines = defaultdict(lambda: {
        "runs": 0, "received": 0, "new_urls": 0, "errors": 0,
        "empty_results": 0
    })
    if has_run_identity:
        run_rows = con.execute("""
            SELECT source, results_count, notes
            FROM search_runs WHERE run_id=? AND run_attempt=?
            ORDER BY id DESC
        """, (current_run_id, current_run_attempt))
    else:
        run_rows = con.execute("""
            SELECT source, results_count, notes
            FROM search_runs ORDER BY id DESC LIMIT 18
        """)
    for row in run_rows:
        name = row["source"] or "unknown"
        item = engines[name]
        item["runs"] += 1
        item["received"] += row["results_count"] or 0
        notes = row["notes"] or ""
        for key in ("new_unique_urls", "errors", "empty_results"):
            match = re.search(rf"(?:^|; )?{key}=(\d+)", notes)
            if match:
                target = "new_urls" if key == "new_unique_urls" else key
                item[target] += int(match.group(1))
    search_result_columns = {
        row[1] for row in con.execute("PRAGMA table_info(search_results)")
    }
    if "quality_status" in search_result_columns:
        quality_counts = {
            row["quality_status"] or "unreviewed": row["count"]
            for row in con.execute("""
                SELECT quality_status, COUNT(*) AS count
                FROM search_results GROUP BY quality_status
            """)
        }
    else:
        quality_counts = {}
    if active_products and {
        "quality_status", "product_category"
    }.issubset(search_result_columns):
        placeholders = ",".join("?" for _ in active_products)
        top = [
            dict(row) for row in con.execute(f"""
                SELECT title,url,domain,relevance_score,relevance_reason,
                       quality_status,product_category,quality_reason,found_at
                FROM search_results
                WHERE quality_status IN ('high_potential','review')
                  AND product_category IN ({placeholders})
                ORDER BY CASE quality_status WHEN 'high_potential' THEN 0 ELSE 1 END,
                         relevance_score DESC, found_at DESC
                LIMIT 30
            """, tuple(active_products))
        ]
    else:
        top = []
    page_stats = {}
    page_columns = set()
    if con.execute("""
        SELECT 1 FROM sqlite_master WHERE type='table' AND name='page_fetches'
    """).fetchone():
        page_columns = {row[1] for row in con.execute("PRAGMA table_info(page_fetches)")}
        for row in con.execute("""
            SELECT status, COUNT(*) AS count
            FROM page_fetches GROUP BY status ORDER BY count DESC
        """):
            page_stats[row["status"]] = row["count"]
    extracted_suppliers = []
    if con.execute("""
        SELECT 1 FROM sqlite_master WHERE type='table' AND name='page_fetches'
    """).fetchone():
        if {"run_id", "run_attempt"}.issubset(page_columns):
            extracted_suppliers = [
                dict(row) for row in con.execute("""
                    SELECT url,domain,title,seller,products,structured_offers,normalized_prices,
                           commercial_terms,visual_evidence,commercial_signals,status,fetched_at
                    FROM page_fetches
                    WHERE run_id=? AND run_attempt=?
                      AND (
                        COALESCE(seller,'') <> ''
                        OR COALESCE(products,'') NOT IN ('','[]')
                        OR COALESCE(structured_offers,'') NOT IN ('','[]')
                        OR COALESCE(normalized_prices,'') NOT IN ('','[]')
                        OR COALESCE(commercial_terms,'') NOT IN ('','{}')
                        OR COALESCE(visual_evidence,'') NOT IN ('','[]')
                        OR COALESCE(commercial_signals,'') NOT IN ('','{}')
                      )
                    ORDER BY fetched_at DESC LIMIT 30
                """, (current_run_id, current_run_attempt))
            ]
        else:
            extracted_suppliers = [
                dict(row) for row in con.execute("""
                    SELECT url,domain,title,seller,products,structured_offers,normalized_prices,
                           commercial_terms,visual_evidence,commercial_signals,status,fetched_at
                    FROM page_fetches
                    WHERE COALESCE(seller,'') <> ''
                       OR COALESCE(products,'') NOT IN ('','[]')
                       OR COALESCE(structured_offers,'') NOT IN ('','[]')
                       OR COALESCE(normalized_prices,'') NOT IN ('','[]')
                       OR COALESCE(commercial_terms,'') NOT IN ('','{}')
                       OR COALESCE(visual_evidence,'') NOT IN ('','[]')
                       OR COALESCE(commercial_signals,'') NOT IN ('','{}')
                    ORDER BY fetched_at DESC LIMIT 30
                """)
            ]
    # Publisher and research pages are evidence sources, never supplier records.
    supplier_pages_only = []
    for item in extracted_suppliers:
        try:
            item_signals = json.loads(item.get("commercial_signals") or "{}")
        except (TypeError, json.JSONDecodeError):
            item_signals = {}
        if not item_signals.get("publisher_is_not_supplier", False) and not item_signals.get("source_is_not_supplier", False):
            supplier_pages_only.append(item)
    extracted_suppliers = supplier_pages_only
    factory_quote_candidates = []
    for item in extracted_suppliers:
        try:
            signals = json.loads(item.get("commercial_signals") or "{}")
        except (TypeError, json.JSONDecodeError):
            signals = {}
        if signals.get("factory_lead_without_public_price") or signals.get("quote_required"):
            factory_quote_candidates.append({
                "url": item.get("url"),
                "domain": item.get("domain"),
                "title": item.get("title"),
                "seller": item.get("seller"),
                "products": item.get("products"),
                "supplier_roles": signals.get("supplier_roles", []),
                "primary_supply_chain_candidate": signals.get("primary_supply_chain_candidate", False),
                "iran_local_presence": signals.get("iran_local_presence", False),
                "iran_local_presence_evidence": signals.get("iran_local_presence_evidence", []),
                "manufacturer_or_factory_claim": signals.get("manufacturer_or_factory_claim", False),
                "contact_emails": signals.get("contact_emails", []),
                "contact_phones": signals.get("contact_phones", []),
                "rfq_or_sales_links": signals.get("rfq_or_sales_links", []),
                "capacity_claims": signals.get("capacity_claims", []),
                "price_missing": signals.get("price_missing", True),
                "quote_required": signals.get("quote_required", False),
                "fetched_at": item.get("fetched_at"),
            })
    if "product_category" in search_result_columns:
        product_category_counts = {
            row["product_category"] or "unclassified": row["count"]
            for row in con.execute("""
                SELECT product_category, COUNT(*) AS count
                FROM search_results GROUP BY product_category
            """)
        }
    else:
        product_category_counts = {}
    normalized_price_pages = 0
    if con.execute("""
        SELECT 1 FROM sqlite_master WHERE type='table' AND name='page_fetches'
    """).fetchone():
        columns = {row[1] for row in con.execute("PRAGMA table_info(page_fetches)")}
        if "normalized_prices" in columns:
            normalized_price_pages = con.execute("""
                SELECT COUNT(*) FROM page_fetches
                WHERE COALESCE(normalized_prices,'') NOT IN ('','[]')
            """).fetchone()[0]
    price_evidence_total = 0
    price_evidence_review_required_total = 0
    price_evidence_trusted_total = 0
    price_history_total = 0
    for table, target in (("price_evidence", "evidence"), ("price_history", "history")):
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)
        ).fetchone()
        if exists:
            count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if target == "evidence":
                price_evidence_total = count
                evidence_columns = {row[1] for row in con.execute("PRAGMA table_info(price_evidence)")}
                if "review_required" in evidence_columns:
                    price_evidence_review_required_total = con.execute(
                        "SELECT COUNT(*) FROM price_evidence WHERE COALESCE(review_required,0)=1"
                    ).fetchone()[0]
                price_evidence_trusted_total = max(
                    0, price_evidence_total - price_evidence_review_required_total
                )
            else:
                price_history_total = count
    latest_price_observations = []
    latest_price_evidence = []
    price_history_quality_counts = {}
    if price_history_total:
        history_columns = {row[1] for row in con.execute("PRAGMA table_info(price_history)")}
        if "quality_status" in history_columns:
            price_history_quality_counts = {
                row["quality_status"] or "unreviewed": row["count"]
                for row in con.execute("""
                    SELECT quality_status,COUNT(*) AS count
                    FROM price_history GROUP BY quality_status
                """)
            }
        history_quality_fields = (
            "quality_status,quality_reason"
            if {"quality_status", "quality_reason"}.issubset(history_columns)
            else "NULL AS quality_status,NULL AS quality_reason"
        )
        latest_price_observations = [
            dict(row) for row in con.execute(f"""
                SELECT product,seller,price,currency,unit,source_url,observed_at,
                       {history_quality_fields}
                FROM price_history ORDER BY observed_at DESC LIMIT 30
            """)
        ]
    if price_evidence_total:
        latest_price_evidence = [
            dict(row) for row in con.execute("""
                SELECT url,seller,product,amount,currency,unit,packaging,
                       raw_evidence,confidence,review_required,review_reasons,
                       sale_unit,package_count,net_weight_per_package_kg,
                       total_net_weight_kg,package_price_per_kg,
                       package_normalization_confidence,package_normalization_status,
                       observed_at
                FROM price_evidence ORDER BY observed_at DESC LIMIT 30
            """)
        ]
    latest = con.execute(
        "SELECT MAX(started_at) FROM search_runs"
    ).fetchone()[0]
    run_started_at = None
    run_fresh_metrics = {
        "search_results_found": 0,
        "search_results_received": sum(item["received"] for item in engines.values()),
        "new_unique_urls": sum(item["new_urls"] for item in engines.values()),
        "provider_errors": sum(item["errors"] for item in engines.values()),
        "empty_provider_responses": sum(item["empty_results"] for item in engines.values()),
        "provider_challenges": 0,
        "pages_fetched": 0,
        "pages_with_seller": 0,
        "price_evidence_observations": 0,
        "price_evidence_trusted_observations": 0,
        "price_evidence_review_required_observations": 0,
        "price_history_observations": 0,
    }
    if has_run_identity:
        challenge_rows = con.execute("""
            SELECT notes FROM search_runs WHERE run_id=? AND run_attempt=?
        """, (current_run_id, current_run_attempt))
    else:
        challenge_rows = []
    for row in challenge_rows:
        if "provider_challenge:" in (row["notes"] or ""):
            run_fresh_metrics["provider_challenges"] += 1
    if has_run_identity:
        run_started_at = con.execute("""
            SELECT MIN(started_at) FROM search_runs
            WHERE run_id=? AND run_attempt=?
        """, (current_run_id, current_run_attempt)).fetchone()[0]
        if not run_started_at and {"run_id", "run_attempt"}.issubset(page_columns):
            run_started_at = con.execute("""
                SELECT MIN(fetched_at) FROM page_fetches
                WHERE run_id=? AND run_attempt=?
            """, (current_run_id, current_run_attempt)).fetchone()[0]
    if run_started_at:
        run_fresh_metrics["search_results_found"] = con.execute("""
            SELECT COUNT(*) FROM search_results WHERE found_at >= ?
        """, (run_started_at,)).fetchone()[0]
        if page_columns:
            if {"run_id", "run_attempt"}.issubset(page_columns):
                run_fresh_metrics["pages_fetched"] = con.execute("""
                    SELECT COUNT(*) FROM page_fetches WHERE run_id=? AND run_attempt=?
                """, (current_run_id, current_run_attempt)).fetchone()[0]
                run_fresh_metrics["pages_with_seller"] = con.execute("""
                    SELECT COUNT(*) FROM page_fetches
                    WHERE run_id=? AND run_attempt=? AND COALESCE(seller,'') <> ''
                """, (current_run_id, current_run_attempt)).fetchone()[0]
            else:
                run_fresh_metrics["pages_fetched"] = con.execute("""
                    SELECT COUNT(*) FROM page_fetches WHERE fetched_at >= ?
                """, (run_started_at,)).fetchone()[0]
                run_fresh_metrics["pages_with_seller"] = con.execute("""
                    SELECT COUNT(*) FROM page_fetches
                    WHERE fetched_at >= ? AND COALESCE(seller,'') <> ''
                """, (run_started_at,)).fetchone()[0]
        if price_evidence_total:
            run_fresh_metrics["price_evidence_observations"] = con.execute("""
                SELECT COUNT(*) FROM price_evidence WHERE observed_at >= ?
            """, (run_started_at,)).fetchone()[0]
            evidence_columns = {row[1] for row in con.execute("PRAGMA table_info(price_evidence)")}
            if "review_required" in evidence_columns:
                run_fresh_metrics["price_evidence_review_required_observations"] = con.execute("""
                    SELECT COUNT(*) FROM price_evidence
                    WHERE observed_at >= ? AND COALESCE(review_required,0)=1
                """, (run_started_at,)).fetchone()[0]
                run_fresh_metrics["price_evidence_trusted_observations"] = max(
                    0, run_fresh_metrics["price_evidence_observations"]
                    - run_fresh_metrics["price_evidence_review_required_observations"]
                )
        if price_history_total:
            run_fresh_metrics["price_history_observations"] = con.execute("""
                SELECT COUNT(*) FROM price_history WHERE observed_at >= ?
            """, (run_started_at,)).fetchone()[0]
    current_run_search_count = (
        con.execute("""
            SELECT COUNT(*) FROM search_runs WHERE run_id=? AND run_attempt=?
        """, (current_run_id, current_run_attempt)).fetchone()[0]
        if has_run_identity else None
    )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workflow_run_id": current_run_id,
        "workflow_run_attempt": current_run_attempt,
        "engine_metrics_scope": (
            "this_workflow_run" if current_run_search_count
            else "no_search_run_this_workflow_run" if has_run_identity
            else "latest_18_search_runs_fallback"
        ),
        "workflow_run_started_at": run_started_at,
        "run_fresh_metrics": run_fresh_metrics,
        "database": str(DB.name),
        "search_results_total": total,
        "search_runs_total": run_total,
        "result_source_links_total": source_total,
        "latest_search_run": latest,
        "engines": dict(engines),
        "quality_counts": quality_counts,
        "product_category_counts": product_category_counts,
        "normalized_price_pages": normalized_price_pages,
        "price_evidence_total": price_evidence_total,
        "price_evidence_trusted_total": price_evidence_trusted_total,
        "price_evidence_review_required_total": price_evidence_review_required_total,
        "price_history_total": price_history_total,
        "price_history_quality_counts": price_history_quality_counts,
        "latest_price_observations": latest_price_observations,
        "latest_price_evidence": latest_price_evidence,
        "actionable_candidates": len(top),
        "factory_quote_candidates_in_recent_extractions": len(factory_quote_candidates),
        "page_extraction_status": page_stats,
        "top_relevance_results": top,
        "extracted_supplier_pages": extracted_suppliers,
        "factory_quote_candidates_from_recent_extractions": factory_quote_candidates,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "search_results_total": total,
        "search_runs_total": run_total,
        "result_source_links_total": source_total,
        "engines": dict(engines),
        "quality_counts": quality_counts,
        "product_category_counts": product_category_counts,
        "normalized_price_pages": normalized_price_pages,
        "actionable_candidates": len(top),
        "page_extraction_status": page_stats,
        "summary_file": str(OUT),
    }, ensure_ascii=False, indent=2))
    con.close()


if __name__ == "__main__":
    main()

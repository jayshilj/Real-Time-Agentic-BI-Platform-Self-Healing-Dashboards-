import contextlib
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TESTS_DIR.parent
os.chdir(PROJECT_DIR)
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from api.main import app  # noqa: E402
from api.routers import dashboards as dashboards_router  # noqa: E402


DASHBOARDS = [
    ("dashboard_001", "Order Lifecycle Executive Dashboard", "fct_orders"),
    ("dashboard_002", "Revenue Analytics Dashboard", "fct_revenue"),
    ("dashboard_003", "Supply Chain KPI Dashboard", "fct_supply_chain"),
]


def build_scenarios():
    """
    Build exactly 200 broken-pipeline stress-test cases:
      - 179 Agent-Fixed (Self-Healed + Great Expectations Passed)
      - 21 Human-Escalated (12 Infrastructure Skipped + 9 dbt Rebuild Failed)
    """
    scenarios = []

    auto_heal_templates = [
        (
            45,
            "Null Join Key Violation",
            "failed",
            "Null values detected in fact table join key",
            "Upstream Bronze source delivered null foreign keys into Silver staging, breaking {model} join integrity.",
            "high",
            0.94,
        ),
        (
            40,
            "Dataset Refresh Timeout",
            "degraded",
            "Dataset refresh timeout after 30 mins",
            "Long-running aggregation in {model} exceeded Power BI dataset refresh SLA.",
            "medium",
            0.88,
        ),
        (
            40,
            "Upstream Staging Dependency Failure",
            "failed",
            "dbt model {model} failed — upstream source missing",
            "Silver staging dependency for {model} was stale/incomplete after incremental batch delay.",
            "high",
            0.91,
        ),
        (
            30,
            "Row-Level Security Zero Rows",
            "degraded",
            "Row-level security filter returned 0 rows",
            "Missing partition refresh in {model} caused RLS predicate to return empty result set.",
            "medium",
            0.86,
        ),
        (
            24,
            "Schema / Type Drift in Silver Staging",
            "failed",
            "Schema mismatch detected during incremental merge on {model}",
            "Unexpected string/numeric casting drift in Silver layer propagated to {model}.",
            "high",
            0.90,
        ),
    ]

    case_idx = 1
    for count, category, health_status, reason_tpl, rc_tpl, severity, conf in auto_heal_templates:
        for _ in range(count):
            did, dname, model = DASHBOARDS[(case_idx - 1) % len(DASHBOARDS)]
            scenarios.append({
                "case_id": case_idx,
                "expected_outcome": "agent_fixed",
                "category": category,
                "dashboard_id": did,
                "dashboard_name": dname,
                "health_status": health_status,
                "failure_reason": reason_tpl.format(model=model),
                "affected_dbt_model": model,
                "diagnosed_model": model,
                "root_cause": rc_tpl.format(model=model),
                "fix_recommendation": f"Rebuild {model} via dbt run and verify Great Expectations quality gate.",
                "severity": severity,
                "confidence_score": conf,
                "dbt_mode": "mock_heal",
            })
            case_idx += 1

    infra_templates = [
        (
            4,
            "Infra: Power BI Gateway Connection Lost",
            "failed",
            "Power BI gateway connection lost",
            "On-premises Power BI Data Gateway is unreachable; network/gateway restart required.",
            "critical",
            0.96,
        ),
        (
            4,
            "Infra: Snowflake Warehouse Suspended",
            "failed",
            "Snowflake warehouse suspended — query timeout",
            "Compute warehouse is suspended or auto-resume quota exhausted; DBA/cloud admin action required.",
            "critical",
            0.95,
        ),
        (
            4,
            "Infra: DAX Memory Limit Exceeded",
            "degraded",
            "Memory limit exceeded during DAX calculation",
            "Power BI Premium capacity memory ceiling reached during visual query execution.",
            "high",
            0.89,
        ),
    ]

    for count, category, health_status, reason, rc, severity, conf in infra_templates:
        for i in range(count):
            did, dname, _ = DASHBOARDS[i % len(DASHBOARDS)]
            scenarios.append({
                "case_id": case_idx,
                "expected_outcome": "human_escalated",
                "escalation_type": "infrastructure_skipped",
                "category": category,
                "dashboard_id": did,
                "dashboard_name": dname,
                "health_status": health_status,
                "failure_reason": reason,
                "affected_dbt_model": None,
                "diagnosed_model": None,
                "root_cause": rc,
                "fix_recommendation": "Escalate to BI Infra / Cloud Ops engineer to restore gateway or compute capacity.",
                "severity": severity,
                "confidence_score": conf,
                "dbt_mode": "skip",
            })
            case_idx += 1

    dbt_fail_templates = [
        (
            "dashboard_001",
            "Order Lifecycle Executive Dashboard",
            "fct_orders",
            "dbt Build Failed: Corrupt Primary Keys & Negative Totals",
            "SQL constraint violation on order_id (NULLs) and negative total_amount in raw_orders.",
        ),
        (
            "dashboard_002",
            "Revenue Analytics Dashboard",
            "fct_revenue",
            "dbt Build Failed: Duplicate Transaction IDs & Negative Amounts",
            "Stripe webhook replay introduced duplicate/null transaction_id records in raw_payments.",
        ),
        (
            "dashboard_003",
            "Supply Chain KPI Dashboard",
            "fct_supply_chain",
            "dbt Build Failed: Invalid Carrier & Negative Transit Days",
            "Corrupted carrier payload from Logistics API with negative days_in_transit and null shipment_id.",
        ),
    ]

    for _ in range(3):
        for did, dname, model, category, rc in dbt_fail_templates:
            scenarios.append({
                "case_id": case_idx,
                "expected_outcome": "human_escalated",
                "escalation_type": "dbt_heal_failed_pagerduty",
                "category": category,
                "dashboard_id": did,
                "dashboard_name": dname,
                "health_status": "failed",
                "failure_reason": f"dbt run failed for {model}: data integrity constraint violation",
                "affected_dbt_model": model,
                "diagnosed_model": model,
                "root_cause": rc,
                "fix_recommendation": f"Escalate to on-call data engineer via PagerDuty; quarantine bad Bronze rows before rebuilding {model}.",
                "severity": "critical",
                "confidence_score": 0.93,
                "dbt_mode": "dbt_fail",
            })
            case_idx += 1

    assert len(scenarios) == 200, f"Expected 200 scenarios, got {len(scenarios)}"
    return scenarios


def main():
    scenarios = build_scenarios()
    client = TestClient(app)

    current_scenario = {"val": None}

    def fake_get_dashboard_health(dashboard_id: str):
        sc = current_scenario["val"]
        return {
            "dashboard_id": sc["dashboard_id"],
            "dashboard_name": sc["dashboard_name"],
            "dataset_id": f"dataset_{sc['dashboard_id'][-3:]}",
            "affected_dbt_model": sc["affected_dbt_model"],
            "status": sc["health_status"],
            "failure_reason": sc["failure_reason"],
            "owner": "Platform Team",
            "checked_at": "2026-12-11T19:30:00",
        }

    def fake_llm_invoke(messages):
        sc = current_scenario["val"]
        payload = {
            "root_cause": sc["root_cause"],
            "affected_dbt_model": sc["diagnosed_model"],
            "fix_recommendation": sc["fix_recommendation"],
            "confidence_score": sc["confidence_score"],
            "severity": sc["severity"],
        }
        return SimpleNamespace(content=json.dumps(payload))

    def fake_run_dbt_command(command, cwd):
        sc = current_scenario["val"]
        if sc["dbt_mode"] == "mock_heal":
            return {"success": False, "stdout": "", "stderr": "dbt not found — using mock heal instead", "returncode": -2}
        if sc["dbt_mode"] == "dbt_fail":
            if command[:2] == ["dbt", "test"]:
                return {"success": False, "stdout": "", "stderr": "1 test failed", "returncode": 1}
            return {
                "success": False,
                "stdout": "",
                "stderr": f"Database Error in model {sc['affected_dbt_model']}: constraint violation / invalid source payload",
                "returncode": 1,
            }
        return {"success": True, "stdout": "ok", "stderr": "", "returncode": 0}

    records = []
    t_total_start = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmpdir, \
         patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir), \
         patch("tools.email_tools.EMAIL_SENDER", ""), \
         patch("agents.monitor_agent.get_dashboard_health", side_effect=fake_get_dashboard_health), \
         patch("tools.gemini_tools.llm") as mock_llm, \
         patch("agents.heal_agent.run_dbt_command", side_effect=fake_run_dbt_command), \
         patch("time.sleep", return_value=None), \
         contextlib.redirect_stdout(open(os.devnull, "w")):

        mock_llm.invoke.side_effect = fake_llm_invoke

        for sc in scenarios:
            current_scenario["val"] = sc
            dashboards_router.dashboard_results.clear()

            t0 = time.perf_counter()
            post_resp = client.post(
                "/api/v1/dashboards/run",
                json={
                    "dashboard_id": sc["dashboard_id"],
                    "dashboard_name": sc["dashboard_name"],
                },
            )
            detail_resp = client.get(f"/api/v1/dashboards/{sc['dashboard_id']}")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            detail = detail_resp.json()
            gx_results = detail.get("gx_validation_results") or []
            gx_total = len(gx_results)
            gx_passed = sum(1 for r in gx_results if r.get("success"))
            gx_failed = gx_total - gx_passed

            logs_joined = "\n".join(detail.get("logs", []))
            email_sent = "Email notification sent" in logs_joined
            escalated = detail.get("heal_status") in ("skipped", "heal_failed")
            agent_fixed = (
                detail.get("heal_status") == "healed"
                and detail.get("gx_validation_status") == "passed"
            )

            records.append({
                "case_id": sc["case_id"],
                "http_post_status": post_resp.status_code,
                "http_get_status": detail_resp.status_code,
                "dashboard_id": sc["dashboard_id"],
                "dashboard_name": sc["dashboard_name"],
                "category": sc["category"],
                "expected_outcome": sc["expected_outcome"],
                "escalation_type": sc.get("escalation_type"),
                "health_status": detail.get("health_status"),
                "heal_status": detail.get("heal_status"),
                "gx_validation_status": detail.get("gx_validation_status"),
                "gx_total_checks": gx_total,
                "gx_passed_checks": gx_passed,
                "gx_failed_checks": gx_failed,
                "email_sent": email_sent,
                "agent_fixed": agent_fixed,
                "human_escalated": escalated,
                "duration_ms": round(elapsed_ms, 2),
                "matched_expectation": (
                    (sc["expected_outcome"] == "agent_fixed" and agent_fixed)
                    or (sc["expected_outcome"] == "human_escalated" and escalated)
                ),
            })

    total_seconds = round(time.perf_counter() - t_total_start, 3)

    durations = [r["duration_ms"] for r in records]
    sorted_d = sorted(durations)
    p95 = sorted_d[int(0.95 * len(sorted_d)) - 1]

    by_category = defaultdict(lambda: {"total": 0, "agent_fixed": 0, "human_escalated": 0, "gx_checks": 0, "gx_passed": 0, "gx_failed": 0, "durations": []})
    by_dashboard = defaultdict(lambda: {"total": 0, "agent_fixed": 0, "human_escalated": 0, "failed": 0, "degraded": 0})

    for r in records:
        cat = by_category[r["category"]]
        cat["total"] += 1
        cat["agent_fixed"] += int(r["agent_fixed"])
        cat["human_escalated"] += int(r["human_escalated"])
        cat["gx_checks"] += r["gx_total_checks"]
        cat["gx_passed"] += r["gx_passed_checks"]
        cat["gx_failed"] += r["gx_failed_checks"]
        cat["durations"].append(r["duration_ms"])

        db = by_dashboard[r["dashboard_id"]]
        db["total"] += 1
        db["agent_fixed"] += int(r["agent_fixed"])
        db["human_escalated"] += int(r["human_escalated"])
        db[r["health_status"]] += 1

    category_summary = {
        k: {
            "total": v["total"],
            "agent_fixed": v["agent_fixed"],
            "human_escalated": v["human_escalated"],
            "gx_checks": v["gx_checks"],
            "gx_passed": v["gx_passed"],
            "gx_failed": v["gx_failed"],
            "avg_ms": round(statistics.mean(v["durations"]), 2),
        }
        for k, v in by_category.items()
    }

    summary = {
        "total_cases": len(records),
        "all_matched_expectation": all(r["matched_expectation"] for r in records),
        "http_200_count": sum(1 for r in records if r["http_post_status"] == 200 and r["http_get_status"] == 200),
        "health_status_counts": dict(Counter(r["health_status"] for r in records)),
        "heal_status_counts": dict(Counter(r["heal_status"] for r in records)),
        "gx_validation_status_counts": dict(Counter(r["gx_validation_status"] for r in records)),
        "agent_fixed_count": sum(1 for r in records if r["agent_fixed"]),
        "human_escalated_count": sum(1 for r in records if r["human_escalated"]),
        "escalation_breakdown": dict(Counter(r["escalation_type"] for r in records if r["human_escalated"])),
        "email_notifications_sent": sum(1 for r in records if r["email_sent"]),
        "total_gx_assertions": sum(r["gx_total_checks"] for r in records),
        "passed_gx_assertions": sum(r["gx_passed_checks"] for r in records),
        "failed_gx_assertions": sum(r["gx_failed_checks"] for r in records),
        "total_duration_seconds": total_seconds,
        "latency_ms": {
            "min": round(min(durations), 2),
            "avg": round(statistics.mean(durations), 2),
            "median": round(statistics.median(durations), 2),
            "p95": round(p95, 2),
            "max": round(max(durations), 2),
        },
        "by_dashboard": dict(by_dashboard),
        "by_category": category_summary,
    }

    report_path = TESTS_DIR / "stress_test_200_results.json"
    report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

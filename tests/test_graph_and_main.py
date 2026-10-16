import unittest
from unittest.mock import patch
import config
import main
from graph.bi_agent_graph import build_graph, should_diagnose
from graph.state import AgentState


def _initial_state(dashboard_id="dashboard_001", dashboard_name="Order Lifecycle Executive Dashboard"):
    return {
        "dashboard_id": dashboard_id,
        "dashboard_name": dashboard_name,
        "health_status": "healthy",
        "failure_reason": None,
        "affected_dbt_model": None,
        "root_cause": None,
        "confidence_score": None,
        "heal_status": "idle",
        "heal_start_time": None,
        "heal_end_time": None,
        "recovery_time_seconds": None,
        "retry_count": 0,
        "logs": [],
        "lineage_path": None,
        "governance_metadata": None,
        "gx_validation_status": "unvalidated",
        "gx_validation_results": [],
        "gx_report_path": None,
    }


class TestGraphAndMain(unittest.TestCase):
    """Tests for LangGraph orchestration, config, and CLI entrypoint."""

    def test_config_defaults(self):
        self.assertEqual(config.GEMINI_MODEL, "gemini-2.5-flash")
        self.assertEqual(config.POLL_INTERVAL_SECONDS, 30)
        self.assertEqual(config.MAX_HEAL_RETRIES, 3)
        self.assertTrue(bool(config.GEMINI_API_KEY))

    def test_agent_state_annotations_include_v2_fields(self):
        annotations = AgentState.__annotations__
        for field in ("lineage_path", "governance_metadata", "gx_validation_status", "gx_validation_results", "gx_report_path"):
            self.assertIn(field, annotations)

    def test_should_diagnose_returns_skip_for_healthy(self):
        self.assertEqual(should_diagnose({"health_status": "healthy"}), "skip")

    def test_should_diagnose_returns_diagnose_for_failed(self):
        self.assertEqual(should_diagnose({"health_status": "failed"}), "diagnose")

    def test_should_diagnose_returns_diagnose_for_degraded(self):
        self.assertEqual(should_diagnose({"health_status": "degraded"}), "diagnose")

    def test_should_diagnose_returns_diagnose_when_missing_health_status(self):
        self.assertEqual(should_diagnose({}), "diagnose")

    def test_build_graph_returns_compiled_graph_with_expected_nodes(self):
        compiled = build_graph()
        node_names = set(compiled.get_graph().nodes.keys())
        for node in ("monitor", "diagnose", "heal", "notify"):
            self.assertIn(node, node_names)

    def test_graph_invoke_healthy_skips_diagnose_heal_notify(self):
        healthy_resp = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "healthy",
            "failure_reason": None,
            "affected_dbt_model": None,
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=healthy_resp), \
             patch("agents.diagnose_agent.diagnose_failure") as m_diag, \
             patch("agents.heal_agent.run_dbt_command") as m_dbt, \
             patch("agents.notify_agent.send_email_notification") as m_email:
            result = build_graph().invoke(_initial_state())

        m_diag.assert_not_called()
        m_dbt.assert_not_called()
        m_email.assert_not_called()
        self.assertEqual(result["health_status"], "healthy")
        self.assertEqual(result["heal_status"], "idle")

    def test_graph_invoke_failed_runs_full_self_healing_pipeline(self):
        failed_resp = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "failed",
            "failure_reason": "Null values detected in fact table join key",
            "affected_dbt_model": "fct_orders",
        }
        diag_resp = {
            "root_cause": "Null order_id in raw_orders",
            "affected_dbt_model": "fct_orders",
            "fix_recommendation": "Filter nulls and rebuild",
            "confidence_score": 0.93,
            "severity": "high",
        }
        gx_res = {
            "success": True,
            "passed_checks": 4,
            "total_checks": 4,
            "results": [{"expectation_type": "not_null", "success": True, "observed_value": 0, "column": "order_id"}],
            "report_path": "logs/r.json",
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=failed_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            result = build_graph().invoke(_initial_state())

        self.assertEqual(result["health_status"], "failed")
        self.assertEqual(result["root_cause"], "Null order_id in raw_orders")
        self.assertEqual(result["heal_status"], "healed")
        self.assertEqual(result["gx_validation_status"], "passed")
        self.assertEqual(len(result["lineage_path"]), 7)
        self.assertEqual(result["governance_metadata"]["id"], "dashboard_001")

    def test_graph_invoke_degraded_runs_full_pipeline(self):
        degraded_resp = {
            "dashboard_id": "dashboard_002",
            "dashboard_name": "Revenue Analytics Dashboard",
            "status": "degraded",
            "failure_reason": "Dataset refresh timeout",
            "affected_dbt_model": "fct_revenue",
        }
        diag_resp = {
            "root_cause": "Slow query in stg_payments",
            "affected_dbt_model": "fct_revenue",
            "fix_recommendation": "Incremental rebuild",
            "confidence_score": 0.87,
            "severity": "medium",
        }
        gx_res = {"success": True, "passed_checks": 3, "total_checks": 3, "results": [], "report_path": "r2.json"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=degraded_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            result = build_graph().invoke(_initial_state("dashboard_002", "Revenue Analytics Dashboard"))

        self.assertEqual(result["health_status"], "degraded")
        self.assertEqual(result["heal_status"], "healed")

    def test_graph_invoke_infra_failure_skips_heal(self):
        failed_resp = {
            "dashboard_id": "dashboard_003",
            "dashboard_name": "Supply Chain KPI Dashboard",
            "status": "failed",
            "failure_reason": "Power BI gateway connection lost",
            "affected_dbt_model": None,
        }
        diag_resp = {
            "root_cause": "Gateway offline",
            "affected_dbt_model": None,
            "fix_recommendation": "Restart gateway",
            "confidence_score": 0.95,
            "severity": "critical",
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=failed_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            result = build_graph().invoke(_initial_state("dashboard_003", "Supply Chain KPI Dashboard"))

        self.assertEqual(result["heal_status"], "skipped")
        self.assertEqual(result["gx_validation_status"], "unvalidated")

    def test_graph_invoke_heal_failed_records_gx_failure(self):
        failed_resp = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "failed",
            "failure_reason": "Null key",
            "affected_dbt_model": "fct_orders",
        }
        diag_resp = {
            "root_cause": "Upstream bad data",
            "affected_dbt_model": "fct_orders",
            "fix_recommendation": "Fix raw table",
            "confidence_score": 0.89,
            "severity": "high",
        }
        dbt_side_effects = [
            {"success": True, "stdout": "", "stderr": "", "returncode": 0},
            {"success": False, "stdout": "", "stderr": "SQL error", "returncode": 1},
        ]
        gx_res = {"success": False, "passed_checks": 1, "total_checks": 4, "results": [], "report_path": "f.json"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=failed_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.heal_agent.run_dbt_command", side_effect=dbt_side_effects), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            result = build_graph().invoke(_initial_state())

        self.assertEqual(result["heal_status"], "heal_failed")
        self.assertEqual(result["gx_validation_status"], "failed")

    def test_main_run_dashboard_invokes_compiled_graph(self):
        fake_result = _initial_state()
        with patch("main.build_graph") as m_build:
            m_build.return_value.invoke.return_value = fake_result
            out = main.run_dashboard("dashboard_001", "Order Lifecycle Executive Dashboard")
        self.assertEqual(out["dashboard_id"], "dashboard_001")
        m_build.return_value.invoke.assert_called_once()

    def test_main_run_dashboard_sets_initial_fields(self):
        with patch("main.build_graph") as m_build:
            m_build.return_value.invoke.side_effect = lambda s: s
            out = main.run_dashboard("dashboard_002", "Revenue Analytics Dashboard")
        self.assertEqual(out["health_status"], "healthy")
        self.assertEqual(out["heal_status"], "idle")
        self.assertEqual(out["retry_count"], 0)
        self.assertEqual(out["gx_validation_status"], "unvalidated")
        self.assertIsNotNone(out["heal_start_time"])

    def test_main_run_polls_all_registered_dashboards(self):
        fake_res = {"health_status": "healthy", "heal_status": "idle", "root_cause": None}
        with patch("main.run_dashboard", return_value=fake_res) as m_run_dash:
            main.run()
        self.assertEqual(m_run_dash.call_count, 3)

    def test_main_run_passes_correct_ids_and_names(self):
        fake_res = {"health_status": "healthy", "heal_status": "idle", "root_cause": None}
        with patch("main.run_dashboard", return_value=fake_res) as m_run_dash:
            main.run()
        called_ids = [c.args[0] for c in m_run_dash.call_args_list]
        self.assertEqual(called_ids, ["dashboard_001", "dashboard_002", "dashboard_003"])

    def test_graph_accumulates_logs_across_all_four_agents(self):
        failed_resp = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "failed",
            "failure_reason": "Timeout",
            "affected_dbt_model": "fct_orders",
        }
        diag_resp = {
            "root_cause": "Timeout",
            "affected_dbt_model": "fct_orders",
            "fix_recommendation": "Rebuild",
            "confidence_score": 0.9,
            "severity": "high",
        }
        gx_res = {"success": True, "passed_checks": 4, "total_checks": 4, "results": [], "report_path": "r.json"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=failed_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            result = build_graph().invoke(_initial_state())

        joined = "\n".join(result["logs"])
        self.assertIn("Monitor Agent", joined)
        self.assertIn("Diagnose Agent", joined)
        self.assertIn("Heal Agent", joined)
        self.assertIn("Notify Agent", joined)

    def test_graph_multiple_invocations_do_not_share_state(self):
        healthy_resp = {"dashboard_id": "dashboard_001", "status": "healthy"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=healthy_resp):
            r1 = build_graph().invoke(_initial_state("dashboard_001", "D1"))
            r2 = build_graph().invoke(_initial_state("dashboard_001", "D1"))
        self.assertIsNot(r1["logs"], r2["logs"])
        self.assertEqual(len(r1["logs"]), 2)
        self.assertEqual(len(r2["logs"]), 2)

    def test_graph_preserves_retry_count(self):
        healthy_resp = {"dashboard_id": "dashboard_001", "status": "healthy"}
        state = _initial_state()
        state["retry_count"] = 2
        with patch("agents.monitor_agent.get_dashboard_health", return_value=healthy_resp):
            out = build_graph().invoke(state)
        self.assertEqual(out["retry_count"], 2)

    def test_build_graph_can_be_called_repeatedly(self):
        g1 = build_graph()
        g2 = build_graph()
        self.assertIsNot(g1, g2)


if __name__ == "__main__":
    unittest.main()

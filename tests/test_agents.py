import subprocess
import unittest
from unittest.mock import MagicMock, patch
from agents.diagnose_agent import diagnose_agent
from agents.heal_agent import heal_agent, mock_heal, run_dbt_command
from agents.monitor_agent import monitor_agent
from agents.notify_agent import notify_agent


def _base_state(**overrides):
    state = {
        "dashboard_id": "dashboard_001",
        "dashboard_name": "Order Lifecycle Executive Dashboard",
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
    state.update(overrides)
    return state


class TestAgents(unittest.TestCase):
    """Tests for monitor, diagnose, heal, and notify agents."""

    # ── monitor_agent ─────────────────────────────────────────────

    def test_monitor_agent_healthy(self):
        state = _base_state()
        health = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "healthy",
            "failure_reason": None,
            "affected_dbt_model": None,
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(out["health_status"], "healthy")
        self.assertIsNone(out["failure_reason"])
        self.assertTrue(any("HEALTHY" in log for log in out["logs"]))

    def test_monitor_agent_degraded(self):
        state = _base_state()
        health = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle Executive Dashboard",
            "status": "degraded",
            "failure_reason": "Slow query",
            "affected_dbt_model": "fct_orders",
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(out["health_status"], "degraded")
        self.assertEqual(out["failure_reason"], "Slow query")
        self.assertEqual(out["affected_dbt_model"], "fct_orders")
        self.assertTrue(any("DEGRADED" in log for log in out["logs"]))

    def test_monitor_agent_failed(self):
        state = _base_state()
        health = {
            "dashboard_id": "dashboard_002",
            "dashboard_name": "Revenue Analytics Dashboard",
            "status": "failed",
            "failure_reason": "Null key",
            "affected_dbt_model": "fct_revenue",
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(out["health_status"], "failed")
        self.assertEqual(out["dashboard_name"], "Revenue Analytics Dashboard")
        self.assertEqual(out["affected_dbt_model"], "fct_revenue")
        self.assertTrue(any("FAILED" in log for log in out["logs"]))

    def test_monitor_agent_falls_back_to_dashboard_id_when_name_missing(self):
        state = _base_state(dashboard_id="unknown_dash")
        health = {
            "dashboard_id": "unknown_dash",
            "status": "failed",
            "failure_reason": "Not found",
            "affected_dbt_model": None,
        }
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(out["dashboard_name"], "unknown_dash")

    def test_monitor_agent_appends_polling_log(self):
        state = _base_state()
        health = {"dashboard_id": "dashboard_001", "status": "healthy"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(len(out["logs"]), 2)
        self.assertIn("Polling dashboard_001", out["logs"][0])

    # ── diagnose_agent ────────────────────────────────────────────

    def test_diagnose_agent_populates_lineage_governance_and_diagnosis(self):
        state = _base_state(
            dashboard_id="dashboard_001",
            health_status="failed",
            failure_reason="Null join key",
            affected_dbt_model="fct_orders",
        )
        diag_resp = {
            "root_cause": "Null customer_id in stg_orders",
            "affected_dbt_model": "stg_orders",
            "fix_recommendation": "Rebuild stg_orders",
            "confidence_score": 0.91,
            "severity": "high",
        }
        with patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp) as mock_diag:
            out = diagnose_agent(state)

        self.assertEqual(out["root_cause"], "Null customer_id in stg_orders")
        self.assertEqual(out["affected_dbt_model"], "stg_orders")
        self.assertEqual(out["confidence_score"], 0.91)
        self.assertEqual(len(out["lineage_path"]), 7)
        self.assertEqual(out["governance_metadata"]["id"], "dashboard_001")
        mock_diag.assert_called_once()

    def test_diagnose_agent_keeps_existing_model_when_diagnosis_returns_none(self):
        state = _base_state(
            dashboard_id="dashboard_002",
            health_status="failed",
            failure_reason="Timeout",
            affected_dbt_model="fct_revenue",
        )
        diag_resp = {
            "root_cause": "Warehouse suspended",
            "affected_dbt_model": None,
            "fix_recommendation": "Resume warehouse",
            "confidence_score": 0.85,
            "severity": "critical",
        }
        with patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp):
            out = diagnose_agent(state)
        self.assertEqual(out["affected_dbt_model"], "fct_revenue")

    def test_diagnose_agent_passes_lineage_and_governance_to_gemini(self):
        state = _base_state(
            dashboard_id="dashboard_003",
            dashboard_name="Supply Chain KPI Dashboard",
            health_status="degraded",
            failure_reason="Lag",
            affected_dbt_model="fct_supply_chain",
        )
        diag_resp = {
            "root_cause": "Carrier API lag",
            "affected_dbt_model": "fct_supply_chain",
            "fix_recommendation": "Retry",
            "confidence_score": 0.8,
            "severity": "medium",
        }
        with patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp) as mock_diag:
            diagnose_agent(state)
        kwargs = mock_diag.call_args.kwargs
        self.assertEqual(kwargs["dashboard_name"], "Supply Chain KPI Dashboard")
        self.assertEqual(len(kwargs["lineage_path"]), 7)
        self.assertEqual(kwargs["governance_metadata"]["owner"], "Operations Team")

    def test_diagnose_agent_appends_three_log_entries(self):
        state = _base_state(health_status="failed", failure_reason="Err", affected_dbt_model="fct_orders")
        diag_resp = {
            "root_cause": "Cause",
            "affected_dbt_model": "fct_orders",
            "fix_recommendation": "Fix",
            "confidence_score": 0.75,
            "severity": "low",
        }
        with patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp):
            out = diagnose_agent(state)
        self.assertEqual(len(out["logs"]), 3)
        self.assertIn("Diagnosis complete", out["logs"][-1])

    def test_diagnose_agent_unknown_dashboard_sets_empty_lineage_and_none_gov(self):
        state = _base_state(
            dashboard_id="dashboard_999",
            health_status="failed",
            failure_reason="Missing",
            affected_dbt_model="fct_unknown",
        )
        diag_resp = {
            "root_cause": "Unknown",
            "affected_dbt_model": "fct_unknown",
            "fix_recommendation": "Check",
            "confidence_score": 0.5,
            "severity": "medium",
        }
        with patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp):
            out = diagnose_agent(state)
        self.assertEqual(out["lineage_path"], [])
        self.assertIsNone(out["governance_metadata"])

    # ── run_dbt_command & mock_heal ───────────────────────────────

    def test_run_dbt_command_success(self):
        completed = subprocess.CompletedProcess(["dbt", "run"], 0, stdout=" OK ", stderr="")
        with patch("agents.heal_agent.subprocess.run", return_value=completed):
            res = run_dbt_command(["dbt", "run"], ".")
        self.assertTrue(res["success"])
        self.assertEqual(res["stdout"], "OK")
        self.assertEqual(res["returncode"], 0)

    def test_run_dbt_command_failure_exit_code(self):
        completed = subprocess.CompletedProcess(["dbt", "run"], 1, stdout="", stderr=" Compilation Error ")
        with patch("agents.heal_agent.subprocess.run", return_value=completed):
            res = run_dbt_command(["dbt", "run"], ".")
        self.assertFalse(res["success"])
        self.assertEqual(res["stderr"], "Compilation Error")
        self.assertEqual(res["returncode"], 1)

    def test_run_dbt_command_timeout(self):
        with patch("agents.heal_agent.subprocess.run", side_effect=subprocess.TimeoutExpired(["dbt"], 300)):
            res = run_dbt_command(["dbt", "run"], ".")
        self.assertFalse(res["success"])
        self.assertEqual(res["returncode"], -1)
        self.assertIn("timed out", res["stderr"])

    def test_run_dbt_command_file_not_found(self):
        with patch("agents.heal_agent.subprocess.run", side_effect=FileNotFoundError()):
            res = run_dbt_command(["dbt", "run"], ".")
        self.assertFalse(res["success"])
        self.assertEqual(res["returncode"], -2)
        self.assertIn("dbt not found", res["stderr"])

    def test_mock_heal_returns_success_payload(self):
        with patch("time.sleep") as mock_sleep:
            res = mock_heal("fct_orders")
        mock_sleep.assert_called_once_with(5)
        self.assertTrue(res["success"])
        self.assertEqual(res["returncode"], 0)
        self.assertIn("fct_orders", res["stdout"])

    # ── heal_agent ────────────────────────────────────────────────

    def test_heal_agent_skips_when_model_is_none(self):
        state = _base_state(affected_dbt_model=None)
        out = heal_agent(state)
        self.assertEqual(out["heal_status"], "skipped")
        self.assertTrue(any("Manual intervention required" in log for log in out["logs"]))

    def test_heal_agent_skips_when_model_is_empty_string(self):
        state = _base_state(affected_dbt_model="")
        out = heal_agent(state)
        self.assertEqual(out["heal_status"], "skipped")

    def test_heal_agent_skips_when_model_is_literal_none_case_insensitive(self):
        state = _base_state(affected_dbt_model="None")
        out = heal_agent(state)
        self.assertEqual(out["heal_status"], "skipped")

    def test_heal_agent_uses_mock_heal_when_dbt_missing_and_runs_gx_passed(self):
        state = _base_state(affected_dbt_model="fct_orders")
        gx_res = {"success": True, "passed_checks": 4, "total_checks": 4, "results": [{"success": True}], "report_path": "/tmp/r.json"}
        with patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "mock ok", "stderr": "", "returncode": 0}) as m_heal, \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res) as m_gx:
            out = heal_agent(state)
        m_heal.assert_called_once_with("fct_orders")
        m_gx.assert_called_once_with("fct_orders", has_failure=False)
        self.assertEqual(out["heal_status"], "healed")
        self.assertEqual(out["gx_validation_status"], "passed")
        self.assertEqual(out["gx_report_path"], "/tmp/r.json")

    def test_heal_agent_runs_real_dbt_when_available_and_succeeds(self):
        state = _base_state(affected_dbt_model="fct_revenue")
        gx_res = {"success": True, "passed_checks": 3, "total_checks": 3, "results": [], "report_path": "r.json"}
        side_effects = [
            {"success": True, "stdout": "test ok", "stderr": "", "returncode": 0},
            {"success": True, "stdout": "run ok", "stderr": "", "returncode": 0},
        ]
        with patch("agents.heal_agent.run_dbt_command", side_effect=side_effects) as m_dbt, \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res):
            out = heal_agent(state)
        self.assertEqual(m_dbt.call_count, 2)
        self.assertEqual(m_dbt.call_args_list[0][0][0][:2], ["dbt", "test"])
        self.assertEqual(m_dbt.call_args_list[1][0][0][:2], ["dbt", "run"])
        self.assertEqual(out["heal_status"], "healed")

    def test_heal_agent_sets_gx_failed_when_post_heal_gx_returns_false(self):
        state = _base_state(affected_dbt_model="fct_orders")
        gx_res = {"success": False, "passed_checks": 2, "total_checks": 4, "results": [], "report_path": "r.json"}
        with patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res):
            out = heal_agent(state)
        self.assertEqual(out["heal_status"], "healed")
        self.assertEqual(out["gx_validation_status"], "failed")

    def test_heal_agent_handles_gx_exception_on_healed_path(self):
        state = _base_state(affected_dbt_model="fct_orders")
        with patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", side_effect=RuntimeError("GX crash")):
            out = heal_agent(state)
        self.assertEqual(out["heal_status"], "healed")
        self.assertEqual(out["gx_validation_status"], "unvalidated")
        self.assertTrue(any("GX crash" in log for log in out["logs"]))

    def test_heal_agent_dbt_run_failure_sets_heal_failed_and_registers_gx_defect(self):
        state = _base_state(affected_dbt_model="fct_supply_chain")
        side_effects = [
            {"success": True, "stdout": "test ok", "stderr": "", "returncode": 0},
            {"success": False, "stdout": "", "stderr": "DB error", "returncode": 1},
        ]
        gx_res = {"success": False, "passed_checks": 0, "total_checks": 3, "results": [{"success": False}], "report_path": "fail.json"}
        with patch("agents.heal_agent.run_dbt_command", side_effect=side_effects), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res) as m_gx:
            out = heal_agent(state)
        m_gx.assert_called_once_with("fct_supply_chain", has_failure=True)
        self.assertEqual(out["heal_status"], "heal_failed")
        self.assertEqual(out["gx_validation_status"], "failed")
        self.assertEqual(out["gx_report_path"], "fail.json")

    def test_heal_agent_handles_gx_exception_on_heal_failed_path(self):
        state = _base_state(affected_dbt_model="fct_orders")
        side_effects = [
            {"success": True, "stdout": "", "stderr": "", "returncode": 0},
            {"success": False, "stdout": "", "stderr": "DB down", "returncode": 1},
        ]
        with patch("agents.heal_agent.run_dbt_command", side_effect=side_effects), \
             patch("agents.heal_agent.run_gx_validation", side_effect=RuntimeError("GX error")):
            out = heal_agent(state)
        self.assertEqual(out["heal_status"], "heal_failed")
        self.assertEqual(out["gx_validation_status"], "unvalidated")

    def test_heal_agent_truncates_long_stdout_in_log(self):
        state = _base_state(affected_dbt_model="fct_orders")
        long_out = "X" * 500
        gx_res = {"success": True, "passed_checks": 4, "total_checks": 4, "results": [], "report_path": "r.json"}
        with patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": long_out, "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res):
            out = heal_agent(state)
        rebuilt_log = [l for l in out["logs"] if "Successfully rebuilt" in l][0]
        self.assertNotIn("X" * 301, rebuilt_log)

    # ── notify_agent ──────────────────────────────────────────────

    def test_notify_agent_skips_healthy_dashboard(self):
        state = _base_state(health_status="healthy")
        with patch("agents.notify_agent.send_email_notification") as m_send:
            out = notify_agent(state)
        m_send.assert_not_called()
        self.assertEqual(out["notify_status"], "skipped")
        self.assertTrue(any("no notification needed" in log for log in out["logs"]))

    def test_notify_agent_sends_for_failed_dashboard_success(self):
        state = _base_state(
            health_status="failed",
            heal_status="healed",
            root_cause="Null key",
            affected_dbt_model="fct_orders",
            confidence_score=0.9,
        )
        with patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}) as m_send:
            out = notify_agent(state)
        m_send.assert_called_once()
        self.assertEqual(out["notify_status"], "sent")
        self.assertTrue(any("Email notification sent" in log for log in out["logs"]))

    def test_notify_agent_sends_for_degraded_dashboard_success(self):
        state = _base_state(health_status="degraded", heal_status="healed", confidence_score=0.8)
        with patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "ok"}):
            out = notify_agent(state)
        self.assertEqual(out["notify_status"], "sent")

    def test_notify_agent_sets_failed_when_email_fails(self):
        state = _base_state(health_status="failed", heal_status="heal_failed", confidence_score=0.6)
        with patch("agents.notify_agent.send_email_notification", return_value={"success": False, "message": "SMTP error"}):
            out = notify_agent(state)
        self.assertEqual(out["notify_status"], "failed")
        self.assertTrue(any("SMTP error" in log for log in out["logs"]))

    def test_notify_agent_forwards_all_fields_to_send_email(self):
        state = _base_state(
            dashboard_name="Revenue Analytics Dashboard",
            health_status="failed",
            heal_status="healed",
            root_cause="Bad join",
            affected_dbt_model="fct_revenue",
            confidence_score=0.95,
            severity="critical",
            fix_recommendation="Rebuild model",
        )
        with patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "ok"}) as m_send:
            notify_agent(state)
        kwargs = m_send.call_args.kwargs
        self.assertEqual(kwargs["dashboard_name"], "Revenue Analytics Dashboard")
        self.assertEqual(kwargs["severity"], "critical")
        self.assertEqual(kwargs["fix_recommendation"], "Rebuild model")

    def test_notify_agent_uses_defaults_when_optional_fields_missing(self):
        minimal_state = {"dashboard_name": "Dash", "health_status": "failed", "logs": []}
        with patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "ok"}) as m_send:
            out = notify_agent(minimal_state)
        kwargs = m_send.call_args.kwargs
        self.assertEqual(kwargs["root_cause"], "Unknown")
        self.assertEqual(kwargs["affected_dbt_model"], "N/A")
        self.assertEqual(kwargs["confidence_score"], 0.0)
        self.assertEqual(out["notify_status"], "sent")

    def test_notify_agent_unknown_health_status_attempts_notification(self):
        state = _base_state(health_status="unknown", confidence_score=0.0)
        with patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}) as m_send:
            out = notify_agent(state)
        m_send.assert_called_once()
        self.assertEqual(out["notify_status"], "sent")

    def test_monitor_agent_preserves_existing_logs(self):
        state = _base_state(logs=["prior log"])
        health = {"dashboard_id": "dashboard_001", "status": "healthy"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=health):
            out = monitor_agent(state)
        self.assertEqual(out["logs"][0], "prior log")

    def test_heal_agent_logs_attempt_message_before_dbt(self):
        state = _base_state(affected_dbt_model="fct_orders")
        gx_res = {"success": True, "passed_checks": 4, "total_checks": 4, "results": [], "report_path": "r.json"}
        with patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res):
            out = heal_agent(state)
        self.assertTrue(any("Attempting rebuild of fct_orders" in log for log in out["logs"]))

    def test_heal_agent_skips_dbt_and_gx_when_model_skipped(self):
        state = _base_state(affected_dbt_model=None)
        with patch("agents.heal_agent.run_dbt_command") as m_dbt, \
             patch("agents.heal_agent.run_gx_validation") as m_gx:
            out = heal_agent(state)
        m_dbt.assert_not_called()
        m_gx.assert_not_called()
        self.assertEqual(out["heal_status"], "skipped")


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from api.main import app
from api.routers import dashboards as dashboards_router


class TestAPI(unittest.TestCase):
    """Tests for FastAPI endpoints, CORS config, and pipeline background tasks."""

    def setUp(self):
        dashboards_router.dashboard_results.clear()
        self.client = TestClient(app)

    def tearDown(self):
        dashboards_router.dashboard_results.clear()

    def test_root_endpoint_status_and_payload(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["name"], "Real-Time Agentic BI Platform")
        self.assertEqual(data["version"], "1.0.0")
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["docs"], "/docs")

    def test_docs_endpoint_available(self):
        resp = self.client.get("/docs")
        self.assertEqual(resp.status_code, 200)

    def test_openapi_schema_contains_expected_paths(self):
        resp = self.client.get("/openapi.json")
        self.assertEqual(resp.status_code, 200)
        paths = resp.json()["paths"]
        self.assertIn("/api/v1/health", paths)
        self.assertIn("/api/v1/dashboards", paths)
        self.assertIn("/api/v1/dashboards/run", paths)
        self.assertIn("/api/v1/dashboards/run-all", paths)

    def test_cors_headers_present_on_preflight(self):
        resp = self.client.options(
            "/api/v1/health",
            headers={"Origin": "http://localhost:8501", "Access-Control-Request-Method": "GET"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("access-control-allow-origin"), "*")

    def test_health_endpoint(self):
        resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["service"], "Real-Time Agentic BI Platform")
        self.assertIn("timestamp", data)

    def test_list_dashboards_initially_empty(self):
        resp = self.client.get("/api/v1/dashboards")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"count": 0, "dashboards": []})

    def test_list_dashboards_returns_stored_results(self):
        dashboards_router.dashboard_results["dashboard_001"] = {
            "dashboard_id": "dashboard_001",
            "health_status": "healthy",
        }
        resp = self.client.get("/api/v1/dashboards")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["dashboards"][0]["dashboard_id"], "dashboard_001")

    def test_get_dashboard_not_found_returns_404(self):
        resp = self.client.get("/api/v1/dashboards/nonexistent")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("nonexistent", resp.json()["detail"])

    def test_get_dashboard_found_returns_200(self):
        dashboards_router.dashboard_results["dashboard_002"] = {
            "dashboard_id": "dashboard_002",
            "dashboard_name": "Revenue Analytics Dashboard",
            "health_status": "healed",
        }
        resp = self.client.get("/api/v1/dashboards/dashboard_002")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["dashboard_name"], "Revenue Analytics Dashboard")

    def test_run_dashboard_returns_running_response(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            resp = self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "running")
        self.assertEqual(resp.json()["dashboard_id"], "dashboard_001")
        m_pipe.assert_called_once()

    def test_run_dashboard_force_failure_overrides_initial_state(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            resp = self.client.post(
                "/api/v1/dashboards/run",
                json={
                    "dashboard_id": "dashboard_001",
                    "dashboard_name": "Order Lifecycle",
                    "force_failure": True,
                    "failure_reason": "Null join key",
                    "affected_dbt_model": "fct_orders",
                },
            )
        self.assertEqual(resp.status_code, 200)
        passed_state = m_pipe.call_args[0][0]
        self.assertEqual(passed_state["health_status"], "failed")
        self.assertEqual(passed_state["failure_reason"], "Null join key")
        self.assertEqual(passed_state["affected_dbt_model"], "fct_orders")

    def test_run_dashboard_force_failure_uses_defaults_when_omitted(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            resp = self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle", "force_failure": True},
            )
        self.assertEqual(resp.status_code, 200)
        passed_state = m_pipe.call_args[0][0]
        self.assertEqual(passed_state["failure_reason"], "Forced failure via API")
        self.assertEqual(passed_state["affected_dbt_model"], "fct_unknown")

    def test_run_dashboard_without_force_failure_initializes_unknown_health(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle"},
            )
        passed_state = m_pipe.call_args[0][0]
        self.assertEqual(passed_state["health_status"], "unknown")
        self.assertEqual(passed_state["heal_status"], "idle")
        self.assertEqual(passed_state["gx_validation_status"], "unvalidated")

    def test_run_dashboard_validation_error_on_missing_fields(self):
        resp = self.client.post("/api/v1/dashboards/run", json={"dashboard_id": "dashboard_001"})
        self.assertEqual(resp.status_code, 422)

    def test_run_dashboard_validation_error_on_empty_body(self):
        resp = self.client.post("/api/v1/dashboards/run", json={})
        self.assertEqual(resp.status_code, 422)

    def test_run_all_dashboards_returns_count_3(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            resp = self.client.post("/api/v1/dashboards/run-all")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["status"], "running")
        self.assertEqual(m_pipe.call_count, 3)

    def test_run_all_dashboards_passes_all_three_dashboard_ids(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            self.client.post("/api/v1/dashboards/run-all")
        ids = [c.args[0]["dashboard_id"] for c in m_pipe.call_args_list]
        self.assertEqual(ids, ["dashboard_001", "dashboard_002", "dashboard_003"])

    def test_run_all_dashboards_passes_expected_dbt_models(self):
        with patch("api.routers.dashboards.run_pipeline") as m_pipe:
            self.client.post("/api/v1/dashboards/run-all")
        models = [c.args[0]["affected_dbt_model"] for c in m_pipe.call_args_list]
        self.assertEqual(models, ["fct_orders", "fct_revenue", "fct_supply_chain"])

    def test_run_pipeline_stores_result_with_timestamp(self):
        initial = {
            "dashboard_id": "dashboard_001",
            "dashboard_name": "Order Lifecycle",
            "health_status": "healthy",
            "logs": [],
        }
        with patch("api.routers.dashboards.build_graph") as m_graph:
            m_graph.return_value.invoke.return_value = {**initial, "heal_status": "idle"}
            dashboards_router.run_pipeline(initial)

        stored = dashboards_router.dashboard_results["dashboard_001"]
        self.assertEqual(stored["heal_status"], "idle")
        self.assertIn("timestamp", stored)

    def test_end_to_end_run_dashboard_executes_background_task_and_persists(self):
        healthy_resp = {"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle", "status": "healthy"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=healthy_resp):
            resp = self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle"},
            )
        self.assertEqual(resp.status_code, 200)
        get_resp = self.client.get("/api/v1/dashboards/dashboard_001")
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()["health_status"], "healthy")

    def test_end_to_end_run_all_persists_three_dashboards(self):
        def fake_health(did):
            return {"dashboard_id": did, "dashboard_name": did, "status": "healthy"}

        with patch("agents.monitor_agent.get_dashboard_health", side_effect=fake_health):
            resp = self.client.post("/api/v1/dashboards/run-all")
        self.assertEqual(resp.status_code, 200)
        list_resp = self.client.get("/api/v1/dashboards")
        self.assertEqual(list_resp.json()["count"], 3)

    def test_end_to_end_run_dashboard_with_failure_heals_and_validates(self):
        failed_resp = {
            "dashboard_id": "dashboard_002",
            "dashboard_name": "Revenue Analytics Dashboard",
            "status": "failed",
            "failure_reason": "Null key",
            "affected_dbt_model": "fct_revenue",
        }
        diag_resp = {
            "root_cause": "Bad Stripe row",
            "affected_dbt_model": "fct_revenue",
            "fix_recommendation": "Rebuild fct_revenue",
            "confidence_score": 0.92,
            "severity": "high",
        }
        gx_res = {"success": True, "passed_checks": 3, "total_checks": 3, "results": [], "report_path": "r.json"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=failed_resp), \
             patch("agents.diagnose_agent.diagnose_failure", return_value=diag_resp), \
             patch("agents.heal_agent.run_dbt_command", return_value={"success": False, "stdout": "", "stderr": "", "returncode": -2}), \
             patch("agents.heal_agent.mock_heal", return_value={"success": True, "stdout": "ok", "stderr": "", "returncode": 0}), \
             patch("agents.heal_agent.run_gx_validation", return_value=gx_res), \
             patch("agents.notify_agent.send_email_notification", return_value={"success": True, "message": "mock"}):
            self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_002", "dashboard_name": "Revenue Analytics Dashboard"},
            )
        detail = self.client.get("/api/v1/dashboards/dashboard_002").json()
        self.assertEqual(detail["heal_status"], "healed")
        self.assertEqual(detail["gx_validation_status"], "passed")
        self.assertEqual(detail["root_cause"], "Bad Stripe row")
        self.assertTrue(any("Email notification sent" in log for log in detail["logs"]))

    def test_run_dashboard_overwrites_previous_result_for_same_id(self):
        dashboards_router.dashboard_results["dashboard_001"] = {"dashboard_id": "dashboard_001", "health_status": "failed"}
        healthy_resp = {"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle", "status": "healthy"}
        with patch("agents.monitor_agent.get_dashboard_health", return_value=healthy_resp):
            self.client.post(
                "/api/v1/dashboards/run",
                json={"dashboard_id": "dashboard_001", "dashboard_name": "Order Lifecycle"},
            )
        detail = self.client.get("/api/v1/dashboards/dashboard_001").json()
        self.assertEqual(detail["health_status"], "healthy")

    def test_wrong_http_method_returns_405(self):
        resp = self.client.post("/api/v1/health")
        self.assertEqual(resp.status_code, 405)

    def test_unknown_route_returns_404(self):
        resp = self.client.get("/api/v1/nonexistent-route")
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()

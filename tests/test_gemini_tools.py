import json
import unittest
from unittest.mock import MagicMock, patch
from langchain_core.messages import HumanMessage, SystemMessage
from tools.gemini_tools import SYSTEM_PROMPT, diagnose_failure, llm


class TestGeminiTools(unittest.TestCase):
    """Tests for Gemini diagnostic prompt assembly and response parsing."""

    def test_system_prompt_mentions_json_only(self):
        self.assertIn("JSON", SYSTEM_PROMPT)
        self.assertIn("root_cause", SYSTEM_PROMPT)
        self.assertIn("affected_dbt_model", SYSTEM_PROMPT)

    def test_llm_instance_configured(self):
        self.assertIsNotNone(llm)
        self.assertEqual(llm.temperature, 0.2)

    def test_diagnose_failure_parses_clean_json(self):
        mock_resp = MagicMock()
        mock_resp.content = json.dumps({
            "root_cause": "Null order_id in raw_orders",
            "affected_dbt_model": "fct_orders",
            "fix_recommendation": "Filter nulls in stg_orders",
            "confidence_score": 0.94,
            "severity": "high",
        })
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Null key", "fct_orders")

        self.assertEqual(res["root_cause"], "Null order_id in raw_orders")
        self.assertEqual(res["affected_dbt_model"], "fct_orders")
        self.assertEqual(res["fix_recommendation"], "Filter nulls in stg_orders")
        self.assertAlmostEqual(res["confidence_score"], 0.94)
        self.assertEqual(res["severity"], "high")

    def test_diagnose_failure_strips_markdown_json_fences(self):
        mock_resp = MagicMock()
        mock_resp.content = """```json
        {
            "root_cause": "Schema mismatch",
            "affected_dbt_model": "fct_revenue",
            "fix_recommendation": "Run dbt run --select fct_revenue",
            "confidence_score": 0.88,
            "severity": "critical"
        }
        ```"""
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Revenue Dash", "Refresh timeout", "fct_revenue")

        self.assertEqual(res["root_cause"], "Schema mismatch")
        self.assertEqual(res["severity"], "critical")

    def test_diagnose_failure_strips_plain_code_fences(self):
        mock_resp = MagicMock()
        mock_resp.content = '```\n{"root_cause": "Timeout", "affected_dbt_model": "fct_orders"}\n```'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Timeout", "fct_orders")

        self.assertEqual(res["root_cause"], "Timeout")

    def test_diagnose_failure_applies_default_fields_when_omitted(self):
        mock_resp = MagicMock()
        mock_resp.content = "{}"
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertEqual(res["root_cause"], "Unknown")
        self.assertEqual(res["affected_dbt_model"], "fct_orders")
        self.assertEqual(res["fix_recommendation"], "")
        self.assertEqual(res["confidence_score"], 0.85)
        self.assertEqual(res["severity"], "high")

    def test_diagnose_failure_converts_string_confidence_to_float(self):
        mock_resp = MagicMock()
        mock_resp.content = json.dumps({"confidence_score": "0.72"})
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIsInstance(res["confidence_score"], float)
        self.assertAlmostEqual(res["confidence_score"], 0.72)

    def test_diagnose_failure_preserves_raw_response(self):
        payload = '{"root_cause": "Bad join", "affected_dbt_model": "fct_orders"}'
        mock_resp = MagicMock()
        mock_resp.content = payload
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertEqual(res["raw_response"], payload)

    def test_diagnose_failure_allows_none_model_in_response(self):
        mock_resp = MagicMock()
        mock_resp.content = json.dumps({
            "root_cause": "Gateway offline",
            "affected_dbt_model": None,
            "severity": "critical",
        })
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Gateway lost", "fct_orders")

        self.assertIsNone(res["affected_dbt_model"])

    def test_diagnose_failure_handles_invalid_json(self):
        mock_resp = MagicMock()
        mock_resp.content = "Not valid JSON at all"
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIn("Gemini response parse error", res["root_cause"])
        self.assertEqual(res["affected_dbt_model"], "fct_orders")
        self.assertEqual(res["confidence_score"], 0.0)
        self.assertEqual(res["severity"], "critical")
        self.assertEqual(res["raw_response"], "Not valid JSON at all")

    def test_diagnose_failure_handles_empty_response(self):
        mock_resp = MagicMock()
        mock_resp.content = "   "
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIn("Gemini response parse error", res["root_cause"])

    def test_diagnose_failure_handles_api_exception(self):
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.side_effect = RuntimeError("Quota exceeded")
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertEqual(res["root_cause"], "Gemini API error: Quota exceeded")
        self.assertEqual(res["affected_dbt_model"], "fct_orders")
        self.assertEqual(res["fix_recommendation"], "Check API key and network connection")
        self.assertEqual(res["confidence_score"], 0.0)
        self.assertEqual(res["severity"], "critical")
        self.assertEqual(res["raw_response"], "")

    def test_diagnose_failure_handles_non_numeric_confidence_via_exception(self):
        mock_resp = MagicMock()
        mock_resp.content = json.dumps({"confidence_score": "invalid_float"})
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIn("Gemini API error", res["root_cause"])
        self.assertEqual(res["severity"], "critical")

    def test_diagnose_failure_sends_system_and_human_messages(self):
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Order Dash", "Timeout", "fct_orders")
            messages = mock_llm.invoke.call_args[0][0]

        self.assertEqual(len(messages), 2)
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIsInstance(messages[1], HumanMessage)

    def test_diagnose_failure_prompt_includes_dashboard_reason_and_model(self):
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Supply Chain", "Carrier API 500", "fct_supply_chain")
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertIn("Supply Chain", prompt)
        self.assertIn("Carrier API 500", prompt)
        self.assertIn("fct_supply_chain", prompt)

    def test_diagnose_failure_prompt_includes_lineage_path(self):
        lineage = [
            {
                "id": "raw_orders",
                "name": "raw_orders",
                "type": "raw_source",
                "owner": "Source Team",
                "tier": "Tier 3 - Bronze",
                "sensitivity": "Restricted",
                "description": "Raw orders table",
            }
        ]
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Order Dash", "Err", "fct_orders", lineage_path=lineage)
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertIn("Upstream Data Lineage Path", prompt)
        self.assertIn("[RAW_SOURCE] raw_orders", prompt)
        self.assertIn("Source Team", prompt)
        self.assertIn("Tier 3 - Bronze", prompt)

    def test_diagnose_failure_prompt_includes_governance_metadata(self):
        gov = {
            "owner": "Finance Team",
            "tier": "Tier 1 - Gold",
            "sensitivity": "Restricted",
            "description": "Tracks margins",
        }
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Revenue Dash", "Err", "fct_revenue", governance_metadata=gov)
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertIn("Dashboard Governance Metadata", prompt)
        self.assertIn("Finance Team", prompt)
        self.assertIn("Tracks margins", prompt)

    def test_diagnose_failure_prompt_omits_lineage_and_gov_when_none(self):
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Order Dash", "Err", "fct_orders", lineage_path=None, governance_metadata=None)
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertNotIn("Upstream Data Lineage Path", prompt)
        self.assertNotIn("Dashboard Governance Metadata", prompt)

    def test_diagnose_failure_prompt_handles_empty_lineage_list(self):
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("Order Dash", "Err", "fct_orders", lineage_path=[])
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertNotIn("Upstream Data Lineage Path", prompt)

    def test_diagnose_failure_prompt_handles_multiple_lineage_nodes(self):
        lineage = [
            {"id": "d1", "name": "D1", "type": "dashboard", "owner": "O1", "tier": "T1", "sensitivity": "S1", "description": "desc1"},
            {"id": "m1", "name": "M1", "type": "dbt_model", "owner": "O2", "tier": "T2", "sensitivity": "S2", "description": "desc2"},
        ]
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "ok"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            diagnose_failure("D1", "Err", "M1", lineage_path=lineage)
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertIn("[DASHBOARD] D1", prompt)
        self.assertIn("[DBT_MODEL] M1", prompt)

    def test_diagnose_failure_handles_list_fix_recommendation(self):
        mock_resp = MagicMock()
        mock_resp.content = json.dumps({
            "root_cause": "Join failure",
            "fix_recommendation": ["Step 1", "Step 2"],
        })
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertEqual(res["fix_recommendation"], ["Step 1", "Step 2"])

    def test_diagnose_failure_handles_whitespace_around_json(self):
        mock_resp = MagicMock()
        mock_resp.content = '\n\n  {"root_cause": "Trimmed"}  \n'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertEqual(res["root_cause"], "Trimmed")

    def test_diagnose_failure_handles_null_failure_reason(self):
        mock_resp = MagicMock()
        mock_resp.content = '{"root_cause": "No reason provided"}'
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = mock_resp
            res = diagnose_failure("Order Dash", None, "fct_orders")
            prompt = mock_llm.invoke.call_args[0][0][1].content

        self.assertEqual(res["root_cause"], "No reason provided")
        self.assertIn("Failure Reason: None", prompt)

    def test_diagnose_failure_handles_timeout_exception(self):
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.side_effect = TimeoutError("Request timed out")
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIn("Request timed out", res["root_cause"])
        self.assertEqual(res["confidence_score"], 0.0)

    def test_diagnose_failure_missing_attribute_on_response_handled(self):
        with patch("tools.gemini_tools.llm") as mock_llm:
            mock_llm.invoke.return_value = object()
            res = diagnose_failure("Order Dash", "Err", "fct_orders")

        self.assertIn("Gemini API error", res["root_cause"])


if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pandas as pd
from tools.expectations_tool import generate_mock_dataframe, run_gx_validation


class TestExpectationsTool(unittest.TestCase):
    """Tests for mock DataFrame generation and Great Expectations validation."""

    # ── generate_mock_dataframe tests ─────────────────────────────

    def test_fct_orders_clean_dataframe_shape_and_columns(self):
        df = generate_mock_dataframe("fct_orders", has_failure=False)
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(len(df), 5)
        self.assertEqual(list(df.columns), ["order_id", "customer_id", "status", "total_amount"])

    def test_fct_orders_clean_has_no_nulls_and_positive_amounts(self):
        df = generate_mock_dataframe("fct_orders", has_failure=False)
        self.assertFalse(df["order_id"].isna().any())
        self.assertTrue((df["total_amount"] >= 0).all())
        self.assertTrue(df["status"].isin(["ordered", "shipped", "delivered", "returned"]).all())

    def test_fct_orders_failure_injects_null_invalid_status_and_negative_amount(self):
        df = generate_mock_dataframe("fct_orders", has_failure=True)
        self.assertTrue(df["order_id"].isna().iloc[2])
        self.assertEqual(df["status"].iloc[3], "pending_invalid")
        self.assertEqual(df["total_amount"].iloc[4], -50.0)

    def test_fct_revenue_clean_dataframe_shape_and_columns(self):
        df = generate_mock_dataframe("fct_revenue", has_failure=False)
        self.assertEqual(len(df), 5)
        self.assertEqual(list(df.columns), ["transaction_id", "order_id", "payment_method", "amount"])

    def test_fct_revenue_clean_unique_non_null_transactions(self):
        df = generate_mock_dataframe("fct_revenue", has_failure=False)
        self.assertTrue(df["transaction_id"].is_unique)
        self.assertFalse(df["transaction_id"].isna().any())
        self.assertTrue((df["amount"] >= 0).all())

    def test_fct_revenue_failure_injects_duplicate_null_and_negative_amount(self):
        df = generate_mock_dataframe("fct_revenue", has_failure=True)
        self.assertEqual(df["transaction_id"].iloc[1], "tx_101")
        self.assertTrue(pd.isna(df["transaction_id"].iloc[3]))
        self.assertEqual(df["amount"].iloc[4], -10.0)

    def test_fct_supply_chain_clean_dataframe_shape_and_columns(self):
        df = generate_mock_dataframe("fct_supply_chain", has_failure=False)
        self.assertEqual(len(df), 5)
        self.assertEqual(list(df.columns), ["shipment_id", "carrier", "days_in_transit", "shipment_status"])

    def test_fct_supply_chain_clean_valid_carriers_and_days(self):
        df = generate_mock_dataframe("fct_supply_chain", has_failure=False)
        self.assertTrue(df["carrier"].isin(["FedEx", "UPS", "DHL", "USPS"]).all())
        self.assertTrue((df["days_in_transit"] >= 0).all())

    def test_fct_supply_chain_failure_injects_bad_carrier_negative_days_and_null_id(self):
        df = generate_mock_dataframe("fct_supply_chain", has_failure=True)
        self.assertEqual(df["carrier"].iloc[2], "Carrier_Unknown")
        self.assertEqual(df["days_in_transit"].iloc[3], -2)
        self.assertTrue(pd.isna(df["shipment_id"].iloc[4]))

    def test_unknown_model_clean_fallback_dataframe(self):
        df = generate_mock_dataframe("fct_custom", has_failure=False)
        self.assertEqual(len(df), 3)
        self.assertEqual(list(df.columns), ["id", "status"])
        self.assertFalse(df["id"].isna().any())

    def test_unknown_model_failure_fallback_dataframe(self):
        df = generate_mock_dataframe("fct_custom", has_failure=True)
        self.assertTrue(df["id"].isna().iloc[2])

    # ── Real Great Expectations execution tests ───────────────────

    def test_run_gx_validation_fct_orders_passes_when_clean(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_orders", has_failure=False)
            self.assertTrue(record["success"])
            self.assertEqual(record["total_checks"], 4)
            self.assertEqual(record["passed_checks"], 4)
            self.assertEqual(record["failed_checks"], 0)
            self.assertTrue(os.path.exists(record["report_path"]))

    def test_run_gx_validation_fct_orders_fails_when_corrupted(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_orders", has_failure=True)
            self.assertFalse(record["success"])
            self.assertEqual(record["total_checks"], 4)
            self.assertGreater(record["failed_checks"], 0)
            json.dumps(record, allow_nan=False)

    def test_run_gx_validation_fct_revenue_passes_when_clean(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_revenue", has_failure=False)
            self.assertTrue(record["success"])
            self.assertEqual(record["total_checks"], 3)
            self.assertEqual(record["passed_checks"], 3)

    def test_run_gx_validation_fct_revenue_fails_when_corrupted(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_revenue", has_failure=True)
            self.assertFalse(record["success"])
            self.assertEqual(record["failed_checks"], 3)

    def test_run_gx_validation_fct_supply_chain_passes_when_clean(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_supply_chain", has_failure=False)
            self.assertTrue(record["success"])
            self.assertEqual(record["total_checks"], 3)
            self.assertEqual(record["passed_checks"], 3)

    def test_run_gx_validation_fct_supply_chain_fails_when_corrupted(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_supply_chain", has_failure=True)
            self.assertFalse(record["success"])
            self.assertEqual(record["failed_checks"], 3)

    def test_run_gx_validation_fallback_model_passes_when_clean(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_other", has_failure=False)
            self.assertTrue(record["success"])
            self.assertEqual(record["total_checks"], 1)

    def test_run_gx_validation_fallback_model_fails_when_corrupted(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_other", has_failure=True)
            self.assertFalse(record["success"])
            self.assertEqual(record["failed_checks"], 1)

    def test_run_gx_validation_persists_valid_json_audit_file(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir):
            record = run_gx_validation("fct_orders", has_failure=False)
            with open(record["report_path"], "r") as f:
                saved = json.load(f)
            self.assertEqual(saved["model_name"], "fct_orders")
            self.assertEqual(saved["run_id"], record["run_id"])
            self.assertEqual(len(saved["results"]), 4)

    # ── Mocked GX context tests for parsing & edge cases ──────────

    def _run_with_mocked_gx(self, model_name, checkpoint_success, items, has_failure=False):
        mock_ctx = MagicMock()
        mock_cp = MagicMock()
        mock_cp.run.return_value = SimpleNamespace(
            success=checkpoint_success,
            run_results={"val": {"results": items}},
        )
        mock_ctx.checkpoints.add.return_value = mock_cp
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch("tools.expectations_tool.GX_RUNS_DIR", tmpdir), \
             patch("tools.expectations_tool.gx.get_context", return_value=mock_ctx), \
             patch("tools.expectations_tool.gx.ExpectationSuite", return_value=MagicMock()), \
             patch("tools.expectations_tool.gx.ValidationDefinition", return_value=MagicMock()), \
             patch("tools.expectations_tool.gx.Checkpoint", return_value=mock_cp):
            return run_gx_validation(model_name, has_failure=has_failure), mock_cp

    def test_run_gx_validation_parses_observed_value_directly(self):
        item = SimpleNamespace(
            expectation_config=SimpleNamespace(type="expect_column_min", kwargs={"column": "amount"}),
            success=True,
            result={"observed_value": 10.5},
        )
        rec, _ = self._run_with_mocked_gx("fct_orders", True, [item], has_failure=False)
        self.assertEqual(rec["results"][0]["observed_value"], 10.5)
        self.assertEqual(rec["results"][0]["column"], "amount")

    def test_run_gx_validation_formats_unexpected_count_when_observed_missing(self):
        item = SimpleNamespace(
            expectation_config=SimpleNamespace(type="expect_column_values_to_not_be_null", kwargs={"column": "id"}),
            success=False,
            result={"unexpected_count": 2},
        )
        rec, _ = self._run_with_mocked_gx("fct_orders", False, [item], has_failure=True)
        self.assertEqual(rec["results"][0]["observed_value"], "2 unexpected rows")

    def test_run_gx_validation_observed_value_defaults_to_na(self):
        item = SimpleNamespace(
            expectation_config=SimpleNamespace(type="expect_custom", kwargs={"column": "c"}),
            success=True,
            result={},
        )
        rec, _ = self._run_with_mocked_gx("fct_orders", True, [item])
        self.assertEqual(rec["results"][0]["observed_value"], "N/A")

    def test_run_gx_validation_handles_missing_expectation_config(self):
        item = SimpleNamespace(expectation_config=None, success=True, result={"observed_value": 1})
        rec, _ = self._run_with_mocked_gx("fct_orders", True, [item])
        self.assertEqual(rec["results"][0]["expectation_type"], "unknown")
        self.assertIsNone(rec["results"][0]["column"])

    def test_run_gx_validation_handles_expectation_type_attribute_fallback(self):
        item = SimpleNamespace(
            expectation_config=SimpleNamespace(expectation_type="legacy_exp", kwargs={"column": "col_a"}),
            success=True,
            result=None,
        )
        rec, _ = self._run_with_mocked_gx("fct_orders", True, [item])
        self.assertEqual(rec["results"][0]["expectation_type"], "legacy_exp")
        self.assertEqual(rec["results"][0]["observed_value"], "N/A")

    def test_run_gx_validation_handles_non_dict_kwargs(self):
        item = SimpleNamespace(
            expectation_config=SimpleNamespace(type="exp_t", kwargs="not_a_dict"),
            success=True,
            result={"observed_value": 5},
        )
        rec, _ = self._run_with_mocked_gx("fct_orders", True, [item])
        self.assertIsNone(rec["results"][0]["column"])

    def test_run_gx_validation_counts_mixed_pass_fail(self):
        items = [
            SimpleNamespace(expectation_config=None, success=True, result={"observed_value": 1}),
            SimpleNamespace(expectation_config=None, success=False, result={"unexpected_count": 1}),
            SimpleNamespace(expectation_config=None, success=True, result={"observed_value": 2}),
        ]
        rec, _ = self._run_with_mocked_gx("fct_orders", False, items)
        self.assertEqual(rec["total_checks"], 3)
        self.assertEqual(rec["passed_checks"], 2)
        self.assertEqual(rec["failed_checks"], 1)

    def test_run_gx_validation_run_id_format(self):
        rec, _ = self._run_with_mocked_gx("fct_revenue", True, [])
        self.assertTrue(rec["run_id"].startswith("run_fct_revenue_"))

    def test_run_gx_validation_report_filename_matches_run_id(self):
        rec, _ = self._run_with_mocked_gx("fct_supply_chain", True, [])
        self.assertTrue(rec["report_path"].endswith(f"{rec['run_id']}.json"))

    def test_run_gx_validation_passes_dataframe_to_checkpoint_run(self):
        _, mock_cp = self._run_with_mocked_gx("fct_orders", True, [], has_failure=False)
        call_kwargs = mock_cp.run.call_args[1]
        self.assertIn("dataframe", call_kwargs["batch_parameters"])
        self.assertIsInstance(call_kwargs["batch_parameters"]["dataframe"], pd.DataFrame)


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import patch
from tools.lineage_governance import (
    CATALOG,
    get_governance_metadata,
    get_lineage_path,
)


class TestLineageGovernance(unittest.TestCase):
    """Comprehensive tests for data lineage and governance catalog utilities."""

    def test_catalog_is_non_empty_dict(self):
        self.assertIsInstance(CATALOG, dict)
        self.assertEqual(len(CATALOG), 19)

    def test_all_catalog_entries_have_required_keys(self):
        required = {"id", "name", "type", "owner", "tier", "sensitivity", "description", "upstream"}
        for key, asset in CATALOG.items():
            self.assertEqual(key, asset["id"])
            self.assertTrue(required.issubset(asset.keys()), f"Missing keys in {key}")

    def test_all_upstream_references_exist_in_catalog(self):
        for asset_id, asset in CATALOG.items():
            for up_id in asset["upstream"]:
                self.assertIn(up_id, CATALOG, f"{asset_id} references missing upstream {up_id}")

    def test_all_asset_types_are_valid(self):
        valid_types = {"dashboard", "dataset", "dbt_model", "raw_source"}
        for asset in CATALOG.values():
            self.assertIn(asset["type"], valid_types)

    def test_all_tiers_are_valid(self):
        valid_tiers = {"Tier 1 - Gold", "Tier 2 - Silver", "Tier 3 - Bronze"}
        for asset in CATALOG.values():
            self.assertIn(asset["tier"], valid_tiers)

    def test_raw_sources_have_no_upstream(self):
        for asset in CATALOG.values():
            if asset["type"] == "raw_source":
                self.assertEqual(asset["upstream"], [])

    def test_dashboards_have_exactly_one_upstream_dataset(self):
        for dash_id in ("dashboard_001", "dashboard_002", "dashboard_003"):
            upstream = CATALOG[dash_id]["upstream"]
            self.assertEqual(len(upstream), 1)
            self.assertEqual(CATALOG[upstream[0]]["type"], "dataset")

    def test_get_governance_metadata_dashboard_001(self):
        meta = get_governance_metadata("dashboard_001")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["name"], "Order Lifecycle Executive Dashboard")
        self.assertEqual(meta["owner"], "BI Platform Team")
        self.assertEqual(meta["tier"], "Tier 1 - Gold")
        self.assertEqual(meta["sensitivity"], "Internal")

    def test_get_governance_metadata_dashboard_002(self):
        meta = get_governance_metadata("dashboard_002")
        self.assertEqual(meta["owner"], "Finance Team")
        self.assertEqual(meta["sensitivity"], "Restricted")

    def test_get_governance_metadata_dashboard_003(self):
        meta = get_governance_metadata("dashboard_003")
        self.assertEqual(meta["owner"], "Operations Team")
        self.assertEqual(meta["tier"], "Tier 1 - Gold")

    def test_get_governance_metadata_excludes_upstream_key(self):
        meta = get_governance_metadata("fct_orders")
        self.assertNotIn("upstream", meta)

    def test_get_governance_metadata_stg_customers_pii(self):
        meta = get_governance_metadata("stg_customers")
        self.assertEqual(meta["sensitivity"], "PII / Restricted")
        self.assertEqual(meta["tier"], "Tier 2 - Silver")

    def test_get_governance_metadata_raw_payments(self):
        meta = get_governance_metadata("raw_payments")
        self.assertEqual(meta["owner"], "Stripe Integrations")
        self.assertEqual(meta["type"], "raw_source")

    def test_get_governance_metadata_unknown_returns_none(self):
        self.assertIsNone(get_governance_metadata("nonexistent_asset"))

    def test_get_governance_metadata_empty_string_returns_none(self):
        self.assertIsNone(get_governance_metadata(""))

    def test_get_governance_metadata_none_input_returns_none(self):
        self.assertIsNone(get_governance_metadata(None))

    def test_get_lineage_path_dashboard_001_length_and_order(self):
        path = get_lineage_path("dashboard_001")
        ids = [n["id"] for n in path]
        self.assertEqual(
            ids,
            [
                "dashboard_001",
                "dataset_001",
                "fct_orders",
                "stg_orders",
                "raw_orders",
                "stg_customers",
                "raw_customers",
            ],
        )

    def test_get_lineage_path_dashboard_002_includes_shared_stg_orders(self):
        path = get_lineage_path("dashboard_002")
        ids = [n["id"] for n in path]
        self.assertEqual(
            ids,
            [
                "dashboard_002",
                "dataset_002",
                "fct_revenue",
                "stg_payments",
                "raw_payments",
                "stg_orders",
                "raw_orders",
            ],
        )

    def test_get_lineage_path_dashboard_003_length_and_order(self):
        path = get_lineage_path("dashboard_003")
        ids = [n["id"] for n in path]
        self.assertEqual(
            ids,
            [
                "dashboard_003",
                "dataset_003",
                "fct_supply_chain",
                "stg_shipments",
                "raw_shipments",
                "stg_inventory",
                "raw_inventory",
            ],
        )

    def test_get_lineage_path_starts_with_requested_asset(self):
        for asset_id in CATALOG:
            path = get_lineage_path(asset_id)
            self.assertGreaterEqual(len(path), 1)
            self.assertEqual(path[0]["id"], asset_id)

    def test_get_lineage_path_for_raw_source_returns_single_node(self):
        path = get_lineage_path("raw_orders")
        self.assertEqual(len(path), 1)
        self.assertEqual(path[0]["id"], "raw_orders")

    def test_get_lineage_path_for_fct_orders(self):
        path = get_lineage_path("fct_orders")
        ids = [n["id"] for n in path]
        self.assertEqual(ids, ["fct_orders", "stg_orders", "raw_orders", "stg_customers", "raw_customers"])

    def test_get_lineage_path_unknown_dashboard_returns_empty(self):
        self.assertEqual(get_lineage_path("dashboard_999"), [])

    def test_get_lineage_path_empty_id_returns_empty(self):
        self.assertEqual(get_lineage_path(""), [])

    def test_get_lineage_path_has_no_duplicate_nodes(self):
        for dash_id in ("dashboard_001", "dashboard_002", "dashboard_003"):
            path = get_lineage_path(dash_id)
            ids = [n["id"] for n in path]
            self.assertEqual(len(ids), len(set(ids)))

    def test_get_lineage_path_nodes_contain_metadata_fields(self):
        path = get_lineage_path("dashboard_001")
        for node in path:
            self.assertIn("owner", node)
            self.assertIn("tier", node)
            self.assertIn("sensitivity", node)
            self.assertNotIn("upstream", node)

    def test_get_lineage_path_handles_cycle_gracefully(self):
        cyclic_catalog = {
            "a": {"id": "a", "name": "A", "type": "dashboard", "owner": "O", "tier": "T1", "sensitivity": "I", "description": "d", "upstream": ["b"]},
            "b": {"id": "b", "name": "B", "type": "dataset", "owner": "O", "tier": "T1", "sensitivity": "I", "description": "d", "upstream": ["a"]},
        }
        with patch("tools.lineage_governance.CATALOG", cyclic_catalog):
            path = get_lineage_path("a")
        self.assertEqual([n["id"] for n in path], ["a", "b"])

    def test_get_lineage_path_handles_diamond_dag_without_duplicates(self):
        diamond_catalog = {
            "top": {"id": "top", "name": "Top", "type": "dashboard", "owner": "O", "tier": "T1", "sensitivity": "I", "description": "d", "upstream": ["left", "right"]},
            "left": {"id": "left", "name": "Left", "type": "dbt_model", "owner": "O", "tier": "T2", "sensitivity": "I", "description": "d", "upstream": ["base"]},
            "right": {"id": "right", "name": "Right", "type": "dbt_model", "owner": "O", "tier": "T2", "sensitivity": "I", "description": "d", "upstream": ["base"]},
            "base": {"id": "base", "name": "Base", "type": "raw_source", "owner": "O", "tier": "T3", "sensitivity": "I", "description": "d", "upstream": []},
        }
        with patch("tools.lineage_governance.CATALOG", diamond_catalog):
            path = get_lineage_path("top")
        self.assertEqual([n["id"] for n in path], ["top", "left", "base", "right"])

    def test_get_lineage_path_skips_missing_upstream_id(self):
        broken_catalog = {
            "top": {"id": "top", "name": "Top", "type": "dashboard", "owner": "O", "tier": "T1", "sensitivity": "I", "description": "d", "upstream": ["missing", "ok"]},
            "ok": {"id": "ok", "name": "OK", "type": "raw_source", "owner": "O", "tier": "T3", "sensitivity": "I", "description": "d", "upstream": []},
        }
        with patch("tools.lineage_governance.CATALOG", broken_catalog):
            path = get_lineage_path("top")
        self.assertEqual([n["id"] for n in path], ["top", "ok"])

    def test_datasets_map_to_fact_models(self):
        self.assertEqual(CATALOG["dataset_001"]["upstream"], ["fct_orders"])
        self.assertEqual(CATALOG["dataset_002"]["upstream"], ["fct_revenue"])
        self.assertEqual(CATALOG["dataset_003"]["upstream"], ["fct_supply_chain"])

    def test_fct_revenue_has_two_upstreams(self):
        self.assertEqual(CATALOG["fct_revenue"]["upstream"], ["stg_payments", "stg_orders"])

    def test_fct_supply_chain_has_two_upstreams(self):
        self.assertEqual(CATALOG["fct_supply_chain"]["upstream"], ["stg_shipments", "stg_inventory"])

    def test_stg_shipments_and_inventory_raw_sources(self):
        self.assertEqual(CATALOG["stg_shipments"]["upstream"], ["raw_shipments"])
        self.assertEqual(CATALOG["stg_inventory"]["upstream"], ["raw_inventory"])

    def test_raw_inventory_owner_and_tier(self):
        meta = get_governance_metadata("raw_inventory")
        self.assertEqual(meta["owner"], "Warehouse WMS Server")
        self.assertEqual(meta["tier"], "Tier 3 - Bronze")

    def test_raw_shipments_owner_and_tier(self):
        meta = get_governance_metadata("raw_shipments")
        self.assertEqual(meta["owner"], "Logistics API Integrations")
        self.assertEqual(meta["tier"], "Tier 3 - Bronze")


if __name__ == "__main__":
    unittest.main()

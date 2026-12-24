#!/usr/bin/env python3
"""
what_if_analyzer のユニットテスト

標準ライブラリの unittest のみを使用（ゼロ依存）
"""

import json
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import mock_open, patch

# テスト対象モジュールのパスを追加
sys.path.insert(0, str(Path(__file__).parent.parent))

from what_if_analyzer import (
    DisplayConfigLoader,
    NoisePatternLoader,
    _extract_actual_provider_type,
    build_output,
    contains_arm_reference,
    evaluate_property_change,
    extract_resource_changes,
    extract_resource_type_from_id,
    flatten_property_changes,
    format_azd_style_output,
    get_azd_env_values,
    get_bicep_param_names,
    get_reference_info,
    is_create_false_positive,
    is_main_resource,
    is_readonly_property,
    match_known_default,
    normalize_stack_what_if,
    parse_azure_yaml_layers,
    resolve_parameters_file_placeholders,
    run_what_if,
    search_bicep_source,
)
from what_if_analyzer import (
    main as analyzer_main,
)


class TestEvaluatePropertyChange(unittest.TestCase):
    """evaluate_property_change のテスト"""

    def test_storage_account_kind_change_remains_pending(self) -> None:
        with tempfile.TemporaryDirectory() as bicep_dir:
            output = build_output(
                {
                    "changes": [
                        {
                            "changeType": "Modify",
                            "resourceId": (
                                "/subscriptions/sub/resourceGroups/rg/providers/"
                                "Microsoft.Storage/storageAccounts/st-test"
                            ),
                            "delta": [
                                {
                                    "path": "kind",
                                    "propertyChangeType": "Modify",
                                    "before": "Storage",
                                    "after": "StorageV2",
                                }
                            ],
                        }
                    ]
                },
                template="infra/main.bicep",
                location="japaneast",
                bicep_dir=bicep_dir,
            )
        change = output["changes"][0]["propertyChanges"][0]
        self.assertEqual(change["evaluation"]["status"], "pending")
        self.assertIsNone(change["evaluation"]["reason"])
        self.assertEqual(output["evaluationSummary"]["noise_confirmed"], 0)
        self.assertEqual(output["pendingEvaluations"]["count"], 1)
        text = format_azd_style_output(output)
        self.assertIn("kind", text)
        self.assertNotIn("readOnly", text)

    def test_dce_properties_change_remains_pending(self) -> None:
        with tempfile.TemporaryDirectory() as bicep_dir:
            output = build_output(
                {
                    "changes": [
                        {
                            "changeType": "Modify",
                            "resourceId": (
                                "/subscriptions/sub/resourceGroups/rg/providers/"
                                "Microsoft.Insights/dataCollectionEndpoints/dce-test"
                            ),
                            "delta": [
                                {
                                    "path": "properties",
                                    "propertyChangeType": "Modify",
                                    "before": {
                                        "networkAcls": {
                                            "publicNetworkAccess": "Disabled"
                                        }
                                    },
                                    "after": {
                                        "networkAcls": {
                                            "publicNetworkAccess": "Enabled"
                                        }
                                    },
                                }
                            ],
                        }
                    ]
                },
                template="infra/main.bicep",
                location="japaneast",
                bicep_dir=bicep_dir,
            )
        change = output["changes"][0]["propertyChanges"][0]
        self.assertEqual(change["path"], "properties")
        self.assertEqual(change["evaluation"]["status"], "pending")
        self.assertIsNone(change["evaluation"]["reason"])
        self.assertEqual(output["evaluationSummary"]["noise_confirmed"], 0)
        self.assertEqual(output["pendingEvaluations"]["count"], 1)
        text = format_azd_style_output(output)
        self.assertIn("dce-test", text)
        self.assertIn("properties", text)
        self.assertNotIn("readOnly", text)

    def test_noeffect_returns_noise_confirmed(self) -> None:
        """NoEffect は noise_confirmed を返す"""
        result = evaluate_property_change(
            path="properties.sku.tier",
            change_type="NoEffect",
            before="Standard",
            after="Standard",
        )
        self.assertEqual(result["status"], "noise_confirmed")
        self.assertEqual(result["reason"], "noEffect")
        self.assertEqual(result["confidence"], "high")

    def test_readonly_pattern_does_not_confirm_azure_evaluation(self) -> None:
        """readOnly パターンは Azure の評価と分けて記録する"""
        result = evaluate_property_change(
            path="properties.provisioningState",
            change_type="Modify",
            before="Succeeded",
            after="Updating",
        )
        self.assertEqual(result["status"], "pending")
        self.assertIsNone(result["reason"])
        self.assertIsNone(result["confidence"])

    def test_arm_reference_remains_pending(self) -> None:
        """ARM 参照式だけでは変更が消えることを証明できない"""
        result = evaluate_property_change(
            path="properties.subnetId",
            change_type="Modify",
            before="[reference(resourceId('Microsoft.Network/virtualNetworks', 'vnet'))]",
            after="/subscriptions/.../subnets/default",
        )
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["reason"], "armReference")
        self.assertIsNone(result["confidence"])

    def test_readonly_match_is_exposed_as_local_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as bicep_dir:
            output = build_output(
                {
                    "changes": [
                        {
                            "changeType": "Modify",
                            "resourceId": (
                                "/subscriptions/sub/resourceGroups/rg/providers/"
                                "Microsoft.Example/resources/example"
                            ),
                            "delta": [
                                {
                                    "path": "properties.provisioningState",
                                    "propertyChangeType": "Modify",
                                    "before": "Succeeded",
                                    "after": "Updating",
                                }
                            ],
                        }
                    ]
                },
                template="infra/main.bicep",
                location="japaneast",
                bicep_dir=bicep_dir,
            )
        change = output["changes"][0]["propertyChanges"][0]
        self.assertEqual(change["evaluation"]["status"], "pending")
        self.assertEqual(
            change["localClassification"],
            {
                "category": "readOnlyPattern",
                "status": "candidate",
                "scope": "common",
                "pattern": "^properties\\.provisioningState$",
            },
        )
        self.assertEqual(output["evaluationSummary"]["noise_confirmed"], 0)
        text = format_azd_style_output(output)
        self.assertIn("ローカル readOnly パターン候補", text)
        self.assertNotIn("Azure 自動設定", text)

    def test_configurable_changes_remain_pending_in_output(self) -> None:
        cases = (
            (
                "Microsoft.ContainerService/fleets",
                "properties",
                {},
                {"hubProfile": {"dnsPrefix": "new-hub"}},
                None,
            ),
            (
                "Microsoft.ManagedIdentity/userAssignedIdentities",
                "properties",
                {"isolationScope": "None"},
                {"isolationScope": "Regional"},
                None,
            ),
            (
                "Microsoft.Monitor/accounts",
                "properties",
                {"publicNetworkAccess": "Disabled"},
                {"publicNetworkAccess": "Enabled"},
                None,
            ),
            (
                "Microsoft.OperationalInsights/workspaces/tables",
                "properties.schema",
                {"columns": []},
                {"columns": [{"name": "Message", "type": "string"}]},
                None,
            ),
            (
                "Microsoft.Monitor/accounts",
                "properties.publicNetworkAccess",
                "Disabled",
                "Enabled",
                None,
            ),
            (
                "Microsoft.OperationalInsights/workspaces/tables",
                "properties.schema.columns",
                [],
                [{"name": "Message", "type": "string"}],
                None,
            ),
            (
                "Microsoft.Web/sites/config",
                "properties.name",
                "old-setting",
                "new-setting",
                None,
            ),
            (
                "Microsoft.Network/privateEndpoints",
                "properties.subnet.id",
                "[resourceId('Microsoft.Network/virtualNetworks/subnets', 'vnet', 'old')]",
                "[resourceId('Microsoft.Network/virtualNetworks/subnets', 'vnet', 'new')]",
                "armReference",
            ),
            (
                "Microsoft.Authorization/roleAssignments",
                "properties.principalId",
                "[reference('old-identity').principalId]",
                "[reference('new-identity').principalId]",
                "armReference",
            ),
            (
                "Microsoft.Network/virtualNetworks",
                "properties.customValue",
                "old",
                "[subscription().subscriptionId]",
                "armReference",
            ),
        )
        with tempfile.TemporaryDirectory() as bicep_dir:
            for resource_type, path, before, after, reason in cases:
                with self.subTest(resource_type=resource_type, path=path):
                    provider, *type_segments = resource_type.split("/")
                    resource_path = "/".join(
                        f"{segment}/test-resource" for segment in type_segments
                    )
                    output = build_output(
                        {
                            "changes": [
                                {
                                    "changeType": "Modify",
                                    "resourceId": (
                                        "/subscriptions/sub/resourceGroups/rg/providers/"
                                        f"{provider}/{resource_path}"
                                    ),
                                    "delta": [
                                        {
                                            "path": path,
                                            "propertyChangeType": "Modify",
                                            "before": before,
                                            "after": after,
                                        }
                                    ],
                                }
                            ]
                        },
                        template="infra/main.bicep",
                        location="japaneast",
                        bicep_dir=bicep_dir,
                    )
                    self.assertEqual(
                        output["changes"][0]["resourceType"], resource_type
                    )
                    change = output["changes"][0]["propertyChanges"][0]
                    self.assertEqual(change["evaluation"]["status"], "pending")
                    self.assertEqual(change["evaluation"]["reason"], reason)
                    self.assertEqual(output["evaluationSummary"]["noise_confirmed"], 0)
                    self.assertEqual(output["pendingEvaluations"]["count"], 1)
                    text = format_azd_style_output(output)
                    self.assertIn(path, text)
                    self.assertNotIn("readOnly", text)
                    self.assertNotIn("非表示", text)
                    if reason == "armReference":
                        self.assertIn("ARM 参照式", text)
                        self.assertIn("要確認", text)

    def test_unverified_and_readonly_paths_remain_visible(
        self,
    ) -> None:
        cases = (
            (
                "Microsoft.Monitor/accounts/monitor-test",
                "Microsoft.Monitor/accounts",
                "properties.endpoints",
            ),
            *(
                (
                    "Microsoft.Network/privateEndpoints/pe-test/"
                    "privateDnsZoneGroups/group-test",
                    "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
                    f"properties.privateDnsZoneConfigs.0.{suffix}",
                )
                for suffix in ("etag", "id", "type", "properties.provisioningState")
            ),
            (
                "Microsoft.Network/privateEndpoints/pe-test/"
                "privateDnsZoneGroups/group-test",
                "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
                "properties.provisioningState",
            ),
        )
        with tempfile.TemporaryDirectory() as bicep_dir:
            for resource_path, resource_type, path in cases:
                for nested in (False, True):
                    with self.subTest(path=path, nested=nested):
                        resource_id = (
                            "/subscriptions/11111111-1111-4111-8111-111111111111/"
                            f"resourceGroups/rg-test/providers/{resource_path}"
                        )
                        self.assertEqual(
                            extract_resource_type_from_id(resource_id), resource_type
                        )
                        segments = path.split(".") if nested else [path]
                        delta = {
                            "path": segments[-1],
                            "propertyChangeType": "Modify",
                            "before": "Succeeded",
                            "after": "Updating",
                        }
                        for segment in reversed(segments[:-1]):
                            delta = {
                                "path": segment,
                                "propertyChangeType": "Modify",
                                "children": [delta],
                            }
                        output = build_output(
                            {
                                "changes": [
                                    {
                                        "changeType": "Modify",
                                        "resourceId": resource_id,
                                        "delta": [delta],
                                    }
                                ]
                            },
                            template="infra/main.bicep",
                            location="japaneast",
                            bicep_dir=bicep_dir,
                        )
                        resource = output["changes"][0]
                        self.assertEqual(resource["resourceType"], resource_type)
                        self.assertEqual(len(resource["propertyChanges"]), 1)
                        change = resource["propertyChanges"][0]
                        self.assertEqual(change["path"], path)
                        evaluation = change["evaluation"]
                        text = format_azd_style_output(output)
                        self.assertIn(resource_path.rsplit("/", 1)[-1], text)
                        self.assertNotIn("非表示", text)
                        if path == "properties.provisioningState":
                            self.assertEqual(evaluation["status"], "pending")
                            self.assertIsNone(evaluation["reason"])
                            self.assertIsNone(evaluation["confidence"])
                            self.assertEqual(
                                output["evaluationSummary"]["noise_confirmed"], 0
                            )
                            self.assertEqual(output["pendingEvaluations"]["count"], 1)
                            self.assertIn(f'~ {path}: "Succeeded" -> "Updating"', text)
                            self.assertIn("ローカル readOnly パターン候補", text)
                        else:
                            self.assertEqual(evaluation["status"], "pending")
                            self.assertIsNone(evaluation["reason"])
                            self.assertIsNone(evaluation["confidence"])
                            self.assertEqual(
                                output["evaluationSummary"]["noise_confirmed"], 0
                            )
                            self.assertEqual(output["pendingEvaluations"]["count"], 1)
                            self.assertIn(f'~ {path}: "Succeeded" -> "Updating"', text)
                            self.assertIn("Bicep ソースを検索できませんでした", text)
                            self.assertNotIn("readOnly", text)

    def test_service_group_member_property_evaluations_in_output(self) -> None:
        with tempfile.TemporaryDirectory() as bicep_dir:
            for parent_type in (
                "Microsoft.Cache/redisEnterprise",
                "Microsoft.ContainerRegistry/registries",
                "Microsoft.ContainerService/managedClusters",
                "Microsoft.Insights/components",
                "Microsoft.Monitor/accounts",
                "Microsoft.OperationalInsights/workspaces",
            ):
                for property_name in (
                    "targetTenant",
                    "metadata",
                    "originInformation",
                    "sourceId",
                ):
                    with self.subTest(
                        parent_type=parent_type, property_name=property_name
                    ):
                        path = f"properties.{property_name}"
                        output = build_output(
                            {
                                "changes": [
                                    {
                                        "changeType": "Modify",
                                        "resourceId": (
                                            "/subscriptions/sub/resourceGroups/rg/providers/"
                                            f"{parent_type}/test-parent/providers/"
                                            "Microsoft.Relationships/serviceGroupMember/test-member"
                                        ),
                                        "delta": [
                                            {
                                                "path": path,
                                                "propertyChangeType": "Modify",
                                                "before": "11111111-1111-4111-8111-111111111111",
                                                "after": "22222222-2222-4222-8222-222222222222",
                                            }
                                        ],
                                    }
                                ]
                            },
                            template="infra/main.bicep",
                            location="japaneast",
                            bicep_dir=bicep_dir,
                        )
                        resource = output["changes"][0]
                        self.assertEqual(
                            resource["resourceType"],
                            f"{parent_type}/providers/serviceGroupMember",
                        )
                        change = resource["propertyChanges"][0]
                        self.assertEqual(change["path"], path)
                        evaluation = change["evaluation"]
                        text = format_azd_style_output(output)
                        if property_name == "targetTenant":
                            self.assertIn(path, text)
                            self.assertEqual(evaluation["status"], "pending")
                            self.assertIsNone(evaluation["reason"])
                            self.assertIsNone(evaluation["confidence"])
                            self.assertEqual(
                                output["evaluationSummary"]["noise_confirmed"], 0
                            )
                            self.assertEqual(output["pendingEvaluations"]["count"], 1)
                            self.assertNotIn("readOnly", text)
                        else:
                            self.assertIn(path, text)
                            self.assertIn(
                                '"11111111-1111-4111-8111-111111111111" -> '
                                '"22222222-2222-4222-8222-222222222222"',
                                text,
                            )
                            self.assertEqual(evaluation["status"], "pending")
                            self.assertIsNone(evaluation["reason"])
                            self.assertIsNone(evaluation["confidence"])
                            self.assertEqual(
                                output["evaluationSummary"]["noise_confirmed"], 0
                            )
                            self.assertEqual(output["pendingEvaluations"]["count"], 1)
                            self.assertIn("ローカル readOnly パターン候補", text)

    def test_noeffect_is_azure_evidence_and_readonly_is_a_local_candidate(self) -> None:
        no_effect = evaluate_property_change(
            "properties.subnetId",
            "NoEffect",
            "[reference('old')]",
            "[reference('new')]",
        )
        readonly = evaluate_property_change(
            "properties.provisioningState",
            "Modify",
            "[reference('old')]",
            "[reference('new')]",
        )
        self.assertEqual(no_effect["status"], "noise_confirmed")
        self.assertEqual(no_effect["reason"], "noEffect")
        self.assertEqual(no_effect["confidence"], "high")
        self.assertEqual(readonly["status"], "pending")
        self.assertEqual(readonly["reason"], "armReference")

    def test_unknown_property_returns_pending(self) -> None:
        """不明なプロパティは pending を返す"""
        result = evaluate_property_change(
            path="properties.customProperty",
            change_type="Modify",
            before="old",
            after="new",
        )
        self.assertEqual(result["status"], "pending")
        self.assertIsNone(result["reason"])


class TestIsReadonlyProperty(unittest.TestCase):
    """is_readonly_property のテスト"""

    def test_kind_is_not_common_readonly(self) -> None:
        for resource_type in (
            "",
            "Microsoft.Storage/storageAccounts",
            "Microsoft.Web/sites",
            "Microsoft.Example/resources",
        ):
            with self.subTest(resource_type=resource_type):
                self.assertFalse(is_readonly_property("kind", resource_type))

    def test_provisioning_state_is_readonly(self) -> None:
        """provisioningState は readOnly"""
        self.assertTrue(is_readonly_property("properties.provisioningState"))

    def test_etag_is_readonly(self) -> None:
        """etag は readOnly"""
        self.assertTrue(is_readonly_property("etag"))

    def test_resource_metadata_does_not_match_settings_dictionary(self) -> None:
        for path in ("name", "type", "id", "etag", "systemData.createdAt"):
            with self.subTest(path=path):
                self.assertTrue(is_readonly_property(path))
                self.assertFalse(
                    is_readonly_property(
                        f"properties.{path}", "Microsoft.Web/sites/config"
                    )
                )
                self.assertFalse(is_readonly_property(f"properties.nested.{path}"))

    def test_resource_specific_readonly_is_preserved(self) -> None:
        for resource_type, path in (
            ("Microsoft.ContainerService/managedClusters", "properties.powerState"),
        ):
            with self.subTest(resource_type=resource_type):
                self.assertTrue(is_readonly_property(path, resource_type))
                self.assertFalse(
                    is_readonly_property(path, "Microsoft.Example/resources")
                )

    def test_custom_property_is_not_readonly(self) -> None:
        """カスタムプロパティは readOnly ではない"""
        self.assertFalse(is_readonly_property("properties.customSetting"))


class TestContainsArmReference(unittest.TestCase):
    """contains_arm_reference のテスト"""

    def test_reference_function(self) -> None:
        """reference() 関数を検出"""
        self.assertTrue(contains_arm_reference("[reference(resourceId('...'))]"))

    def test_resourceid_function(self) -> None:
        """resourceId() 関数を検出"""
        self.assertTrue(
            contains_arm_reference(
                "[resourceId('Microsoft.Network/virtualNetworks', 'vnet')]"
            )
        )

    def test_plain_string(self) -> None:
        """通常の文字列は検出しない"""
        self.assertFalse(contains_arm_reference("/subscriptions/xxx/resourceGroups/rg"))

    def test_non_string(self) -> None:
        """文字列以外は False"""
        self.assertFalse(contains_arm_reference(123))
        self.assertFalse(contains_arm_reference(None))
        self.assertFalse(contains_arm_reference({"key": "value"}))


class TestFlattenPropertyChanges(unittest.TestCase):
    """flatten_property_changes のテスト"""

    def test_empty_delta(self) -> None:
        """空の delta は空リストを返す"""
        result = flatten_property_changes(None)
        self.assertEqual(result, [])

        result = flatten_property_changes([])
        self.assertEqual(result, [])

    def test_simple_change(self) -> None:
        """単純な変更を正しくフラット化"""
        delta = [
            {
                "path": "properties.enableRBAC",
                "propertyChangeType": "Modify",
                "before": True,
                "after": False,
            }
        ]
        result = flatten_property_changes(delta)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["path"], "properties.enableRBAC")
        self.assertEqual(result[0]["changeType"], "Modify")

    def test_nested_change(self) -> None:
        """ネストされた変更を正しくフラット化"""
        delta = [
            {
                "path": "properties",
                "propertyChangeType": "Modify",
                "children": [
                    {
                        "path": "addressSpace",
                        "propertyChangeType": "Modify",
                        "children": [
                            {
                                "path": "addressPrefixes",
                                "propertyChangeType": "Modify",
                                "before": ["10.0.0.0/16"],
                                "after": ["10.0.0.0/15"],
                            }
                        ],
                    }
                ],
            }
        ]
        result = flatten_property_changes(delta)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["path"], "properties.addressSpace.addressPrefixes")


class TestExtractResourceChanges(unittest.TestCase):
    """extract_resource_changes のテスト"""

    def test_normalizes_unsupported_extension_resource(self) -> None:
        """Unsupported な extensionResourceId を正規化する"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Unsupported",
                    "resourceId": (
                        "[extensionResourceId("
                        "'/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerRegistry/registries/acrtest', "
                        "'Microsoft.Authorization/roleAssignments', "
                        "guid('/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerRegistry/registries/acrtest', "
                        "reference('/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerService/managedClusters/akstest', "
                        "'2025-06-02-preview').identityProfile.kubeletidentity.objectId, "
                        "'AcrPull'))]"
                    ),
                }
            ]
        }

        result = extract_resource_changes(what_if_result)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["resourceType"],
            "Microsoft.ContainerRegistry/registries/providers/roleAssignments",
        )
        self.assertEqual(result[0]["resourceName"], "<dynamic>")
        self.assertEqual(
            result[0]["resourceId"],
            "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
            "Microsoft.ContainerRegistry/registries/acrtest/providers/"
            "Microsoft.Authorization/roleAssignments/<dynamic>",
        )
        self.assertEqual(
            result[0]["originalResourceId"],
            what_if_result["changes"][0]["resourceId"],
        )

    def test_uses_last_providers_segment_for_nested_extensions(self) -> None:
        """ネストした拡張リソースでも最後の providers を使う"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Unsupported",
                    "resourceId": (
                        "[extensionResourceId("
                        "'/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerService/managedClusters/"
                        "akstest/providers/Microsoft.Chaos/targets/chaosmesh', "
                        "'Microsoft.Authorization/roleAssignments', guid('scope', 'id'))]"
                    ),
                }
            ]
        }

        result = extract_resource_changes(what_if_result)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["resourceType"],
            "Microsoft.Chaos/targets/providers/roleAssignments",
        )
        self.assertEqual(
            result[0]["resourceId"],
            "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
            "Microsoft.ContainerService/managedClusters/akstest/providers/"
            "Microsoft.Chaos/targets/chaosmesh/providers/"
            "Microsoft.Authorization/roleAssignments/<dynamic>",
        )

    def test_keeps_existing_type_for_regular_extension_resource_ids(self) -> None:
        """通常の拡張リソース ID は既存の型抽出を維持する"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Modify",
                    "resourceId": (
                        "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
                        "Microsoft.Network/virtualNetworks/vnettest/subnets/snet-app/"
                        "providers/Microsoft.Authorization/roleAssignments/assignment1"
                    ),
                    "delta": [],
                }
            ]
        }

        result = extract_resource_changes(what_if_result)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["resourceType"],
            "Microsoft.Network/virtualNetworks/subnets/providers/roleAssignments",
        )


class TestNoisePatternLoader(unittest.TestCase):
    """NoisePatternLoader のテスト"""

    def _loader_with_entries(
        self, scope: str, category: str, entries: list[object]
    ) -> NoisePatternLoader:
        loader = NoisePatternLoader()
        if scope == "common":
            loader._data = {"common": {category: entries}}
        else:
            loader._data = {
                "resource_types": {"Microsoft.Test/resources": {category: entries}}
            }
        return loader

    def test_rejects_non_string_pattern_fields(self) -> None:
        """不正な文字列型にはカテゴリ、リソース型、添字、フィールドを示す"""
        for scope, category, field in (
            ("common", "readonly_patterns", None),
            ("common", "auto_managed_patterns", "pattern"),
            ("common", "custom_patterns", "pattern"),
            ("resource_types.Microsoft.Test/resources", "readonly_patterns", None),
            (
                "resource_types.Microsoft.Test/resources",
                "auto_managed_patterns",
                "pattern",
            ),
            ("resource_types.Microsoft.Test/resources", "custom_patterns", "pattern"),
            ("resource_types.Microsoft.Test/resources", "known_defaults", "path"),
        ):
            for value in (None, 42, True, [], {}):
                with self.subTest(scope=scope, category=category, value=value):
                    valid = {field: "valid"} if field else "valid"
                    invalid = {field: value} if field else value
                    loader = self._loader_with_entries(
                        scope, category, [valid, invalid]
                    )
                    with self.assertRaises(ValueError) as error:
                        loader._validate_patterns()
                    location = f"{scope}.{category}[1]"
                    if field:
                        location += f".{field}"
                    self.assertIn(location, str(error.exception))
                    self.assertIn("文字列が必要", str(error.exception))

    def test_rejects_missing_fields_and_non_object_entries(self) -> None:
        """辞書でない項目や必須文字列の欠落を読み飛ばさない"""
        for scope, category, field in (
            ("common", "auto_managed_patterns", "pattern"),
            ("common", "custom_patterns", "pattern"),
            (
                "resource_types.Microsoft.Test/resources",
                "auto_managed_patterns",
                "pattern",
            ),
            ("resource_types.Microsoft.Test/resources", "custom_patterns", "pattern"),
            ("resource_types.Microsoft.Test/resources", "known_defaults", "path"),
        ):
            for item in (None, "pattern", [], {}):
                with self.subTest(scope=scope, category=category, item=item):
                    loader = self._loader_with_entries(scope, category, [item])
                    with self.assertRaises(ValueError) as error:
                        loader._validate_patterns()
                    self.assertIn(
                        f"{scope}.{category}[0].{field}", str(error.exception)
                    )

    def test_valid_patterns_keep_values_and_prefix_warning_scope(self) -> None:
        """型別 prefix と共通の辞書形式パターンだけを警告する"""
        for scope in ("common", "resource_types.Microsoft.Test/resources"):
            for category, field, normal, prefixed in (
                ("readonly_patterns", None, "^state$", "^properties\\.state$"),
                ("auto_managed_patterns", "pattern", "^state$", "^properties\\.state$"),
                ("custom_patterns", "pattern", "^state$", "^properties\\.state$"),
                ("known_defaults", "path", "state", "properties.state"),
            ):
                for value in (normal, prefixed, ""):
                    with self.subTest(scope=scope, category=category, value=value):
                        entry = (
                            {field: value, "value": True, "description": "説明"}
                            if field
                            else value
                        )
                        loader = self._loader_with_entries(scope, category, [entry])
                        should_warn = value == prefixed and not (
                            scope == "common"
                            and category in ("readonly_patterns", "known_defaults")
                        )
                        if should_warn:
                            with self.assertLogs(
                                "what_if_analyzer", level="WARNING"
                            ) as logs:
                                loader._validate_patterns()
                            self.assertEqual(len(logs.records), 3)
                            self.assertIn(
                                f"{scope}.{category}[0]", logs.records[1].getMessage()
                            )
                        else:
                            with self.assertNoLogs("what_if_analyzer", level="WARNING"):
                                loader._validate_patterns()
                        resource_type = (
                            "" if scope == "common" else "Microsoft.Test/resources"
                        )
                        if category == "readonly_patterns":
                            self.assertEqual(
                                loader.get_readonly_patterns(resource_type), [value]
                            )
                        elif category == "known_defaults":
                            self.assertEqual(
                                loader.get_known_defaults(resource_type),
                                [(value, True, "説明")],
                            )
                        else:
                            getter = (
                                loader.get_auto_managed_patterns
                                if category == "auto_managed_patterns"
                                else loader.get_custom_patterns
                            )
                            self.assertEqual(getter(resource_type), [(value, "説明")])

    def test_common_readonly_full_path_is_valid(self) -> None:
        """共通 readonly の properties. フルパスは警告せず照合できる"""
        loader = self._loader_with_entries(
            "common", "readonly_patterns", ["^properties\\.provisioningState$"]
        )
        with self.assertNoLogs("what_if_analyzer", level="WARNING"):
            patterns = loader.get_readonly_patterns()
            loader._validate_patterns()
        self.assertEqual(patterns, ["^properties\\.provisioningState$"])
        with patch("what_if_analyzer.get_pattern_loader", return_value=loader):
            self.assertTrue(is_readonly_property("properties.provisioningState"))

    def test_invalid_loaded_patterns_are_not_cached_or_replaced_with_fallback(
        self,
    ) -> None:
        """検証エラーは伝播し、再読み込みでも不正データを返さない"""
        data = {"common": {"custom_patterns": [{"pattern": 42}]}}
        loader = NoisePatternLoader()
        with patch("builtins.open", mock_open(read_data=json.dumps(data))) as opened:
            for _ in range(2):
                with self.assertRaisesRegex(
                    ValueError, r"common\.custom_patterns\[0\]\.pattern"
                ):
                    loader.get_custom_patterns()
                self.assertIsNone(loader._data)
            self.assertEqual(opened.call_count, 2)

    def test_invalid_json_returns_empty(self) -> None:
        """JSON 構文エラー時の既存 fallback を維持する"""
        loader = NoisePatternLoader()
        with (
            patch("builtins.open", mock_open(read_data="{")),
            self.assertLogs("what_if_analyzer", level="WARNING"),
        ):
            self.assertEqual(loader.get_readonly_patterns(), [])

    def test_load_default_patterns(self) -> None:
        """デフォルトパターンを読み込める"""
        loader = NoisePatternLoader()
        readonly = loader.get_readonly_patterns()
        self.assertIn("^properties\\.provisioningState$", readonly)

    def test_load_custom_patterns(self) -> None:
        """カスタムパターンを読み込める"""
        loader = NoisePatternLoader()
        custom = loader.get_custom_patterns()
        # 共通の tags パターンが存在するはず
        patterns = [p[0] for p in custom]
        self.assertTrue(any("tags" in p for p in patterns))

    def test_missing_file_returns_empty(self) -> None:
        """存在しないファイルは空の辞書を返す"""
        loader = NoisePatternLoader("/nonexistent/path.json")
        readonly = loader.get_readonly_patterns()
        self.assertEqual(readonly, [])


class TestDisplayConfigLoader(unittest.TestCase):
    """DisplayConfigLoader のテスト"""

    def test_load_display_names(self) -> None:
        """表示名を読み込める"""
        loader = DisplayConfigLoader()
        names = loader.get_display_names()
        self.assertEqual(
            names.get("Microsoft.ContainerService/managedClusters"),
            "AKS Managed Cluster",
        )

    def test_load_filtered_types(self) -> None:
        """フィルタリング対象を読み込める"""
        loader = DisplayConfigLoader()
        filtered = loader.get_filtered_types()
        self.assertIn("microsoft.authorization/roleassignments", filtered)

    def test_missing_file_returns_empty(self) -> None:
        """存在しないファイルは空を返す"""
        loader = DisplayConfigLoader("/nonexistent/path.json")
        names = loader.get_display_names()
        self.assertEqual(names, {})


class TestMatchKnownDefault(unittest.TestCase):
    def test_only_exact_path_and_value_match(self) -> None:
        defaults = [
            ("enableRBAC", True, "RBAC default"),
            ("networkProfile.ipFamilies", ["IPv4"], "IPv4 default"),
        ]
        for path, value, expected in (
            ("enableRBAC", True, "RBAC default"),
            ("enableRBAC", False, None),
            ("enableRBAC", None, None),
            ("enableRBAC", 1, None),
            ("otherenableRBAC", True, None),
            ("nested.enableRBAC", True, None),
            ("networkProfile.ipFamilies", ["IPv4"], "IPv4 default"),
            ("ipFamilies", ["IPv4"], None),
            ("other.networkProfile.ipFamilies", ["IPv4"], None),
        ):
            with self.subTest(path=path, value=value):
                self.assertEqual(match_known_default(path, value, defaults), expected)


class TestGetReferenceInfo(unittest.TestCase):
    """get_reference_info のテスト"""

    def test_custom_tags_returns_warning(self) -> None:
        """tags.* は警告を返す"""
        result = get_reference_info(
            path="tags.Environment",
            before="dev",
            after="prod",
            bicep_definition={"status": "noMatch"},
        )
        self.assertIn("⚠️", result)

    def test_readonly_pattern_is_not_claimed_as_azure_confirmation(self) -> None:
        result = get_reference_info(
            path="properties.provisioningState",
            before="Succeeded",
            after="Updating",
            bicep_definition={"status": "noMatch"},
        )
        self.assertNotIn("🔒", result)
        self.assertNotIn("Azure 自動設定", result)

    def test_single_bicep_search_match_is_presented_as_candidate(self) -> None:
        result = get_reference_info(
            path="properties.customSetting",
            before="old",
            after="new",
            bicep_definition={
                "status": "singleMatch",
                "file": "main.bicep",
                "line": 42,
            },
        )
        self.assertIn("Bicep 検索候補", result)
        self.assertIn("値の流れは未確認", result)

    def test_unknown_returns_question(self) -> None:
        """未分類は❓を返す"""
        result = get_reference_info(
            path="properties.unknownProperty",
            before="old",
            after="new",
            bicep_definition={"status": "noMatch"},
        )
        self.assertIn("❓", result)

    def test_bicep_search_statuses_do_not_claim_definition_presence(self) -> None:
        with tempfile.TemporaryDirectory() as bicep_dir:
            path = Path(bicep_dir) / "main.bicep"
            path.write_text(
                "resource item 'Microsoft.Example/items@2024-01-01' = {\n"
                "  name: 'item'\n"
                "  properties: {\n"
                "    desiredValue: 'configured'\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            one_match = search_bicep_source(
                "properties.desiredValue", bicep_dir, "Microsoft.Example/items"
            )
            no_match = search_bicep_source(
                "properties.otherValue", bicep_dir, "Microsoft.Example/items"
            )
            not_searched = search_bicep_source(
                "properties.desiredValue", bicep_dir, "Microsoft.Example/other"
            )

        self.assertEqual(one_match["status"], "singleMatch")
        self.assertEqual(no_match["status"], "noMatch")
        self.assertEqual(not_searched["status"], "notSearched")

    def test_aks_nginx_mode_returns_warning(self) -> None:
        """自動管理候補は適用条件の確認を促す"""
        result = get_reference_info(
            path="properties.ingressProfile.webAppRouting.nginx.mode",
            before="Enabled",
            after=None,
            bicep_definition={"status": "noMatch"},
            resource_type="Microsoft.ContainerService/managedClusters",
        )
        self.assertIn("⚠️", result)
        self.assertIn("要確認", result)

    def test_extension_generated_properties_return_warning(self) -> None:
        """生成プロパティの候補もパス一致だけでは断定しない"""
        resource_type = (
            "Microsoft.ContainerService/managedClusters/providers/extensions"
        )
        for path in ("aksAssignedIdentity", "extensionState", "managementDetails"):
            with self.subTest(path=path):
                result = get_reference_info(
                    path=f"properties.{path}",
                    before={"value": "generated"},
                    after=None,
                    bicep_definition={"status": "noMatch"},
                    resource_type=resource_type,
                )
                self.assertIn("⚠️", result)
                self.assertIn("要確認", result)

    def test_auto_managed_candidates_do_not_claim_equivalence(self) -> None:
        for resource_type, path, before, after in (
            ("Microsoft.Insights/scheduledQueryRules", "windowSize", "PT60M", "PT30M"),
            (
                "Microsoft.Insights/diagnosticSettings",
                "logs.0",
                {"enabled": False},
                {"enabled": True},
            ),
            (
                "Microsoft.Chaos/experiments",
                "steps.0.branches.0.actions.0.parameters.0.value",
                '{"mode":"one"}',
                '{"mode":"all"}',
            ),
            (
                "Microsoft.ContainerService/managedClusters",
                "agentPoolProfiles.0.count",
                2,
                4,
            ),
            (
                "Microsoft.Storage/storageAccounts/blobServices",
                "properties",
                {},
                {"deleteRetentionPolicy": {"enabled": True, "days": 7}},
            ),
        ):
            for bicep_status in (
                "singleMatch",
                "multipleMatches",
                "noMatch",
                "notSearched",
            ):
                with self.subTest(
                    resource_type=resource_type, bicep_status=bicep_status
                ):
                    full_path = path if path == "properties" else f"properties.{path}"
                    result = get_reference_info(
                        full_path,
                        before,
                        after,
                        {"status": bicep_status},
                        resource_type,
                    )
                    self.assertIn("⚠️", result)
                    self.assertIn("適用条件と変更内容は要確認", result)
                    self.assertNotIn("📘", result)
                    self.assertNotIn("値は等価", result)
                    self.assertNotIn("ノイズ", result)
                    evaluation = evaluate_property_change(
                        full_path, "Modify", before, after, resource_type
                    )
                    self.assertEqual(evaluation["status"], "pending")

    def test_known_default_identifies_matching_side(self) -> None:
        for before, after, before_matches, after_matches in (
            (True, False, True, False),
            (False, True, False, True),
            (True, True, True, True),
            (True, None, True, False),
            (None, True, False, True),
            (None, None, False, False),
            (False, False, False, False),
        ):
            with self.subTest(before=before, after=after):
                result = get_reference_info(
                    "properties.enableRBAC",
                    before,
                    after,
                    {"status": "noMatch"},
                    "Microsoft.ContainerService/managedClusters",
                )
                self.assertEqual("変更前が既定値" in result, before_matches)
                self.assertEqual("変更後が既定値" in result, after_matches)
                self.assertEqual("📘" in result, before_matches or after_matches)
                evaluation = evaluate_property_change(
                    "properties.enableRBAC",
                    "Modify",
                    before,
                    after,
                    "Microsoft.ContainerService/managedClusters",
                )
                self.assertEqual(evaluation["status"], "pending")

    def test_extension_auto_upgrade_mode_returns_warning(self) -> None:
        """AKS 拡張機能の autoUpgradeMode は要確認として扱う"""
        resource_type = (
            "Microsoft.ContainerService/managedClusters/providers/extensions"
        )
        for before, after in (("compatible", None), ("compatible", "patch")):
            with self.subTest(before=before, after=after):
                result = get_reference_info(
                    path="properties.autoUpgradeMode",
                    before=before,
                    after=after,
                    bicep_definition={"status": "noMatch"},
                    resource_type=resource_type,
                )
                self.assertIn("⚠️", result)

    def test_extension_scope_returns_warning(self) -> None:
        """AKS 拡張機能の scope は要確認として扱う"""
        result = get_reference_info(
            path="properties.scope",
            before={"cluster": {"releaseNamespace": "gadget"}},
            after=None,
            bicep_definition={"status": "noMatch"},
            resource_type=(
                "Microsoft.ContainerService/managedClusters/providers/extensions"
            ),
        )
        self.assertIn("⚠️", result)

    def test_sli_window_size_returns_warning(self) -> None:
        """SLI の windowSizeMinutes は要確認として扱う"""
        result = get_reference_info(
            path=(
                "properties.sliProperties.goodSignals.signalSources.0."
                "temporalAggregation.windowSizeMinutes"
            ),
            before=None,
            after=5,
            bicep_definition={"status": "singleMatch"},
            resource_type="Microsoft.Management/serviceGroups/providers/slis",
        )
        self.assertIn("⚠️", result)


class TestFormatAzdStyleOutput(unittest.TestCase):
    """format_azd_style_output のテスト"""

    def test_filtered_prometheus_rule_group_modify_is_visible(self) -> None:
        """filtered_resource_types 対象でも Modify は text 出力に表示する"""
        output_data = {
            "changes": [
                {
                    "operation": "Modify",
                    "resourceId": (
                        "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
                        "Microsoft.AlertsManagement/prometheusRuleGroups/"
                        "app-operational-alerts"
                    ),
                    "resourceType": "Microsoft.AlertsManagement/prometheusRuleGroups",
                    "resourceName": "app-operational-alerts",
                    "propertyChanges": [
                        {
                            "changeType": "Modify",
                            "path": "properties.rules.0.expression",
                            "before": "old-expression",
                            "after": "new-expression",
                            "referenceInfo": "❓ 未分類。確認推奨",
                        }
                    ],
                    "likelyFalsePositive": False,
                }
            ]
        }

        result = format_azd_style_output(output_data)

        self.assertIn("Modify", result)
        self.assertIn("Prometheus Rule Group", result)
        self.assertIn("app-operational-alerts", result)
        self.assertIn("properties.rules.0.expression", result)
        self.assertIn('"old-expression" -> "new-expression"', result)
        self.assertIn("適用可否の判定ではありません", result)

    def test_readonly_property_is_separated_without_hiding_configuration(
        self,
    ) -> None:
        """readOnly 差分も値と分類を表示し、設定差分を保持する"""
        output_data = {
            "changes": [
                {
                    "operation": "Modify",
                    "resourceType": "Microsoft.Example/resources",
                    "resourceName": "example",
                    "propertyChanges": [
                        {
                            "changeType": "Modify",
                            "path": "properties.provisioningState",
                            "before": "Succeeded",
                            "after": "Updating",
                            "localClassification": {
                                "category": "readOnlyPattern",
                                "status": "candidate",
                                "scope": "common",
                                "pattern": "^properties\\.provisioningState$",
                            },
                        },
                        {
                            "changeType": "Delete",
                            "path": "properties.networkAccess",
                            "before": "Private",
                            "after": None,
                            "evaluation": {
                                "status": "pending",
                                "reason": None,
                            },
                        },
                    ],
                }
            ]
        }

        result = format_azd_style_output(output_data)

        self.assertIn('"Private" -> null', result)
        self.assertIn("properties.networkAccess", result)
        self.assertIn('"Succeeded" -> "Updating"', result)
        self.assertIn("properties.provisioningState", result)
        self.assertIn("ローカル readOnly パターン候補", result)
        self.assertNotIn("Azure 自動設定", result)

    def test_stack_summary_surfaces_potential_deletes_and_diagnostics(self) -> None:
        """Stack の操作件数、削除確度、診断をプロパティ差分より先に示す"""
        output_data = {
            "summary": {
                "create": 0,
                "modify": 1,
                "delete": 2,
                "detach": 0,
                "unsupported": 1,
                "noChange": 0,
                "ignore": 0,
            },
            "changes": [
                {
                    "operation": "Delete",
                    "resourceType": "Microsoft.Example/resources",
                    "resourceName": "potential-one",
                    "stack": {"changeCertainty": "potential"},
                    "propertyChanges": [],
                },
                {
                    "operation": "Delete",
                    "resourceType": "Microsoft.Example/resources",
                    "resourceName": "potential-two",
                    "stack": {"changeCertainty": "potential"},
                    "propertyChanges": [],
                },
                {
                    "operation": "Unsupported",
                    "resourceType": "Microsoft.Example/resources",
                    "resourceName": "unsupported",
                    "stack": {"changeCertainty": "definite"},
                    "propertyChanges": [],
                },
            ],
            "stack": {
                "diagnostics": [
                    {
                        "level": "warning",
                        "code": "ShortCircuitedResourceId",
                        "message": "Result is non-deterministic.",
                    }
                ]
            },
        }

        result = format_azd_style_output(output_data)

        self.assertIn("Summary: Modify 1, Delete 2, Unsupported 1", result)
        self.assertIn("Delete certainty: potential 2", result)
        self.assertIn(
            "Stack diagnostic (WARNING, ShortCircuitedResourceId): "
            "Result is non-deterministic.",
            result,
        )

    def test_filtered_prometheus_rule_group_nochange_is_hidden(self) -> None:
        """filtered_resource_types 対象の NoChange は引き続き非表示にする"""
        output_data = {
            "changes": [
                {
                    "operation": "NoChange",
                    "resourceId": (
                        "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
                        "Microsoft.AlertsManagement/prometheusRuleGroups/"
                        "app-operational-alerts"
                    ),
                    "resourceType": "Microsoft.AlertsManagement/prometheusRuleGroups",
                    "resourceName": "app-operational-alerts",
                    "propertyChanges": [],
                }
            ]
        }

        result = format_azd_style_output(output_data)

        self.assertEqual(
            result.strip(),
            "Resources:\n※ What-if の予測結果です。適用可否の判定ではありません。",
        )

    def test_filtered_nochange_or_ignore_with_property_changes_is_visible(self) -> None:
        for operation in ("NoChange", "Ignore"):
            with self.subTest(operation=operation):
                output_data = {
                    "changes": [
                        {
                            "operation": operation,
                            "resourceId": (
                                "/subscriptions/sub/resourceGroups/rg/providers/"
                                "Microsoft.AlertsManagement/prometheusRuleGroups/rules"
                            ),
                            "resourceType": (
                                "Microsoft.AlertsManagement/prometheusRuleGroups"
                            ),
                            "resourceName": "rules",
                            "propertyChanges": [
                                {
                                    "changeType": "NoEffect",
                                    "path": "properties.value",
                                    "before": "old",
                                    "after": "new",
                                }
                            ],
                        }
                    ]
                }

                text = format_azd_style_output(output_data)
                self.assertIn("rules", text)
                self.assertIn("properties.value", text)
                self.assertIn('"old" -> "new"', text)
                self.assertIn("Azure changeType=NoEffect", text)

    def test_filters_known_acr_acrpull_unsupported(self) -> None:
        """既知の ACR AcrPull Unsupported だけを非表示にする"""
        output_data = {
            "changes": [
                {
                    "operation": "Unsupported",
                    "resourceId": (
                        "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
                        "Microsoft.ContainerRegistry/registries/acrtest/providers/"
                        "Microsoft.Authorization/roleAssignments/<dynamic>"
                    ),
                    "resourceType": (
                        "Microsoft.ContainerRegistry/registries/providers/"
                        "roleAssignments"
                    ),
                    "originalResourceId": (
                        "[extensionResourceId("
                        "'/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerRegistry/registries/acrtest', "
                        "'Microsoft.Authorization/roleAssignments', "
                        "guid('scope', reference('aks', '2025-06-02-preview')."
                        "identityProfile.kubeletidentity.objectId, 'AcrPull'))]"
                    ),
                    "resourceName": "<dynamic>",
                    "propertyChanges": [],
                }
            ]
        }

        result = format_azd_style_output(output_data)

        self.assertEqual(
            result.strip(),
            "Resources:\n※ What-if の予測結果です。適用可否の判定ではありません。",
        )

    def test_filters_acr_role_assignment_by_provider_type(self) -> None:
        """ACR の拡張リソース role assignment は実際のプロバイダー型でフィルタされる"""
        output_data = {
            "changes": [
                {
                    "operation": "Unsupported",
                    "resourceId": (
                        "/subscriptions/test-sub/resourceGroups/test-rg/providers/"
                        "Microsoft.ContainerRegistry/registries/acrtest/providers/"
                        "Microsoft.Authorization/roleAssignments/<dynamic>"
                    ),
                    "resourceType": (
                        "Microsoft.ContainerRegistry/registries/providers/"
                        "roleAssignments"
                    ),
                    "originalResourceId": (
                        "[extensionResourceId("
                        "'/subscriptions/test-sub/resourceGroups/test-rg/"
                        "providers/Microsoft.ContainerRegistry/registries/acrtest', "
                        "'Microsoft.Authorization/roleAssignments', "
                        "guid('scope', 'pipeline-sp-id', 'AcrPush'))]"
                    ),
                    "resourceName": "<dynamic>",
                    "propertyChanges": [],
                }
            ]
        }

        result = format_azd_style_output(output_data)

        # 拡張リソース型マッチングにより Microsoft.Authorization/roleAssignments として
        # filtered_resource_types にマッチしフィルタされる
        self.assertEqual(
            result.strip(),
            "Resources:\n※ What-if の予測結果です。適用可否の判定ではありません。",
        )


class TestExtractActualProviderType(unittest.TestCase):
    """_extract_actual_provider_type のテスト"""

    def test_extension_resource_role_assignment(self) -> None:
        """AKS スコープのロールアサインメントから実際のプロバイダー型を抽出"""
        resource_id = (
            "/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.ContainerService/managedClusters/aks-test/providers/"
            "Microsoft.Authorization/roleAssignments/guid-123"
        )
        result = _extract_actual_provider_type(resource_id)
        self.assertEqual(result, "Microsoft.Authorization/roleAssignments")

    def test_regular_resource(self) -> None:
        """通常リソースはプロバイダー型をそのまま返す"""
        resource_id = (
            "/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.Chaos/experiments/exp-aks-test"
        )
        result = _extract_actual_provider_type(resource_id)
        self.assertEqual(result, "Microsoft.Chaos/experiments")

    def test_empty_resource_id(self) -> None:
        """空の ID は None を返す"""
        self.assertIsNone(_extract_actual_provider_type(""))


class TestIsMainResourceExtensionType(unittest.TestCase):
    """is_main_resource の拡張リソース型マッチングテスト"""

    def test_aks_scoped_role_assignment_is_filtered(self) -> None:
        """AKS スコープのロールアサインメントはフィルタされる"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.ContainerService/managedClusters/providers/roleAssignments",
            "resourceId": (
                "/subscriptions/sub/resourceGroups/rg/providers/"
                "Microsoft.ContainerService/managedClusters/aks-test/providers/"
                "Microsoft.Authorization/roleAssignments/guid-123"
            ),
            "resourceName": "guid-123",
        }
        self.assertFalse(is_main_resource(change))

    def test_chaos_experiment_is_not_filtered(self) -> None:
        """Chaos experiments はフィルタされない（主要ワークロードリソース）"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Chaos/experiments",
            "resourceId": (
                "/subscriptions/sub/resourceGroups/rg/providers/"
                "Microsoft.Chaos/experiments/exp-aks-pod-failure"
            ),
            "resourceName": "exp-aks-pod-failure",
        }
        self.assertTrue(is_main_resource(change))


class TestIsCreateFalsePositiveWithPattern(unittest.TestCase):
    """is_create_false_positive のパターンマッチテスト（resourceType 対応）"""

    def test_chaos_experiment_create_is_false_positive_by_pattern(self) -> None:
        """Chaos experiments の Create はパターン B で false positive 判定"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Chaos/experiments",
            "resourceName": "exp-aks-pod-failure",
            "resourceId": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Chaos/experiments/exp-aks-pod-failure",
            "beforeState": None,
            "afterState": {"type": "Microsoft.Chaos/experiments"},
            "propertyChanges": [],
        }
        self.assertTrue(is_create_false_positive(change))

    def test_non_matching_create_is_not_false_positive(self) -> None:
        """パターンにマッチしない Create は false positive ではない"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Network/virtualNetworks",
            "resourceName": "vnet-test",
            "resourceId": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Network/virtualNetworks/vnet-test",
            "beforeState": None,
            "afterState": {"type": "Microsoft.Network/virtualNetworks"},
            "propertyChanges": [],
        }
        self.assertFalse(is_create_false_positive(change))


class TestIsCreateFalsePositive(unittest.TestCase):
    """is_create_false_positive のテスト"""

    def test_create_with_null_before_and_after_is_false_positive(self) -> None:
        """before/after 両方 null の Create は false positive"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Chaos/experiments",
            "resourceName": "exp-aks-pod-failure",
            "resourceId": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Chaos/experiments/exp-aks-pod-failure",
            "beforeState": None,
            "afterState": None,
            "propertyChanges": [],
        }
        self.assertTrue(is_create_false_positive(change))

    def test_create_with_after_state_is_not_false_positive(self) -> None:
        """after がある Create でパターン外のリソースは正当な新規作成"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Network/virtualNetworks",
            "resourceName": "vnet-new",
            "resourceId": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Network/virtualNetworks/vnet-new",
            "beforeState": None,
            "afterState": {
                "type": "Microsoft.Network/virtualNetworks",
                "name": "vnet-new",
            },
            "propertyChanges": [],
        }
        self.assertFalse(is_create_false_positive(change))

    def test_modify_operation_is_not_false_positive(self) -> None:
        """Modify 操作は false positive 判定の対象外"""
        change = {
            "operation": "Modify",
            "resourceType": "Microsoft.ContainerService/managedClusters",
            "resourceName": "aks-test",
            "resourceId": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.ContainerService/managedClusters/aks-test",
            "beforeState": None,
            "afterState": None,
            "propertyChanges": [],
        }
        self.assertFalse(is_create_false_positive(change))

    def test_create_with_before_state_is_not_false_positive(self) -> None:
        """before がある Create は false positive ではない"""
        change = {
            "operation": "Create",
            "resourceType": "Microsoft.Authorization/roleAssignments",
            "resourceName": "role-1",
            "resourceId": "/subscriptions/sub/providers/Microsoft.Authorization/roleAssignments/role-1",
            "beforeState": {"type": "Microsoft.Authorization/roleAssignments"},
            "afterState": None,
            "propertyChanges": [],
        }
        self.assertFalse(is_create_false_positive(change))


class TestExtractResourceChangesWithFalsePositive(unittest.TestCase):
    """extract_resource_changes の false positive フラグテスト"""

    def test_create_with_null_state_gets_flagged(self) -> None:
        """before/after null の Create に likelyFalsePositive フラグが付く"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Create",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Chaos/experiments/exp-aks-pod-failure"
                    ),
                }
            ]
        }
        result = extract_resource_changes(what_if_result)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["likelyFalsePositive"])

    def test_create_with_after_state_not_flagged(self) -> None:
        """after がありパターン外の Create には likelyFalsePositive フラグが付かない"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Create",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Network/virtualNetworks/vnet-new"
                    ),
                    "after": {
                        "type": "Microsoft.Network/virtualNetworks",
                        "name": "vnet-new",
                    },
                }
            ]
        }
        result = extract_resource_changes(what_if_result)
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0]["likelyFalsePositive"])

    def test_modify_not_flagged(self) -> None:
        """Modify 操作には likelyFalsePositive フラグが付かない"""
        what_if_result = {
            "changes": [
                {
                    "changeType": "Modify",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.ContainerService/managedClusters/aks-test"
                    ),
                    "delta": [],
                }
            ]
        }
        result = extract_resource_changes(what_if_result)
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0]["likelyFalsePositive"])


class TestFormatAzdStyleOutputFalsePositive(unittest.TestCase):
    """誤検知候補の Create も表示して注意を促すテスト"""

    def test_possible_false_positive_create_shown_with_warning(self) -> None:
        """誤検知候補もリソース名と要確認注記を表示する"""
        output_data = {
            "changes": [
                {
                    "operation": "Create",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Chaos/experiments/exp-aks-pod-failure"
                    ),
                    "resourceType": "Microsoft.Chaos/experiments",
                    "resourceName": "exp-aks-pod-failure",
                    "propertyChanges": [],
                    "likelyFalsePositive": True,
                    "beforeState": None,
                    "afterState": None,
                },
                {
                    "operation": "Modify",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.ContainerService/managedClusters/aks-test"
                    ),
                    "resourceType": "Microsoft.ContainerService/managedClusters",
                    "resourceName": "aks-test",
                    "propertyChanges": [],
                    "likelyFalsePositive": False,
                    "beforeState": {},
                    "afterState": {},
                },
            ]
        }
        result = format_azd_style_output(output_data)
        self.assertIn("Create", result)
        self.assertIn("exp-aks-pod-failure", result)
        self.assertIn("aks-test", result)
        self.assertIn("誤検知の可能性", result)
        self.assertIn("要確認", result)
        self.assertNotIn("非表示", result)

    def test_create_visible_after_classification(self) -> None:
        for resource_type, name, after, expected_flag in (
            (
                "Microsoft.Chaos/experiments",
                "exp-aks-new",
                {"type": "Microsoft.Chaos/experiments", "name": "exp-aks-new"},
                True,
            ),
            ("Microsoft.Chaos/experiments", "exp-aks-unknown", None, True),
            ("Microsoft.Network/virtualNetworks", "vnet-unknown", None, True),
            (
                "Microsoft.Network/virtualNetworks",
                "vnet-new",
                {"type": "Microsoft.Network/virtualNetworks", "name": "vnet-new"},
                False,
            ),
            ("Microsoft.Authorization/roleAssignments", "role-new", None, True),
        ):
            with self.subTest(resource_type=resource_type, name=name):
                output_data = build_output(
                    {
                        "changes": [
                            {
                                "changeType": "Create",
                                "resourceId": (
                                    "/subscriptions/sub/resourceGroups/rg/providers/"
                                    f"{resource_type}/{name}"
                                ),
                                "before": None,
                                "after": after,
                            }
                        ]
                    },
                    template="infra/main.bicep",
                    location="japaneast",
                )
                self.assertEqual(output_data["summary"]["create"], 1)
                self.assertEqual(
                    output_data["createFalsePositives"], int(expected_flag)
                )
                self.assertEqual(
                    output_data["changes"][0]["likelyFalsePositive"], expected_flag
                )
                result = format_azd_style_output(output_data)
                self.assertIn("Create", result)
                self.assertIn(name, result)
                self.assertEqual("要確認" in result, expected_flag)
                self.assertNotIn("非表示", result)

    def test_no_summary_when_no_false_positives(self) -> None:
        """false positive がない場合はサマリー行なし"""
        output_data = {
            "changes": [
                {
                    "operation": "Create",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Chaos/experiments/exp-aks-new"
                    ),
                    "resourceType": "Microsoft.Chaos/experiments",
                    "resourceName": "exp-aks-new",
                    "propertyChanges": [],
                    "likelyFalsePositive": False,
                    "beforeState": None,
                    "afterState": {"type": "Microsoft.Chaos/experiments"},
                },
            ]
        }
        result = format_azd_style_output(output_data)
        self.assertIn("exp-aks-new", result)
        self.assertNotIn("要確認", result)
        self.assertNotIn("非表示", result)


class TestParseAzureYamlLayers(unittest.TestCase):
    """parse_azure_yaml_layers のテスト"""

    def _write_yaml(self, content: str) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", delete=False, encoding="utf-8"
        ) as f:
            f.write(content)
            return f.name

    def test_repo_format(self) -> None:
        """本リポと同じ multi-layer 形式を解析できる"""
        path = self._write_yaml(
            "name: aks-chaos-lab\n"
            "infra:\n"
            "  layers:\n"
            "    - name: base\n"
            "      path: ./infra\n"
            "    - name: sli\n"
            "      path: ./infra/sli\n"
            "\n"
            "services:\n"
            "  api:\n"
            "    project: src\n"
        )
        layers = parse_azure_yaml_layers(path)
        self.assertEqual(
            layers,
            [
                {"name": "base", "path": "./infra"},
                {"name": "sli", "path": "./infra/sli"},
            ],
        )

    def test_no_layers_section(self) -> None:
        """layers セクションがなければ空リスト"""
        path = self._write_yaml("name: app\nservices:\n  api:\n    host: aks\n")
        self.assertEqual(parse_azure_yaml_layers(path), [])

    def test_missing_yaml(self) -> None:
        """yaml が無ければ空リスト"""
        self.assertEqual(parse_azure_yaml_layers("/no/such/file.yaml"), [])

    def test_quoted_values_stripped(self) -> None:
        """quote を剥がす"""
        path = self._write_yaml(
            "infra:\n  layers:\n    - name: \"base\"\n      path: './infra'\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )

    def test_inline_comments_stripped(self) -> None:
        """値の後ろの inline comment を除去する"""
        path = self._write_yaml(
            "infra:\n"
            "  layers:\n"
            "    - name: base  # primary layer\n"
            "      path: ./infra\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )

    def test_path_first_then_name(self) -> None:
        """- path: で項目が始まり次に name: の形式も解析できる"""
        path = self._write_yaml(
            "infra:\n  layers:\n    - path: ./infra/sli\n      name: sli\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "sli", "path": "./infra/sli"}]
        )

    def test_duplicate_name_keeps_first(self) -> None:
        """重複した name は最初のものを採用する"""
        path = self._write_yaml(
            "infra:\n"
            "  layers:\n"
            "    - name: base\n"
            "      path: ./infra\n"
            "    - name: base\n"
            "      path: ./infra/dup\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )

    def test_layer_without_path_excluded(self) -> None:
        """name のみで path がない項目は除外される"""
        path = self._write_yaml(
            "infra:\n"
            "  layers:\n"
            "    - name: base\n"
            "      path: ./infra\n"
            "    - name: incomplete\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )

    def test_top_level_keys_after_layers(self) -> None:
        """layers の後に来る他のトップレベルキーを誤って取り込まない"""
        path = self._write_yaml(
            "infra:\n"
            "  layers:\n"
            "    - name: base\n"
            "      path: ./infra\n"
            "workflows:\n"
            "  up:\n"
            "    steps:\n"
            "      - azd: provision base\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )

    def test_other_infra_keys_after_layers(self) -> None:
        """infra 配下の layers と同じ indent の別キーを誤って取り込まない"""
        path = self._write_yaml(
            "infra:\n"
            "  provider: bicep\n"
            "  layers:\n"
            "    - name: base\n"
            "      path: ./infra\n"
            "  someOther: value\n"
        )
        self.assertEqual(
            parse_azure_yaml_layers(path), [{"name": "base", "path": "./infra"}]
        )


class TestGetBicepParamNames(unittest.TestCase):
    """get_bicep_param_names のテスト"""

    def _write_bicep(self, content: str) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".bicep", delete=False, encoding="utf-8"
        ) as f:
            f.write(content)
            return f.name

    def test_extracts_params(self) -> None:
        """param 宣言を抽出する"""
        path = self._write_bicep(
            "targetScope = 'subscription'\n"
            "\n"
            "param environment string\n"
            "param location string = 'japaneast'\n"
            "param appName string = 'aks-chaos-lab'\n"
            "var foo = 'bar'\n"
        )
        self.assertEqual(
            get_bicep_param_names(path), {"environment", "location", "appName"}
        )

    def test_skips_commented_param(self) -> None:
        """コメント行内の 'param' は拾わない"""
        path = self._write_bicep("// param disabled string\nparam environment string\n")
        self.assertEqual(get_bicep_param_names(path), {"environment"})

    def test_missing_template(self) -> None:
        """template が無い場合は空集合"""
        self.assertEqual(get_bicep_param_names("/no/such/file.bicep"), set())


class TestResolveParametersFilePlaceholders(unittest.TestCase):
    """resolve_parameters_file_placeholders のテスト"""

    def _write_params(self, data: dict) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        ) as f:
            json.dump(data, f)
            return f.name

    def test_resolves_env_var(self) -> None:
        """${VAR} を env から解決する"""
        path = self._write_params(
            {
                "parameters": {
                    "environment": {"value": "${AZURE_ENV_NAME}"},
                    "appName": {"value": "aks-chaos-lab"},
                }
            }
        )
        result = resolve_parameters_file_placeholders(path, {"AZURE_ENV_NAME": "eval"})
        self.assertEqual(result, {"environment": "eval"})

    def test_uses_default_when_env_missing(self) -> None:
        """env が無ければ ${VAR:default} の default を使う"""
        path = self._write_params(
            {"parameters": {"resourceGroupName": {"value": "${AZURE_RG:none}"}}}
        )
        result = resolve_parameters_file_placeholders(path, {})
        self.assertEqual(result, {"resourceGroupName": "none"})

    def test_skips_when_no_env_no_default(self) -> None:
        """env も default もなければ含めない (file の literal がそのまま渡る)"""
        path = self._write_params({"parameters": {"x": {"value": "${MISSING_VAR}"}}})
        self.assertEqual(resolve_parameters_file_placeholders(path, {}), {})

    def test_azd_default_preserves_explicit_localdns_mode(self) -> None:
        path = self._write_params(
            {
                "parameters": {
                    "localDnsMode": {"value": "${AZURE_AKS_LOCAL_DNS_MODE=Required}"}
                }
            }
        )
        self.addCleanup(Path(path).unlink)
        for env_values, expected in (
            ({}, "Required"),
            ({"AZURE_AKS_LOCAL_DNS_MODE": ""}, "Required"),
            ({"AZURE_AKS_LOCAL_DNS_MODE": "Required"}, "Required"),
            ({"AZURE_AKS_LOCAL_DNS_MODE": "Disabled"}, "Disabled"),
        ):
            with self.subTest(env_values=env_values):
                self.assertEqual(
                    resolve_parameters_file_placeholders(path, env_values),
                    {"localDnsMode": expected},
                )

    def test_ignores_non_string_values(self) -> None:
        """bool / int / array / object はそのまま file 側に任せる"""
        path = self._write_params(
            {
                "parameters": {
                    "enabled": {"value": True},
                    "count": {"value": 42},
                    "items": {"value": ["a", "b"]},
                    "nested": {"value": {"k": "v"}},
                    "name": {"value": "${AZURE_ENV_NAME}"},
                }
            }
        )
        result = resolve_parameters_file_placeholders(path, {"AZURE_ENV_NAME": "eval"})
        self.assertEqual(result, {"name": "eval"})

    def test_ignores_partial_placeholder(self) -> None:
        """部分一致 (prefix-${VAR}) は対象外で literal のまま"""
        path = self._write_params(
            {"parameters": {"x": {"value": "prefix-${AZURE_ENV_NAME}-suffix"}}}
        )
        self.assertEqual(
            resolve_parameters_file_placeholders(path, {"AZURE_ENV_NAME": "eval"}),
            {},
        )

    def test_missing_file(self) -> None:
        """存在しないファイルは空 dict"""
        self.assertEqual(
            resolve_parameters_file_placeholders("/no/such/file.json", {}), {}
        )

    def test_default_with_empty_string(self) -> None:
        """${VAR:} (空 default) は空文字列を返す"""
        path = self._write_params({"parameters": {"x": {"value": "${VAR:}"}}})
        self.assertEqual(resolve_parameters_file_placeholders(path, {}), {"x": ""})


class TestRunWhatIfCommandConstruction(unittest.TestCase):
    """run_what_if のコマンド構築テスト (subprocess.run をモック)"""

    def test_parameters_file_before_inline(self) -> None:
        """--parameters @file が --parameters key=value より先に来る (= 後勝ち)"""
        import subprocess
        from unittest.mock import patch

        captured: dict[str, list[str]] = {}

        class _Result:
            returncode = 0
            stdout = "{}"
            stderr = ""

        def _fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return _Result()

        with patch.object(subprocess, "run", _fake_run):
            run_what_if(
                template="t.bicep",
                location="japaneast",
                parameters={"environment": "eval"},
                parameters_file="/tmp/params.json",
            )

        cmd = captured["cmd"]
        # @file の位置 < key=value の位置 を確認
        file_idx = cmd.index("@/tmp/params.json")
        kv_idx = cmd.index("environment=eval")
        self.assertLess(file_idx, kv_idx)

    def test_no_parameters_file_when_unset(self) -> None:
        """parameters_file 未指定時は --parameters @ は付かない"""
        import subprocess
        from unittest.mock import patch

        captured: dict[str, list[str]] = {}

        class _Result:
            returncode = 0
            stdout = "{}"
            stderr = ""

        def _fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return _Result()

        with patch.object(subprocess, "run", _fake_run):
            run_what_if(template="t.bicep", location="japaneast")

        cmd = captured["cmd"]
        for arg in cmd:
            self.assertFalse(
                isinstance(arg, str) and arg.startswith("@"),
                f"unexpected file arg: {arg}",
            )


class TestStackWhatIf(unittest.TestCase):
    def test_analysis_does_not_write_pattern_stats(self) -> None:
        env = {
            "AZURE_ENV_NAME": "eval",
            "AZURE_LOCATION": "japaneast",
            "AZURE_SUBSCRIPTION_ID": "sub",
        }
        result = {
            "changes": [
                {
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Storage/storageAccounts/example"
                    ),
                    "changeType": "Modify",
                    "delta": [
                        {
                            "path": "etag",
                            "propertyChangeType": "Modify",
                            "before": "old",
                            "after": "new",
                        }
                    ],
                }
            ]
        }

        for existing_stats in (False, True):
            with (
                self.subTest(existing_stats=existing_stats),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                patterns_file = Path(temp_dir) / "noise_patterns.json"
                patterns_file.write_text(
                    json.dumps({"common": {"readonly_patterns": ["^etag$"]}}),
                    encoding="utf-8",
                )
                stats_file = Path(temp_dir) / "pattern_stats.json"
                old_stats = '{"patterns": {}, "lastRun": null}'
                if existing_stats:
                    stats_file.write_text(old_stats, encoding="utf-8")

                with (
                    patch(
                        "what_if_analyzer.detect_azd_project",
                        return_value=(True, env),
                    ),
                    patch(
                        "what_if_analyzer.resolve_parameters_file_placeholders",
                        return_value={},
                    ),
                    patch("what_if_analyzer.run_what_if", return_value=result),
                    patch(
                        "what_if_analyzer.get_pattern_loader",
                        return_value=NoisePatternLoader(str(patterns_file)),
                    ),
                    patch(
                        "sys.argv",
                        [
                            "analyzer",
                            "--layer",
                            "base",
                            "--bicep-dir",
                            temp_dir,
                            "--format",
                            "json",
                        ],
                    ),
                    patch("sys.stdout", new_callable=StringIO) as stdout,
                ):
                    self.assertEqual(analyzer_main(), 0)

                output = json.loads(stdout.getvalue())
                self.assertEqual(output["summary"]["modify"], 1)
                self.assertEqual(
                    output["changes"][0]["propertyChanges"][0]["evaluation"]["status"],
                    "pending",
                )
                self.assertEqual(
                    output["changes"][0]["propertyChanges"][0]["localClassification"][
                        "status"
                    ],
                    "candidate",
                )
                if existing_stats:
                    self.assertEqual(stats_file.read_text(encoding="utf-8"), old_stats)
                else:
                    self.assertFalse(stats_file.exists())

    def test_project_layer_selects_stack_and_requires_explicit_layer(self) -> None:
        env = {
            "AZURE_ENV_NAME": "eval",
            "AZURE_LOCATION": "japaneast",
            "AZURE_SUBSCRIPTION_ID": "sub",
        }
        with (
            patch("what_if_analyzer.detect_azd_project", return_value=(True, env)),
            patch(
                "what_if_analyzer.resolve_parameters_file_placeholders", return_value={}
            ),
            patch("what_if_analyzer.run_what_if", return_value={"changes": []}) as run,
            patch("sys.argv", ["analyzer", "--layer", "base"]),
        ):
            self.assertEqual(analyzer_main(), 0)
            self.assertEqual(run.call_args.kwargs["stack_name"], "azd-stack-eval-base")
        with (
            patch("sys.argv", ["analyzer"]),
            patch("what_if_analyzer.run_what_if") as run,
        ):
            self.assertEqual(analyzer_main(), 1)
            run.assert_not_called()

    def payload(self) -> dict:
        return {
            "id": "/subscriptions/sub/providers/Microsoft.Resources/deploymentStacksWhatIfResults/test",
            "properties": {
                "provisioningState": "succeeded",
                "deploymentStackResourceId": "/subscriptions/sub/providers/Microsoft.Resources/deploymentStacks/test",
                "diagnostics": [],
                "changes": {
                    "resourceChanges": [
                        {
                            "id": "/providers/Microsoft.Management/serviceGroups/test/providers/Microsoft.Monitor/slis/availability",
                            "changeType": "delete",
                            "changeCertainty": "definite",
                            "managementStatusChange": {
                                "before": "managed",
                                "after": "notManaged",
                            },
                        }
                    ],
                },
            },
        }

    def test_delete_and_stack_evidence_are_preserved(self) -> None:
        normalized = normalize_stack_what_if(self.payload())
        output = build_output(normalized, "test.bicep", "japaneast")
        self.assertEqual(output["summary"]["delete"], 1)
        self.assertEqual(output["changes"][0]["resourceType"], "Microsoft.Monitor/slis")
        self.assertEqual(output["changes"][0]["stack"]["changeCertainty"], "definite")
        self.assertIn("notManaged", format_azd_style_output(output))
        self.assertIn("resultId", output["stack"])

    def test_same_resource_modify_and_delete_remain_separate(self) -> None:
        payload = self.payload()
        resources = payload["properties"]["changes"]["resourceChanges"]
        resource_id = resources[0]["id"]
        resources[0]["changeCertainty"] = "potential"
        resources.append(
            {
                "id": resource_id,
                "changeType": "modify",
                "changeCertainty": "potential",
                "resourceConfigurationChanges": {
                    "delta": [
                        {
                            "path": "properties.value",
                            "changeType": "modify",
                            "before": "old",
                            "after": "new",
                        }
                    ]
                },
            }
        )

        output = build_output(
            normalize_stack_what_if(payload), "test.bicep", "japaneast"
        )
        changes = json.loads(json.dumps(output))["changes"]
        self.assertEqual(output["summary"]["delete"], 1)
        self.assertEqual(output["summary"]["modify"], 1)
        self.assertEqual(
            [change["resourceId"] for change in changes], [resource_id] * 2
        )
        self.assertEqual(
            [change["operation"] for change in changes], ["Delete", "Modify"]
        )
        self.assertEqual(
            [change["stack"]["changeCertainty"] for change in changes],
            ["potential"] * 2,
        )
        self.assertEqual(changes[1]["propertyChanges"][0]["after"], "new")

    def test_error_diagnostic_keeps_changes_and_returns_nonzero(self) -> None:
        payload = self.payload()
        payload["properties"]["diagnostics"] = [
            {
                "level": "error",
                "code": "TestDiagnostic",
                "message": "Partial result is not reliable.",
            }
        ]
        normalized = normalize_stack_what_if(payload)
        output = build_output(normalized, "infra/main.bicep", "japaneast")
        self.assertEqual(output["summary"]["delete"], 1)
        self.assertEqual(output["stack"]["diagnostics"][0]["code"], "TestDiagnostic")

        env = {
            "AZURE_ENV_NAME": "eval",
            "AZURE_LOCATION": "japaneast",
            "AZURE_SUBSCRIPTION_ID": "sub",
        }
        with (
            patch("what_if_analyzer.detect_azd_project", return_value=(True, env)),
            patch(
                "what_if_analyzer.resolve_parameters_file_placeholders", return_value={}
            ),
            patch("what_if_analyzer.run_what_if", return_value=normalized),
            patch(
                "sys.argv",
                ["analyzer", "--layer", "base", "--format", "json"],
            ),
            patch("sys.stdout", new_callable=StringIO) as stdout,
        ):
            self.assertEqual(analyzer_main(), 1)
        printed = json.loads(stdout.getvalue())
        self.assertEqual(printed["summary"]["delete"], 1)
        self.assertEqual(printed["stack"]["diagnostics"][0]["code"], "TestDiagnostic")

    def test_failed_stack_keeps_changes_and_returns_nonzero(self) -> None:
        cases = (
            (
                "failed",
                {"code": "TestFailure", "message": "Test error."},
                [{"level": "error", "code": "TestDiagnostic", "message": "Test."}],
            ),
            ("failed", None, []),
            ("succeeded", {"code": "TestFailure", "message": "Test error."}, []),
        )
        env = {
            "AZURE_ENV_NAME": "eval",
            "AZURE_LOCATION": "japaneast",
            "AZURE_SUBSCRIPTION_ID": "sub",
        }
        for state, error, diagnostics in cases:
            with self.subTest(state=state, error=error, diagnostics=diagnostics):
                payload = self.payload()
                payload["properties"].update(
                    provisioningState=state, error=error, diagnostics=diagnostics
                )
                normalized = normalize_stack_what_if(payload)
                with (
                    patch(
                        "what_if_analyzer.detect_azd_project", return_value=(True, env)
                    ),
                    patch(
                        "what_if_analyzer.resolve_parameters_file_placeholders",
                        return_value={},
                    ),
                    patch("what_if_analyzer.run_what_if", return_value=normalized),
                    patch(
                        "sys.argv",
                        ["analyzer", "--layer", "base", "--format", "json"],
                    ),
                    patch("sys.stdout", new_callable=StringIO) as stdout,
                ):
                    self.assertEqual(analyzer_main(), 1)
                printed = json.loads(stdout.getvalue())
                self.assertEqual(printed["summary"]["delete"], 1)
                self.assertEqual(printed["stack"]["provisioningState"], state)
                self.assertEqual(printed["stack"]["error"], error)
                self.assertEqual(printed["stack"]["diagnostics"], diagnostics)
                text = format_azd_style_output(printed)
                self.assertIn(state, text)
                if error:
                    self.assertIn(error["code"], text)
                if diagnostics:
                    self.assertIn(diagnostics[0]["code"], text)

    def test_nested_property_change_types_are_normalized(self) -> None:
        payload = self.payload()
        resource = payload["properties"]["changes"]["resourceChanges"][0]
        resource["changeType"] = "modify"
        resource["resourceConfigurationChanges"] = {
            "delta": [
                {
                    "path": "properties.values",
                    "changeType": "array",
                    "children": [
                        {"path": "[0]", "changeType": "modify", "before": 1, "after": 2}
                    ],
                }
            ]
        }
        result = normalize_stack_what_if(payload)
        self.assertEqual(
            result["changes"][0]["delta"][0]["children"][0]["changeType"], "Modify"
        )

    def test_stack_property_change_type_is_evaluated(self) -> None:
        payload = self.payload()
        resource = payload["properties"]["changes"]["resourceChanges"][0]
        resource["changeType"] = "modify"
        resource["resourceConfigurationChanges"] = {
            "delta": [
                {
                    "path": "properties.values",
                    "changeType": "array",
                    "children": [
                        {
                            "path": "[0]",
                            "changeType": "noEffect",
                            "before": 1,
                            "after": 1,
                        }
                    ],
                }
            ]
        }

        normalized = normalize_stack_what_if(payload)
        property_change = flatten_property_changes(normalized["changes"][0]["delta"])[0]

        self.assertEqual(property_change["changeType"], "NoEffect")
        self.assertEqual(property_change["evaluation"]["status"], "noise_confirmed")
        self.assertEqual(property_change["evaluation"]["reason"], "noEffect")
        output = build_output(normalized, "test.bicep", "japaneast")
        self.assertIn(
            "Azure changeType=NoEffect",
            format_azd_style_output(output),
        )

    def test_stack_nochange_preserves_noeffect_in_text(self) -> None:
        payload = self.payload()
        resource = payload["properties"]["changes"]["resourceChanges"][0]
        resource["changeType"] = "noChange"
        resource["resourceConfigurationChanges"] = {
            "delta": [
                {
                    "path": "properties.features",
                    "changeType": "noEffect",
                    "before": "old",
                    "after": "new",
                }
            ]
        }

        output = build_output(
            normalize_stack_what_if(payload), "test.bicep", "japaneast"
        )
        self.assertEqual(output["summary"]["noChange"], 1)
        self.assertEqual(
            output["changes"][0]["propertyChanges"][0]["evaluation"]["reason"],
            "noEffect",
        )
        text = format_azd_style_output(output)
        self.assertIn("properties.features", text)
        self.assertIn('"old" -> "new"', text)
        self.assertIn("Azure changeType=NoEffect", text)

    def test_unresolved_ids_preserve_stack_resource_type_and_original_expression(
        self,
    ) -> None:
        expressions = [
            "[resourceId('sub', 'rg', 'Microsoft.Authorization/roleAssignments', "
            "guid(reference('/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.Insights/scheduledQueryRules/alert').identity.principalId, "
            "'/subscriptions/sub/providers/Microsoft.Authorization/roleDefinitions/reader'))]",
            "[extensionResourceId('/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.ContainerRegistry/registries/acr', "
            "'Microsoft.Authorization/roleAssignments', guid('runtime'))]",
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                payload = self.payload()
                payload["properties"]["changes"]["resourceChanges"] = [
                    {
                        "id": expression,
                        "type": "Microsoft.Authorization/roleAssignments",
                        "changeType": "unsupported",
                        "unsupportedReason": "Resource ID cannot be calculated.",
                    }
                ]
                output = build_output(
                    normalize_stack_what_if(payload), "test.bicep", "japaneast"
                )
                change = output["changes"][0]
                self.assertEqual(
                    change["resourceType"], "Microsoft.Authorization/roleAssignments"
                )
                self.assertEqual(change["resourceName"], "<dynamic>")
                self.assertEqual(change["resourceId"], expression)
                self.assertEqual(change["originalResourceId"], expression)
                text = format_azd_style_output(output)
                self.assertIn("<dynamic>", text)
                self.assertIn("Resource ID cannot be calculated.", text)
                self.assertIn("1 件の動的リソース ID 式", text)
                self.assertIn("resultId から取得", text)

    def test_resource_identity_uses_explicit_type_before_id_inference(self) -> None:
        cases = [
            (
                "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Test/items/item[0]",
                "Microsoft.Test/items",
                "item[0]",
                "Microsoft.Test/items",
            ),
            (
                "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Test/items/item",
                None,
                "item",
                "Microsoft.Test/items",
            ),
            (
                "[guid(reference('/providers/Microsoft.Test/items/referenced').id)]",
                None,
                "<dynamic>",
                "",
            ),
        ]
        for resource_id, explicit_type, name, expected_type in cases:
            with self.subTest(resource_id=resource_id):
                change = {
                    "resourceId": resource_id,
                    "resourceType": explicit_type,
                    "changeType": "Unsupported",
                    "stack": {},
                }
                result = extract_resource_changes({"changes": [change]})[0]
                self.assertEqual(result["resourceId"], resource_id)
                self.assertEqual(result["resourceName"], name)
                self.assertEqual(result["resourceType"], expected_type)

    def test_failed_and_missing_results_are_rejected(self) -> None:
        for properties in (
            {"provisioningState": "failed"},
            {"provisioningState": "succeeded"},
        ):
            with self.assertRaises(RuntimeError):
                normalize_stack_what_if({"properties": properties})

    def test_diagnostics_are_logged_when_changes_are_missing(self) -> None:
        payload = {
            "properties": {
                "provisioningState": "failed",
                "error": {"code": "TestFailure"},
                "diagnostics": [
                    {"level": "error", "code": "TestDiagnostic", "message": "Test."}
                ],
            }
        }
        with (
            self.assertLogs("what_if_analyzer", level="ERROR") as logs,
            self.assertRaises(RuntimeError),
        ):
            normalize_stack_what_if(payload)
        self.assertIn("TestDiagnostic", "\n".join(logs.output))
        self.assertIn("TestFailure", "\n".join(logs.output))

    def test_stack_command_includes_deletion_policy_and_json_output(
        self,
    ) -> None:
        results = [
            subprocess.CompletedProcess([], 0, json.dumps(self.payload()), ""),
        ]
        with patch("what_if_analyzer.subprocess.run", side_effect=results) as run:
            run_what_if(
                "test.bicep",
                "japaneast",
                subscription="sub",
                stack_name="azd-stack-eval-base",
                parameters_file="params.json",
                parameters={"environment": "eval"},
            )
        create = run.call_args_list[0].args[0]
        self.assertEqual(run.call_count, 1)
        self.assertEqual(create[1:4], ["stack-whatif", "sub", "create"])
        self.assertIn("deleteAll", create)
        self.assertIn("PT1H", create)
        self.assertLess(create.index("@params.json"), create.index("environment=eval"))
        self.assertIn("--no-pretty-print", create)

    def test_stack_cli_failure_preserves_partial_result_and_stays_nonzero(self) -> None:
        result = subprocess.CompletedProcess(
            [], 1, json.dumps(self.payload()), "Azure CLI failed"
        )
        with patch("what_if_analyzer.subprocess.run", return_value=result):
            normalized = run_what_if(
                "test.bicep",
                "japaneast",
                subscription="sub",
                stack_name="azd-stack-eval-base",
            )
        env = {
            "AZURE_ENV_NAME": "eval",
            "AZURE_LOCATION": "japaneast",
            "AZURE_SUBSCRIPTION_ID": "sub",
        }
        with (
            patch("what_if_analyzer.detect_azd_project", return_value=(True, env)),
            patch(
                "what_if_analyzer.resolve_parameters_file_placeholders", return_value={}
            ),
            patch("what_if_analyzer.run_what_if", return_value=normalized),
            patch("sys.argv", ["analyzer", "--layer", "base", "--format", "json"]),
            patch("sys.stdout", new_callable=StringIO) as stdout,
        ):
            self.assertEqual(analyzer_main(), 1)
        printed = json.loads(stdout.getvalue())
        self.assertEqual(printed["summary"]["delete"], 1)
        self.assertEqual(printed["stack"]["cliExitCode"], 1)
        self.assertEqual(printed["stack"]["cliError"], "Azure CLI failed")

    def test_azd_failure_keeps_its_diagnostic(self) -> None:
        denial = (
            "panic: failed opening azd configuration file: open "
            "/home/user/.azd/config.json: operation not permitted"
        )
        failure = subprocess.CalledProcessError(2, ["azd"], output="", stderr=denial)
        with (
            patch("what_if_analyzer.subprocess.run", side_effect=failure),
            self.assertLogs("what_if_analyzer", level="ERROR") as logs,
        ):
            self.assertEqual(get_azd_env_values(), {})
        self.assertIn(denial, logs.output[0])

    def test_layer_parser_recognizes_stack_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "azure.yaml"
            path.write_text(
                "infra:\n  layers:\n    - name: base\n      path: ./infra\n"
                "      deploymentStacks:\n        denySettings:\n          mode: none\n",
                encoding="utf-8",
            )
            self.assertEqual(
                parse_azure_yaml_layers(str(path))[0]["deploymentStacks"], "enabled"
            )

    def test_build_output_includes_modify_summary_with_deleted_paths(self) -> None:
        what_if_result = {
            "changes": [
                {
                    "changeType": "NoChange",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Network/networkSecurityGroups/nsg-aks"
                    ),
                },
                {
                    "changeType": "Modify",
                    "resourceId": (
                        "/subscriptions/sub/resourceGroups/rg/providers/"
                        "Microsoft.Network/virtualNetworks/vnet-eval"
                    ),
                    "delta": [
                        {
                            "path": "properties.subnets.1.properties.networkSecurityGroup",
                            "propertyChangeType": "Delete",
                            "before": {
                                "id": (
                                    "/subscriptions/sub/resourceGroups/rg/providers/"
                                    "Microsoft.Network/networkSecurityGroups/policy-nsg"
                                )
                            },
                            "after": None,
                        },
                        {
                            "path": "tags.env",
                            "propertyChangeType": "Create",
                            "before": None,
                            "after": "eval",
                        },
                    ],
                },
            ]
        }
        output = build_output(what_if_result, "infra/main.bicep", "japaneast")
        self.assertEqual(len(output["modifySummary"]), 1)
        entry = output["modifySummary"][0]
        self.assertEqual(entry["resourceType"], "Microsoft.Network/virtualNetworks")
        self.assertEqual(entry["resourceName"], "vnet-eval")
        self.assertEqual(
            entry["propertyChangeCounts"], {"create": 1, "modify": 0, "delete": 1}
        )
        self.assertEqual(
            entry["deletedPaths"],
            ["properties.subnets.1.properties.networkSecurityGroup"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

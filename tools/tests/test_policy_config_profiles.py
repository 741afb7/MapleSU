"""Tests for group-level ``kernelSeries`` scoping in policy_config_profiles."""

import copy
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "policy_config_profiles.py"
REAL_POLICY = ROOT / "runtime" / "ultra" / "policy" / "kernel_compatibility_profiles.json"

CONFIG_ARCH_WANTS = "CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT"
CONFIG_TRIM = "CONFIG_TRIM_UNUSED_KSYMS"


def _load_module():
    spec = importlib.util.spec_from_file_location("policy_config_profiles", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy_config_profiles = _load_module()


class PolicyConfigProfilesTest(unittest.TestCase):
    def load_real_policy(self):
        with REAL_POLICY.open(encoding="utf-8") as handle:
            return json.load(handle)

    def series_group(self, policy):
        """The real 6.1-scoped group; its presence is part of the contract."""
        groups = [
            group for group in policy["configProfiles"]
            if group.get("kernelSeries") == ["6.1"]
        ]
        self.assertEqual(1, len(groups), "real policy needs one 6.1 group")
        self.assertIn(CONFIG_ARCH_WANTS, groups[0]["requiresConsumed"])
        return groups[0]

    @staticmethod
    def consuming_config():
        return {
            "CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT": "n",
            "CONFIG_TRIM_UNUSED_KSYMS": "n",
            "CONFIG_LTO": "n",
            "CONFIG_LTO_CLANG": "n",
            "CONFIG_PAGE_BLOCK_ORDER": "11",
        }

    def test_lto_group_does_not_project_onto_6_1(self):
        # The LTO / PAGE_BLOCK_ORDER matrix carries no 6.1 proof and android14-6.1
        # runs with LTO off. Applying it there demanded CONFIG_LTO=y builds that
        # the family can never satisfy; that scope must be declared, not implied.
        policy = self.load_real_policy()
        contract = {"kernelSeries": "6.1", "config": self.consuming_config()}
        result = policy_config_profiles.required_profiles(policy, contract)
        self.assertEqual([], [entry for entry in result if "CONFIG_LTO" in entry[0]])
        self.assertNotIn(
            {"CONFIG_LTO", "CONFIG_LTO_CLANG"},
            [set(declaration) for declaration, _ in
             policy_config_profiles.declared_profiles(policy, contract)],
        )

    def test_lto_group_still_applies_to_its_own_series(self):
        policy = self.load_real_policy()
        for series in ("5.10", "5.15", "6.6", "6.12", "6.18"):
            with self.subTest(series=series):
                contract = {"kernelSeries": series, "config": self.consuming_config()}
                result = policy_config_profiles.required_profiles(policy, contract)
                self.assertIn(
                    ({"CONFIG_LTO": "y", "CONFIG_LTO_CLANG": "y"}, True),
                    result,
                )

    def test_group_scope_does_not_project_onto_other_series(self):
        policy = self.load_real_policy()
        self.series_group(policy)
        contract = {"kernelSeries": "5.15", "config": self.consuming_config()}

        result = policy_config_profiles.required_profiles(policy, contract)

        self.assertEqual(
            [],
            [entry for entry in result if CONFIG_ARCH_WANTS in entry[0]],
        )

    def test_group_scope_projects_onto_matching_series(self):
        policy = self.load_real_policy()
        self.series_group(policy)
        contract = {"kernelSeries": "6.1", "config": self.consuming_config()}

        result = policy_config_profiles.required_profiles(policy, contract)

        self.assertIn(
            ({CONFIG_ARCH_WANTS: "y", CONFIG_TRIM: "y"}, True),
            result,
        )

    def test_group_scope_requires_every_consumed_field(self):
        policy = self.load_real_policy()
        self.series_group(policy)
        config = self.consuming_config()
        del config[CONFIG_ARCH_WANTS]
        contract = {"kernelSeries": "6.1", "config": config}

        result = policy_config_profiles.required_profiles(policy, contract)

        self.assertEqual(
            [],
            [entry for entry in result if CONFIG_ARCH_WANTS in entry[0]],
        )

    def test_invalid_group_scope_is_rejected(self):
        for scope in ([], ["6.1", "6.1"], ["6.1", 61], "6.1"):
            policy = copy.deepcopy(self.load_real_policy())
            policy["configProfiles"][0]["kernelSeries"] = scope
            with self.subTest(scope=scope):
                with self.assertRaises(ValueError) as raised:
                    policy_config_profiles.required_profiles(
                        policy, {"kernelSeries": "6.1", "config": {}}
                    )
                self.assertIn("series scope", str(raised.exception))

    def test_policy_without_series_scope_projects_to_every_series(self):
        base = {
            "schemaVersion": 1,
            "profilesBySeries": {},
            "configProfiles": [
                {
                    "requiresConsumed": ["CONFIG_LTO", "CONFIG_LTO_CLANG"],
                    "payloadVariants": [
                        {"CONFIG_LTO": "y", "CONFIG_LTO_CLANG": "y"},
                    ],
                }
            ],
        }
        expected = [
            ({"CONFIG_LTO": "y", "CONFIG_LTO_CLANG": "y"}, True),
        ]
        results = {}
        for series in ("5.15", "6.1", ""):
            policy = copy.deepcopy(base)
            contract = {
                "kernelSeries": series,
                "config": {"CONFIG_LTO": "n", "CONFIG_LTO_CLANG": "n"},
            }
            results[series] = policy_config_profiles.required_profiles(
                policy, contract
            )
        for series, result in results.items():
            with self.subTest(series=series):
                self.assertEqual(expected, result)

    def test_declared_profiles_survive_the_folded_contract(self):
        # A declaration whose fields already equal the target config projects to
        # an empty difference, so required_profiles() cannot see it. Completeness
        # must still be judged from the declaration itself, otherwise the folded
        # proof is recompiled on every generation.
        policy = copy.deepcopy(self.load_real_policy())
        contract = {
            "kernelSeries": "6.1",
            "config": {
                "CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT": "y",
                "CONFIG_TRIM_UNUSED_KSYMS": "y",
            },
        }
        declared = policy_config_profiles.declared_profiles(policy, contract)
        self.assertIn(
            ({"CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT": "y",
              "CONFIG_TRIM_UNUSED_KSYMS": "y"}, True),
            declared,
        )
        self.assertEqual([], policy_config_profiles.required_profiles(policy, contract))
        other = copy.deepcopy(contract)
        other["kernelSeries"] = "6.6"
        self.assertNotIn(
            ({"CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT": "y",
              "CONFIG_TRIM_UNUSED_KSYMS": "y"}, True),
            policy_config_profiles.declared_profiles(policy, other),
        )

    def test_series_declarations_keep_only_consumed_fields(self):
        policy = self.load_real_policy()
        self.assertEqual([], policy_config_profiles.declared_profiles(
            policy, {"kernelSeries": "6.6", "config": {}}))
        self.assertIn(({"CONFIG_PAGE_BLOCK_ORDER": "n"}, False),
                      policy_config_profiles.declared_profiles(policy, {
                          "kernelSeries": "6.6", "config": {"CONFIG_PAGE_BLOCK_ORDER": "n"}}))

    def test_unknown_schema_version_is_rejected(self):
        for version in (0, 2, None):
            policy = copy.deepcopy(self.load_real_policy())
            policy["schemaVersion"] = version
            with self.subTest(schemaVersion=version):
                with self.assertRaises(ValueError):
                    policy_config_profiles.required_profiles(
                        policy, {"kernelSeries": "6.1", "config": {}}
                    )


if __name__ == "__main__":
    unittest.main()

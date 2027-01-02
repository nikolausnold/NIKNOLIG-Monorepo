"""Static guards that the two apps keep separate account (Supabase) identities on every platform."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from authentication import APP_AREAS, AREA_PREFIXES

ANDROID = {
    "niknolig": ROOT / "apps/niknolig",
    "niknolig-defense": ROOT / "apps/niknolig-defense",
}
ENV_PREFIX = {"niknolig": "NIKNOLIG_ACCOUNT_", "niknolig-defense": "NIKNOLIG_DEFENSE_ACCOUNT_"}


def read(path):
    return path.read_text(encoding="utf-8")


class AccountIdentitySeparationTests(unittest.TestCase):
    def test_backend_verifies_each_app_against_its_own_settings_prefix(self):
        self.assertEqual(APP_AREAS, set(AREA_PREFIXES))
        self.assertEqual(len(AREA_PREFIXES), len(set(AREA_PREFIXES.values())))

    def test_android_apps_read_only_their_own_account_project(self):
        for area, module in ANDROID.items():
            script = read(module / "build.gradle.kts")
            own = ENV_PREFIX[area]
            with self.subTest(area=area):
                self.assertIn(f'"{own}AUTH_URL"', script)
                self.assertIn(f'"{own}AUTH_KEY"', script)
                if area == "niknolig":
                    self.assertNotIn("NIKNOLIG_DEFENSE_ACCOUNT_", script)
                else:
                    self.assertNotIn('"NIKNOLIG_ACCOUNT_', script)

    def test_android_refresh_tokens_live_in_differently_named_keystore_entries(self):
        aliases = {}
        for area, module in ANDROID.items():
            match = re.search(r'KEY_ALIAS = "([^"]+)"', read(next(module.glob("src/main/java/**/AccountSession.kt"))))
            self.assertIsNotNone(match, area)
            aliases[area] = match.group(1)
        self.assertEqual(2, len(set(aliases.values())))
        self.assertIn("defense", aliases["niknolig-defense"])
        self.assertNotIn("defense", aliases["niknolig"])

    def test_android_account_flows_stay_in_each_app_without_cross_references(self):
        for area, module in ANDROID.items():
            package = "com.niknolig.app" if area == "niknolig" else "com.niknolig.defense"
            foreign = "com.niknolig.defense" if area == "niknolig" else "com.niknolig.app"
            for source in module.glob("src/**/Account*.kt"):
                with self.subTest(file=str(source.relative_to(ROOT))):
                    text = read(source)
                    self.assertIn(f"package {package}", text)
                    self.assertNotIn(foreign + ".", text)

    def test_ios_targets_use_their_own_account_settings_and_keychain_scope(self):
        project = read(ROOT / "apps/ios/NIKNOLIG.xcodeproj/project.pbxproj")
        settings = {
            "com.niknolig.app": ("NIKNOLIG_ACCOUNT_AUTH_URL", "NIKNOLIG_ACCOUNT_AUTH_KEY"),
            "com.niknolig.defense": ("NIKNOLIG_DEFENSE_ACCOUNT_AUTH_URL", "NIKNOLIG_DEFENSE_ACCOUNT_AUTH_KEY"),
        }
        configurations = re.findall(r"buildSettings = \{([^}]*)\}", project)
        for bundle, (url, key) in settings.items():
            matching = [c for c in configurations if f"PRODUCT_BUNDLE_IDENTIFIER = {bundle};" in c]
            self.assertEqual(2, len(matching), bundle)  # Debug and Release
            for configuration in matching:
                with self.subTest(bundle=bundle):
                    self.assertIn(f'INFOPLIST_KEY_AccountAuthURL = "$({url})";', configuration)
                    self.assertIn(f'INFOPLIST_KEY_AccountAuthKey = "$({key})";', configuration)
        billing = read(ROOT / "modules/billing/ios/StoreBilling.swift")
        self.assertIn("AccountCredentialsStore(bundleIdentifier: scheme)", billing)
        account = read(ROOT / "modules/billing/ios/AccountAuth.swift")
        self.assertIn('keychain = AccountKeychain(service: bundleIdentifier + ".account")', account)
        self.assertNotIn("kSecAttrAccessGroup", account)
        self.assertNotIn("kSecAttrSynchronizable", account.replace("never synced", ""))

    def test_ios_account_management_is_scoped_to_each_apps_own_session(self):
        niknolig = read(ROOT / "apps/ios/NIKNOLIGApp.swift")
        defense = read(ROOT / "apps/ios/NIKNOLIGDefenseApp.swift")
        self.assertIn("StoreBilling(app: .niknolig)", niknolig)
        self.assertNotIn("StoreBilling(app: .defense)", niknolig)
        self.assertIn("StoreBilling(app: .defense)", defense)
        self.assertNotIn("StoreBilling(app: .niknolig)", defense)
        for name in ("AccountManagement.swift", "AccountSettings.swift"):
            text = read(ROOT / "modules/billing/ios" / name)
            with self.subTest(file=name):
                self.assertNotIn("kSecAttrAccessGroup", text)
                self.assertNotIn("UserDefaults(suiteName", text)
        billing = read(ROOT / "modules/billing/ios/StoreBilling.swift")
        self.assertIn('var areaName: String { self == .defense ? "niknolig-defense" : "niknolig" }', billing)
        self.assertIn("credentials.clearAll()", billing)


if __name__ == "__main__":
    unittest.main()

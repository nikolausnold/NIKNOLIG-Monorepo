import unittest
import json
import copy
import base64
import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


BACKEND = Path(__file__).resolve().parents[1]


class BackendContractTests(unittest.TestCase):
    def test_signup_trigger_scripts_bind_each_project_to_exactly_one_app_area(self):
        for name, area, other in (
            ("niknolig", "niknolig", "niknolig-defense"),
            ("niknolig_defense", "niknolig-defense", "niknolig'"),
        ):
            sql = (BACKEND / "supabase" / f"app_area_on_signup_{name}.sql").read_text(encoding="utf-8")
            self.assertEqual([area], re.findall(r"jsonb_build_object\('app_area', '([^']+)'\)", sql))
            self.assertIn("before insert on auth.users", sql)
            self.assertNotIn(other, sql.split("create or replace", 1)[1])

    def test_openapi_exposes_health_and_configured_authentication_operations(self):
        contract = (BACKEND / "openapi.yaml").read_text(encoding="utf-8")
        self.assertIn("openapi: 3.1.0", contract)
        self.assertIn("/health/live:", contract)
        self.assertIn("/health/ready:", contract)
        self.assertIn("/v1/session:", contract)
        self.assertIn("security: []", contract)
        self.assertIn("AUTHENTICATION_REQUIRED", contract)
        self.assertIn("APP_AREA_MISMATCH", contract)
        self.assertIn("REPLAY_DETECTED", contract)
        self.assertIn("JWT is verified against the configured Supabase JWKS", contract)
        self.assertIn("no operational app, device, profile", contract)

    def test_migration_separates_app_domains_and_does_not_store_private_keys(self):
        migration = (BACKEND / "migrations/001_initial_contract.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("'niknolig'", migration)
        self.assertIn("'niknolig-defense'", migration)
        self.assertIn("public_key_fingerprint", migration)
        self.assertIn("identity_state <> 'verified' OR public_key_fingerprint IS NOT NULL", migration)
        self.assertIn("CHECK (first_device_id <> second_device_id)", migration)
        self.assertIn("CHECK (first_app_area <> second_app_area)", migration)
        self.assertIn("identity_state <> 'verified' OR verified_at IS NOT NULL", migration)
        self.assertIn("grants no action or", migration)
        self.assertNotIn("private_key", migration.lower())

    def test_compose_is_loopback_only_and_requires_local_password(self):
        compose = (BACKEND / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("127.0.0.1:${POSTGRES_PORT:-54329}:5432", compose)
        self.assertNotIn("  api:", compose)
        self.assertIn("${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD", compose)
        self.assertIn("internal: true", compose)
        self.assertIn("pg_isready", compose)
        self.assertNotIn("0.0.0.0:", compose)

    def test_example_configuration_contains_no_password_value(self):
        example = (BACKEND / ".env.example").read_text(encoding="utf-8")
        self.assertIn("POSTGRES_PASSWORD=", example)
        self.assertNotRegex(example, r"(?m)^POSTGRES_PASSWORD=.+$")

    def test_device_transfer_consent_is_explicit_and_scoped(self):
        schema = json.loads(
            (BACKEND / "contracts/device-consent-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        required = set(schema["required"])
        self.assertTrue(
            {
                "grantedByInstallationId",
                "grantedByAppArea",
                "targetInstallationId",
                "targetAppArea",
                "purpose",
                "userFacingTextVersion",
                "grantedAt",
                "expiresAt",
            }.issubset(required)
        )
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(
            3,
            len(schema["properties"]["purpose"]["oneOf"]),
        )
        self.assertNotIn("assistant_messages", str(schema))
        self.assertNotIn("remote_control", str(schema))

    def test_sensor_contract_fails_closed_for_unknown_or_unapproved_capabilities(self):
        capability = json.loads(
            (BACKEND / "contracts/sensor-capability-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertFalse(capability["additionalProperties"])
        self.assertIn("unknown", capability["properties"]["availability"]["enum"])
        self.assertIn("revoked", capability["properties"]["permissionState"]["enum"])
        self.assertIn("allOf", capability)
        self.assertIn("extensionId", str(capability["allOf"]))

        summary = json.loads(
            (BACKEND / "contracts/sensor-summary-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertFalse(summary["additionalProperties"])
        self.assertEqual(True, summary["properties"]["processedOnDevice"]["const"])
        self.assertIn(
            "consented_remote",
            summary["properties"]["transmission"]["enum"],
        )
        self.assertIn("consentId", summary["required"])
        self.assertNotIn("rawImage", summary["properties"])
        self.assertNotIn("audioBytes", summary["properties"])
        self.assertNotIn("pointCloud", summary["properties"])

    def test_audit_contract_excludes_free_form_or_sensor_payloads(self):
        schema = json.loads(
            (BACKEND / "contracts/consent-audit-event-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertFalse(schema["additionalProperties"])
        self.assertIn(
            "revoke",
            schema["properties"]["eventType"]["enum"],
        )
        self.assertIn("correlationId", schema["required"])
        self.assertNotIn("payload", schema["properties"])
        self.assertNotIn("notes", schema["properties"])

    def test_device_link_message_contract_is_bounded_and_fails_closed(self):
        schema = json.loads(
            (BACKEND / "contracts/device-link-message-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual("1.0", schema["properties"]["contractVersion"]["const"])
        self.assertEqual(
            {"consent.accepted", "session.heartbeat", "session.revoke"},
            set(schema["properties"]["eventType"]["enum"]),
        )
        self.assertEqual(
            {"niknolig", "niknolig-defense"},
            set(schema["properties"]["senderAppArea"]["enum"]),
        )
        self.assertNotIn("payload", schema["properties"])
        self.assertIn("signature", schema["required"])
        self.assertIn("nonce", schema["required"])

    @unittest.skipIf(Draft202012Validator is None, "jsonschema is optional")
    def test_device_link_signature_size_boundary(self):
        schema = json.loads(
            (BACKEND / "contracts/device-link-message-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        validator = Draft202012Validator(schema["properties"]["signature"])
        for size, accepted in (
            (31, False), (32, True), (33, True), (34, True), (512, True), (513, False)
        ):
            signature = base64.urlsafe_b64encode(bytes(size)).rstrip(b"=").decode("ascii")
            with self.subTest(signature_bytes=size):
                self.assertEqual(accepted, validator.is_valid(signature))
        for length in (45, 49, 681):
            with self.subTest(encoded_length=length):
                self.assertFalse(validator.is_valid("A" * length))
        self.assertFalse(validator.is_valid("A" * 44 + "\n"))

    def test_sensor_and_device_plan_keeps_p0_and_app_boundaries(self):
        plan = (
            BACKEND.parent / "docs/electro-engel-multidevice-sensors.md"
        ).read_text(encoding="utf-8")
        self.assertIn("P0: BLOCKED", plan)
        self.assertIn("Keine Rohbilder", plan)
        self.assertIn("frische Peer-Authentifizierung", plan)
        self.assertIn("Keine Änderung an den separaten Quell-Repositories", plan)
        self.assertIn("minSdk 26", plan)
        self.assertIn("nicht durchgeführt", plan)

    def test_device_link_stays_disabled_until_p0_approval(self):
        root = BACKEND.parent
        doc = (root / "docs/device-link-security-design.md").read_text(encoding="utf-8")
        self.assertIn("P0-blockiert", doc)
        self.assertIn("Vorschlag zur Entscheidung", doc)
        for app in ("niknolig", "niknolig-defense"):
            manifest = (root / f"apps/{app}/src/main/AndroidManifest.xml").read_text(
                encoding="utf-8"
            )
            for forbidden in ("BLUETOOTH", "CAMERA", "NEARBY", "ACCESS_FINE_LOCATION"):
                self.assertNotIn(forbidden, manifest)
            package = "app" if app == "niknolig" else "defense"
            source = root / f"apps/{app}/src/main/java/com/niknolig/{package}"
            security = (source / "DeviceSecurity.kt").read_text(encoding="utf-8")
            support = (source / "DeviceLinkSupport.kt").read_text(encoding="utf-8")
            self.assertRegex(
                security, r"val APPROVED: Set<PairingBlocker> = emptySet\(\)"
            )
            self.assertIn("PairingBlocker.values().filterNot { it in approved }", security)
            self.assertIn("return if (open.isEmpty()) Open else Blocked(open)", security)
            self.assertIn("val securityGate = PairingGate.evaluate()", support)
            self.assertIn("return if (BuildConfig.DEVICE_LINK_P0_APPROVED) securityGate", support)
            self.assertIn(
                "DeviceLinkGate(deviceLinkPairingGate() == PairingGate.Open)", support
            )

    def test_electro_engel_architecture_preserves_app_boundaries(self):
        root = BACKEND.parent
        settings = (root / "settings.gradle.kts").read_text(encoding="utf-8")
        self.assertIn('include(":niknolig", ":niknolig-defense")', settings)
        niknolig_build = (root / "apps/niknolig/build.gradle.kts").read_text(
            encoding="utf-8"
        )
        defense_build = (
            root / "apps/niknolig-defense/build.gradle.kts"
        ).read_text(encoding="utf-8")
        self.assertIn('implementation(project(":electro-engel-core"))', niknolig_build)
        self.assertIn('implementation(project(":support-core"))', niknolig_build)
        self.assertIn('implementation(project(":support-core"))', defense_build)
        self.assertIn('implementation(project(":electro-engel-core"))', defense_build)
        self.assertNotIn('implementation(project(":niknolig-defense"))', niknolig_build)
        self.assertNotIn('implementation(project(":niknolig"))', defense_build)

        core = root / "modules/electro-engel/core"
        core_source = (
            core / "src/main/kotlin/org/elektroengel/core/Analysis.kt"
        ).read_text(encoding="utf-8")
        self.assertTrue((core / "src/test/kotlin/org/elektroengel/core/AnalysisTest.kt").is_file())
        self.assertNotRegex(core_source, r"\b(?:android|com\.niknolig)\.")
        for forbidden in ("HttpURLConnection", "System.out", "println(", "SharedPreferences"):
            self.assertNotIn(forbidden, core_source)
        self.assertNotIn(
            "com.android",
            (core / "build.gradle.kts").read_text(encoding="utf-8"),
        )
        swift_core = root / "modules/electro-engel/ios/ElectroEngelAnalyzer.swift"
        self.assertTrue(swift_core.is_file())
        swift_source = swift_core.read_text(encoding="utf-8")
        for forbidden in ("URLSession", "UserDefaults", "print("):
            self.assertNotIn(forbidden, swift_source)
        project = (root / "apps/ios/NIKNOLIG.xcodeproj/project.pbxproj").read_text(
            encoding="utf-8"
        )
        self.assertIn("ElectroEngelAnalyzer.swift", project)
        self.assertEqual(
            swift_core.resolve(),
            (root / "apps/ios/../../modules/electro-engel/ios/ElectroEngelAnalyzer.swift").resolve(),
        )
        defense_sources = next(
            line for line in project.splitlines()
            if "A10000000000000000000072 /* Sources */" in line
        )
        self.assertNotIn("ElectroEngelAnalyzer.swift", defense_sources)

        architecture = (
            root / "docs/electro-engel-architecture-and-migration.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Kotlin/JVM-Core", architecture)
        self.assertIn("SecurityChain-P0 bleiben BLOCKED", architecture)
        self.assertIn("NIKNOLIG-Integration", architecture)
        self.assertIn("NIKNOLIG-Abhängigkeiten im Core", architecture)
        self.assertIn("python3 -m unittest discover -s backend/tests", architecture)

    def test_security_decision_matrix_covers_all_decisions_without_closing_them(self):
        specification = (
            BACKEND.parent / "docs/securitychain-p0-specification.md"
        ).read_text(encoding="utf-8")
        section = specification.split(
            "## 10. Offene Entscheidungen und menschliche Freigaben", 1
        )[1].split("## 11. Versionierung und Änderungssteuerung", 1)[0]
        rows = [
            [cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in section.splitlines()
            if line.startswith("| D-")
        ]
        expected_ids = {f"D-{number:02}" for number in range(1, 13)}
        self.assertEqual(expected_ids, {row[0] for row in rows})
        self.assertEqual(len(expected_ids), len(rows))
        statuses = {
            "TECHNISCH NACHGEWIESEN",
            "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "BLOCKIERT / NACHWEIS FEHLT",
        }
        for row in rows:
            with self.subTest(decision=row[0]):
                self.assertEqual(7, len(row))
                self.assertIn(row[1], statuses)
                self.assertTrue(all(row[2:]))
        self.assertIn(
            "Keine D-01–D-12-Entscheidung ist durch diese Bestandsprüfung geschlossen.",
            section,
        )
        self.assertIn("BLE bleibt deaktiviert", section)
        self.assertIn(
            "eine iOS-Implementierung noch eine Validierung",
            section,
        )

    def test_section_10_closeout_preserves_each_open_decision_status(self):
        specification = (
            BACKEND.parent / "docs/securitychain-p0-specification.md"
        ).read_text(encoding="utf-8")
        section = specification.split(
            "## 10. Offene Entscheidungen und menschliche Freigaben", 1
        )[1].split("## 11. Versionierung und Änderungssteuerung", 1)[0]
        statuses = {
            "D-01": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-02": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-03": "BLOCKIERT / NACHWEIS FEHLT",
            "D-04": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-05": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-06": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-07": "TECHNISCH NACHGEWIESEN",
            "D-08": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-09": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-10": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
            "D-11": "BLOCKIERT / NACHWEIS FEHLT",
            "D-12": "ENTSCHEIDUNG DURCH MENSCHEN ERFORDERLICH",
        }
        rows = {
            cells[0]: cells[1]
            for cells in (
                [cell.strip() for cell in line.strip().strip("|").split("|")]
                for line in section.splitlines()
                if line.startswith("| D-")
            )
        }
        self.assertEqual(statuses, rows)
        self.assertIn("Technischer Abschluss von Abschnitt 10", section)
        self.assertIn("D-03 und D-11", section)
        self.assertIn("nicht aber SecurityChain-P0 freigegeben oder erfüllt", section)
        self.assertIn(
            "Keine D-01–D-12-Entscheidung ist durch diese Bestandsprüfung geschlossen.",
            section,
        )

    def test_current_android_ble_and_ios_targets_are_explicit(self):
        root = BACKEND.parent
        for app in ("niknolig", "niknolig-defense"):
            manifest = (
                root / "apps" / app / "src/main/AndroidManifest.xml"
            ).read_text(encoding="utf-8")
            with self.subTest(app=app):
                permissions = re.findall(
                    r'<uses-permission android:name="([^"]+)"', manifest
                )
                self.assertEqual(
                    [
                        "android.permission.INTERNET",
                        "android.permission.POST_NOTIFICATIONS",
                    ],
                    permissions,
                )
                self.assertNotIn("BLUETOOTH", manifest.upper())
        ios = root / "apps" / "ios"
        project = ios / "NIKNOLIG.xcodeproj" / "project.pbxproj"
        self.assertTrue((ios / "NIKNOLIGApp.swift").is_file())
        self.assertTrue((ios / "NIKNOLIGDefenseApp.swift").is_file())
        self.assertTrue(project.is_file())
        project_contents = project.read_text(encoding="utf-8")
        self.assertIn("name = NIKNOLIG;", project_contents)
        self.assertIn('name = "NIKNOLIG Defense";', project_contents)
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = com.niknolig.app;", project_contents)
        self.assertIn(
            "PRODUCT_BUNDLE_IDENTIFIER = com.niknolig.defense;",
            project_contents,
        )

    def test_support_queues_do_not_persist_free_text(self):
        root = BACKEND.parent
        activities = (
            root / "apps/niknolig/src/main/java/com/niknolig/app/SupportActivity.kt",
            root / "apps/niknolig-defense/src/main/java/com/niknolig/defense/SupportActivity.kt",
            root / "apps/ios/NIKNOLIGApp.swift",
            root / "apps/ios/NIKNOLIGDefenseApp.swift",
        )
        for path in activities:
            with self.subTest(activity=path.name, app=path.parent.name):
                source = path.read_text(encoding="utf-8")
                encrypted_arguments = re.findall(
                    r"payloadCipher\.encrypt\(([^)]*)\)", source
                )
                self.assertTrue(encrypted_arguments)
                self.assertTrue(all(argument.strip() == '""' for argument in encrypted_arguments))

    def test_support_privacy_texts_do_not_claim_encrypted_questions(self):
        root = BACKEND.parent
        sources = [
            *root.glob("apps/*/src/main/res/values*/support_strings.xml"),
            root / "apps/ios/NIKNOLIGApp.swift",
            root / "apps/ios/NIKNOLIGDefenseApp.swift",
        ]
        self.assertEqual(len(sources), 6)
        claims = re.compile(
            r"(Fragen|Anfragen?)\s+bleiben\s+(lokal\s+)?verschlüsselt"
            r"|questions\s+stay\s+encrypted|(stored|gespeichert)\s+encrypted"
            r"|lokal\s+verschlüsselt\s+vorgemerkt|sicher verschlüsselt und vorgemerkt",
            re.IGNORECASE,
        )
        for path in sources:
            with self.subTest(source=str(path.relative_to(root))):
                self.assertIsNone(claims.search(path.read_text(encoding="utf-8")))

    def test_support_privacy_notices_cover_legacy_tickets_and_backup_limits(self):
        root = BACKEND.parent
        for app in ("niknolig", "niknolig-defense"):
            main = root / "apps" / app / "src/main"
            for folder, expected in (
                ("values", ("Wiederhergestellte ältere Vorgänge", "Migration", "allowBackup=false")),
                ("values-en", ("Restored older tickets", "migrated", "allowBackup=false")),
            ):
                with self.subTest(app=app, locale=folder):
                    resources = ET.parse(main / "res" / folder / "support_strings.xml")
                    strings = {
                        item.get("name"): item.text
                        for item in resources.findall("string")
                    }
                    self.assertTrue(all(
                        term in strings["support_answer_privacy"]
                        for term in expected
                    ))
                    for term in expected[:2]:
                        self.assertIn(term, strings["support_ticket_queued"])
            manifest = ET.parse(main / "AndroidManifest.xml")
            self.assertEqual(
                "false",
                manifest.find("./application").get(
                    "{http://schemas.android.com/apk/res/android}allowBackup"
                ),
            )

        for filename in ("NIKNOLIGApp.swift", "NIKNOLIGDefenseApp.swift"):
            source = (root / "apps/ios" / filename).read_text(encoding="utf-8")
            with self.subTest(app=filename):
                self.assertIn("Wiederhergestellte ältere Vorgänge", source)
                self.assertIn("iCloud-Backups", source)
                self.assertIn("vor der Migration erstellte Backups", source)

        support_core = (
            root / "modules/support/ios/Sources/SupportCore/SupportCore.swift"
        ).read_text(encoding="utf-8")
        for target in ("directory", "protectedURL"):
            with self.subTest(backup_exclusion_target=target):
                self.assertIn(
                    "resourceValues.isExcludedFromBackup = true\n"
                    f"        try {target}.setResourceValues(resourceValues)",
                    support_core,
                )
        self.assertIn("completeUntilFirstUserAuthentication", support_core)
        self.assertIn("defaults.removeObject(forKey: key)", support_core)

    @unittest.skipIf(
        Draft202012Validator is None,
        "jsonschema is optional; structural assertions still run",
    )
    def test_schemas_accept_valid_contracts_and_reject_negative_cases(self):
        schemas = {
            path.name.removesuffix(".schema.json"): json.loads(
                path.read_text(encoding="utf-8")
            )
            for path in (BACKEND / "contracts").glob("*.schema.json")
        }
        for schema in schemas.values():
            Draft202012Validator.check_schema(schema)

        consent = {
            "contractVersion": "1.0",
            "consentId": "00000000-0000-4000-8000-000000000001",
            "subjectRef": "opaque-subject-ref-001",
            "grantedByInstallationId": "00000000-0000-4000-8000-000000000002",
            "grantedByAppArea": "niknolig",
            "targetInstallationId": "00000000-0000-4000-8000-000000000003",
            "targetAppArea": "niknolig-defense",
            "purpose": {
                "code": "assistant_session_resume",
                "dataCategories": ["session_resume_marker"],
            },
            "userFacingTextVersion": "consent.v1",
            "grantedAt": "2026-10-16T00:00:00Z",
            "expiresAt": "2026-10-16T01:00:00Z",
        }
        event = {
            "contractVersion": "1.0",
            "eventId": "00000000-0000-4000-8000-000000000004",
            "eventType": "grant",
            "consentId": consent["consentId"],
            "actorInstallationId": consent["grantedByInstallationId"],
            "actorAppArea": "niknolig",
            "targetInstallationId": consent["targetInstallationId"],
            "targetAppArea": "niknolig-defense",
            "purposeCode": "assistant_session_resume",
            "occurredAt": "2026-10-16T00:00:00Z",
            "correlationId": "00000000-0000-4000-8000-000000000005",
        }
        capability = {
            "contractVersion": "1.0",
            "pluginId": "com.example.depth",
            "pluginVersion": "1.0.0",
            "sensorType": "depth_camera",
            "providerId": "android.camera2",
            "availability": "available",
            "permissionState": "granted",
            "requiredAndroidPermissions": ["android.permission.CAMERA"],
            "capabilities": ["depth_map"],
            "discoveredAt": "2026-10-16T00:00:00Z",
        }
        summary = {
            "contractVersion": "1.0",
            "sensorType": "depth_camera",
            "providerId": "android.camera2",
            "sourceInstallationId": consent["grantedByInstallationId"],
            "targetInstallationId": consent["targetInstallationId"],
            "purposeCode": "sensor_depth_summary",
            "capturedAt": "2026-10-16T00:00:00Z",
            "processedOnDevice": True,
            "dataClass": "derived_depth_summary",
            "retentionPolicyId": "approved-policy.pending",
            "transmission": "consented_remote",
            "consentId": consent["consentId"],
            "summary": {
                "metric": "nearest_depth_m",
                "value": 1.5,
                "unit": "m",
            },
        }
        link_message = {
            "contractVersion": "1.0",
            "messageId": "00000000-0000-4000-8000-000000000011",
            "sessionId": "00000000-0000-4000-8000-000000000012",
            "senderInstallationId": "00000000-0000-4000-8000-000000000013",
            "senderAppArea": "niknolig",
            "recipientAppArea": "niknolig-defense",
            "sequence": 1,
            "eventType": "session.heartbeat",
            "issuedAt": "2026-10-16T00:00:00Z",
            "expiresAt": "2026-10-16T00:01:00Z",
            "nonce": "A" * 22,
            "signature": "B" * 86,
        }
        valid_instances = {
            "device-consent-v1": consent,
            "consent-audit-event-v1": event,
            "sensor-capability-v1": capability,
            "sensor-summary-v1": summary,
            "device-link-message-v1": link_message,
        }
        invalid_instances = {
            "device-consent-v1": [
                {**consent, "targetInstallationId": None},
                {
                    **consent,
                    "purpose": {
                        "code": "assistant_session_resume",
                        "dataCategories": ["derived_depth_summary"],
                    },
                },
                {**consent, "unapprovedContent": "private message"},
            ],
            "consent-audit-event-v1": [
                {**event, "sensorPayload": "must not be logged"},
            ],
            "sensor-capability-v1": [
                {**capability, "permissionState": "denied"},
                {**capability, "sensorType": "infrared"},
                {**capability, "sensorType": "other"},
            ],
            "sensor-summary-v1": [
                {**summary, "processedOnDevice": False},
                {key: value for key, value in summary.items() if key != "consentId"},
                {**summary, "dataClass": "derived_environment_summary"},
                {**summary, "rawImage": "base64-data"},
            ],
            "device-link-message-v1": [
                {**link_message, "contractVersion": "2.0"},
                {**link_message, "sequence": 0},
                {**link_message, "eventType": "device.unlock"},
                {**link_message, "extra": "not allowed"},
                {key: value for key, value in link_message.items() if key != "signature"},
            ],
        }
        for name, instance in valid_instances.items():
            validator = Draft202012Validator(schemas[name])
            with self.subTest(schema=name, case="valid"):
                self.assertTrue(validator.is_valid(instance))
            for invalid in invalid_instances[name]:
                with self.subTest(schema=name, case="invalid"):
                    self.assertFalse(validator.is_valid(invalid))


class IosAccountFlowTests(unittest.TestCase):
    def test_both_ios_targets_compile_account_flows_and_register_own_link_scheme(self):
        root = BACKEND.parent
        project = (root / "apps/ios/NIKNOLIG.xcodeproj/project.pbxproj").read_text(encoding="utf-8")
        self.assertEqual(1, project.count("AccountAuth.swift */ = {isa = PBXFileReference"))
        self.assertEqual(4, len(re.findall(r"AccountAuth\.swift in (?:NIKNOLIG|Defense) Sources", project)))
        self.assertEqual(4, project.count('INFOPLIST_FILE = "AccountLinks-Info.plist"'))
        plist = (root / "apps/ios/AccountLinks-Info.plist").read_text(encoding="utf-8")
        self.assertIn("<string>$(PRODUCT_BUNDLE_IDENTIFIER)</string>", plist)
        for key in ("AccountAuthKey", "AccountAuthURL", "BackendBaseURL",
                    "AISubscriptionProductID", "DefensePurchaseProductID"):
            self.assertIn(f"<key>{key}</key>\n\t<string>$(INFOPLIST_KEY_{key})</string>", plist)
        auth = (root / "modules/billing/ios/AccountAuth.swift").read_text(encoding="utf-8")
        for endpoint in ("/auth/v1/signup", "/auth/v1/resend", "/auth/v1/recover", "/auth/v1/user", "/auth/v1/logout"):
            self.assertIn(endpoint, auth)
        self.assertIn('"code_challenge_method": "s256"', auth)
        billing = (root / "modules/billing/ios/StoreBilling.swift").read_text(encoding="utf-8")
        for call in ("func signUp(", "func resendConfirmation(", "func requestPasswordReset(",
                     "func completePasswordReset(", "func restoreSession("):
            self.assertIn(call, billing)
        for filename in ("NIKNOLIGApp.swift", "NIKNOLIGDefenseApp.swift"):
            self.assertIn(".onOpenURL", (root / "apps/ios" / filename).read_text(encoding="utf-8"))

    def test_reset_verifier_and_form_order(self):
        root = BACKEND.parent
        auth = (root / "modules/billing/ios/AccountAuth.swift").read_text(encoding="utf-8")
        billing = (root / "modules/billing/ios/StoreBilling.swift").read_text(encoding="utf-8")
        self.assertIn("func saveVerifier(_ verifier: String, now: Date = Date()) -> Bool", auth)
        request = billing.split("func requestPasswordReset(", 1)[1].split("private func report(", 1)[0]
        self.assertLess(request.index("credentials.stageVerifier"), request.index("await auth.recover"))
        self.assertGreater(request.index("credentials.saveVerifier"), request.index("await auth.recover"))
        self.assertIn(".requestRejected", request)
        handler = billing.split("func handle(link url: URL)", 1)[1].split("func completePasswordReset", 1)[0]
        self.assertEqual(1, handler.count("credentials.clearVerifier()"))
        self.assertIn("if credentials.loadVerifier() == verifier { credentials.clearVerifier() }", handler)
        self.assertIn("credentials.loadVerifier(staged: true)", handler)
        self.assertIn("if result != .verifierMismatch { break }", handler)
        self.assertIn('case code == "bad_code_verifier": return .verifierMismatch', auth)
        section = billing.split("private var accountSection:", 1)[1].split("private func switchMode", 1)[0]
        self.assertLess(section.index("if billing.recoveryPending"), section.index("else if billing.signedIn"))

    def test_confirmation_links_use_verified_https_and_pending_links_wait_for_idle(self):
        root = BACKEND.parent
        auth = (root / "modules/billing/ios/AccountAuth.swift").read_text(encoding="utf-8")
        billing = (root / "modules/billing/ios/StoreBilling.swift").read_text(encoding="utf-8")
        self.assertIn("AccountRedirect.confirmation(origin: api?.origin)", billing)
        self.assertNotIn("://auth/confirmed", billing)
        for call in ("func signUp(", "func resendConfirmation("):
            body = auth.split(call, 1)[1].split("\n    }\n", 1)[0]
            self.assertIn("guard AccountRedirect.isVerifiedHTTPS(redirectTo) else { return .notConfigured }", body)
        view = billing.split("struct BillingView", 1)[1]
        process = view.split("private func processPendingLink()", 1)[1].split("private var accountSection", 1)[0]
        self.assertLess(process.index("guard !billing.busy"), process.index("inbox.pending = nil"))
        self.assertLess(process.index("inbox.pending = nil"), process.index("await billing.handle(link: url)"))
        self.assertIn(".onChange(of: billing.busy)", view)
        receive = view.split(".onReceive(inbox.$pending)", 1)[1].split(".onChange", 1)[0]
        self.assertNotIn("inbox.pending = nil", receive)

    def test_confirmation_page_is_static_scriptless_apart_from_fragment_removal(self):
        caddy = (BACKEND / "Caddyfile").read_text(encoding="utf-8")
        page = caddy.split("handle @account_confirmed {", 1)[1].split("\n\thandle {", 1)[0]
        self.assertIn("path /account/confirmed", caddy)
        self.assertIn('Referrer-Policy "no-referrer"', page)
        self.assertIn("default-src 'none'; script-src 'sha256-", page)
        script = re.search(r"<script>(.*?)</script>", page).group(1)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", page)
        self.assertEqual('history.replaceState(null,"",location.pathname)', script)
        self.assertNotIn("reverse_proxy", page)

    def test_android_confirmation_redirect_is_https_and_no_custom_scheme_receiver(self):
        root = BACKEND.parent
        for app, package in (("niknolig", "app"), ("niknolig-defense", "defense")):
            manifest = (root / f"apps/{app}/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
            self.assertNotIn('android:path="/confirmed"', manifest)
            source = (root / f"apps/{app}/src/main/java/com/niknolig/{package}/AccountRecovery.kt").read_text(
                encoding="utf-8")
            self.assertNotIn("://auth/confirmed", source)
            self.assertIn("confirmation(BuildConfig.BACKEND_BASE_URL)", source)

    def test_account_credentials_and_session_retry_wiring(self):
        root = BACKEND.parent
        auth = (root / "modules/billing/ios/AccountAuth.swift").read_text(encoding="utf-8")
        billing = (root / "modules/billing/ios/StoreBilling.swift").read_text(encoding="utf-8")
        chat = (root / "modules/billing/ios/AIChat.swift").read_text(encoding="utf-8")
        save = auth.split("func save(_ account:", 1)[1].split("func delete(", 1)[0]
        self.assertLess(save.index("SecItemUpdate"), save.index("SecItemAdd"))
        self.assertIn("errSecItemNotFound", save)
        self.assertNotIn("delete(account)", save)
        renewal = billing.split("private func renewSession(", 1)[1].split("func chatRenewal()", 1)[0]
        self.assertIn("task = renewal.task", renewal)
        self.assertIn("credentials.refreshToken == stored", renewal)
        self.assertIn("case .invalidCredentials:", renewal)
        self.assertIn("credentialStorageFailed", renewal)
        self.assertIn("renewing: false", billing.split("private func checkPurchaseEligibility", 1)[1])
        self.assertIn("return try await operation(renewed)", chat)
        self.assertIn("case .rateLimited, .providerUnavailable, .unavailable, .renewalUnavailable: return true", chat)
        self.assertIn("throw ChatFailure.renewalUnavailable(message)", billing)
        redemption = billing.split("private func redeem(", 1)[1].split("private func handle(", 1)[0]
        self.assertIn("return await redeem(transaction, renewing: false)", redemption)
        self.assertIn("accountToken(for: transaction.productID) == account", redemption)
        self.assertLess(redemption.index('"/v1/subscriptions/ai/purchase"'), redemption.index("await transaction.finish()"))
        self.assertLess(redemption.index('"/v1/entitlements/defense/purchase"'), redemption.rindex("await transaction.finish()"))
        self.assertNotIn("if failure == .unauthorized { onUnauthorized() }", chat)


class ContainerImageTests(unittest.TestCase):
    def test_image_contains_every_local_module_the_asgi_app_imports(self):
        import ast
        local = {path.stem for path in BACKEND.glob("*.py")}
        dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
        ignore = (BACKEND / ".dockerignore").read_text(encoding="utf-8").split()
        copied = {name[:-3] for line in dockerfile.splitlines() if line.startswith("COPY ")
                  for name in line.split()[1:-1] if name.endswith(".py")}
        pending, needed = ["asgi"], set()
        while pending:
            module = pending.pop()
            for node in ast.walk(ast.parse((BACKEND / f"{module}.py").read_text(encoding="utf-8"))):
                names = ([a.name.split(".")[0] for a in node.names] if isinstance(node, ast.Import)
                         else [node.module.split(".")[0]] if isinstance(node, ast.ImportFrom)
                         and node.module and node.level == 0 else [])
                for name in names:
                    if name in local and name not in needed:
                        needed.add(name)
                        pending.append(name)
        self.assertEqual(set(), needed - copied)
        self.assertEqual(set(), {name for name in needed if f"!{name}.py" not in ignore})


if __name__ == "__main__":
    unittest.main()

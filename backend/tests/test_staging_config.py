import os
import subprocess
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


class StagingConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.compose = (BACKEND / "compose.staging.yaml").read_text()
        self.deploy_script = (BACKEND / "scripts/staging-deploy.sh").read_text()

    def test_staging_is_isolated_from_production(self):
        self.assertIn("name: niknolig-staging", self.compose)
        self.assertIn("staging-postgres-data", self.compose)
        self.assertNotIn("niknolig_health", self.compose)
        self.assertNotIn("/opt/nold/backend", self.compose)
        self.assertNotIn("443", self.compose)
        for secret in ("postgres_password", "health_password", "device_api_password", "device_token_secret"):
            self.assertIn("${STAGING_SECRETS_DIR:?", self.compose)
            self.assertIn(f"/{secret}", self.compose)

    def test_only_loopback_port_8001_is_published(self):
        self.assertEqual(1, self.compose.count("ports:"))
        self.assertIn('"127.0.0.1:8001:8000"', self.compose)
        self.assertIn("internal: true", self.compose)

    def test_device_api_and_supabase_auth_are_required(self):
        self.assertIn('DEVICE_API_ENABLED: "1"', self.compose)
        for name in ("AUTH_ISSUER", "AUTH_AUDIENCE", "AUTH_JWKS_URL"):
            self.assertIn(f"{name}: ${{{name}:?", self.compose)

    def test_no_credentials_in_templates(self):
        env = (BACKEND / "staging.env.example").read_text()
        self.assertNotIn("PASSWORD=", env.upper())
        self.assertIn("REPLACE_STAGING_REF", env)

    def test_staging_caddy_targets_only_staging_host_and_allowlisted_paths(self):
        caddy = (BACKEND / "Caddyfile.staging").read_text()
        self.assertIn("staging-api.niknolig.com {", caddy)
        self.assertNotIn("auto_https off", caddy)
        self.assertIn("reverse_proxy 127.0.0.1:8001", caddy)
        self.assertIn("respond 404", caddy)

    def test_device_modules_are_in_the_docker_build_context(self):
        ignore = (BACKEND / ".dockerignore").read_text().split()
        dockerfile = (BACKEND / "Dockerfile").read_text()
        for module in ("device_security.py", "device_store.py", "device_api.py"):
            self.assertIn(f"!{module}", ignore)
            self.assertIn(module, dockerfile)

    def test_staging_script_uses_canonical_paths_and_validated_compose_settings(self):
        self.assertIn('SECRETS_DIR="$(realpath -m -- "$SECRETS_DIR")"', self.deploy_script)
        self.assertIn("get() { grep -E", self.deploy_script)
        self.assertIn("| cut -d= -f2- || true; }", self.deploy_script)
        self.assertIn('export STAGING_SECRETS_DIR="$SECRETS_DIR" STAGING_DB_NAME', self.deploy_script)
        self.assertIn("export AUTH_ISSUER AUTH_AUDIENCE AUTH_JWKS_URL", self.deploy_script)
        self.assertIn("env -u COMPOSE_PROJECT_NAME docker compose --project-name niknolig-staging", self.deploy_script)

    def test_staging_verification_checks_authentication_on_protected_route(self):
        self.assertIn("http://127.0.0.1:8001/v1/devices/me", self.deploy_script)
        self.assertIn('[[ "$code" == 401 ]] ||', self.deploy_script)
        self.assertIn('https://$STAGING_HOST/v1/devices/me', self.deploy_script)
        self.assertIn("Public unauthenticated protected route returned $code (expected 401)", self.deploy_script)
        self.assertNotIn("-X POST", self.deploy_script)

    def test_staging_secrets_are_readable_only_by_the_container_uid(self):
        self.assertIn("setfacl -b --", self.deploy_script)
        self.assertIn('chmod 600 "$SECRETS_DIR/$name"', self.deploy_script)
        self.assertIn("setfacl -m u:10001:r--", self.deploy_script)
        self.assertIn('command -v getfacl >/dev/null', self.deploy_script)
        self.assertIn('$(stat -c %a "$file")" == 640', self.deploy_script)
        self.assertIn('getfacl -cpn -- "$file"', self.deploy_script)
        self.assertIn("$'user::rw-\\nuser:10001:r--\\ngroup::---\\nmask::r--\\nother::---'", self.deploy_script)

    def test_staging_secret_symlinks_are_rejected_before_file_access(self):
        self.assertIn('[[ ! -L "$SECRETS_DIR/$name" ]] ||', self.deploy_script)
        self.assertIn("reject_secret_symlinks", self.deploy_script)
        self.assertLess(self.deploy_script.index("reject_secret_symlinks\n  for name"), self.deploy_script.index('[[ -s "$SECRETS_DIR/$name" ]]'))
        self.assertLess(self.deploy_script.index("reject_secret_symlinks\n  command -v getfacl"), self.deploy_script.index('[[ -s "$file" ]]'))

    def test_deploy_starts_database_and_backs_up_before_migration(self):
        deploy = self.deploy_script.split('  deploy)', 1)[1].split('  verify)', 1)[0]
        self.assertLess(deploy.index("dc up -d --wait postgres"), deploy.index("backup"))
        self.assertLess(deploy.index("backup"), deploy.index("dc run --rm migrate"))


class ProductionDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.compose = (BACKEND / "compose.production.yaml").read_text()
        self.script = (BACKEND / "scripts/production-deploy.sh").read_text()
        self.workflow = (BACKEND.parent / ".github/workflows/backend-deploy.yml").read_text()

    def test_every_chat_and_ai_setting_reaches_the_api_container(self):
        for name in (
            "CHAT_REQUIRE_ENTITLEMENT", "CHAT_RETENTION_DAYS", "CHAT_CALLS_PER_MINUTE",
            "CHAT_USER_DAILY_CALLS", "CHAT_USER_DAILY_COST_MICRO_USD", "CHAT_APP_DAILY_COST_MICRO_USD",
            "CHAT_GLOBAL_DAILY_COST_MICRO_USD", "AI_APP_DAILY_CALLS", "AI_GLOBAL_DAILY_CALLS",
            "AI_APP_DAILY_TOKENS", "AI_CALLS_PER_MINUTE",
        ):
            self.assertIn(f"      {name}: ${{{name}", self.compose)

    def test_deploy_backs_up_then_migrates_through_compose_dependencies(self):
        deploy = self.script.split("deploy() {", 1)[1].split("\n}\n", 1)[0]
        for earlier, later in (("preflight", "approvals"), ("approvals", "dc up -d --wait postgres"),
                               ("dc up -d --wait postgres", "backup"), ("backup", "dc build"),
                               ("dc build", "dc up -d --remove-orphans"),
                               ("dc up -d --remove-orphans", "verify")):
            self.assertLess(deploy.index(earlier), deploy.index(later))
        self.assertIn("service_completed_successfully", self.compose.split("  api:", 1)[1].split("  proxy:", 1)[0])
        self.assertIn('[[ "$(stat -c %a "$ENV_FILE")" =~ ^[46]00$ ]]', self.script)

    def test_production_compose_preserves_the_documented_project_identity(self):
        self.assertIn('docker compose --project-name "$(basename "$PRODUCTION_ROOT")"', self.script)
        self.assertNotIn("niknolig-production", self.script)

    def test_production_auth_requires_complete_app_or_shared_triples(self):
        self.assertIn("auth_preflight", self.script)
        self.assertIn('issuer="$(get "${area}_AUTH_ISSUER")"', self.script)
        self.assertIn('jwks="$(get "${area}_AUTH_JWKS_URL")"', self.script)
        self.assertIn('audience="$(get "${area}_AUTH_AUDIENCE")"', self.script)
        self.assertIn('[[ -n "$issuer" && -n "$jwks" && -n "$audience" ]]', self.script)
        self.assertIn('[[ -n "$shared_issuer" && -n "$shared_jwks" && -n "$shared_audience" ]]', self.script)

    def test_production_preflight_rejects_partial_auth_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "scripts"
            scripts.mkdir()
            script = scripts / "production-deploy.sh"
            script.write_text(self.script)
            script.chmod(0o755)
            commands = root / "commands"
            commands.mkdir()
            for name in ("docker", "age"):
                command = commands / name
                command.write_text("#!/bin/sh\nexit 0\n")
                command.chmod(0o755)
            secrets = root / "secrets"
            secrets.mkdir()
            secret_paths = {}
            for name in ("postgres", "health", "certificate", "private-key"):
                secret = secrets / name
                secret.write_text("test")
                secret_paths[name] = secret

            def run_preflight(auth_settings):
                settings = {
                    "BACKEND_HOSTNAME": "api.example.org",
                    "BACKEND_HOSTNAME_CONFIRMED": "api.example.org",
                    "BACKUP_RECIPIENT": "age1test",
                    "POSTGRES_PASSWORD_SECRET_FILE": str(secret_paths["postgres"]),
                    "HEALTH_PASSWORD_SECRET_FILE": str(secret_paths["health"]),
                    "TLS_CERTIFICATE_FILE": str(secret_paths["certificate"]),
                    "TLS_PRIVATE_KEY_FILE": str(secret_paths["private-key"]),
                    **auth_settings,
                }
                (root / "production.env").write_text(
                    "".join(f"{name}={value}\n" for name, value in settings.items())
                )
                (root / "production.env").chmod(0o600)
                return subprocess.run(
                    [str(script), "preflight"],
                    cwd=root,
                    env={**os.environ, "PATH": f"{commands}:{os.environ['PATH']}",
                         "PRODUCTION_ROOT": str(root)},
                    capture_output=True,
                    text=True,
                    check=False,
                )

            shared = {
                "AUTH_ISSUER": "https://shared.example.org",
                "AUTH_JWKS_URL": "https://shared.example.org/keys",
                "AUTH_AUDIENCE": "authenticated",
            }
            self.assertEqual(0, run_preflight(shared).returncode)
            partial_override = {**shared, "DEFENSE_AUTH_ISSUER": "https://defense.example.org"}
            result = run_preflight(partial_override)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("DEFENSE authentication requires its complete", result.stderr)
            app_overrides = {
                f"{area}_AUTH_{field}": value
                for area, host in (("NIKNOLIG", "niknolig"), ("DEFENSE", "defense"))
                for field, value in (
                    ("ISSUER", f"https://{host}.example.org"),
                    ("JWKS_URL", f"https://{host}.example.org/keys"),
                    ("AUDIENCE", "authenticated"),
                )
            }
            self.assertEqual(0, run_preflight(app_overrides).returncode)
            incomplete_shared = {key: value for key, value in shared.items() if key != "AUTH_JWKS_URL"}
            result = run_preflight(incomplete_shared)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("NIKNOLIG authentication requires its complete", result.stderr)

    def test_contract_schema_is_explicitly_approved_for_deploy_migrations(self):
        self.assertIn("APPROVE_CONTRACT_SCHEMA: ${APPROVE_CONTRACT_SCHEMA:-0}", self.compose)
        self.assertIn("approve_contract=args.approve_contract_schema", (BACKEND / "migrate.py").read_text())
        self.assertIn('os.environ.get("APPROVE_CONTRACT_SCHEMA") == "1"', (BACKEND / "migrate.py").read_text())
        self.assertIn('export APPROVE_CONTRACT_SCHEMA=1', self.script)

    def test_production_backup_is_encrypted_and_fails_closed(self):
        self.assertIn('command -v age', self.script)
        self.assertIn('need BACKUP_RECIPIENT', self.script)
        self.assertIn('age --encrypt --recipient "$(get BACKUP_RECIPIENT)"', self.script)
        self.assertIn('age --encrypt --recipient "$recipient" > "$BACKUP_TEMP"', self.script)
        self.assertIn('BACKUP_DIR=/opt/nold/backups', self.script)
        self.assertNotIn(".sql.gz", self.script)
        self.assertIn("BACKUP_RECIPIENT=age1REPLACE_WITH_OPERATOR_PROVISIONED_RECIPIENT", (BACKEND / "production.env.example").read_text())

    def test_workflow_deploys_only_tested_main_commits_with_pinned_host_key(self):
        self.assertIn("workflow_run.conclusion == 'success'", self.workflow)
        self.assertIn("StrictHostKeyChecking=yes", self.workflow)
        self.assertIn("DEPLOY_SSH_KNOWN_HOSTS", self.workflow)
        self.assertIn("persist-credentials: false", self.workflow)


if __name__ == "__main__":
    unittest.main()

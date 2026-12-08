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
        for earlier, later in (("preflight", "approvals"), ("approvals", "backup"), ("backup", "dc build"),
                               ("dc build", "dc up -d"), ("dc up -d", "verify")):
            self.assertLess(deploy.index(earlier), deploy.index(later))
        self.assertIn("service_completed_successfully", self.compose.split("  api:", 1)[1].split("  proxy:", 1)[0])
        self.assertIn('[[ "$(stat -c %a "$ENV_FILE")" =~ ^[46]00$ ]]', self.script)

    def test_workflow_deploys_only_tested_main_commits_with_pinned_host_key(self):
        self.assertIn("workflow_run.conclusion == 'success'", self.workflow)
        self.assertIn("StrictHostKeyChecking=yes", self.workflow)
        self.assertIn("DEPLOY_SSH_KNOWN_HOSTS", self.workflow)
        self.assertIn("persist-credentials: false", self.workflow)


if __name__ == "__main__":
    unittest.main()

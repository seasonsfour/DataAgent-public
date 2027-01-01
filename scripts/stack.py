"""Bootstrap a local Compose deployment and check it without printing credentials."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from smoke import check_api

ROOT = Path(__file__).resolve().parents[1]
URL = "http://localhost:8080"


def first_run():
    path = ROOT / ".env"
    if path.exists():
        return
    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8-sig").splitlines():
        key, _, value = line.partition("=")
        if value.startswith("replace-with-"):
            line = f"{key}={secrets.token_hex(32)}"
        lines.append(line)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")
    print("Created .env for local testing. See DEMO_PASSWORD for sign-in.")


def compose(*args, capture=False, stdin=None):
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True,
                          stdout=subprocess.PIPE if capture else None, encoding="utf-8", input=stdin)


def sync_database_roles():
    # A changed POSTGRES_PASSWORD alone has no effect on existing data volumes.
    compose("up", "-d", "--wait", "--wait-timeout", "300", "app-postgres", "analytics-postgres")
    for service, owner in (("app-postgres", "dataagent"), ("analytics-postgres", "analytics")):
        roles = {owner: "POSTGRES_PASSWORD"}
        if service == "analytics-postgres":
            roles.update(demo_a_reader="DEMO_A_READER_PASSWORD", demo_b_reader="DEMO_B_READER_PASSWORD")
        # psql reads the recreated container's environment. No secret appears in argv.
        statements = ["BEGIN;"]
        for role, variable in roles.items():
            statements.extend([f"\\getenv pw {variable}", f"ALTER ROLE {role} PASSWORD :'pw';"])
        statements.append("COMMIT;")
        compose("exec", "-T", service, "psql", "-X", "-v", "ON_ERROR_STOP=1",
                "-U", owner, "-d", owner, stdin="\n".join(statements) + "\n")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-config", action="store_true", help="Only create missing .env and validate Compose")
    mode.add_argument("--verify-only", action="store_true", help="Check an already running deployment")
    mode.add_argument("--verify-deepseek", action="store_true",
                      help="Start Compose and run one paid DeepSeek analysis (up to three model calls)")
    mode.add_argument("--sync-passwords", action="store_true", help="Apply configured demo and database passwords to existing volumes")
    options = parser.parse_args()
    first_run()
    compose("config", "--quiet")
    if options.check_config:
        print("Compose configuration is valid.")
        return
    subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], check=True, cwd=ROOT)
    config = json.loads(compose("config", "--format", "json", capture=True).stdout)["services"]
    env = config["worker"]["environment"]
    origin = config["api"]["environment"]["APP_ORIGIN"]
    if options.verify_deepseek:
        if (env.get("LLM_PROVIDER") != "compatible"
                or env.get("LLM_BASE_URL", "").strip().rstrip("/") not in
                {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
                or not env.get("LLM_MODEL", "").strip().startswith("deepseek-")
                or not env.get("LLM_API_KEY", "").strip()):
            raise RuntimeError("Check DeepSeek provider, official URL, model and key in .env")
        if origin != URL:
            raise RuntimeError("DeepSeek verification requires APP_ORIGIN=http://localhost:8080")
    if options.sync_passwords:
        sync_database_roles()
    if not options.verify_only:
        compose("up", "-d", "--build", "--wait", "--wait-timeout", "300")
    if options.sync_passwords:
        compose("run", "--rm", "--no-deps", "migration", "python", "-m", "app.seed", "--sync-passwords")
    compose("ps")
    compose("exec", "-T", "worker", "python", "-m", "app.verify_readers")
    for _ in range(30):
        try:
            with urlopen(URL + "/api/v1/health/ready", timeout=3) as res:
                if json.load(res).get("status") == "ready":
                    break
        except (URLError, TimeoutError, ValueError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Nginx/API readiness failed")
    password = config["migration"]["environment"]["DEMO_PASSWORD"]
    if options.verify_deepseek:
        print("Submitting one paid DeepSeek analysis through the local API...", flush=True)
        check_api(URL, password, postgres=True, deepseek_model=env["LLM_MODEL"].strip())
        return
    if env.get("LLM_PROVIDER", "mock") != "mock":
        print("External provider configured. Skipping model requests to avoid paid calls.")
        return
    if origin != URL:
        raise RuntimeError("This local smoke test requires APP_ORIGIN=http://localhost:8080")
    check_api(URL, password, postgres=True)
    print("Verified DataAgent at " + URL)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, OSError, RuntimeError, ValueError, KeyError) as err:
        print(f"Deployment check stopped: {err}", file=sys.stderr)
        sys.exit(1)

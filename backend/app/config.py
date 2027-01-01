from pathlib import Path
import os, json, re

ROOT = Path(__file__).resolve().parents[2]
LOCAL_DIR = Path(os.environ.get("DATAAGENT_LOCAL_DIR") or ROOT / ".local").resolve()
LOCAL_DIR.mkdir(parents=True, exist_ok=True)
APP_DATABASE_URL = os.getenv("APP_DATABASE_URL", f"sqlite:///{LOCAL_DIR / 'app.db'}")
LOCAL = APP_DATABASE_URL.startswith("sqlite")
BROKER = os.getenv("REDIS_BROKER_URL", "")
if not LOCAL and BROKER and not BROKER.startswith(("redis://","rediss://")):
    raise RuntimeError("Expected a Redis broker")
SECRET = os.getenv("JWT_SIGNING_KEY", "")
if not SECRET:
    if not LOCAL:
        raise RuntimeError("JWT_SIGNING_KEY is required")
    # Persist a random local-only secret so sessions survive restarts.
    secret_file = LOCAL_DIR / "session.key"
    if not secret_file.exists():
        import secrets
        try:
            with secret_file.open("x") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    SECRET = secret_file.read_text().strip()
ORIGIN = os.getenv("APP_ORIGIN", "http://localhost:5173").rstrip("/")
SECURE_COOKIE = os.getenv("SECURE_COOKIE", "false").lower() == "true"
QUERY_TIMEOUT_MS = 5000
RUN_DEADLINE_SEC = 60
QUEUE_DEADLINE_SEC = 120
LEASE_SEC = 30
SOURCES = {
    "demo_a": os.getenv("DEMO_A_READER_DSN", ""),
    "demo_b": os.getenv("DEMO_B_READER_DSN", ""),
}
SOURCE_BINDINGS = {"demo_a":"workspace-a","demo_b":"workspace-b"}
from urllib.parse import urlsplit
READER_HOSTS=set(os.getenv("READER_HOSTS","analytics-postgres:5432").lower().split(","))
def approved(dsn):
    u=urlsplit(dsn)
    if u.scheme not in ("mysql","postgres","postgresql") or not u.hostname or u.query or u.fragment:
        return False
    port=u.port or (3306 if u.scheme=="mysql" else 5432)
    return (f"{u.hostname}:{port}" in READER_HOSTS and bool(re.fullmatch(r"/[A-Za-z0-9_]+",u.path))
            and bool(re.fullmatch(r"[a-z0-9_.-]+",u.hostname)))

def mysql(key):
    return SOURCES.get(key,"").startswith("mysql://")

try:
    for key, entry in json.loads(os.getenv("EXTRA_READERS_JSON") or "{}").items():
        if (not re.fullmatch(r"ext_[a-z][a-z0-9_]{0,14}",key)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,36}",entry["workspace"])
                or not approved(entry["dsn"])):
            raise ValueError()
        SOURCES[key]=entry["dsn"]
        SOURCE_BINDINGS[key]=entry["workspace"]
except (KeyError,ValueError,TypeError,AttributeError):
    raise RuntimeError("Invalid external reader configuration") from None

"""Start the built frontend and mock API for one Playwright worker only."""
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading

import uvicorn


ROOT = Path(__file__).resolve().parents[1]


def main():
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").is_file() or not (dist / "assets").is_dir():
        raise SystemExit("Run npm run build in frontend before starting Playwright.")

    with tempfile.TemporaryDirectory(prefix="dataagent-e2e-") as temp, socket.socket() as listener:
        # Keep the socket reserved until Uvicorn takes over. Never reuse a dev server.
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        os.environ.update(
            DATAAGENT_LOCAL_DIR=temp,
            APP_DATABASE_URL="sqlite:///" + (Path(temp) / "app.db").as_posix(),
            APP_ORIGIN=origin,
            DEMO_PASSWORD="e2e-only-password",
            JWT_SIGNING_KEY=secrets.token_hex(32),
            SECURE_COOKIE="false",
            LLM_PROVIDER="mock",
            LLM_API_KEY="",
            REDIS_BROKER_URL="",
            DEMO_A_READER_DSN="",
            DEMO_B_READER_DSN="",
        )
        sys.path.insert(0, str(ROOT / "backend"))
        from app.main import app
        from app.models import engine
        from app.runs import pool

        class TestServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    print(origin, flush=True)

        server = TestServer(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))

        def stop_on_disconnect():
            # The worker closes stdin even when a test fails. This also works
            # on Windows, where forced termination skips TemporaryDirectory cleanup.
            sys.stdin.buffer.read(1)
            server.should_exit = True

        threading.Thread(target=stop_on_disconnect, daemon=True).start()
        try:
            server.run(sockets=[listener])
        finally:
            pool.shutdown(wait=True)
            engine.dispose()


if __name__ == "__main__":
    main()

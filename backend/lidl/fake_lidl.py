"""
A fake Lidl Plus API for end-to-end tests and local development — no account, no SMS.

Serves the three endpoints lidl.auth / lidl.client use:
  POST /connect/token                    refresh_token or authorization_code grant
  GET  /api/v2/{country}/tickets         paginated stubs, newest first
  GET  /api/v3/{country}/tickets/{id}    receipt detail (HTML or JSON format)

Point the real client at it (only localhost URLs are accepted):
  LIDL_ACCOUNTS_BASE=http://127.0.0.1:8900  LIDL_TICKETS_BASE=http://127.0.0.1:8900/api

Run standalone:  uv run python -m lidl.fake_lidl --port 8900 --seed 42 --format html
"""
import secrets
import threading
from dataclasses import dataclass

from fastapi import FastAPI, Form, Header, HTTPException, Query

from lidl import fake_data


def create_app(receipts: list[tuple[dict, list[dict]]], fmt: str = "html",
               page_size: int | None = None, fail_ids: set[str] | None = None) -> FastAPI:
    """`page_size` forces a server-side page size (to exercise pagination);
    `fail_ids` makes those receipt details return 500 (to exercise error reporting)."""
    app = FastAPI(title="Fake Lidl Plus API")
    newest_first = sorted(receipts, key=lambda ri: ri[0]["date"], reverse=True)
    by_id = {r["id"]: (r, items) for r, items in receipts}
    fail_ids = fail_ids or set()
    state = {"access_token": None}

    def check(authorization: str | None) -> None:
        if not state["access_token"] or authorization != f"Bearer {state['access_token']}":
            raise HTTPException(401, "invalid token")

    @app.post("/connect/token")
    def token(grant_type: str = Form(...), refresh_token: str | None = Form(None),
              code: str | None = Form(None)):
        if grant_type == "refresh_token" and not refresh_token:
            raise HTTPException(400, "refresh_token required")
        if grant_type == "authorization_code" and not code:
            raise HTTPException(400, "code required")
        if grant_type not in ("refresh_token", "authorization_code"):
            raise HTTPException(400, "unsupported grant_type")
        state["access_token"] = "fake-access-" + secrets.token_hex(8)
        return {"access_token": state["access_token"],
                "refresh_token": "fake-refresh-" + secrets.token_hex(8),
                "expires_in": 3600, "token_type": "Bearer"}

    @app.get("/api/v2/{country}/tickets")
    def tickets(country: str, pageNumber: int = Query(1, ge=1), pageSize: int = Query(100, ge=1),
                authorization: str | None = Header(None)):
        check(authorization)
        size = page_size or pageSize
        page = newest_first[(pageNumber - 1) * size: pageNumber * size]
        return {"tickets": [fake_data.to_api_stub(r) for r, _ in page],
                "totalCount": len(newest_first), "size": size}

    @app.get("/api/v3/{country}/tickets/{ticket_id}")
    def ticket(country: str, ticket_id: str, authorization: str | None = Header(None)):
        check(authorization)
        if ticket_id in fail_ids:
            raise HTTPException(500, "injected failure")
        if ticket_id not in by_id:
            raise HTTPException(404, "not found")
        receipt, items = by_id[ticket_id]
        return fake_data.to_api_detail(receipt, items, fmt=fmt)

    return app


@dataclass
class RunningServer:
    base_url: str
    _server: object
    _thread: threading.Thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


def serve_in_thread(app: FastAPI, host: str = "127.0.0.1") -> RunningServer:
    """Start `app` on a free port in a background thread (for tests)."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    tick = threading.Event()  # waits without time.sleep, which callers may stub
    for _ in range(500):
        if server.started:
            break
        tick.wait(0.01)
    else:
        raise RuntimeError("fake Lidl server did not start")
    port = server.servers[0].sockets[0].getsockname()[1]
    return RunningServer(f"http://{host}:{port}", server, thread)


if __name__ == "__main__":
    import argparse
    import uvicorn

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--format", choices=["html", "json"], default="html")
    args = ap.parse_args()
    data = fake_data.generate(seed=args.seed, start=args.start)
    print(f"Serving {len(data)} fake receipts on http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(data, fmt=args.format), host="127.0.0.1", port=args.port)

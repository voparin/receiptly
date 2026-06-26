import json
import threading
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

load_dotenv()

app = FastAPI(title="Lidl Invoices")

_HERE = Path(__file__).parent
app.mount("/static", StaticFiles(directory=_HERE / "static"), name="static")
_jinja = Environment(
    loader=FileSystemLoader(_HERE / "templates"),
    autoescape=True,
)
_jinja.filters["tojson"] = lambda v: json.dumps(v, ensure_ascii=False)

_WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
_sync_status = {"running": False, "message": ""}
_active_runs: dict[str, threading.Event] = {}  # run_id -> stop event


def _fmt(value: float) -> str:
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}"


def _render(name: str, path: str = "/", syncing: bool = False, **ctx) -> HTMLResponse:
    t = _jinja.get_template(name)
    html = t.render(path=path, sync_status=_sync_status.copy(),
                    syncing=syncing, fmt=_fmt, **ctx)
    return HTMLResponse(html)


def _db():
    from lidl import db
    return db


# ── Dashboard ────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    s = _db().stats()
    return _render("index.html", path="/",
                   syncing=bool(request.query_params.get("syncing")),
                   stats=s)


# ── Search ────────────────────────────────────────────────────────────────────

@app.get("/search", response_class=HTMLResponse)
async def search(q: str = "", limit: int = 50):
    from lidl.search import search as do_search
    results = do_search(q)[:limit] if q else []
    return _render("search.html", path="/search", q=q, results=results)


# ── Receipts browser ─────────────────────────────────────────────────────────

@app.get("/receipts", response_class=HTMLResponse)
async def receipts(page: int = 1):
    size = 50
    rows, total = _db().list_receipts(page=page, size=size)
    total_pages = max(1, (total + size - 1) // size)
    return _render("receipts.html", path="/receipts",
                   receipts=rows, page=page, total_pages=total_pages, total=total)


@app.get("/receipts/{receipt_id}", response_class=HTMLResponse)
async def receipt_detail(receipt_id: str):
    receipt, items = _db().get_receipt(receipt_id)
    if receipt is None:
        return HTMLResponse("Receipt not found", status_code=404)
    return _render("receipt.html", path="/receipts",
                   receipt=dict(receipt),
                   items=[dict(i) for i in items])


# ── Items list ────────────────────────────────────────────────────────────────

@app.get("/items", response_class=HTMLResponse)
async def items(sort: str = "times", dir: str = "desc"):
    if sort not in ("times", "spent", "name", "avg", "min", "max"):
        sort = "times"
    if dir not in ("asc", "desc"):
        dir = "desc"
    rows = _db().list_items(sort=sort, direction=dir)
    return _render("items.html", path="/items", rows=rows, sort=sort, dir=dir)


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/stats/spending", response_class=HTMLResponse)
async def stats_spending():
    db = _db()
    monthly = db.monthly_spend()
    weekday = db.spend_by_weekday()
    stores = db.spend_by_store()
    return _render("stats_spending.html", path="/stats/spending",
                   monthly=monthly,
                   monthly_json=json.dumps({
                       "labels": [r["month"] for r in monthly],
                       "spend": [r["spend"] for r in monthly],
                       "avg": [round(r["avg_basket"]) for r in monthly],
                   }),
                   weekday=[{**r, "day": _WEEKDAYS[r["weekday"]]} for r in weekday],
                   stores=stores)


@app.get("/stats/price", response_class=HTMLResponse)
async def stats_price(item: str = ""):
    rows = _db().price_history(item) if item else []
    return _render("stats_price.html", path="/stats/price",
                   item=item, rows=rows,
                   price_json=json.dumps({
                       "labels": [r["date"][:10] for r in rows],
                       "prices": [r["unit_price"] for r in rows],
                       "names": [r["name"] for r in rows],
                   }))


@app.get("/stats/pairs", response_class=HTMLResponse)
async def stats_pairs(min_support: int = 5):
    pairs = _db().basket_pairs(min_support=min_support)
    return _render("stats_pairs.html", path="/stats/pairs",
                   pairs=pairs, min_support=min_support)


@app.get("/stats/basket", response_class=HTMLResponse)
async def stats_basket(top_n: int = 10, min_pct: int = 20):
    if min_pct < 1 or min_pct > 100:
        min_pct = 20
    data = _db().smart_basket_inflation(min_pct=min_pct / 100)
    return _render("stats_basket.html", path="/stats/basket", data=data, min_pct=min_pct)


@app.get("/stats/yoy", response_class=HTMLResponse)
async def stats_yoy():
    rows = _db().yoy_spend()
    enriched = []
    for i, r in enumerate(rows):
        prev = rows[i - 1]["spend"] if i > 0 else None
        diff = r["spend"] - prev if prev else None
        pct = diff / prev * 100 if prev else None
        enriched.append({**r, "diff": diff, "pct": pct})
    return _render("stats_yoy.html", path="/stats/yoy",
                   rows=enriched,
                   yoy_json=json.dumps({
                       "labels": [r["year"] for r in rows],
                       "spend": [r["spend"] for r in rows],
                   }))


# ── AI Insights ───────────────────────────────────────────────────────────────

@app.get("/insights", response_class=HTMLResponse)
async def insights():
    from lidl.ai import SECTIONS
    from lidl import db
    s = db.stats()
    return _render("insights.html", path="/insights",
                   all_sections=SECTIONS,
                   db_earliest=s["earliest"][:10] if s["earliest"] else "",
                   db_latest=s["latest"][:10] if s["latest"] else "")


@app.get("/insights/stream")
async def insights_stream(
    since: str = "",
    until: str = "",
    sections: str = "",
    run_id: str = "",
):
    from lidl.ai import stream_analysis
    selected = [s.strip() for s in sections.split(",") if s.strip()] or None

    stop_event = threading.Event()
    if run_id:
        _active_runs[run_id] = stop_event

    def _generate():
        try:
            for chunk in stream_analysis(
                since=since or None,
                until=until or None,
                selected_sections=selected,
                stop_event=stop_event,
            ):
                if stop_event.is_set():
                    yield f"data: {json.dumps({'type': 'stopped'})}\n\n"
                    return
                yield chunk
        finally:
            _active_runs.pop(run_id, None)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/insights/stop/{run_id}")
async def insights_stop(run_id: str):
    event = _active_runs.get(run_id)
    if event:
        event.set()
        return JSONResponse({"ok": True})
    return JSONResponse({"ok": False, "error": "Run not found"}, status_code=404)


# ── Sync ──────────────────────────────────────────────────────────────────────

def _run_sync():
    _sync_status["running"] = True
    _sync_status["message"] = "Syncing…"
    try:
        from lidl import client, db as dbmod
        dbmod.init()
        stubs = client.list_tickets()
        total = len(stubs)
        for i, stub in enumerate(stubs):
            _sync_status["message"] = f"Fetching {i+1}/{total}…"
            try:
                receipt, items = client.get_ticket(stub["id"])
                dbmod.upsert_receipt(receipt, items)
            except Exception:
                pass
            time.sleep(0.2)
        _sync_status["message"] = f"Done — {total} receipts synced."
    except Exception as e:
        _sync_status["message"] = f"Error: {e}"
    finally:
        _sync_status["running"] = False


@app.post("/sync")
async def sync_trigger():
    if not _sync_status["running"]:
        threading.Thread(target=_run_sync, daemon=True).start()
    return RedirectResponse("/?syncing=1", status_code=303)

"""
JSON API (/api/v1) — the contract the Android app is generated from.

- Every route except /health requires `Authorization: Bearer <RECEIPTLY_API_TOKEN>`.
  If the token is not configured the API fails closed (503).
- Response models are explicit so the generated OpenAPI spec (api/openapi.json)
  is precise enough to generate a typed client. Regenerate with `make api-spec`.
- Handlers stay thin: call lidl.db / lidl.search and return.
"""
import json
import os
import secrets
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.openapi.utils import get_openapi
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

API_TITLE = "Receiptly API"
API_VERSION = "1.0.0"
_WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

_bearer = HTTPBearer(auto_error=False)


def require_token(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    expected = os.getenv("RECEIPTLY_API_TOKEN", "")
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "API disabled: RECEIPTLY_API_TOKEN is not configured")
    if creds is None or not secrets.compare_digest(creds.credentials.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing token",
                            headers={"WWW-Authenticate": "Bearer"})


def _operation_id(route) -> str:
    """Use the handler name as operationId, so generated clients get e.g. `receiptDetail()`."""
    return route.name


public = APIRouter(prefix="/api/v1", tags=["health"], generate_unique_id_function=_operation_id)
router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)],
                   generate_unique_id_function=_operation_id)


def _db():
    from lidl import db
    return db


# ── models ────────────────────────────────────────────────────────────────────

class Health(BaseModel):
    status: Literal["ok"]


class TopItem(BaseModel):
    name: str
    times: int
    total_spent: float | None


class Summary(BaseModel):
    total_receipts: int
    total_spend: float
    earliest: str | None
    latest: str | None
    top_items: list[TopItem]


class ReceiptSummary(BaseModel):
    id: str
    date: str
    store_name: str | None
    store_address: str | None
    total: float | None
    currency: str | None


class ReceiptPage(BaseModel):
    items: list[ReceiptSummary]
    page: int
    size: int
    total: int
    total_pages: int


class LineItem(BaseModel):
    name: str
    quantity: float | None
    unit_price: float | None
    amount: float | None
    tax_group: str | None
    discount: float | None


class ReceiptDetail(ReceiptSummary):
    synced_at: str
    items: list[LineItem]


class SearchHit(BaseModel):
    name: str
    quantity: float | None
    unit_price: float | None
    amount: float | None
    discount: float | None
    receipt_id: str
    date: str
    store_name: str | None
    currency: str | None


class ItemStat(BaseModel):
    name: str
    times: int
    total_spent: float | None
    avg_price: float | None
    min_price: float | None
    max_price: float | None


class MonthSpend(BaseModel):
    month: str
    receipts: int
    spend: float | None
    avg_basket: float | None


class WeekdaySpend(BaseModel):
    weekday: int
    day: str
    receipts: int
    spend: float | None
    avg_basket: float | None


class StoreSpend(BaseModel):
    store_name: str | None
    receipts: int
    spend: float | None
    avg_basket: float | None


class Spending(BaseModel):
    monthly: list[MonthSpend]
    weekday: list[WeekdaySpend]
    stores: list[StoreSpend]


class PricePoint(BaseModel):
    date: str
    name: str
    unit_price: float | None
    quantity: float | None
    amount: float | None


class ItemPair(BaseModel):
    item_a: str
    item_b: str
    times: int


class YearSpend(BaseModel):
    year: str
    receipts: int
    spend: float | None
    avg_basket: float | None
    diff: float | None
    pct: float | None


class SyncStatus(BaseModel):
    running: bool
    message: str


# ── routes ────────────────────────────────────────────────────────────────────

@public.get("/health", response_model=Health)
def health():
    return {"status": "ok"}


@router.get("/summary", response_model=Summary, tags=["stats"])
def summary():
    return _db().stats()


@router.get("/receipts", response_model=ReceiptPage, tags=["receipts"])
def receipts(page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200)):
    rows, total = _db().list_receipts(page=page, size=size)
    return {"items": rows, "page": page, "size": size, "total": total,
            "total_pages": max(1, (total + size - 1) // size)}


@router.get("/receipts/{receipt_id}", response_model=ReceiptDetail, tags=["receipts"],
            responses={404: {"description": "Receipt not found"}})
def receipt_detail(receipt_id: str):
    receipt, items = _db().get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Receipt not found")
    return {**dict(receipt), "items": [dict(i) for i in items]}


@router.get("/search", response_model=list[SearchHit], tags=["receipts"])
def search(q: str = Query(..., min_length=1), limit: int = Query(50, ge=1, le=500)):
    from lidl.search import search as do_search
    return do_search(q)[:limit]


@router.get("/items", response_model=list[ItemStat], tags=["items"])
def items(sort: Literal["times", "spent", "name", "avg", "min", "max"] = "times",
          dir: Literal["asc", "desc"] = "desc"):
    return _db().list_items(sort=sort, direction=dir)


@router.get("/stats/spending", response_model=Spending, tags=["stats"])
def stats_spending():
    db = _db()
    return {
        "monthly": db.monthly_spend(),
        "weekday": [{**r, "day": _WEEKDAYS[r["weekday"]]} for r in db.spend_by_weekday()],
        "stores": db.spend_by_store(),
    }


@router.get("/stats/price", response_model=list[PricePoint], tags=["stats"])
def stats_price(item: str = Query(..., min_length=1)):
    return _db().price_history(item)


@router.get("/stats/pairs", response_model=list[ItemPair], tags=["stats"])
def stats_pairs(min_support: int = Query(5, ge=1), limit: int = Query(20, ge=1, le=200)):
    return _db().basket_pairs(min_support=min_support, limit=limit)


@router.get("/stats/yoy", response_model=list[YearSpend], tags=["stats"])
def stats_yoy():
    db = _db()
    return db.yoy_change(db.yoy_spend())


@router.get("/sync", response_model=SyncStatus, tags=["sync"])
def sync_status():
    from web import server
    return server._sync_status.copy()


@router.post("/sync", response_model=SyncStatus, status_code=status.HTTP_202_ACCEPTED,
             tags=["sync"])
def sync_trigger():
    """Start a background sync from Lidl Plus if one is not already running."""
    from web import server
    if not server._sync_status["running"]:
        threading.Thread(target=server._run_sync, daemon=True).start()
    return server._sync_status.copy()


# ── OpenAPI contract ──────────────────────────────────────────────────────────

def openapi_spec() -> dict:
    """The API-only OpenAPI document (HTML routes excluded). Committed as api/openapi.json."""
    return get_openapi(title=API_TITLE, version=API_VERSION,
                       routes=[*public.routes, *router.routes])


def openapi_json() -> str:
    return json.dumps(openapi_spec(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(openapi_json(), end="")

"""
Synthetic Lidl-style receipts for development, tests, CI and screenshots.

Deterministic for a given seed. Everything is fictional — catalogue, stores and IDs
(IDs start with "FAKE") — but shaped like real data so every stats query and the
client/parser path get exercised:
  - 2-3 shopping trips a week, weekday-weighted, morning-to-evening times
  - staples bought on most trips (a stable "typical basket"), plus occasional items
  - items bought together (pasta + sauce, ...) for basket-pair analysis
  - per-item price inflation over time, rare price spikes (anomalies), some discounts
  - a product renamed mid-history (fuzzy name variants), accented names, kg items

Use `seed_db()` for a local DB, `to_api_detail()` for Lidl API payloads (HTML as
Hungarian receipts use, or JSON as other countries use).
"""
import html
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class Product:
    name: str
    price: float          # HUF at the start of the history, per piece or per kg
    tax: str              # tax group letter as printed on receipts
    by_kg: bool = False
    staple: float = 0.0   # probability of being on any given trip (0 = occasional)
    inflation: float = 0.08  # yearly


CATALOG: list[Product] = [
    # staples — form the typical basket
    Product("BANÁN KG", 549, "C", by_kg=True, staple=0.75, inflation=0.06),
    Product("NOSZTALGIA KIFLI", 45, "C", staple=0.7, inflation=0.12),
    Product("TEJ 2,8% 1L", 319, "B", staple=0.65, inflation=0.10),
    Product("FÉLBARNA KENYÉR 500G", 429, "C", staple=0.5, inflation=0.11),
    Product("TOJÁS M 10DB", 899, "C", staple=0.45, inflation=0.14),
    Product("TRAPPISTA SAJT KG", 3290, "C", by_kg=True, staple=0.35),
    Product("JOGHURT NATÚR 150G", 129, "B", staple=0.4),
    Product("ALMA KG", 449, "C", by_kg=True, staple=0.4, inflation=0.05),
    # occasional
    Product("PARADICSOM KG", 899, "C", by_kg=True),
    Product("PAPRIKA KG", 1299, "C", by_kg=True),
    Product("BURGONYA 2KG", 799, "C"),
    Product("VAJ 82% 200G", 899, "C", inflation=0.15),
    Product("CSIRKEMELL KG", 2490, "C", by_kg=True),
    Product("SERTÉSKARAJ KG", 2290, "C", by_kg=True),
    Product("SPAGETTI 500G", 349, "C"),
    Product("PARADICSOMSZÓSZ 400G", 499, "C"),
    Product("RIZS 1KG", 699, "C"),
    Product("NAPRAFORGÓOLAJ 1L", 899, "C", inflation=0.04),
    Product("KÁVÉ ŐRÖLT 250G", 1599, "C", inflation=0.18),
    Product("ÁSVÁNYVÍZ 1,5L", 99, "C"),
    Product("NARANCSLÉ 1L", 599, "C"),
    Product("CSOKOLÁDÉ 100G", 399, "C"),
    Product("CHIPS 150G", 549, "C"),
    Product("SÖR 0,5L", 299, "A"),
    Product("VÖRÖSBOR 0,75L", 1490, "A"),
    Product("MOSÓSZER 1,5L", 2999, "A"),
    Product("WC-PAPÍR 8TEK", 1499, "A"),
    Product("FOGKRÉM 75ML", 599, "A"),
    Product("VIRÁGMÉZ 500G", 1999, "C"),
]
_BY_NAME = {p.name: p for p in CATALOG}

# Items that tend to be bought together: if the first is on the receipt, the
# others follow with the given probability.
PAIRS: dict[str, list[tuple[str, float]]] = {
    "SPAGETTI 500G": [("PARADICSOMSZÓSZ 400G", 0.85)],
    "CSIRKEMELL KG": [("RIZS 1KG", 0.5), ("PAPRIKA KG", 0.5)],
    "SÖR 0,5L": [("CHIPS 150G", 0.6)],
    "PARADICSOM KG": [("PAPRIKA KG", 0.6)],
}

# Product renamed partway through the history (exercises fuzzy name clustering).
RENAMES: list[tuple[str, str, str]] = [
    ("NOSZTALGIA KIFLI", "NOSZTALG. KIFLI", "2023-07-01"),
]

STORES: list[tuple[str, str]] = [
    ("Store Riverside", "Fő utca 12"),
    ("Store Hilltop", "Hegy út 3"),
    ("Store Market Square", "Piac tér 7"),
]

# Relative shopping likelihood per weekday (Mon..Sun); Thu and Sat are busy.
_WEEKDAY_WEIGHT = [0.8, 0.7, 0.8, 1.2, 1.0, 1.4, 0.3]


def generate(seed: int = 42, start: str = "2022-01-01", end: str | None = None
             ) -> list[tuple[dict, list[dict]]]:
    """Return [(receipt, items)], oldest first. `end` defaults to today."""
    rng = random.Random(seed)
    day = date.fromisoformat(start)
    last = date.fromisoformat(end) if end else date.today()
    origin = day
    out: list[tuple[dict, list[dict]]] = []
    home = rng.randrange(len(STORES))

    while day <= last:
        # ~2.4 trips a week on average
        if rng.random() < 0.34 * _WEEKDAY_WEIGHT[day.weekday()]:
            when = datetime(day.year, day.month, day.day,
                            rng.choice([8, 9, 10, 11, 16, 17, 18, 19]), rng.randrange(60))
            store = STORES[home] if rng.random() < 0.7 else rng.choice(STORES)
            items = _basket(rng, day, origin)
            total = sum(i["amount"] - i["discount"] for i in items)
            out.append(({
                "id": f"FAKE{len(out) + 1:010d}",
                "date": when.isoformat(),
                "store_name": store[0],
                "store_address": store[1],
                "total": round(total, 2),
                "currency": "HUF",
            }, items))
        day += timedelta(days=1)
    return out


def _basket(rng: random.Random, day: date, origin: date) -> list[dict]:
    chosen: list[str] = [p.name for p in CATALOG if p.staple and rng.random() < p.staple]
    for _ in range(rng.choice([0, 1, 1, 2, 3, 4])):
        chosen.append(rng.choice([p.name for p in CATALOG if not p.staple]))
    for name in list(chosen):
        for other, prob in PAIRS.get(name, []):
            if rng.random() < prob:
                chosen.append(other)
    if not chosen:
        chosen.append(rng.choice(CATALOG).name)

    seen: set[str] = set()
    items = []
    years = (day - origin).days / 365.25
    for name in chosen:
        if name in seen:
            continue
        seen.add(name)
        p = _BY_NAME[name]
        unit = round(p.price * (1 + p.inflation) ** years * rng.uniform(0.97, 1.03))
        if rng.random() < 0.01:           # rare price spike → shows up as an anomaly
            unit = round(unit * rng.uniform(1.6, 2.0))
        qty = round(rng.uniform(0.3, 1.8), 3) if p.by_kg else float(rng.choice([1, 1, 1, 2, 2, 3, 4]))
        amount = float(round(unit * qty))
        discount = float(round(amount * rng.choice([0.1, 0.2, 0.3]))) if rng.random() < 0.06 else 0.0
        items.append({
            "name": _display_name(name, day),
            "quantity": qty,
            "unit_price": float(unit),
            "amount": amount,
            "tax_group": p.tax,
            "discount": discount,
        })
    return items


def _display_name(name: str, day: date) -> str:
    for old, new, since in RENAMES:
        if name == old and day.isoformat() >= since:
            return new
    return name


def seed_db(path: str, receipts: list[tuple[dict, list[dict]]] | None = None) -> int:
    """Create/extend a SQLite DB at `path` with synthetic receipts. Returns how many."""
    from lidl import db
    receipts = generate() if receipts is None else receipts
    db.init(path)
    for receipt, items in receipts:
        db.upsert_receipt(receipt, items, path)
    return len(receipts)


# ── Lidl API payloads ─────────────────────────────────────────────────────────

def _hu_number(value: float, decimals: int) -> str:
    """1182.5 → '1182,50' (Hungarian decimal comma, no grouping)."""
    return f"{value:.{decimals}f}".replace(".", ",")


def _hu_amount(value: float) -> str:
    """1182 → '1\xa0182' (thousands grouped with a non-breaking space, as printed)."""
    return f"{int(round(value)):,}".replace(",", "\xa0")


def _html_receipt(items: list[dict]) -> str:
    """Hungarian-style printed receipt: a detail span for kg items, then a summary
    span ending in the tax code. Mirrors what lidl.client._parse_html_items reads."""
    lines = ['<div class="receipt">']
    for n, i in enumerate(items, 1):
        attrs = (f'class="article" data-art-id="{n:07d}"'
                 f' data-art-description="{html.escape(i["name"])}"'
                 f' data-unit-price="{_hu_number(i["unit_price"], 2)}"'
                 f' data-art-quantity="{_hu_number(i["quantity"], 3)}"'
                 f' data-tax-type="{i["tax_group"]}"')
        if i["quantity"] != int(i["quantity"]):
            detail = f'  {_hu_number(i["quantity"], 3)} kg  *  {_hu_number(i["unit_price"], 2)} Ft /kg '
            lines.append(f"<span {attrs}>{html.escape(detail)}</span>")
        summary = f'{i["name"]:<28}{_hu_amount(i["amount"])}  {i["tax_group"]}00'
        lines.append(f"<span {attrs}>{html.escape(summary)}</span>")
    lines.append("</div>")
    return "\n".join(lines)


def to_api_detail(receipt: dict, items: list[dict], fmt: str = "html") -> dict:
    """A `GET /v3/<country>/tickets/<id>` response body for this receipt."""
    body = {
        "id": receipt["id"],
        "date": receipt["date"],
        "store": {"name": receipt["store_name"], "address": receipt["store_address"]},
        "totalAmount": receipt["total"],
        "currency": {"code": receipt["currency"], "symbol": "Ft"},
    }
    if fmt == "html":
        body["htmlPrintedReceipt"] = _html_receipt(items)
    elif fmt == "json":
        body["itemsLine"] = [{
            "name": i["name"],
            "quantity": i["quantity"],
            "currentUnitPrice": i["unit_price"],
            "originalAmount": i["amount"],
            "taxGroupName": i["tax_group"],
            "discounts": [{"amount": i["discount"]}] if i["discount"] else [],
        } for i in items]
    else:
        raise ValueError(f"fmt must be 'html' or 'json', not {fmt!r}")
    return body


def to_api_stub(receipt: dict) -> dict:
    """An entry of the `GET /v2/<country>/tickets` list."""
    return {"id": receipt["id"], "date": receipt["date"], "totalAmount": receipt["total"]}

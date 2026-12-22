import sqlite3
import os
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone


def _db_path() -> str:
    return os.getenv("LIDL_DB_PATH", "lidl.db")


@contextmanager
def _conn(path: str | None = None):
    db = sqlite3.connect(path or _db_path())
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def classify_db(path: str) -> str:
    """Classify a DB file, read-only. Callers must treat anything unexpected as a refusal.

    'empty'   — missing, or a 0-byte file with no pending WAL data
    'initialised' — a receipts table with no rows (e.g. after `lidl serve` ran once)
    'fake'    — a receipts table whose IDs all start with FAKE
    'real'    — a receipts table with any other ID
    'other'   — not SQLite, or SQLite without a receipts table
    'unknown' — could not be read (locked, permissions, …)
    """
    p = Path(path)
    wal = Path(f"{p}-wal")
    if not p.exists() or (p.stat().st_size == 0 and (not wal.exists() or wal.stat().st_size == 0)):
        return "empty"
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'").fetchone():
                return "other"
            total, real = con.execute(
                "SELECT COUNT(*), COUNT(*) FILTER (WHERE id NOT LIKE 'FAKE%') FROM receipts").fetchone()
        finally:
            con.close()
    except sqlite3.OperationalError:
        return "unknown"
    except sqlite3.DatabaseError:
        return "other"
    if total == 0:
        return "initialised"
    return "real" if real else "fake"


def init(path: str | None = None) -> None:
    with _conn(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS receipts (
                id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                store_name TEXT,
                store_address TEXT,
                total REAL,
                currency TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS line_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_id TEXT NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                quantity REAL,
                unit_price REAL,
                amount REAL,
                tax_group TEXT,
                discount REAL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_line_items_name ON line_items(name COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_receipts_date ON receipts(date);
        """)


def upsert_receipt(receipt: dict, items: list[dict], path: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn(path) as db:
        db.execute(
            """INSERT OR REPLACE INTO receipts
               (id, date, store_name, store_address, total, currency, synced_at)
               VALUES (:id, :date, :store_name, :store_address, :total, :currency, :synced_at)""",
            {**receipt, "synced_at": now},
        )
        db.execute("DELETE FROM line_items WHERE receipt_id = ?", (receipt["id"],))
        db.executemany(
            """INSERT INTO line_items
               (receipt_id, name, quantity, unit_price, amount, tax_group, discount)
               VALUES (:receipt_id, :name, :quantity, :unit_price, :amount, :tax_group, :discount)""",
            [{"receipt_id": receipt["id"], **item} for item in items],
        )


def search_items(query: str, path: str | None = None) -> list[sqlite3.Row]:
    with _conn(path) as db:
        rows = db.execute(
            """SELECT li.name, li.quantity, li.unit_price, li.amount, li.discount,
                      r.id AS receipt_id, r.date, r.store_name, r.currency
               FROM line_items li
               JOIN receipts r ON r.id = li.receipt_id
               WHERE li.name LIKE ? COLLATE NOCASE
               ORDER BY r.date DESC""",
            (f"%{query}%",),
        ).fetchall()
    return rows


def get_receipt(receipt_id: str, path: str | None = None) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
    with _conn(path) as db:
        receipt = db.execute(
            "SELECT * FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        items = db.execute(
            "SELECT * FROM line_items WHERE receipt_id = ? ORDER BY id",
            (receipt_id,),
        ).fetchall() if receipt else []
    return receipt, items


def all_item_names(path: str | None = None) -> list[str]:
    with _conn(path) as db:
        rows = db.execute(
            "SELECT DISTINCT name FROM line_items ORDER BY name COLLATE NOCASE"
        ).fetchall()
    return [r["name"] for r in rows]


def receipt_count(path: str | None = None) -> int:
    with _conn(path) as db:
        return db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]


def list_receipts(page: int = 1, size: int = 50, path: str | None = None) -> tuple[list[dict], int]:
    """Paginated receipts ordered by date desc. Returns (rows, total_count)."""
    offset = (page - 1) * size
    with _conn(path) as db:
        total = db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
        rows = db.execute(
            """SELECT id, date, store_name, store_address, total, currency
               FROM receipts ORDER BY date DESC, id DESC LIMIT ? OFFSET ?""",
            (size, offset),
        ).fetchall()
    return [dict(r) for r in rows], total


def list_items(sort: str = "times", direction: str = "desc", path: str | None = None) -> list[dict]:
    """All distinct items with purchase count and total spent.
    sort: 'times' | 'spent' | 'name' | 'avg' | 'min' | 'max'
    direction: 'asc' | 'desc'
    """
    _col = {
        "times": "times",
        "spent": "total_spent",
        "name":  "name",
        "avg":   "avg_price",
        "min":   "min_price",
        "max":   "max_price",
    }
    col = _col.get(sort, "times")
    dir_ = "ASC" if direction == "asc" else "DESC"
    collate = " COLLATE NOCASE" if col == "name" else ""
    with _conn(path) as db:
        rows = db.execute(
            f"""SELECT name,
                       COUNT(*) AS times,
                       SUM(amount) AS total_spent,
                       AVG(unit_price) AS avg_price,
                       MIN(unit_price) AS min_price,
                       MAX(unit_price) AS max_price
                FROM line_items
                GROUP BY name COLLATE NOCASE
                ORDER BY {col}{collate} {dir_}"""
        ).fetchall()
    return [dict(r) for r in rows]


def receipt_item_summary(limit: int = 200, path: str | None = None) -> list[dict]:
    """Recent receipts each with their top 3 items by amount — for basket profiling."""
    with _conn(path) as db:
        receipts = db.execute(
            """SELECT id, date, total FROM receipts ORDER BY date DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        result = []
        for r in receipts:
            items = db.execute(
                """SELECT name, amount FROM line_items
                   WHERE receipt_id = ? ORDER BY amount DESC LIMIT 3""",
                (r["id"],),
            ).fetchall()
            result.append({
                "id": r["id"],
                "date": r["date"][:10],
                "total": r["total"],
                "top_items": [i["name"] for i in items],
            })
    return result


def item_weekday_counts(top_n: int = 30, path: str | None = None) -> list[dict]:
    """For top N items: how many purchases per weekday — for habit detection."""
    with _conn(path) as db:
        top = db.execute(
            """SELECT name FROM line_items GROUP BY name COLLATE NOCASE
               ORDER BY COUNT(*) DESC LIMIT ?""", (top_n,)
        ).fetchall()
        result = []
        for row in top:
            name = row["name"]
            counts = db.execute(
                """SELECT CAST(strftime('%w', r.date) AS INTEGER) AS wd, COUNT(*) AS cnt
                   FROM line_items li JOIN receipts r ON r.id = li.receipt_id
                   WHERE li.name = ? COLLATE NOCASE
                   GROUP BY wd""", (name,)
            ).fetchall()
            result.append({"name": name, "weekdays": {str(r["wd"]): r["cnt"] for r in counts}})
    return result


def item_price_stats(top_n: int = 20, path: str | None = None) -> list[dict]:
    """Per-item first/last price and avg for top N items — for inflation tracking."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT li.name,
                      MIN(r.date) AS first_date, MAX(r.date) AS last_date,
                      AVG(li.unit_price) AS avg_price,
                      MIN(li.unit_price) AS min_price,
                      MAX(li.unit_price) AS max_price,
                      COUNT(*) AS times
               FROM line_items li JOIN receipts r ON r.id = li.receipt_id
               GROUP BY li.name COLLATE NOCASE
               ORDER BY times DESC LIMIT ?""", (top_n,)
        ).fetchall()
        result = []
        for r in rows:
            # first and last unit price
            first = db.execute(
                """SELECT li.unit_price FROM line_items li
                   JOIN receipts r ON r.id = li.receipt_id
                   WHERE li.name = ? COLLATE NOCASE ORDER BY r.date ASC LIMIT 1""",
                (r["name"],)
            ).fetchone()
            last = db.execute(
                """SELECT li.unit_price FROM line_items li
                   JOIN receipts r ON r.id = li.receipt_id
                   WHERE li.name = ? COLLATE NOCASE ORDER BY r.date DESC LIMIT 1""",
                (r["name"],)
            ).fetchone()
            result.append({
                "name": r["name"],
                "first_date": r["first_date"][:10],
                "last_date": r["last_date"][:10],
                "first_price": first["unit_price"] if first else 0,
                "last_price": last["unit_price"] if last else 0,
                "avg_price": round(r["avg_price"], 1),
                "times": r["times"],
            })
    return result


def price_anomalies(threshold: float = 1.5, path: str | None = None) -> list[dict]:
    """Receipts where an item's price was >= threshold * historical avg — for anomaly detection."""
    with _conn(path) as db:
        avgs = db.execute(
            """SELECT name, AVG(unit_price) AS avg, COUNT(*) AS cnt
               FROM line_items GROUP BY name COLLATE NOCASE HAVING cnt >= 3"""
        ).fetchall()
        result = []
        for a in avgs:
            rows = db.execute(
                """SELECT li.unit_price, li.amount, r.date, r.id AS receipt_id, r.store_name
                   FROM line_items li JOIN receipts r ON r.id = li.receipt_id
                   WHERE li.name = ? COLLATE NOCASE
                     AND li.unit_price >= ?
                   ORDER BY r.date DESC LIMIT 5""",
                (a["name"], a["avg"] * threshold)
            ).fetchall()
            for r in rows:
                result.append({
                    "name": a["name"],
                    "date": r["date"][:10],
                    "receipt_id": r["receipt_id"],
                    "store": r["store_name"],
                    "price": r["unit_price"],
                    "avg": round(a["avg"], 1),
                    "pct_above": round((r["unit_price"] / a["avg"] - 1) * 100),
                })
        result.sort(key=lambda x: x["pct_above"], reverse=True)
    return result[:30]



def receipt_ids_in_range(since: str | None = None, until: str | None = None,
                         path: str | None = None) -> list[str]:
    """Return receipt IDs within the given date range (ISO date strings, inclusive)."""
    clauses, params = [], []
    if since:
        clauses.append("date >= ?")
        params.append(since)
    if until:
        clauses.append("date <= ?")
        params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        rows = db.execute(f"SELECT id FROM receipts {where} ORDER BY date DESC", params).fetchall()
    return [r["id"] for r in rows]


def stats_for_range(since: str | None = None, until: str | None = None,
                    path: str | None = None) -> dict:
    clauses, params = [], []
    if since:
        clauses.append("date >= ?")
        params.append(since)
    if until:
        clauses.append("date <= ?")
        params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        total_receipts = db.execute(f"SELECT COUNT(*) FROM receipts {where}", params).fetchone()[0]
        total_spend = db.execute(f"SELECT COALESCE(SUM(total),0) FROM receipts {where}", params).fetchone()[0]
        date_range = db.execute(f"SELECT MIN(date), MAX(date) FROM receipts {where}", params).fetchone()
        top_items = db.execute(
            f"""SELECT li.name, COUNT(*) AS times, SUM(li.amount) AS total_spent
                FROM line_items li JOIN receipts r ON r.id = li.receipt_id
                {where.replace('date', 'r.date')}
                GROUP BY li.name COLLATE NOCASE ORDER BY times DESC LIMIT 10""",
            params,
        ).fetchall()
    return {
        "total_receipts": total_receipts,
        "total_spend": total_spend,
        "earliest": date_range[0],
        "latest": date_range[1],
        "top_items": [dict(r) for r in top_items],
    }


def monthly_spend_range(since: str | None = None, until: str | None = None,
                        path: str | None = None) -> list[dict]:
    clauses, params = [], []
    if since:
        clauses.append("date >= ?"); params.append(since)
    if until:
        clauses.append("date <= ?"); params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        rows = db.execute(
            f"""SELECT strftime('%Y-%m', date) AS month, COUNT(*) AS receipts,
                       SUM(total) AS spend, AVG(total) AS avg_basket
                FROM receipts {where} GROUP BY month ORDER BY month""", params
        ).fetchall()
    return [dict(r) for r in rows]


def weekday_spend_range(since: str | None = None, until: str | None = None,
                        path: str | None = None) -> list[dict]:
    clauses, params = [], []
    if since:
        clauses.append("date >= ?"); params.append(since)
    if until:
        clauses.append("date <= ?"); params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        rows = db.execute(
            f"""SELECT CAST(strftime('%w', date) AS INTEGER) AS weekday,
                       COUNT(*) AS receipts, SUM(total) AS spend, AVG(total) AS avg_basket
                FROM receipts {where} GROUP BY weekday ORDER BY weekday""", params
        ).fetchall()
    return [dict(r) for r in rows]


def top_items_range(since: str | None = None, until: str | None = None,
                    top_n: int = 30, path: str | None = None) -> list[dict]:
    clauses, params = [], []
    if since:
        clauses.append("r.date >= ?"); params.append(since)
    if until:
        clauses.append("r.date <= ?"); params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        rows = db.execute(
            f"""SELECT li.name, COUNT(*) AS times, SUM(li.amount) AS total_spent,
                       AVG(li.unit_price) AS avg_price
                FROM line_items li JOIN receipts r ON r.id = li.receipt_id
                {where} GROUP BY li.name COLLATE NOCASE
                ORDER BY times DESC LIMIT ?""",
            params + [top_n],
        ).fetchall()
    return [dict(r) for r in rows]


def receipt_summary_range(since: str | None = None, until: str | None = None,
                           limit: int = 200, path: str | None = None) -> list[dict]:
    clauses, params = [], []
    if since:
        clauses.append("date >= ?"); params.append(since)
    if until:
        clauses.append("date <= ?"); params.append(until + "T23:59:59")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        receipts = db.execute(
            f"SELECT id, date, total FROM receipts {where} ORDER BY date DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        result = []
        for r in receipts:
            items = db.execute(
                "SELECT name FROM line_items WHERE receipt_id = ? ORDER BY amount DESC LIMIT 3",
                (r["id"],),
            ).fetchall()
            result.append({"id": r["id"], "date": r["date"][:10],
                           "total": r["total"], "top_items": [i["name"] for i in items]})
    return result


def price_anomalies_range(since: str | None = None, until: str | None = None,
                           threshold: float = 1.5, path: str | None = None) -> list[dict]:
    clauses, params = [], []
    if since:
        clauses.append("r.date >= ?"); params.append(since)
    if until:
        clauses.append("r.date <= ?"); params.append(until + "T23:59:59")
    range_where = f"AND {' AND '.join(clauses)}" if clauses else ""
    with _conn(path) as db:
        avgs = db.execute(
            "SELECT name, AVG(unit_price) AS avg, COUNT(*) AS cnt "
            "FROM line_items GROUP BY name COLLATE NOCASE HAVING cnt >= 3"
        ).fetchall()
        result = []
        for a in avgs:
            rows = db.execute(
                f"""SELECT li.unit_price, r.date, r.id AS receipt_id, r.store_name
                    FROM line_items li JOIN receipts r ON r.id = li.receipt_id
                    WHERE li.name = ? COLLATE NOCASE AND li.unit_price >= ? {range_where}
                    ORDER BY r.date DESC LIMIT 5""",
                [a["name"], a["avg"] * threshold] + params,
            ).fetchall()
            for r in rows:
                result.append({
                    "name": a["name"], "date": r["date"][:10],
                    "receipt_id": r["receipt_id"], "store": r["store_name"],
                    "price": r["unit_price"], "avg": round(a["avg"], 1),
                    "pct_above": round((r["unit_price"] / a["avg"] - 1) * 100),
                })
        result.sort(key=lambda x: x["pct_above"], reverse=True)
    return result[:30]


def typical_basket_inflation(top_n: int = 10, path: str | None = None) -> dict:
    """
    Build a typical basket (top N items by frequency) and track its monthly cost.

    Returns:
      {
        "basket": [{"name", "times", "avg_price"}, ...],   # top_n items
        "monthly": [{"month", "cost", "items_priced"}, ...],  # oldest first
        "inflation_pct": float | None,   # (last_cost - first_cost) / first_cost * 100
      }
    """
    with _conn(path) as db:
        # 1. Pick top_n items by purchase count
        basket_rows = db.execute(
            """SELECT name, COUNT(*) AS times, AVG(unit_price) AS avg_price
               FROM line_items
               GROUP BY name COLLATE NOCASE
               ORDER BY times DESC LIMIT ?""",
            (top_n,),
        ).fetchall()

        if not basket_rows:
            return {"basket": [], "monthly": [], "inflation_pct": None}

        basket_names = [r["name"] for r in basket_rows]

        # 2. For each month, get avg unit price for each basket item bought that month
        placeholders = ",".join("?" * len(basket_names))
        monthly_prices = db.execute(
            f"""SELECT strftime('%Y-%m', r.date) AS month,
                       li.name,
                       AVG(li.unit_price) AS avg_price
                FROM line_items li
                JOIN receipts r ON r.id = li.receipt_id
                WHERE li.name IN ({placeholders}) COLLATE NOCASE
                GROUP BY month, li.name COLLATE NOCASE
                ORDER BY month""",
            basket_names,
        ).fetchall()

    # 3. Aggregate: per month, sum avg prices of items present that month
    from collections import defaultdict
    month_data: dict[str, dict] = defaultdict(lambda: {"cost": 0.0, "items_priced": 0})
    for row in monthly_prices:
        m = row["month"]
        month_data[m]["cost"] += row["avg_price"]
        month_data[m]["items_priced"] += 1

    monthly = [
        {"month": m, "cost": round(v["cost"], 1), "items_priced": v["items_priced"]}
        for m, v in sorted(month_data.items())
    ]

    # 4. Inflation: first month with full coverage vs last
    first_cost = monthly[0]["cost"] if monthly else None
    last_cost  = monthly[-1]["cost"] if monthly else None
    if first_cost and last_cost and first_cost != last_cost and len(monthly) > 1:
        inflation_pct = round((last_cost - first_cost) / first_cost * 100, 1)
    else:
        inflation_pct = None

    return {
        "basket": [{"name": r["name"], "times": r["times"],
                    "avg_price": round(r["avg_price"], 1)} for r in basket_rows],
        "monthly": monthly,
        "inflation_pct": inflation_pct,
    }



def smart_basket_inflation(
    min_pct: float = 0.20,
    recent_days: int = 90,
    path: str | None = None,
) -> dict:
    """
    Build a heuristic typical basket and track its monthly cost.

    Steps:
    1. Fetch all item names and fuzzy-cluster variants (≥85% similarity)
       into canonical names (most-purchased variant per cluster).
    2. Score each canonical item with recency weighting:
       purchases in last `recent_days` × 3, last year × 2, older × 1.
    3. Select basket: canonical items present in ≥ min_pct of receipts
       in the recent window (co-occurrence filter).
       If no recent receipts exist, fall back to full history.
    4. Build monthly cost series using canonical name aggregation.

    Returns:
      {
        "basket": [{"canonical", "variants", "score", "co_occurrence_pct",
                    "avg_price", "times"}, ...],
        "monthly": [{"month", "cost", "items_priced"}, ...],
        "inflation_pct": float | None,
      }
    """
    from thefuzz import fuzz
    from collections import defaultdict, Counter
    from datetime import datetime, timezone, timedelta

    empty = {"basket": [], "monthly": [], "inflation_pct": None}

    with _conn(path) as db_conn:
        # ── 1. Fetch all distinct item names with total purchase count ────────
        all_items = db_conn.execute(
            """SELECT name, COUNT(*) AS times, AVG(unit_price) AS avg_price
               FROM line_items GROUP BY name COLLATE NOCASE ORDER BY times DESC"""
        ).fetchall()

        if not all_items:
            return empty

        names      = [r["name"] for r in all_items]
        times_map  = {r["name"]: r["times"] for r in all_items}
        price_map  = {r["name"]: r["avg_price"] for r in all_items}

        # ── 2. Fuzzy-cluster variants into canonical names ────────────────────
        assigned: dict[str, str] = {}   # name -> canonical
        clusters: dict[str, list[str]] = {}  # canonical -> [variants]

        for name in names:
            if name in assigned:
                continue
            cluster = [name]
            for other in names:
                if other == name or other in assigned:
                    continue
                if fuzz.ratio(name, other) >= 85:
                    cluster.append(other)
            # Canonical = most-purchased variant in cluster
            canonical = max(cluster, key=lambda n: times_map.get(n, 0))
            clusters[canonical] = cluster
            for n in cluster:
                assigned[n] = canonical

        # ── 3. Recency-weighted scores ────────────────────────────────────────
        recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=recent_days)).strftime("%Y-%m-%d")
        year_cutoff   = (datetime.now(timezone.utc) - timedelta(days=365)).strftime("%Y-%m-%d")

        purchase_rows = db_conn.execute(
            """SELECT li.name, r.date
               FROM line_items li JOIN receipts r ON r.id = li.receipt_id
               ORDER BY r.date"""
        ).fetchall()

        canonical_scores: dict[str, float] = defaultdict(float)
        for row in purchase_rows:
            canonical = assigned.get(row["name"], row["name"])
            date_str  = row["date"][:10]
            if date_str >= recent_cutoff:
                canonical_scores[canonical] += 3
            elif date_str >= year_cutoff:
                canonical_scores[canonical] += 2
            else:
                canonical_scores[canonical] += 1

        # ── 4. Co-occurrence: which canonicals appear in ≥ min_pct recent receipts ──
        recent_receipt_items = db_conn.execute(
            """SELECT r.id, li.name
               FROM receipts r JOIN line_items li ON li.receipt_id = r.id
               WHERE r.date >= ?""",
            (recent_cutoff,),
        ).fetchall()

        # Fall back to full history if no recent receipts
        if not recent_receipt_items:
            recent_receipt_items = db_conn.execute(
                "SELECT r.id, li.name FROM receipts r JOIN line_items li ON li.receipt_id = r.id"
            ).fetchall()

        recent_receipts_by_id: dict[str, set] = defaultdict(set)
        for row in recent_receipt_items:
            canonical = assigned.get(row["name"], row["name"])
            recent_receipts_by_id[row["id"]].add(canonical)

        n_recent = len(recent_receipts_by_id)
        canonical_cooccurrence: Counter = Counter()
        for items_in_receipt in recent_receipts_by_id.values():
            for canonical in items_in_receipt:
                canonical_cooccurrence[canonical] += 1

        # ── 5. Build basket: canonicals above threshold, sorted by score ─────
        basket = []
        for canonical, cluster in clusters.items():
            cooc = canonical_cooccurrence.get(canonical, 0)
            pct  = cooc / n_recent if n_recent > 0 else 0
            if pct < min_pct:
                continue
            avg_price = sum(price_map.get(v, 0) * times_map.get(v, 1)
                            for v in cluster) / sum(times_map.get(v, 1) for v in cluster)
            total_times = sum(times_map.get(v, 0) for v in cluster)
            basket.append({
                "canonical":          canonical,
                "variants":           sorted(set(cluster)),
                "score":              round(canonical_scores.get(canonical, 0), 1),
                "co_occurrence_pct":  round(pct * 100, 1),
                "avg_price":          round(avg_price, 1),
                "times":              total_times,
            })

        basket.sort(key=lambda x: -x["score"])

        if not basket:
            return empty

        basket_canonicals = {b["canonical"] for b in basket}

        # ── 6. Monthly cost using canonical aggregation ────────────────────────
        all_price_rows = db_conn.execute(
            """SELECT strftime('%Y-%m', r.date) AS month, li.name, AVG(li.unit_price) AS avg_price
               FROM line_items li JOIN receipts r ON r.id = li.receipt_id
               GROUP BY month, li.name COLLATE NOCASE
               ORDER BY month"""
        ).fetchall()

    # Aggregate by canonical per month
    from collections import defaultdict
    month_canonical: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for row in all_price_rows:
        canonical = assigned.get(row["name"], row["name"])
        if canonical in basket_canonicals:
            month_canonical[row["month"]][canonical].append(row["avg_price"])

    monthly = []
    for month in sorted(month_canonical.keys()):
        canonicals_this_month = month_canonical[month]
        cost = sum(sum(prices) / len(prices)
                   for prices in canonicals_this_month.values())
        monthly.append({
            "month":        month,
            "cost":         round(cost, 1),
            "items_priced": len(canonicals_this_month),
        })

    # Inflation: first vs last month
    if len(monthly) > 1:
        first, last = monthly[0]["cost"], monthly[-1]["cost"]
        inflation_pct = round((last - first) / first * 100, 1) if first else None
    else:
        inflation_pct = None

    return {
        "basket":        basket,
        "monthly":       monthly,
        "inflation_pct": inflation_pct,
    }



def monthly_spend(path: str | None = None) -> list[dict]:
    """Spend and receipt count per calendar month, oldest first."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT strftime('%Y-%m', date) AS month,
                      COUNT(*) AS receipts,
                      SUM(total) AS spend,
                      AVG(total) AS avg_basket
               FROM receipts
               WHERE strftime('%Y-%m', date) IS NOT NULL
               GROUP BY month
               ORDER BY month"""
        ).fetchall()
    return [dict(r) for r in rows]


def spend_by_weekday(path: str | None = None) -> list[dict]:
    """Spend and receipt count by day of week (0=Sunday … 6=Saturday)."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT CAST(strftime('%w', date) AS INTEGER) AS weekday,
                      COUNT(*) AS receipts,
                      SUM(total) AS spend,
                      AVG(total) AS avg_basket
               FROM receipts
               WHERE strftime('%w', date) IS NOT NULL
               GROUP BY weekday
               ORDER BY weekday"""
        ).fetchall()
    return [dict(r) for r in rows]


def spend_by_store(path: str | None = None) -> list[dict]:
    """Total spend, receipt count and avg basket per store, sorted by spend desc."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT store_name,
                      COUNT(*) AS receipts,
                      SUM(total) AS spend,
                      AVG(total) AS avg_basket
               FROM receipts
               GROUP BY store_name
               ORDER BY spend DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


def price_history(query: str, path: str | None = None) -> list[dict]:
    """Unit price over time for items matching query, oldest first."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT r.date, li.name, li.unit_price, li.quantity, li.amount
               FROM line_items li
               JOIN receipts r ON r.id = li.receipt_id
               WHERE li.name LIKE ? COLLATE NOCASE
               ORDER BY r.date ASC""",
            (f"%{query}%",),
        ).fetchall()
    return [dict(r) for r in rows]


def basket_pairs(min_support: int = 5, limit: int = 20, path: str | None = None) -> list[dict]:
    """Item pairs that appear together most often on the same receipt."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT a.name AS item_a, b.name AS item_b, COUNT(*) AS times
               FROM line_items a
               JOIN line_items b
                 ON a.receipt_id = b.receipt_id
                AND a.name < b.name COLLATE NOCASE
               GROUP BY a.name COLLATE NOCASE, b.name COLLATE NOCASE
               HAVING times >= ?
               ORDER BY times DESC
               LIMIT ?""",
            (min_support, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def yoy_spend(path: str | None = None) -> list[dict]:
    """Spend, receipt count and avg basket per calendar year, oldest first."""
    with _conn(path) as db:
        rows = db.execute(
            """SELECT strftime('%Y', date) AS year,
                      COUNT(*) AS receipts,
                      SUM(total) AS spend,
                      AVG(total) AS avg_basket
               FROM receipts
               WHERE strftime('%Y', date) IS NOT NULL
               GROUP BY year
               ORDER BY year"""
        ).fetchall()
    return [dict(r) for r in rows]


def yoy_change(rows: list[dict]) -> list[dict]:
    """Add `diff` and `pct` (vs. the previous year's spend) to yoy_spend() rows.
    Both are None for the first year or when the previous year's spend is 0."""
    enriched = []
    for i, r in enumerate(rows):
        prev = rows[i - 1]["spend"] if i > 0 else None
        diff = r["spend"] - prev if prev else None
        pct = diff / prev * 100 if prev else None
        enriched.append({**r, "diff": diff, "pct": pct})
    return enriched


def stats(path: str | None = None) -> dict:
    with _conn(path) as db:
        total_receipts = db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
        total_spend = db.execute("SELECT COALESCE(SUM(total), 0) FROM receipts").fetchone()[0]
        date_range = db.execute(
            "SELECT MIN(date), MAX(date) FROM receipts"
        ).fetchone()
        top_items = db.execute(
            """SELECT name, COUNT(*) AS times, SUM(amount) AS total_spent
               FROM line_items GROUP BY name COLLATE NOCASE
               ORDER BY times DESC LIMIT 10"""
        ).fetchall()
    return {
        "total_receipts": total_receipts,
        "total_spend": total_spend,
        "earliest": date_range[0],
        "latest": date_range[1],
        "top_items": [dict(r) for r in top_items],
    }

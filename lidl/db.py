import sqlite3
import os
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

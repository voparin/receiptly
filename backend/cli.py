import os
import sys
from datetime import datetime, timezone, timedelta

import click
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table
from rich import box

load_dotenv()
console = Console()


def _db_path() -> str:
    return os.getenv("LIDL_DB_PATH", "lidl.db")


def _fmt(value: float) -> str:
    """Format a number with thousands separator, dropping unnecessary decimals."""
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}"


@click.group()
def cli():
    """Lidl Plus invoice tool — sync, search, and analyse your receipts."""


@cli.command()
@click.option("--days", default=None, type=int, show_default=True,
              help="How many days back to sync. Omit to fetch all available history.")
@click.option("--force", is_flag=True, help="Re-fetch even if already cached.")
def sync(days: int | None, force: bool):
    """Fetch receipts from Lidl Plus and store in local database."""
    from lidl import client, db

    db.init(_db_path())
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    since_label = since.date() if since else "the beginning"

    console.print(f"[bold]Syncing receipts since[/bold] {since_label} …")

    with console.status("[cyan]Syncing…") as status:
        def progress(current, total, skipped):
            status.update(f"[cyan]{current}/{total} fetched, {skipped} skipped…")

        errors: list[tuple[str, str]] = []
        try:
            new_count, total, skipped = client.sync_all(
                since=since, force=force, progress_cb=progress, path=_db_path(),
                errors=errors,
            )
        except Exception as e:
            console.print(f"[red]Sync error:[/red] {e}")
            sys.exit(1)

    skip_msg = f", [dim]{skipped} already cached[/dim]" if skipped else ""
    console.print(f"[green]Done.[/green] Fetched {new_count}/{total} receipts{skip_msg}.")
    if errors:
        console.print(f"[yellow]{len(errors)} receipt(s) failed:[/yellow]")
        for ticket_id, msg in errors:
            console.print(f"  {ticket_id}: {msg}")


@cli.command()
@click.argument("query")
@click.option("--limit", default=50, show_default=True, help="Max results to show.")
def search(query: str, limit: int):
    """Search for an item across all cached receipts."""
    from lidl.search import search as do_search

    results = do_search(query, _db_path())
    if not results:
        console.print(f"[yellow]No results for[/yellow] [bold]{query!r}[/bold]")
        return

    results = results[:limit]

    table = Table(
        title=f"Results for [bold]{query!r}[/bold] ({len(results)} found)",
        box=box.ROUNDED,
        show_lines=False,
    )
    table.add_column("Date", style="dim", width=12)
    table.add_column("Store", style="cyan", max_width=20)
    table.add_column("Item", style="bold")
    table.add_column("Qty", justify="right")
    table.add_column("Unit price", justify="right")
    table.add_column("Amount", justify="right", style="green")
    table.add_column("Receipt ID", style="dim", max_width=16)

    for r in results:
        date = r["date"][:10] if r["date"] else "?"
        currency = r.get("currency", "")
        table.add_row(
            date,
            r.get("store_name", ""),
            r["name"],
            f"{r['quantity']:g}",
            f"{_fmt(r['unit_price'])} {currency}",
            f"{_fmt(r['amount'])} {currency}",
            r["receipt_id"],
        )

    console.print(table)


@cli.command()
@click.argument("receipt_id")
def show(receipt_id: str):
    """Show full details for a receipt."""
    from lidl import db

    receipt, items = db.get_receipt(receipt_id, _db_path())
    if receipt is None:
        console.print(f"[red]Receipt not found:[/red] {receipt_id}")
        sys.exit(1)

    currency = receipt["currency"] or ""

    console.print(f"\n[bold]Receipt {receipt['id']}[/bold]")
    console.print(f"  Date:     {receipt['date']}")
    console.print(f"  Store:    {receipt['store_name']} — {receipt['store_address']}")
    console.print(f"  Total:    [green bold]{_fmt(receipt['total'])} {currency}[/green bold]")
    console.print()

    table = Table(box=box.SIMPLE, show_header=True)
    table.add_column("Item")
    table.add_column("Qty", justify="right")
    table.add_column("Unit price", justify="right")
    table.add_column("Amount", justify="right", style="green")
    table.add_column("Tax", style="dim")
    table.add_column("Discount", justify="right", style="yellow")

    for item in items:
        disc = f"-{_fmt(item['discount'])}" if item["discount"] else ""
        table.add_row(
            item["name"],
            f"{item['quantity']:g}",
            f"{_fmt(item['unit_price'])} {currency}",
            f"{_fmt(item['amount'])} {currency}",
            item["tax_group"] or "",
            disc,
        )

    console.print(table)


_WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


@cli.group()
def stats():
    """Purchase statistics and analysis."""


@stats.command("summary")
def stats_summary():
    """Overall summary: totals, top items."""
    from lidl import db

    s = db.stats(_db_path())

    if s["total_receipts"] == 0:
        console.print("[yellow]No receipts cached. Run [bold]lidl sync[/bold] first.[/yellow]")
        return

    console.print("\n[bold]Purchase Summary[/bold]")
    console.print(f"  Receipts:     {s['total_receipts']}")
    console.print(f"  Total spend:  [green bold]{_fmt(s['total_spend'])}[/green bold]")
    console.print(f"  Date range:   {s['earliest'][:10] if s['earliest'] else '?'} → {s['latest'][:10] if s['latest'] else '?'}")
    console.print()

    if s["top_items"]:
        table = Table(title="Top 10 Most Purchased Items", box=box.ROUNDED)
        table.add_column("Item", style="bold")
        table.add_column("Times bought", justify="right")
        table.add_column("Total spent", justify="right", style="green")
        for item in s["top_items"]:
            table.add_row(item["name"], str(item["times"]), _fmt(item["total_spent"]))
        console.print(table)


@stats.command("spending")
def stats_spending():
    """Monthly spend, day-of-week patterns, and store breakdown."""
    from lidl import db

    monthly = db.monthly_spend(_db_path())
    if not monthly:
        console.print("[yellow]No receipts cached. Run [bold]lidl sync[/bold] first.[/yellow]")
        return

    # Monthly spend table
    table = Table(title="Monthly Spend", box=box.ROUNDED)
    table.add_column("Month", style="bold")
    table.add_column("Receipts", justify="right")
    table.add_column("Spend", justify="right", style="green")
    table.add_column("Avg basket", justify="right")
    for r in monthly:
        table.add_row(r["month"], str(r["receipts"]), _fmt(r["spend"]), _fmt(r["avg_basket"]))
    console.print(table)
    console.print()

    # Day-of-week table
    weekday_rows = db.spend_by_weekday(_db_path())
    table = Table(title="Spend by Day of Week", box=box.ROUNDED)
    table.add_column("Day", style="bold")
    table.add_column("Receipts", justify="right")
    table.add_column("Spend", justify="right", style="green")
    table.add_column("Avg basket", justify="right")
    for r in weekday_rows:
        table.add_row(_WEEKDAYS[r["weekday"]], str(r["receipts"]), _fmt(r["spend"]), _fmt(r["avg_basket"]))
    console.print(table)
    console.print()

    # Store breakdown
    store_rows = db.spend_by_store(_db_path())
    table = Table(title="Spend by Store", box=box.ROUNDED)
    table.add_column("Store", style="bold")
    table.add_column("Visits", justify="right")
    table.add_column("Total spend", justify="right", style="green")
    table.add_column("Avg basket", justify="right")
    for r in store_rows:
        table.add_row(r["store_name"] or "?", str(r["receipts"]), _fmt(r["spend"]), _fmt(r["avg_basket"]))
    console.print(table)


@stats.command("price-history")
@click.argument("item")
def stats_price_history(item: str):
    """Show unit price over time for an item."""
    from lidl import db

    rows = db.price_history(item, _db_path())
    if not rows:
        console.print(f"[yellow]No purchases found matching[/yellow] [bold]{item!r}[/bold]")
        return

    table = Table(title=f"Price history for {item!r}", box=box.ROUNDED)
    table.add_column("Date", style="dim")
    table.add_column("Item", style="bold")
    table.add_column("Qty", justify="right")
    table.add_column("Unit price", justify="right", style="green")
    table.add_column("Amount", justify="right")

    prev_price = None
    for r in rows:
        price = r["unit_price"]
        if prev_price is not None and price > prev_price:
            price_str = f"[red]{_fmt(price)}[/red]"
        elif prev_price is not None and price < prev_price:
            price_str = f"[green]{_fmt(price)}[/green]"
        else:
            price_str = _fmt(price)
        table.add_row(r["date"][:10], r["name"], f"{r['quantity']:g}", price_str, _fmt(r["amount"]))
        prev_price = price

    console.print(table)


@stats.command("basket-pairs")
@click.option("--min-support", default=5, show_default=True, help="Min times a pair must co-occur.")
@click.option("--limit", default=20, show_default=True, help="Max pairs to show.")
def stats_basket_pairs(min_support: int, limit: int):
    """Show item pairs that are most often bought together."""
    from lidl import db

    pairs = db.basket_pairs(min_support=min_support, limit=limit, path=_db_path())
    if not pairs:
        console.print(f"[yellow]No pairs found with min-support {min_support}. Try a lower value.[/yellow]")
        return

    table = Table(title=f"Top item pairs (min {min_support} co-occurrences)", box=box.ROUNDED)
    table.add_column("Item A", style="bold")
    table.add_column("Item B", style="bold")
    table.add_column("Times together", justify="right", style="green")
    for r in pairs:
        table.add_row(r["item_a"], r["item_b"], str(r["times"]))
    console.print(table)


@stats.command("yoy")
def stats_yoy():
    """Year-over-year spend comparison."""
    from lidl import db

    rows = db.yoy_spend(_db_path())
    if not rows:
        console.print("[yellow]No receipts cached. Run [bold]lidl sync[/bold] first.[/yellow]")
        return

    table = Table(title="Year-over-Year Spend", box=box.ROUNDED)
    table.add_column("Year", style="bold")
    table.add_column("Receipts", justify="right")
    table.add_column("Total spend", justify="right", style="green")
    table.add_column("Avg basket", justify="right")
    table.add_column("vs prev year", justify="right")

    prev_spend = None
    for r in rows:
        if prev_spend is not None:
            diff = r["spend"] - prev_spend
            pct = diff / prev_spend * 100
            sign = "+" if diff >= 0 else ""
            color = "red" if diff > 0 else "green"
            vs = f"[{color}]{sign}{_fmt(diff)} ({sign}{pct:.1f}%)[/{color}]"
        else:
            vs = "—"
        table.add_row(r["year"], str(r["receipts"]), _fmt(r["spend"]), _fmt(r["avg_basket"]), vs)
        prev_spend = r["spend"]

    console.print(table)


@cli.command("items")
@click.option("--sort", default="times", type=click.Choice(["times", "spent"]), show_default=True,
              help="Sort by times bought or total spent.")
@click.option("--limit", default=None, type=int, help="Max rows (default: all).")
def items_list(sort: str, limit: int | None):
    """List all items sorted by times bought or total spent."""
    from lidl import db

    rows = db.list_items(sort=sort)
    if not rows:
        console.print("[yellow]No items cached. Run [bold]lidl sync[/bold] first.[/yellow]")
        return

    if limit:
        rows = rows[:limit]

    sort_label = "times bought" if sort == "times" else "total spent"
    table = Table(title=f"All items — sorted by {sort_label} ({len(rows)})", box=box.ROUNDED)
    table.add_column("#", style="dim", justify="right")
    table.add_column("Item", style="bold")
    table.add_column("Times", justify="right")
    table.add_column("Total spent", justify="right", style="green")
    table.add_column("Avg price", justify="right")
    table.add_column("Min price", justify="right", style="dim")
    table.add_column("Max price", justify="right", style="dim")

    for i, r in enumerate(rows, 1):
        table.add_row(
            str(i),
            r["name"],
            str(r["times"]),
            _fmt(r["total_spent"]),
            _fmt(r["avg_price"]),
            _fmt(r["min_price"]),
            _fmt(r["max_price"]),
        )

    console.print(table)


@cli.command()
@click.option("--host", default="127.0.0.1", show_default=True,
              help="Bind host. The web UI has no login: use 0.0.0.0 only on a trusted private network.")
@click.option("--port", default=8000, show_default=True, help="Port to listen on.")
def serve(host: str, port: int):
    """Start the web interface."""
    import uvicorn
    console.print(f"[bold]Starting web interface at[/bold] http://{host}:{port}")
    uvicorn.run("web.server:app", host=host, port=port, reload=False)


@cli.command()
def login():
    """Perform interactive login (opens browser for SMS 2FA)."""
    from lidl.auth import login_interactive

    console.print("[bold]Opening browser for Lidl Plus login…[/bold]")
    console.print("Complete the login + SMS verification in the browser window.")
    try:
        login_interactive()
        console.print("[green]Login successful. Refresh token saved to .env.[/green]")
    except Exception as e:
        console.print(f"[red]Login failed:[/red] {e}")
        sys.exit(1)


@cli.command("seed-fake")
@click.option("--path", default="fake.db", show_default=True, help="SQLite file to create.")
@click.option("--seed", default=42, show_default=True, help="Random seed (same seed, same data).")
@click.option("--start", default="2022-01-01", show_default=True, help="First day of history.")
@click.option("--force", is_flag=True, help="Replace an existing fake DB.")
def seed_fake(path: str, seed: int, start: str, force: bool):
    """Create a DB of synthetic receipts (for development, demos and screenshots)."""
    from pathlib import Path
    from lidl import db, fake_data

    target = Path(path)
    kind = db.classify_db(path)
    if kind == "real":
        console.print(f"[red]Refusing:[/red] {path} contains real receipts. "
                      "seed-fake only writes to fake databases.")
        sys.exit(1)
    if kind == "other":
        console.print(f"[red]Refusing:[/red] {path} exists and is not a receipts database. "
                      "seed-fake never deletes it, with or without --force.")
        sys.exit(1)
    if kind == "unknown":
        console.print(f"[red]Refusing:[/red] {path} could not be read (locked?). Nothing was changed.")
        sys.exit(1)
    if kind in ("fake", "initialised") and not force:
        console.print(f"[red]{path} exists.[/red] Use --force to replace it.")
        sys.exit(1)

    # Build next to the target, then swap it in atomically; drop the old DB's WAL/SHM
    # so SQLite never replays a stale journal into the new file.
    tmp = target.with_name(target.name + ".building")
    for f in (tmp, Path(f"{tmp}-wal"), Path(f"{tmp}-shm")):
        f.unlink(missing_ok=True)
    count = fake_data.seed_db(str(tmp), fake_data.generate(seed=seed, start=start))
    for suffix in ("-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)
    tmp.replace(target)
    console.print(f"[green]Created {path}[/green] with {count} synthetic receipts. "
                  f"Try: LIDL_DB_PATH={path} uv run lidl serve")


if __name__ == "__main__":
    cli()

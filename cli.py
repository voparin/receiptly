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

    with console.status("[cyan]Fetching receipt list…") as status:
        try:
            stubs = client.list_tickets(since)
        except Exception as e:
            console.print(f"[red]Error fetching ticket list:[/red] {e}")
            sys.exit(1)

        total = len(stubs)
        console.print(f"Found [bold]{total}[/bold] receipts to fetch.")

        new_count = 0
        for i, stub in enumerate(stubs):
            status.update(f"[cyan]Fetching {i+1}/{total}: {stub['id']}…")
            try:
                receipt, items = client.get_ticket(stub["id"])
                db.upsert_receipt(receipt, items, _db_path())
                new_count += 1
            except Exception as e:
                console.print(f"[yellow]Warning: skipping {stub['id']}: {e}[/yellow]")

            import time
            time.sleep(0.2)

    console.print(f"[green]Done.[/green] Stored {new_count}/{total} receipts.")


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


@cli.command()
def stats():
    """Show purchase statistics."""
    from lidl import db

    s = db.stats(_db_path())

    if s["total_receipts"] == 0:
        console.print("[yellow]No receipts cached. Run [bold]lidl sync[/bold] first.[/yellow]")
        return

    console.print(f"\n[bold]Purchase Summary[/bold]")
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
            table.add_row(item["name"], str(item["times"]), _fmt(item['total_spent']))

        console.print(table)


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


if __name__ == "__main__":
    cli()

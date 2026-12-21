"""
AI-powered analysis of purchase data using Claude (endpoint configurable via ANTHROPIC_BASE_URL).
"""
import json
import os
import threading
from typing import Iterator

_WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

SECTIONS = [
    ("habits",           "Shopping habits"),
    ("basket_profiles",  "Basket profiles"),
    ("substitutions",    "Product substitutions"),
    ("price_anomalies",  "Price anomalies"),
    ("inflation",        "Price inflation"),
    ("unusual_receipts", "Unusual receipts"),
    ("typical_basket",   "Typical basket & inflation"),
]

def _system_prompt(selected_keys: list[str]) -> str:
    section_template = "\n".join(
        f"<<<SECTION:{key}>>>\n<markdown analysis here>"
        for key, _ in SECTIONS if key in selected_keys
    )
    return f"""You are a personal shopping analyst. You will receive structured data from a
Hungarian Lidl Plus loyalty app covering several years of grocery receipts.

Analyse the data and produce exactly the requested sections in this exact format:

{section_template}
<<<END>>>

Rules:
- Output only the requested sections, in the order shown, no extra text before or after.
- Each section: use **bold**, bullet lists, and tables where helpful.
- You MAY use markdown headings (##, ###) freely inside section content.
- Write in English. Reference actual item names, dates, and numbers from the data.
- Do not invent data. If insufficient data for a section, say so briefly.
- IMPORTANT: Use ONLY <<<SECTION:key>>> and <<<END>>> as delimiters. Never use these strings for any other purpose."""


def _client():
    import anthropic
    return anthropic.Anthropic(
        base_url=os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com",
        api_key=os.environ.get("ANTHROPIC_AUTH_TOKEN", ""),
    )


def _build_payload(since: str | None = None, until: str | None = None,
                   db_path: str | None = None) -> dict:
    from lidl import db

    summary   = db.stats_for_range(since, until, db_path)
    monthly   = db.monthly_spend_range(since, until, db_path)
    weekday   = db.weekday_spend_range(since, until, db_path)
    top_items = db.top_items_range(since, until, top_n=30, path=db_path)
    basket    = db.receipt_summary_range(since, until, limit=200, path=db_path)
    habits    = db.item_weekday_counts(top_n=30, path=db_path)  # needs full history for pattern
    prices    = db.item_price_stats(top_n=20, path=db_path)
    anomalies = db.price_anomalies_range(since, until, path=db_path)
    yoy       = db.yoy_spend(db_path)
    basket_inflation = db.smart_basket_inflation(path=db_path)

    date_label = ""
    if since or until:
        date_label = f"{since or 'start'} to {until or 'now'}"
    else:
        date_label = f"{summary['earliest'][:10] if summary['earliest'] else '?'} to {summary['latest'][:10] if summary['latest'] else '?'}"

    return {
        "summary": {
            "total_receipts": summary["total_receipts"],
            "total_spend_huf": summary["total_spend"],
            "date_range": date_label,
        },
        "monthly_spend": [
            {"month": r["month"], "spend": r["spend"],
             "receipts": r["receipts"], "avg_basket": round(r["avg_basket"])}
            for r in monthly
        ],
        "weekday_spend": [
            {"day": _WEEKDAY_NAMES[r["weekday"]], "receipts": r["receipts"],
             "spend": r["spend"], "avg_basket": round(r["avg_basket"])}
            for r in weekday
        ],
        "year_over_year": yoy,
        "top_items": [
            {"name": r["name"], "times": r["times"],
             "total_spent": round(r["total_spent"]), "avg_price": round(r["avg_price"])}
            for r in top_items
        ],
        "basket_sample": basket[:100],
        "item_weekday_habits": habits,
        "price_inflation": prices,
        "price_anomalies": anomalies,
        "typical_basket": basket_inflation,
    }


def _chart_data_for(key: str, payload: dict) -> dict:
    """Extract the chart-relevant slice of the payload for a given section key."""
    return {
        "habits": {
            "weekday_spend":       payload.get("weekday_spend", []),
            "item_weekday_habits": payload.get("item_weekday_habits", []),
        },
        "basket_profiles": {
            "basket_sample": payload.get("basket_sample", []),
        },
        "substitutions": {
            "top_items":      payload.get("top_items", []),
            "price_inflation": payload.get("price_inflation", []),
        },
        "price_anomalies": {
            "price_anomalies": payload.get("price_anomalies", []),
        },
        "inflation": {
            "price_inflation": payload.get("price_inflation", []),
            "year_over_year":  payload.get("year_over_year", []),
        },
        "unusual_receipts": {
            "basket_sample": payload.get("basket_sample", []),
            "monthly_spend": payload.get("monthly_spend", []),
        },
        "typical_basket": {
            "typical_basket": payload.get("typical_basket", {}),
            "monthly_spend":  payload.get("monthly_spend", []),
        },
    }.get(key, {})


def stream_analysis(
    since: str | None = None,
    until: str | None = None,
    selected_sections: list[str] | None = None,
    stop_event: threading.Event | None = None,
    db_path: str | None = None,
) -> Iterator[str]:
    """
    Stream SSE events. Each event is a JSON string:
      {"type": "status",        "message": "..."}
      {"type": "section_start", "key": "habits", "title": "Shopping habits"}
      {"type": "section_done",  "key": "habits", "markdown": "..."}
      {"type": "token",         "count": 42}
      {"type": "stopped"}
      {"type": "error",         "message": "..."}
      {"type": "done"}
    """
    def _emit(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    def _stopped() -> bool:
        return stop_event is not None and stop_event.is_set()

    active = [
        (k, t) for k, t in SECTIONS
        if selected_sections is None or k in selected_sections
    ]
    if not active:
        yield _emit({"type": "error", "message": "No sections selected."})
        return

    date_label = ""
    if since or until:
        date_label = f" ({since or 'start'} → {until or 'now'})"

    yield _emit({"type": "status", "message": f"Querying database{date_label}…"})
    if _stopped():
        yield _emit({"type": "stopped"}); return

    try:
        payload = _build_payload(since, until, db_path)
    except Exception as e:
        yield _emit({"type": "error", "message": f"Data preparation failed: {e}"}); return

    if _stopped():
        yield _emit({"type": "stopped"}); return

    n_receipts = len(payload.get("basket_sample", []))
    n_items    = len(payload.get("top_items", []))
    n_months   = len(payload.get("monthly_spend", []))
    yield _emit({"type": "status",
                 "message": f"Prepared {n_receipts} receipts, {n_items} items, {n_months} months of data"})

    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-latest")
    selected_keys = [k for k, _ in active]
    system = _system_prompt(selected_keys)

    section_names = ", ".join(t for _, t in active)
    user_msg = (
        f"Here is my Lidl grocery shopping data{date_label}. "
        f"Please analyse: {section_names}.\n\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )

    input_chars = len(user_msg)
    yield _emit({"type": "status",
                 "message": f"Sending {input_chars:,} characters to {model}…"})

    for key, title in active:
        yield _emit({"type": "chart_data", "key": key,
                     "data": _chart_data_for(key, payload)})
        yield _emit({"type": "section_start", "key": key, "title": title})

    yield _emit({"type": "status", "message": "Claude is thinking…"})

    try:
        client = _client()
        buffer = ""
        current_key = None
        current_buf = ""
        total_tokens = 0

        with client.messages.stream(
            model=model,
            max_tokens=4096,
            system=system,
            messages=[{"role": "user", "content": user_msg}],
        ) as stream:
            for text in stream.text_stream:
                if _stopped():
                    yield _emit({"type": "stopped"})
                    return

                buffer += text
                total_tokens += len(text)

                # Emit raw text chunk for live preview
                yield _emit({"type": "text", "chunk": text})

                if total_tokens % 200 < len(text):
                    yield _emit({"type": "token", "count": total_tokens})

                while True:
                    if current_key is None:
                        start = buffer.find("<<<SECTION:")
                        if start == -1:
                            break
                        end = buffer.find(">>>", start + 11)
                        if end == -1:
                            break
                        current_key = buffer[start + 11:end].strip()
                        current_buf = ""
                        buffer = buffer[end + 3:]
                        if buffer.startswith("\n"):
                            buffer = buffer[1:]
                        title = next((t for k, t in active if k == current_key), current_key)
                        yield _emit({"type": "status", "message": f"Writing: {title}…"})
                    else:
                        next_delim = buffer.find("<<<")
                        if next_delim == -1:
                            safe = max(0, len(buffer) - 15)
                            current_buf += buffer[:safe]
                            buffer = buffer[safe:]
                            break
                        else:
                            current_buf += buffer[:next_delim]
                            buffer = buffer[next_delim:]
                            yield _emit({
                                "type": "section_done",
                                "key": current_key,
                                "markdown": current_buf.strip(),
                            })
                            current_key = None
                            current_buf = ""
                            if buffer.startswith("<<<END>>>"):
                                buffer = buffer[9:]
                                break

            if current_key and current_buf.strip():
                yield _emit({
                    "type": "section_done",
                    "key": current_key,
                    "markdown": current_buf.strip(),
                })

        yield _emit({"type": "token", "count": total_tokens})
        yield _emit({"type": "status",
                     "message": f"Done — {total_tokens:,} characters generated."})
        yield _emit({"type": "done"})

    except Exception as e:
        yield _emit({"type": "error", "message": str(e)})

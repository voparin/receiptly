"""
AI-powered analysis of purchase data using Claude.
"""
import json
import os
from typing import Iterator

_WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

_SECTIONS = [
    ("habits",           "Shopping habits"),
    ("basket_profiles",  "Basket profiles"),
    ("substitutions",    "Product substitutions"),
    ("price_anomalies",  "Price anomalies"),
    ("inflation",        "Price inflation"),
    ("unusual_receipts", "Unusual receipts"),
]

_SYSTEM = """You are a personal shopping analyst. You will receive structured data from a
Hungarian Lidl Plus loyalty app covering several years of grocery receipts.

Analyse the data and produce exactly six sections in this exact format:

###SECTION:habits###
<markdown analysis here>
###SECTION:basket_profiles###
<markdown analysis here>
###SECTION:substitutions###
<markdown analysis here>
###SECTION:price_anomalies###
<markdown analysis here>
###SECTION:inflation###
<markdown analysis here>
###SECTION:unusual_receipts###
<markdown analysis here>
###END###

Rules:
- Output the sections in the order shown above, no extra text before or after.
- Each section: use **bold**, bullet lists, and tables where helpful.
- Write in English. Reference actual item names, dates, and numbers from the data.
- Do not invent data. If insufficient data for a section, say so briefly."""


def _client():
    import anthropic
    return anthropic.Anthropic(
        base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
        api_key=os.environ.get("ANTHROPIC_AUTH_TOKEN", ""),
    )


def _build_payload(db_path=None) -> dict:
    from lidl import db

    monthly    = db.monthly_spend(db_path)
    weekday    = db.spend_by_weekday(db_path)
    yoy        = db.yoy_spend(db_path)
    top_items  = db.list_items(sort="times", direction="desc", path=db_path)[:30]
    basket     = db.receipt_item_summary(limit=200, path=db_path)
    habits     = db.item_weekday_counts(top_n=30, path=db_path)
    prices     = db.item_price_stats(top_n=20, path=db_path)
    anomalies  = db.price_anomalies(threshold=1.5, path=db_path)
    summary    = db.stats(db_path)

    return {
        "summary": {
            "total_receipts": summary["total_receipts"],
            "total_spend_huf": summary["total_spend"],
            "date_range": f"{summary['earliest'][:10]} to {summary['latest'][:10]}",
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
    }


def stream_analysis(db_path=None) -> Iterator[str]:
    """
    Stream SSE events. Each event is a JSON string:
      {"type": "status",        "message": "..."}
      {"type": "section_start", "key": "habits", "title": "Shopping habits"}
      {"type": "section_done",  "key": "habits", "markdown": "..."}
      {"type": "token",         "count": 42}
      {"type": "error",         "message": "..."}
      {"type": "done"}
    """
    def _emit(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    yield _emit({"type": "status", "message": "Querying database…"})

    try:
        payload = _build_payload(db_path)
    except Exception as e:
        yield _emit({"type": "error", "message": f"Data preparation failed: {e}"})
        return

    n_receipts = len(payload.get("basket_sample", []))
    n_items    = len(payload.get("top_items", []))
    n_months   = len(payload.get("monthly_spend", []))
    yield _emit({"type": "status",
                 "message": f"Prepared {n_receipts} receipts, {n_items} items, {n_months} months of data"})

    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-latest")
    user_msg = (
        "Here is my complete Lidl grocery shopping data. "
        "Please analyse it for all six dimensions.\n\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )

    input_chars = len(user_msg)
    yield _emit({"type": "status",
                 "message": f"Sending {input_chars:,} characters to {model}…"})

    # Signal which sections are coming
    for key, title in _SECTIONS:
        yield _emit({"type": "section_start", "key": key, "title": title})

    yield _emit({"type": "status", "message": f"Claude is thinking…"})

    try:
        client = _client()
        buffer = ""
        current_key = None
        current_buf = ""
        total_tokens = 0

        with client.messages.stream(
            model=model,
            max_tokens=4096,
            system=_SYSTEM,
            messages=[{"role": "user", "content": user_msg}],
        ) as stream:
            for text in stream.text_stream:
                buffer += text
                total_tokens += len(text)

                # Emit a token count every ~200 chars
                if total_tokens % 200 < len(text):
                    yield _emit({"type": "token", "count": total_tokens})

                # Parse section delimiters out of the accumulated buffer
                while True:
                    if current_key is None:
                        start = buffer.find("###SECTION:")
                        if start == -1:
                            break
                        end = buffer.find("###", start + 11)
                        if end == -1:
                            break
                        key_raw = buffer[start + 11:end]
                        current_key = key_raw.strip()
                        current_buf = ""
                        buffer = buffer[end + 3:]
                        if buffer.startswith("\n"):
                            buffer = buffer[1:]
                        title = next((t for k, t in _SECTIONS if k == current_key), current_key)
                        yield _emit({"type": "status",
                                     "message": f"Writing: {title}…"})
                    else:
                        next_delim = buffer.find("###")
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
                            if buffer.startswith("###END###"):
                                buffer = buffer[9:]
                                break

            # Flush remaining
            if current_key and current_buf.strip():
                yield _emit({
                    "type": "section_done",
                    "key": current_key,
                    "markdown": current_buf.strip(),
                })

        yield _emit({"type": "token", "count": total_tokens})
        yield _emit({"type": "status", "message": f"Done — {total_tokens:,} characters generated."})
        yield _emit({"type": "done"})

    except Exception as e:
        yield _emit({"type": "error", "message": str(e)})

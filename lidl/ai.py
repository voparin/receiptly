"""
AI-powered analysis of purchase data using Claude.
"""
import json
import os

_WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

_SYSTEM = """You are a personal shopping analyst. You will receive structured data from a
Hungarian Lidl Plus loyalty app covering several years of grocery receipts.
Analyse the data and return a JSON object with exactly these six keys:
  habits, basket_profiles, substitutions, price_anomalies, inflation, unusual_receipts

Each value must be a markdown string (use **bold**, bullet lists, tables where helpful).
Write in English. Be specific — reference actual item names, dates, and numbers from the data.
Do not invent data. If there is insufficient data for a section, say so briefly.
Return ONLY the JSON object, no prose before or after it."""


def _client():
    import anthropic
    return anthropic.Anthropic(
        base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
        api_key=os.environ.get("ANTHROPIC_AUTH_TOKEN", ""),
    )


def _build_payload(db_path=None) -> dict:
    from lidl import db

    monthly = db.monthly_spend(db_path)
    weekday = db.spend_by_weekday(db_path)
    yoy = db.yoy_spend(db_path)
    top_items = db.list_items(sort="times", direction="desc", path=db_path)[:30]
    basket_sample = db.receipt_item_summary(limit=200, path=db_path)
    habit_data = db.item_weekday_counts(top_n=30, path=db_path)
    price_stats = db.item_price_stats(top_n=20, path=db_path)
    anomalies = db.price_anomalies(threshold=1.5, path=db_path)
    summary = db.stats(db_path)

    return {
        "summary": {
            "total_receipts": summary["total_receipts"],
            "total_spend_huf": summary["total_spend"],
            "date_range": f"{summary['earliest'][:10]} to {summary['latest'][:10]}",
        },
        "monthly_spend": [
            {"month": r["month"], "spend": r["spend"], "receipts": r["receipts"],
             "avg_basket": round(r["avg_basket"])}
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
             "total_spent": round(r["total_spent"]),
             "avg_price": round(r["avg_price"])}
            for r in top_items
        ],
        "basket_sample": basket_sample[:100],
        "item_weekday_habits": habit_data,
        "price_inflation": [
            {k: v for k, v in r.items()}
            for r in price_stats
        ],
        "price_anomalies": anomalies,
    }


def run_analysis(db_path=None) -> dict:
    """
    Run all 6 AI analyses in one Claude call.
    Returns dict with keys: habits, basket_profiles, substitutions,
    price_anomalies, inflation, unusual_receipts.
    """
    payload = _build_payload(db_path)
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-latest")

    user_msg = (
        "Here is my complete Lidl grocery shopping data. "
        "Please analyse it for all six dimensions.\n\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )

    client = _client()
    response = client.messages.create(
        model=model,
        max_tokens=4096,
        system=_SYSTEM,
        messages=[{"role": "user", "content": user_msg}],
    )

    raw = response.content[0].text.strip()
    # strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    result = json.loads(raw)

    expected = {"habits", "basket_profiles", "substitutions",
                "price_anomalies", "inflation", "unusual_receipts"}
    for key in expected:
        result.setdefault(key, "_No data available._")

    return result

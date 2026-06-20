from thefuzz import process
from lidl import db


def search(query: str, db_path: str | None = None) -> list[dict]:
    """
    Search for items by name. SQL LIKE first; fuzzy fallback if no results.
    Returns list of dicts with receipt + line item fields.
    """
    rows = db.search_items(query, db_path)
    if rows:
        return [dict(r) for r in rows]

    # Fuzzy fallback: match against all known item names
    all_names = db.all_item_names(db_path)
    if not all_names:
        return []

    matches = process.extractBests(query, all_names, score_cutoff=70, limit=5)
    if not matches:
        return []

    results = []
    seen = set()
    for matched_name, _score in matches:
        if matched_name in seen:
            continue
        seen.add(matched_name)
        rows = db.search_items(matched_name, db_path)
        results.extend([dict(r) for r in rows])

    results.sort(key=lambda r: r["date"], reverse=True)
    return results

"""
Tests for the SSE stream parser in lidl/ai.py.

The Claude client is mocked — we feed fake streamed text and assert
the correct sequence of SSE events is emitted.

Key cases:
- Normal single/multi-section output
- Regression: ### H3 headings inside content must NOT split sections
- stop_event aborts mid-stream
- Delimiter split across chunks
- Empty section content
- Unknown section key is passed through gracefully
- selected_sections filters which sections are requested
- Data preparation error surfaces as an error event
"""
import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from lidl.ai import stream_analysis, SECTIONS


# ── helpers ───────────────────────────────────────────────────────────────────

def parse_events(chunks):
    """Collect all SSE data lines from a list of 'data: {...}\\n\\n' strings."""
    events = []
    for chunk in chunks:
        data = chunk.strip()
        if data.startswith("data: "):
            events.append(json.loads(data[6:]))
    return events


def events_of(chunks, type_):
    return [e for e in parse_events(chunks) if e["type"] == type_]


def fake_stream(text: str):
    """
    Build a mock that makes client.messages.stream() behave like the real SDK:
    iterates text character by character (worst case for buffer splitting).
    """
    mock_stream = MagicMock()
    mock_stream.__enter__ = lambda s: s
    mock_stream.__exit__ = MagicMock(return_value=False)
    mock_stream.text_stream = iter(text)
    return mock_stream


def run_with_mock(text: str, selected=None, stop_event=None, payload_override=None):
    """Run stream_analysis with a mocked Claude client and DB payload."""
    mock_client = MagicMock()
    mock_client.messages.stream.return_value = fake_stream(text)

    payload = payload_override or {
        "summary": {"total_receipts": 5, "total_spend_huf": 10000,
                    "date_range": "2024-01-01 to 2024-12-31"},
        "monthly_spend": [{"month": "2024-01", "spend": 5000, "receipts": 3, "avg_basket": 1667}],
        "weekday_spend": [{"weekday": 4, "receipts": 3, "spend": 5000, "avg_basket": 1667}],
        "year_over_year": [{"year": "2024", "spend": 5000, "receipts": 3, "avg_basket": 1667}],
        "top_items": [{"name": "KIFLI", "times": 10, "total_spent": 1000, "avg_price": 100}],
        "basket_sample": [{"id": "r1", "date": "2024-01-15", "total": 5000,
                           "top_items": ["KIFLI", "TEJ"]}],
        "item_weekday_habits": [{"name": "KIFLI", "weekdays": {"4": 5, "6": 3}}],
        "price_inflation": [{"name": "KIFLI", "first_date": "2023-01-01",
                             "last_date": "2024-01-01", "first_price": 100.0,
                             "last_price": 135.0, "avg_price": 115.0, "times": 10}],
        "price_anomalies": [{"name": "KIFLI", "date": "2024-01-15", "receipt_id": "r1",
                             "store": "LIDL", "price": 200.0, "avg": 100.0, "pct_above": 100}],
        "typical_basket": {"basket": [], "monthly": [], "inflation_pct": None},
    }

    with patch("lidl.ai._client", return_value=mock_client), \
         patch("lidl.ai._build_payload", return_value=payload):
        chunks = list(stream_analysis(
            selected_sections=selected,
            stop_event=stop_event,
        ))
    return chunks


# ── single section ────────────────────────────────────────────────────────────

class TestSingleSection:
    def test_section_done_emitted(self):
        text = "<<<SECTION:habits>>>\nYou buy kifli every Thursday.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        dones = events_of(chunks, "section_done")
        assert len(dones) == 1
        assert dones[0]["key"] == "habits"

    def test_section_content_correct(self):
        text = "<<<SECTION:habits>>>\nYou buy kifli every Thursday.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        done = events_of(chunks, "section_done")[0]
        assert "kifli" in done["markdown"]
        assert "Thursday" in done["markdown"]

    def test_done_event_emitted(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        assert any(e["type"] == "done" for e in parse_events(chunks))

    def test_section_start_emitted_before_done(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        events = parse_events(chunks)
        types = [e["type"] for e in events]
        start_i = types.index("section_start")
        done_i  = types.index("section_done")
        assert start_i < done_i


# ── multiple sections ─────────────────────────────────────────────────────────

class TestMultipleSections:
    def test_two_sections_both_emitted(self):
        text = (
            "<<<SECTION:habits>>>\nHabit content.\n"
            "<<<SECTION:inflation>>>\nInflation content.\n"
            "<<<END>>>"
        )
        chunks = run_with_mock(text, selected=["habits", "inflation"])
        dones = events_of(chunks, "section_done")
        keys = [d["key"] for d in dones]
        assert "habits" in keys
        assert "inflation" in keys

    def test_sections_in_order(self):
        text = (
            "<<<SECTION:habits>>>\nA.\n"
            "<<<SECTION:inflation>>>\nB.\n"
            "<<<END>>>"
        )
        chunks = run_with_mock(text, selected=["habits", "inflation"])
        dones = events_of(chunks, "section_done")
        assert dones[0]["key"] == "habits"
        assert dones[1]["key"] == "inflation"

    def test_each_section_has_correct_content(self):
        text = (
            "<<<SECTION:habits>>>\nHabit text.\n"
            "<<<SECTION:inflation>>>\nInflation text.\n"
            "<<<END>>>"
        )
        chunks = run_with_mock(text, selected=["habits", "inflation"])
        dones = {d["key"]: d for d in events_of(chunks, "section_done")}
        assert "Habit text." in dones["habits"]["markdown"]
        assert "Inflation text." in dones["inflation"]["markdown"]


# ── regression: ### headings must not split sections ─────────────────────────

class TestH3RegressionFix:
    """The original bug: Claude uses ### H3 headings inside content, which
    matched the old ###SECTION:key### delimiter and truncated output."""

    def test_h3_heading_does_not_split_section(self):
        text = (
            "<<<SECTION:basket_profiles>>>\n"
            "## Overview\n\n"
            "### Basket Type 1\nBig weekly shop.\n\n"
            "### Basket Type 2\nQuick top-up.\n\n"
            "<<<END>>>"
        )
        chunks = run_with_mock(text, selected=["basket_profiles"])
        dones = events_of(chunks, "section_done")
        assert len(dones) == 1
        md = dones[0]["markdown"]
        assert "Basket Type 1" in md
        assert "Basket Type 2" in md

    def test_h3_content_fully_captured(self):
        text = (
            "<<<SECTION:habits>>>\n"
            "### Monday pattern\nYou shop on Mondays.\n"
            "### Saturday pattern\nBig shops on Saturdays.\n"
            "<<<END>>>"
        )
        chunks = run_with_mock(text, selected=["habits"])
        done = events_of(chunks, "section_done")[0]
        assert "Monday pattern" in done["markdown"]
        assert "Saturday pattern" in done["markdown"]

    def test_markdown_hr_does_not_split_section(self):
        # --- horizontal rule also must not cause issues
        text = "<<<SECTION:habits>>>\nTop.\n\n---\n\nBottom.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        done = events_of(chunks, "section_done")[0]
        assert "Top." in done["markdown"]
        assert "Bottom." in done["markdown"]


# ── delimiter split across chunks ─────────────────────────────────────────────

class TestDelimiterSplitAcrossChunks:
    def test_opening_delimiter_split(self):
        # Simulate <<<SECTION: arriving split: "<<<SEC" + "TION:habits>>>\ncontent\n<<<END>>>"
        text = "<<<SECTION:habits>>>\nContent here.\n<<<END>>>"
        # Feeding char by char already exercises this — just verify it works
        chunks = run_with_mock(text, selected=["habits"])
        dones = events_of(chunks, "section_done")
        assert len(dones) == 1
        assert "Content here." in dones[0]["markdown"]

    def test_end_delimiter_split(self):
        text = "<<<SECTION:habits>>>\nFinal content.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        assert any(e["type"] == "done" for e in parse_events(chunks))


# ── stop_event ────────────────────────────────────────────────────────────────

class TestStopEvent:
    def test_stop_before_db_query_emits_stopped(self):
        stop = threading.Event()
        stop.set()  # pre-set before analysis starts
        with patch("lidl.ai._build_payload") as mock_bp:
            chunks = list(stream_analysis(
                selected_sections=["habits"],
                stop_event=stop,
            ))
        events = parse_events(chunks)
        types = [e["type"] for e in events]
        assert "stopped" in types
        mock_bp.assert_not_called()

    def test_stop_mid_stream_emits_stopped(self):
        stop = threading.Event()

        # Stream will set the stop_event after first few chars
        long_text = "<<<SECTION:habits>>>\n" + "x" * 500 + "\n<<<END>>>"

        call_count = [0]
        original_iter = iter(long_text)

        def stopping_iter():
            for ch in original_iter:
                call_count[0] += 1
                if call_count[0] == 30:
                    stop.set()
                yield ch

        mock_stream = MagicMock()
        mock_stream.__enter__ = lambda s: s
        mock_stream.__exit__ = MagicMock(return_value=False)
        mock_stream.text_stream = stopping_iter()

        mock_client = MagicMock()
        mock_client.messages.stream.return_value = mock_stream

        payload = {
            "summary": {"total_receipts": 1, "total_spend_huf": 100,
                        "date_range": "2024-01-01 to 2024-12-31"},
            "monthly_spend": [], "weekday_spend": [], "year_over_year": [],
            "top_items": [], "basket_sample": [], "item_weekday_habits": [],
            "price_inflation": [], "price_anomalies": [],
        }

        with patch("lidl.ai._client", return_value=mock_client), \
             patch("lidl.ai._build_payload", return_value=payload):
            chunks = list(stream_analysis(
                selected_sections=["habits"],
                stop_event=stop,
            ))

        events = parse_events(chunks)
        types = [e["type"] for e in events]
        assert "stopped" in types
        assert "done" not in types


# ── edge cases ────────────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_empty_section_content_still_emits_done(self):
        text = "<<<SECTION:habits>>>\n\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        # May emit section_done with empty markdown or skip — either is acceptable,
        # but must not crash and must emit done
        assert any(e["type"] == "done" for e in parse_events(chunks))

    def test_no_sections_selected_emits_error(self):
        chunks = run_with_mock("", selected=[])
        events = parse_events(chunks)
        assert any(e["type"] == "error" for e in events)

    def test_data_prep_failure_emits_error(self):
        with patch("lidl.ai._build_payload", side_effect=RuntimeError("DB down")):
            chunks = list(stream_analysis(selected_sections=["habits"]))
        events = parse_events(chunks)
        assert any(e["type"] == "error" and "DB down" in e["message"] for e in events)

    def test_selected_sections_filters_section_starts(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        starts = events_of(chunks, "section_start")
        assert all(s["key"] == "habits" for s in starts)
        assert not any(s["key"] == "inflation" for s in starts)

    def test_text_events_emitted_during_stream(self):
        text = "<<<SECTION:habits>>>\nSome text here.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        assert any(e["type"] == "text" for e in parse_events(chunks))

    def test_token_count_increases(self):
        text = "<<<SECTION:habits>>>\n" + "x" * 500 + "\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        token_events = events_of(chunks, "token")
        if token_events:
            counts = [e["count"] for e in token_events]
            assert counts[-1] > counts[0]

    def test_typical_basket_section_selectable(self):
        text = "<<<SECTION:typical_basket>>>\nBasket analysis here.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["typical_basket"])
        dones = events_of(chunks, "section_done")
        assert len(dones) == 1
        assert dones[0]["key"] == "typical_basket"
        assert "Basket analysis here." in dones[0]["markdown"]

    def test_typical_basket_in_sections_list(self):
        from lidl.ai import SECTIONS
        keys = [k for k, _ in SECTIONS]
        assert "typical_basket" in keys

    def test_status_events_include_model_name(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        statuses = [e["message"] for e in events_of(chunks, "status")]
        assert any("claude" in s.lower() for s in statuses)


# ── chart_data events ─────────────────────────────────────────────────────────

class TestChartDataEvents:
    def test_chart_data_emitted_for_selected_section(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        charts = events_of(chunks, "chart_data")
        assert len(charts) >= 1
        assert charts[0]["key"] == "habits"

    def test_chart_data_emitted_before_section_start(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        events = parse_events(chunks)
        types_and_keys = [(e["type"], e.get("key")) for e in events]
        chart_idx = next(i for i, (t, _) in enumerate(types_and_keys) if t == "chart_data")
        start_idx = next(i for i, (t, _) in enumerate(types_and_keys) if t == "section_start")
        assert chart_idx < start_idx

    def test_chart_data_has_data_field(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        chart = events_of(chunks, "chart_data")[0]
        assert "data" in chart
        assert isinstance(chart["data"], dict)

    def test_habits_chart_weekday_data_is_list_of_dicts(self):
        text = "<<<SECTION:habits>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "habits")
        weekday = chart["data"]["weekday_spend"]
        assert isinstance(weekday, list)
        assert len(weekday) > 0
        row = weekday[0]
        assert "weekday" in row and "spend" in row and "receipts" in row

    def test_price_anomalies_data_has_correct_schema(self):
        text = "<<<SECTION:price_anomalies>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["price_anomalies"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "price_anomalies")
        anomalies = chart["data"]["price_anomalies"]
        assert isinstance(anomalies, list)
        assert len(anomalies) > 0
        row = anomalies[0]
        for field in ("name", "pct_above", "price", "avg", "date"):
            assert field in row, f"Missing field: {field}"

    def test_inflation_data_has_correct_schema(self):
        text = "<<<SECTION:inflation>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["inflation"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "inflation")
        items = chart["data"]["price_inflation"]
        assert isinstance(items, list)
        assert len(items) > 0
        row = items[0]
        for field in ("name", "first_price", "last_price", "first_date", "last_date"):
            assert field in row, f"Missing field: {field}"

    def test_typical_basket_data_has_monthly_list(self):
        text = "<<<SECTION:typical_basket>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["typical_basket"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "typical_basket")
        basket = chart["data"]["typical_basket"]
        assert isinstance(basket, dict)
        assert "monthly" in basket
        # monthly can be empty list in test payload — just validate it's a list
        assert isinstance(basket["monthly"], list)

    def test_basket_profiles_data_has_sample_with_required_fields(self):
        text = "<<<SECTION:basket_profiles>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["basket_profiles"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "basket_profiles")
        samples = chart["data"]["basket_sample"]
        assert isinstance(samples, list)
        assert len(samples) > 0
        row = samples[0]
        for field in ("id", "date", "total", "top_items"):
            assert field in row, f"Missing field: {field}"

    def test_unusual_receipts_has_monthly_spend(self):
        text = "<<<SECTION:unusual_receipts>>>\nContent.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["unusual_receipts"])
        chart = next(e for e in events_of(chunks, "chart_data") if e["key"] == "unusual_receipts")
        monthly = chart["data"]["monthly_spend"]
        assert isinstance(monthly, list)
        assert len(monthly) > 0
        row = monthly[0]
        for field in ("month", "spend", "receipts"):
            assert field in row, f"Missing field: {field}"

    def test_chart_data_only_for_selected_sections(self):
        text = "<<<SECTION:habits>>>\nA.\n<<<END>>>"
        chunks = run_with_mock(text, selected=["habits"])
        keys = {e["key"] for e in events_of(chunks, "chart_data")}
        assert keys == {"habits"}  # exactly habits, nothing else

    def test_no_chart_data_when_stopped_before_stream(self):
        import threading
        stop = threading.Event()
        stop.set()
        with patch("lidl.ai._build_payload"):
            chunks = list(stream_analysis(selected_sections=["habits"], stop_event=stop))
        assert not events_of(chunks, "chart_data")


def test_client_empty_base_url_falls_back_to_default(monkeypatch):
    from lidl import ai
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "x")
    assert str(ai._client().base_url).startswith("https://api.anthropic.com")

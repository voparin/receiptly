"""
Tests for _parse_html_items — the Hungarian HTML receipt parser.
All HTML is hand-crafted from real receipt structure, with item names
and prices replaced with neutral values.
"""
import pytest
from lidl.client import _parse_html_items


def article(art_id, description, unit_price, tax_type, summary_text, quantity=None):
    """Build a pair of spans (detail + summary) matching the real receipt structure."""
    qty_attr = f' data-art-quantity="{quantity}"' if quantity else ""
    detail = ""
    if quantity:
        detail = (
            f'<span id="d_{art_id}" class="article"'
            f' data-art-id="{art_id}"{qty_attr}'
            f' data-unit-price="{unit_price}"'
            f' data-tax-type="{tax_type}"'
            f' data-art-description="{description}">'
            f'    {quantity} db  *        {unit_price} Ft /db </span>\n'
        )
    summary = (
        f'<span id="s_{art_id}" class="article"'
        f' data-art-id="{art_id}"{qty_attr}'
        f' data-unit-price="{unit_price}"'
        f' data-tax-type="{tax_type}"'
        f' data-art-description="{description}">'
        f'{summary_text}</span>\n'
    )
    return detail + summary


def discount_span(text):
    return f'<span class="discount" data-promotion-id="promo-1">{text}</span>\n'


class TestBasicParsing:
    def test_single_item_qty1(self):
        html = article("0001000", "ITEM A", "399,00", "B", "ITEM A                    399  B00")
        items = _parse_html_items(html)
        assert len(items) == 1
        assert items[0]["name"] == "ITEM A"
        assert items[0]["unit_price"] == pytest.approx(399.0)
        assert items[0]["amount"] == pytest.approx(399.0)
        assert items[0]["quantity"] == pytest.approx(1.0)
        assert items[0]["tax_group"] == "B"

    def test_weighted_item_quantity_and_amount(self):
        # Weighted item: quantity comes from attr, amount from summary text
        html = article("0080000", "FRUIT KG", "699,00", "C",
                       "FRUIT KG                  350  C00", quantity="0,5")
        items = _parse_html_items(html)
        assert len(items) == 1
        assert items[0]["quantity"] == pytest.approx(0.5)
        assert items[0]["unit_price"] == pytest.approx(699.0)
        assert items[0]["amount"] == pytest.approx(350.0)

    def test_thousands_separator_in_amount(self):
        html = article("0002000", "ITEM B", "1999,00", "C",
                       "ITEM B                 1\xa0999  C00")
        items = _parse_html_items(html)
        assert items[0]["amount"] == pytest.approx(1999.0)

    def test_tax_group_preserved(self):
        html = (
            article("0003000", "ITEM C", "209,00", "C", "ITEM C                    209  C00") +
            article("0004000", "ITEM D", "379,00", "B", "ITEM D                    379  B00") +
            article("0005000", "ITEM E", "559,00", "A", "ITEM E                    559  A00")
        )
        items = _parse_html_items(html)
        assert {i["tax_group"] for i in items} == {"A", "B", "C"}


class TestDuplicateProducts:
    def test_same_product_bought_twice_both_rows_kept(self):
        # Same art-id, same name — two separate purchases on the same receipt
        html = (
            article("0080000", "FRUIT KG", "699,00", "C",
                    "FRUIT KG                  350  C00", quantity="0,5") +
            article("0080000", "FRUIT KG", "699,00", "C",
                    "FRUIT KG                  490  C00", quantity="0,7")
        )
        items = _parse_html_items(html)
        assert len(items) == 2
        amounts = sorted(i["amount"] for i in items)
        assert amounts == pytest.approx([350.0, 490.0])

    def test_same_fixed_qty_product_twice(self):
        html = (
            article("0001695", "KEFIR", "379,00", "B", "KEFIR                     379  B00") +
            article("0001695", "KEFIR", "379,00", "B", "KEFIR                     379  B00")
        )
        items = _parse_html_items(html)
        assert len(items) == 2
        assert all(i["amount"] == pytest.approx(379.0) for i in items)

    def test_mixed_duplicate_and_unique(self):
        html = (
            article("0001000", "ITEM A", "399,00", "B", "ITEM A                    399  B00") +
            article("0002000", "ITEM B", "599,00", "C", "ITEM B                    599  C00") +
            article("0001000", "ITEM A", "399,00", "B", "ITEM A                    399  B00")
        )
        items = _parse_html_items(html)
        assert len(items) == 3


class TestHtmlEntities:
    def test_accented_chars_decoded(self):
        # Real receipt encodes Hungarian chars as HTML entities in both attr and text
        html = (
            '<span class="article" data-art-id="0001" data-unit-price="699,00"'
            ' data-tax-type="C" data-art-description="BAN&Aacute;N KG">'
            'BAN&Aacute;N KG                   699  C00</span>\n'
        )
        items = _parse_html_items(html)
        assert items[0]["name"] == "BANÁN KG"

    def test_entities_in_summary_text_dont_break_amount(self):
        html = (
            '<span class="article" data-art-id="0002" data-unit-price="1299,00"'
            ' data-art-quantity="0,91" data-tax-type="C"'
            ' data-art-description="FEH&Eacute;RSZŐ KG">'
            'FEH&Eacute;RSZŐ KG             1&nbsp;182  C00</span>\n'
        )
        items = _parse_html_items(html)
        assert items[0]["amount"] == pytest.approx(1182.0)


class TestItemNameEdgeCases:
    def test_name_ending_in_digits_does_not_corrupt_amount(self):
        # "VIRÁGMÉZ 90" — the "90" in the name must not be parsed as the amount
        html = article("0003146", "VIRÁGMÉZ 90", "1999,00", "C",
                       "VIRÁGMÉZ 90            1\xa0999  C00")
        items = _parse_html_items(html)
        assert items[0]["amount"] == pytest.approx(1999.0)

    def test_name_with_parenthesised_count(self):
        # e.g. "HUMUSZ,PIKÁNS(6)" — parens in name
        html = article("0005555", "HUMUSZ(6)", "399,00", "C",
                       "HUMUSZ(6)                 399  C00", quantity="3,0")
        items = _parse_html_items(html)
        assert items[0]["name"] == "HUMUSZ(6)"
        assert items[0]["quantity"] == pytest.approx(3.0)
        assert items[0]["amount"] == pytest.approx(399.0)


class TestDiscountSpans:
    def test_discount_span_not_included_as_item(self):
        html = (
            article("0001000", "ITEM A", "399,00", "B", "ITEM A                    399  B00") +
            discount_span("LIDL PLUS KEDVEZMÉNY           -273 eC00")
        )
        items = _parse_html_items(html)
        assert len(items) == 1
        assert items[0]["name"] == "ITEM A"

    def test_multiple_discounts_ignored(self):
        html = (
            article("0001000", "ITEM A", "399,00", "B", "ITEM A                    399  B00") +
            discount_span("KEDVEZMÉNY 1                    -50 eC00") +
            discount_span("KEDVEZMÉNY 2                   -100 eC00")
        )
        items = _parse_html_items(html)
        assert len(items) == 1


class TestAmountSumMatchesTotal:
    def test_no_discount_sum_equals_total(self):
        html = (
            article("0001000", "ITEM A", "379,00", "B", "ITEM A                    379  B00") +
            article("0002000", "ITEM B", "699,00", "C",
                    "ITEM B                    350  C00", quantity="0,5") +
            article("0003000", "ITEM C", "239,00", "B", "ITEM C                    239  B00")
        )
        items = _parse_html_items(html)
        assert sum(i["amount"] for i in items) == pytest.approx(968.0)

    def test_with_discount_sum_differs_from_total(self):
        # When a Lidl Plus discount applies, items sum > receipt total — expected
        html = (
            article("0001000", "ITEM A", "699,00", "C",
                    "ITEM A                    350  C00", quantity="0,5") +
            article("0002000", "ITEM B", "1299,00", "C",
                    "ITEM B                 1\xa0182  C00", quantity="0,91") +
            article("0003000", "ITEM C", "379,00", "B", "ITEM C                    379  B00") +
            article("0004000", "ITEM D", "239,00", "B", "ITEM D                    239  B00") +
            discount_span("LIDL PLUS KEDVEZMÉNY           -273 eC00")
        )
        items = _parse_html_items(html)
        items_sum = sum(i["amount"] for i in items)
        receipt_total = 1877.0
        # items sum is higher than receipt total due to discount
        assert items_sum > receipt_total
        assert items_sum == pytest.approx(2150.0)

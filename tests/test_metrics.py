import unicodedata

import pytest

from meety.bench.metrics import (
    canonical_number,
    extract_numbers,
    normalize,
    number_recall,
    word_error_rate,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.500.000", "1500000"),
        ("1,500,000", "1500000"),
        ("1.500", "1500"),
        ("1,6", "1.6"),
        ("1.6", "1.6"),
        ("1.500,5", "1500.5"),
        ("1,500.5", "1500.5"),
        ("42", "42"),
    ],
)
def test_canonical_number(raw, expected):
    assert canonical_number(raw) == expected


def test_normalize_drops_punctuation_and_unifies_numbers():
    assert normalize("Doanh thu 1.500.000 đồng, tăng 1,6%!") == [
        "doanh",
        "thu",
        "1500000",
        "đồng",
        "tăng",
        "1.6",
    ]


def test_normalize_treats_composed_and_decomposed_accents_alike():
    decomposed = unicodedata.normalize("NFD", "Chốt đơn hàng")
    assert normalize(decomposed) == normalize("Chốt đơn hàng")


def test_wer_identical_is_zero():
    assert word_error_rate("chốt giá 150 nghìn", "Chốt giá 150 nghìn.") == 0.0


def test_wer_one_substitution():
    assert word_error_rate("chốt giá 150 nghìn", "chốt giá 160 nghìn") == 0.25


def test_wer_counts_insertions_and_deletions():
    assert word_error_rate("họp lúc chín giờ", "họp chín giờ sáng") == 0.5


def test_wer_empty_reference():
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("", "xin chào") == 1.0


def test_extract_numbers():
    assert extract_numbers("Đơn 1.500.000 đồng, giao ngày 15/12") == ["1500000", "15", "12"]


def test_number_recall_matches_different_formats():
    assert number_recall(["1.500.000", "15"], "doanh thu 1,500,000, ngày 15") == 1.0


def test_number_recall_counts_repeats():
    assert number_recall(["3", "3"], "3 cửa hàng") == 0.5


def test_number_recall_empty_reference():
    assert number_recall([], "không có số") == 1.0

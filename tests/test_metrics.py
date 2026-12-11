import unicodedata

import pytest

from meety.bench.metrics import (
    canonical_number,
    extract_numbers,
    normalize,
    number_recall,
    word_error_rate,
)
from meety.spoken import read_integer, spoken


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


def test_normalize_drops_punctuation_and_reads_numbers():
    words = "doanh thu một triệu năm trăm nghìn đồng tăng một phẩy sáu phần trăm"
    assert normalize("Doanh thu 1.500.000 đồng, tăng 1,6%!") == words.split()


def test_normalize_same_for_digits_and_words():
    assert normalize("Tổng 120 kg, giá 335.000") == normalize(
        "tổng một trăm hai mươi ki lô gam giá ba trăm ba mươi lăm ngàn"
    )


def test_normalize_treats_composed_and_decomposed_accents_alike():
    decomposed = unicodedata.normalize("NFD", "Chốt đơn hàng")
    assert normalize(decomposed) == normalize("Chốt đơn hàng")


def test_wer_identical_is_zero():
    assert word_error_rate("chốt giá 150 nghìn", "Chốt giá 150 nghìn.") == 0.0


def test_wer_one_substitution():
    assert word_error_rate("chốt đơn hàng mới", "chốt đơn hàng cũ") == 0.25


def test_wer_counts_number_words():
    # "một trăm năm mươi" -> "một trăm sáu mươi": một từ sai trên bảy từ
    assert word_error_rate("chốt giá 150 nghìn", "chốt giá 160 nghìn") == 1 / 7


def test_wer_counts_insertions_and_deletions():
    assert word_error_rate("họp lúc chín giờ", "họp chín giờ sáng") == 0.5


def test_wer_empty_reference():
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("", "xin chào") == 1.0


def test_extract_numbers_keeps_dates_and_percents_whole():
    assert extract_numbers("Đơn 1.500.000 đồng, giảm 3%, giao ngày 15/12 lúc 21h") == [
        "1.500.000",
        "3%",
        "15/12",
        "21h",
    ]


def test_number_recall_matches_different_formats():
    assert number_recall(["1.500.000", "15"], "doanh thu 1,500,000, ngày 15") == 1.0


def test_number_recall_matches_spoken_numbers():
    reference = ["120", "20/01/2027", "3%"]
    hypothesis = (
        "một trăm hai mươi kg, hạn hai mươi tháng một năm hai nghìn không trăm hai mươi bảy, "
        "giảm ba phần trăm"
    )
    assert number_recall(reference, hypothesis) == 1.0


def test_number_recall_ignores_part_of_longer_number():
    assert number_recall(["20"], "hai mươi bảy cái") == 0.0


def test_number_recall_stops_at_punctuation():
    assert number_recall(["350.000"], "giá tầm 350 nghìn. Hai trang trí quán") == 1.0


def test_number_recall_price_per_unit():
    assert number_recall(["335.000"], "giá mới là 335.000 một kg") == 1.0


def test_reference_scores_full_against_itself():
    text = "Giá 335.000 một kg, đặt 40 kg trước 20/01 không? Thiếu 18,2 triệu, giảm 3%."
    assert number_recall(extract_numbers(text), text) == 1.0


def test_number_recall_counts_repeats():
    assert number_recall(["3", "3"], "3 cửa hàng") == 0.5


def test_number_recall_empty_reference():
    assert number_recall([], "không có số") == 1.0


@pytest.mark.parametrize(
    ("number", "words"),
    [
        (0, "không"),
        (15, "mười lăm"),
        (21, "hai mươi mốt"),
        (24, "hai mươi tư"),
        (105, "một trăm linh năm"),
        (1050, "một nghìn không trăm năm mươi"),
        (2027, "hai nghìn không trăm hai mươi bảy"),
        (40_200_000, "bốn mươi triệu hai trăm nghìn"),
    ],
)
def test_read_integer(number, words):
    assert read_integer(number) == words


def test_spoken_dates_hours_and_decimals():
    assert spoken("Hạn 20/01/2027, đóng 21h, còn 8,5 kg") == (
        "Hạn hai mươi tháng một năm hai nghìn không trăm hai mươi bảy, đóng hai mươi mốt giờ, "
        "còn tám phẩy năm ki lô gam"
    )


@pytest.mark.parametrize(
    ("reference", "hypothesis", "recall"),
    [
        # "năm", "tư", "một" là từ thường khi không đứng trong một con số
        (["2"], "thuê mặt bằng 2 năm", 1.0),
        (["2026"], "doanh thu năm 2026", 1.0),
        (["50 triệu"], "đầu tư 50 triệu", 1.0),
        (["15"], "hợp đồng 10 năm", 0.0),
        (["21"], "hai mươi một người", 1.0),
        (["20"], "hai mươi mốt", 0.0),
        (["2 triệu"], "hai triệu rưỡi", 0.0),
        (["2.000"], "hai nghìn ba trăm", 0.0),
        (["12"], "tháng mười hai", 1.0),
        (["2"], "tháng mười hai", 0.0),
        (["105"], "một trăm lẻ năm", 1.0),
        # hai số đứng cạnh nhau là hai số riêng
        (["20", "25"], "từ 20-25 kg", 1.0),
        (["3", "4"], "3 4 người", 1.0),
        (["2", "2"], "hoà 2-2", 1.0),
        # viết tắt
        (["59.000"], "giá 59k", 1.0),
        (["2 triệu"], "đặt 2tr", 1.0),
    ],
)
def test_number_recall_edge_cases(reference, hypothesis, recall):
    assert number_recall(reference, hypothesis) == recall


def test_spoken_abbreviations_and_glued_units():
    assert spoken("giá 59k, đặt 2tr, chờ 30p, hẹn 5h30p, dài 30cm") == (
        "giá năm mươi chín nghìn, đặt hai triệu, chờ ba mươi phút, hẹn năm giờ ba mươi, "
        "dài ba mươi cm"
    )


def test_spoken_long_numbers_and_leading_zero():
    assert spoken("0,125") == "không phẩy một trăm hai mươi lăm"
    assert spoken("1.000.000.000.000") == "một nghìn tỷ"
    assert spoken("gọi 0912345678") == "gọi không chín một hai ba bốn năm sáu bảy tám"
    assert read_integer(10**18) == "một tỷ tỷ"

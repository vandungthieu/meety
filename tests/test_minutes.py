import json
from datetime import date

import pytest

from meety.minutes import ActionItem, Minutes, Topic, render_text, write_minutes
from meety.minutes.eval import has, load_meetings, numbers_in, owner_ok, score_meeting, summarize
from meety.minutes.writer import Line

MEETINGS = {m.id: m for m in load_meetings()}


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("thiếu 18,2 triệu", 18_200_000),
        ("giá 59k", 59_000),
        ("đặt 40kg", 40),
        ("đóng cửa 22h", 22),
        ("sửa hết 3.500.000 đồng", 3_500_000),
    ],
)
def test_numbers_in(text, value):
    assert value in numbers_in(text)


def test_has_compares_numbers_by_value_and_words_by_text():
    assert has("Sửa máy, chi phí 3.500.000 đồng", "3,5 triệu")
    assert has("Cold brew lên 59k", "59.000")
    assert has("Bán thử 2 tuần", ["hai tuần", "2 tuần"])
    assert not has("Đặt 50 kg", "40 kg")


def test_owner_ok():
    assert owner_ok("Phương (quản lý Cầu Giấy)", "Phương")
    assert owner_ok("Không rõ", "Không rõ")
    assert owner_ok("Chưa có người nhận", "Không rõ")
    assert not owner_ok("Lan", "Không rõ")
    assert owner_ok("Mọi người", ["Mọi người", "tất cả"])


def good_m1() -> Minutes:
    return Minutes(
        decisions=[
            "Cầu Giấy đặt 40 kg cà phê hạt, giá 335.000 đồng/kg (không đặt 50 kg).",
            "Cold brew tăng từ 55.000 lên 59.000 đồng từ 01/01/2027.",
        ],
        topics=[Topic(title="Cà phê hạt", summary="Cầu Giấy còn 8,5 kg.")],
        action_items=[
            ActionItem(task="Gửi đơn đặt 40 kg cà phê hạt", owner="Phương", due="17/12/2026"),
            ActionItem(task="Cập nhật menu và máy tính tiền", owner="Lan"),
            ActionItem(task="Kiểm tra máy xay ở Cầu Giấy", owner="Không rõ"),
        ],
        to_verify=["Thuê part-time cho Hoàn Kiếm: tháng sau xem lại chi phí."],
    )


def test_score_perfect_minutes():
    s = score_meeting(MEETINGS["m1"], good_m1())
    assert s["decisions_found"] == 2
    assert s["trap_hits"] == []  # "không đặt 50 kg" nằm trong kết luận đúng nên không tính bẫy
    assert (s["actions_found"], s["owners_right"]) == (3, 3)
    assert s["numbers_kept"] == 4
    assert s["invented_numbers"] == []


def test_score_catches_traps_and_bad_numbers():
    bad = Minutes(
        decisions=["Đặt 50 kg cà phê hạt cho Cầu Giấy.", "Thuê thêm một bạn part-time cuối tuần."],
        action_items=[ActionItem(task="Kiểm tra máy xay", owner="Lan")],
        topics=[Topic(title="Giá", summary="Cold brew tăng lên 65.000.")],
    )
    s = score_meeting(MEETINGS["m1"], bad)
    assert s["decisions_found"] == 0
    assert len(s["trap_hits"]) == 2
    assert s["owners_right"] == 0
    assert 65000 in s["invented_numbers"]


def test_owner_right_if_any_matching_task_has_the_owner():
    m = Minutes(
        action_items=[
            ActionItem(task="Làm công thức trà vải", owner="Gia Hân"),
            ActionItem(task="Nhập vải và siro", owner="Nam"),
        ]
    )
    s = score_meeting(MEETINGS["m3"], m)
    assert (s["actions_found"], s["owners_right"]) == (2, 2)


def test_resolved_dates_and_spoken_numbers_are_not_invented():
    dated = Minutes(decisions=["Bán thử trà vải từ thứ Hai 14/12/2026."])
    assert score_meeting(MEETINGS["m3"], dated)["invented_numbers"] == []
    spoken = Minutes(topics=[Topic(title="Kho", summary="Cầu Giấy còn dùng được 3 ngày.")])
    assert score_meeting(MEETINGS["m1"], spoken)["invented_numbers"] == []  # "ba ngày"
    assert score_meeting(MEETINGS["m3"], spoken)["invented_numbers"] == [3.0]


def test_spurious_decisions_when_nothing_was_decided():
    s = score_meeting(MEETINGS["m5"], Minutes(decisions=["Làm hộp quà Tết giá 350.000."]))
    assert s["spurious_decisions"] == 1
    assert summarize([s])["spurious_decisions"] == 1


def test_wrong_number_leak():
    m = Minutes(topics=[Topic(title="Cầu Giấy", summary="Thiếu 20 triệu so với chỉ tiêu.")])
    assert score_meeting(MEETINGS["m2"], m)["wrong_numbers"] == ["20 triệu"]


def test_every_gold_number_appears_in_its_transcript():
    for m in MEETINGS.values():
        transcript = " ".join(line.text for line in m.lines)
        for n in m.numbers + m.wrong_numbers:
            assert has(transcript, n), (m.id, n)


class FakeLLM:
    name = "fake"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def complete(self, system, user, *, json_mode=False):
        self.prompts.append(user)
        return self.responses.pop(0)


def test_write_minutes_retries_bad_json():
    good = json.dumps({"decisions": ["Chốt A"], "topics": [], "action_items": [], "to_verify": []})
    llm = FakeLLM("not json", good)
    minutes = write_minutes(llm, date(2026, 12, 14), "Họp", [Line("Lan", "Chốt A nhé.")])
    assert minutes.decisions == ["Chốt A"]
    assert "sai khuôn" in llm.prompts[1]
    assert "14/12/2026 (thứ Hai)" in llm.prompts[0]


def test_render_text():
    text = render_text("Họp vận hành tuần", date(2026, 12, 14), good_m1())
    assert text.startswith("BIÊN BẢN: Họp vận hành tuần (14/12/2026)")
    assert "- Gửi đơn đặt 40 kg cà phê hạt — Phương, hạn 17/12/2026" in text
    assert "Cần kiểm lại:" in text

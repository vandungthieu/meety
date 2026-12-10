import json
import random

from meety.agent.eval import EVAL_DIR, score
from meety.agent.evalgen import casual, strip_accents


def test_strip_accents():
    assert strip_accents("Doanh thu Đống Đa tháng này") == "Doanh thu Dong Da thang nay"


def test_casual_keeps_meaning_words():
    rng = random.Random(0)
    outputs = {
        casual("Doanh thu tháng 11 của cửa hàng Láng Hạ là bao nhiêu?", rng) for _ in range(20)
    }
    assert "doanh thu thang 11 cua cua hang lang ha la bao nhieu" in outputs
    assert any("DT" in o and "bn" in o for o in outputs)


def test_heldout_set_is_large_and_balanced():
    data = json.loads((EVAL_DIR / "heldout.json").read_text(encoding="utf-8"))
    questions = data["questions"]
    assert len(questions) == 250
    assert len({q["question"] for q in questions}) == 250
    expects = [q.get("expect", "rows") for q in questions]
    assert expects.count("refuse") == 30
    assert expects.count("no_data") == 20


def test_score_counts_runs_and_stability():
    records = [
        {"id": "a", "category": "x", "correct": True, "seconds": 1, "error": None},
        {"id": "a", "category": "x", "correct": True, "seconds": 1, "error": None},
        {"id": "b", "category": "y", "correct": True, "seconds": 1, "error": None},
        {"id": "b", "category": "y", "correct": False, "seconds": 1, "error": "API: timeout"},
    ]
    s = score(records)
    assert s["questions"] == 2
    assert s["runs"] == 2
    assert s["accuracy"] == 0.75
    assert s["stable"] == 0.5
    assert s["always_wrong"] == []
    assert s["groups"] == {"x": 1.0, "y": 0.5}
    assert s["api_errors"] == 1

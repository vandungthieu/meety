import json
from pathlib import Path

import pytest

from meety.asr.base import Utterance
from meety.bench import cli
from meety.bench.dataset import (
    Hypothesis,
    Reference,
    Segment,
    load_hypotheses,
    load_meetings,
    save_hypothesis,
)
from meety.bench.score import aggregate, render_table, score_meeting, speaker_accuracy

REFERENCE = {
    "meeting_id": "m001",
    "duration_s": 60,
    "utterances": [
        {"speaker": "Lan", "start_s": 0, "end_s": 10, "text": "Doanh thu tuần này 1.500.000 đồng."},
        {"speaker": "Minh", "start_s": 10, "end_s": 20, "text": "Chốt giao hàng ngày 15."},
    ],
    "numbers": ["1.500.000", "15"],
    "action_items": ["Minh giao hàng ngày 15"],
}


def make_meeting(root: Path, data: dict = REFERENCE, audio: bool = True) -> Path:
    folder = root / data["meeting_id"]
    folder.mkdir(parents=True)
    (folder / "reference.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if audio:
        (folder / "audio.mp3").write_bytes(b"fake")
    return folder


def hyp(text: str, speakers: bool = False, elapsed: float | None = 30.0) -> Hypothesis:
    if speakers:
        utts = [
            Segment(speaker="lan", start_s=0, end_s=9, text=text),
            Segment(speaker="Lan", start_s=9, end_s=20, text=""),
        ]
    else:
        utts = [Segment(start_s=0, end_s=0, text=text)]
    return Hypothesis(system="fake", meeting_id="m001", utterances=utts, elapsed_s=elapsed)


def test_load_meetings_skips_examples_and_checks_id(tmp_path):
    make_meeting(tmp_path)
    make_meeting(tmp_path, {**REFERENCE, "meeting_id": "_example"}, audio=False)
    meetings = load_meetings(tmp_path)
    assert [m.id for m in meetings] == ["m001"]
    assert meetings[0].audio.name == "audio.mp3"

    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "reference.json").write_text(json.dumps(REFERENCE), encoding="utf-8")
    with pytest.raises(ValueError, match="khác tên thư mục"):
        load_meetings(tmp_path)


def test_hypothesis_round_trip(tmp_path):
    save_hypothesis(tmp_path, hyp("xin chào"))
    loaded = load_hypotheses(tmp_path)
    assert loaded["fake"]["m001"].text == "xin chào"


def test_score_perfect_transcript():
    ref = Reference.model_validate(REFERENCE)
    score = score_meeting(ref, hyp("doanh thu tuần này 1,500,000 đồng chốt giao hàng ngày 15"))
    assert score.wer == 0.0
    assert score.numbers_found == 2
    assert score.rtf == 0.5
    assert score.speaker_accuracy is None


def test_score_counts_wrong_number():
    ref = Reference.model_validate(REFERENCE)
    score = score_meeting(ref, hyp("doanh thu tuần này 1.600.000 đồng chốt giao hàng ngày 15"))
    assert score.word_errors == 1
    assert score.numbers_found == 1


def test_speaker_accuracy_by_time_overlap():
    ref = Reference.model_validate(REFERENCE)
    # Lượt 1 trùng nhiều nhất với "lan" (đúng), lượt 2 trùng với "Lan" (sai, phải là Minh).
    assert speaker_accuracy(ref.utterances, hyp("x", speakers=True).utterances) == 0.5


def test_aggregate_weights_by_words():
    ref = Reference.model_validate(REFERENCE)
    good = score_meeting(ref, hyp(ref.text))
    bad = score_meeting(ref, hyp(""))
    result = aggregate("fake", [good, bad])
    assert result.meetings == 2
    assert result.wer == pytest.approx(0.5)
    assert result.number_recall == pytest.approx(0.5)


def test_render_table_sorts_by_wer():
    ref = Reference.model_validate(REFERENCE)
    a = aggregate("a", [score_meeting(ref, hyp(""))])
    b = aggregate("b", [score_meeting(ref, hyp(ref.text))])
    table = render_table([a, b])
    assert table.index("| b |") < table.index("| a |")
    assert "| — |" in table


class FakeTranscriber:
    name = "fake"

    def __init__(self):
        self.calls = 0

    async def transcribe_file(self, path, language="vi", speakers=None):
        self.calls += 1
        return [Utterance(speaker=None, start_s=0, end_s=0, text="doanh thu 1.500.000 ngày 15")]


def test_cli_transcribe_then_score(tmp_path, monkeypatch, capsys):
    meetings, results = tmp_path / "meetings", tmp_path / "results"
    make_meeting(meetings)
    fake = FakeTranscriber()
    monkeypatch.setattr(cli, "build_transcriber", lambda system, model: fake)
    base = ["--meetings", str(meetings), "--results", str(results)]

    assert cli.main([*base, "transcribe", "--system", "faster-whisper"]) == 0
    assert cli.main([*base, "transcribe", "--system", "faster-whisper"]) == 0
    assert fake.calls == 1  # lần hai bỏ qua vì đã có kết quả

    out_file = tmp_path / "RESULTS.md"
    assert cli.main([*base, "score", "--write", str(out_file)]) == 0
    assert "| fake | 1 |" in out_file.read_text(encoding="utf-8")
    assert "100.0%" in capsys.readouterr().out  # đủ 2/2 con số


def test_cli_paid_system_needs_yes(tmp_path, monkeypatch, capsys):
    meetings = tmp_path / "meetings"
    make_meeting(meetings)
    fake = FakeTranscriber()
    monkeypatch.setattr(cli, "build_transcriber", lambda system, model: fake)
    args = ["--meetings", str(meetings), "--results", str(tmp_path / "r"), "transcribe"]
    assert cli.main([*args, "--system", "openai"]) == 2
    assert fake.calls == 0
    assert "--yes" in capsys.readouterr().out

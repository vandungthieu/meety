"""Tạo ghi âm giả cho bộ đo: đọc 6 cuộc họp viết tay (evals/minutes/meetings.json) bằng giọng máy.

Mỗi người một giọng cố định. Các câu được ghép nối, xen 0,4 giây im lặng, nên biết chính xác
lúc nào ai nói: reference.json có thời gian thật, chấm được cả việc gắn tên người nói.
Mỗi người còn một mẫu giọng ngắn (bench/voices/<tên>.wav) để bộ chép lời nhận ra ai đang nói.

Câu đưa cho giọng máy đã viết số thành chữ (meety.spoken), để nó không đọc sai ngày, giờ,
số tiền; đáp án vẫn giữ cách viết số như bản gốc.

Giọng máy sạch, không ồn, không ai nói chồng lên ai: WER trên bộ này sẽ thấp hơn họp thật.

    meety-synth            in số câu, số ký tự sẽ gửi đi rồi dừng
    meety-synth --yes      gọi API đọc thành giọng (câu đã đọc được lưu lại, chạy lại không tốn)
"""

import argparse
import contextlib
import hashlib
import json
import sys
import wave
from pathlib import Path

from openai import OpenAI

from meety.bench.dataset import Reference, Segment
from meety.bench.metrics import extract_numbers
from meety.spoken import spoken

MEETINGS = Path("evals/minutes/meetings.json")
BENCH = Path("bench/meetings")
VOICES_DIR = Path("bench/voices")
CACHE = Path("data/tts_cache")

MODEL = "gpt-4o-mini-tts"
SAMPLE_RATE = 24_000  # định dạng "pcm" của API: 24 kHz, 16 bit, một kênh
GAP_S = 0.4
INSTRUCTIONS = (
    "Đọc bằng tiếng Việt, giọng Hà Nội, tự nhiên như đang nói trong một cuộc họp công việc, "
    "tốc độ bình thường."
)
# Giọng cố định cho từng người (nhân vật giả của chuỗi Cà Phê Mây).
VOICES = {
    "Lan": "coral",
    "Phương": "nova",
    "Gia Hân": "shimmer",
    "Thu Hà": "marin",
    "Minh": "onyx",
    "Nam": "ash",
    "Trường": "echo",
    "Bảo": "cedar",
}
INTRO = "Chào mọi người, mình là {name}. Hôm nay mình sẽ cập nhật nhanh tình hình bên mình."


class Speaker:
    """Đọc câu thành âm thanh PCM, lưu lại theo (model, giọng, câu) để chạy lại không tốn tiền."""

    def __init__(self, client: OpenAI | None, cache: Path = CACHE) -> None:
        self.client = client
        self.cache = cache
        self.calls = 0
        self.chars = 0

    def say(self, voice: str, text: str) -> bytes:
        key = hashlib.sha1(f"{MODEL}|{voice}|{INSTRUCTIONS}|{text}".encode()).hexdigest()
        path = self.cache / f"{key}.pcm"
        if path.exists():
            return path.read_bytes()
        if self.client is None:
            raise RuntimeError("Chưa có câu này trong bộ nhớ đệm mà không được gọi API.")
        response = self.client.audio.speech.create(
            model=MODEL,
            voice=voice,
            input=text,
            instructions=INSTRUCTIONS,
            response_format="pcm",
        )
        audio = response.content
        self.calls += 1
        self.chars += len(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
        return audio


def duration(pcm: bytes) -> float:
    return len(pcm) / 2 / SAMPLE_RATE


def write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm)


def build_meeting(meeting: dict, speaker: Speaker) -> tuple[bytes, Reference]:
    """Ghép các câu thành một ghi âm và dựng đáp án với thời gian chính xác."""
    silence = b"\x00\x00" * int(GAP_S * SAMPLE_RATE)
    audio, utterances, clock = bytearray(), [], 0.0
    for name, text in meeting["lines"]:
        pcm = speaker.say(VOICES[name], spoken(text))
        length = duration(pcm)
        utterances.append(
            Segment(
                speaker=name, start_s=round(clock, 2), end_s=round(clock + length, 2), text=text
            )
        )
        audio += pcm + silence
        clock += length + GAP_S
    full_text = " ".join(u.text for u in utterances)
    reference = Reference(
        meeting_id=meeting["id"],
        duration_s=round(duration(bytes(audio)), 2),
        utterances=utterances,
        numbers=extract_numbers(full_text),
        decisions=[d["note"] for d in meeting["decisions"]],
        action_items=[f"{a['owner']}: {a['note']}" for a in meeting["action_items"]],
    )
    return bytes(audio), reference


def plan(meetings: list[dict]) -> tuple[int, int]:
    """Số câu và số ký tự sẽ gửi đi nếu chưa có gì trong bộ nhớ đệm."""
    texts = [spoken(text) for m in meetings for _, text in m["lines"]]
    names = sorted({name for m in meetings for name, _ in m["lines"]})
    texts += [INTRO.format(name=n) for n in names]
    return len(texts), sum(len(t) for t in texts)


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-synth", description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="đồng ý gọi API đọc thành giọng")
    args = parser.parse_args(argv)

    meetings = json.loads(MEETINGS.read_text(encoding="utf-8"))["meetings"]
    lines, chars = plan(meetings)
    print(f"{len(meetings)} cuộc họp, {lines} câu, {chars} ký tự (model {MODEL}).")
    if not args.yes:
        print("Câu đã đọc lần trước không tính lại. Chạy với --yes để bắt đầu.")
        return 2

    from meety.config import get_settings

    key = get_settings().openai_api_key
    speaker = Speaker(OpenAI(api_key=key.get_secret_value() if key else None, max_retries=6))

    names = sorted({name for m in meetings for name, _ in m["lines"]})
    for name in names:
        pcm = speaker.say(VOICES[name], INTRO.format(name=name))
        write_wav(VOICES_DIR / f"{name}.wav", pcm)
        print(f"  giọng {name} ({VOICES[name]}): mẫu {duration(pcm):.1f} giây")

    for meeting in meetings:
        audio, reference = build_meeting(meeting, speaker)
        folder = BENCH / meeting["id"]
        write_wav(folder / "audio.wav", audio)
        (folder / "reference.json").write_text(
            reference.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"  {meeting['id']}: {reference.duration_s:.0f} giây, {len(reference.utterances)} lượt"
        )
    print(f"Đã gọi API {speaker.calls} lần, {speaker.chars} ký tự.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

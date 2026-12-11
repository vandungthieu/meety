"""Luồng xử lý một cuộc họp: ghi âm → chép lời (tách người nói) → sửa tên riêng → biên bản →
lưu vào trí nhớ.

    meety-process cuoc_hop.wav --title "Họp vận hành tuần" --date 2026-12-14 \\
        --speakers Lan Minh Nam Phương --yes

Mẫu giọng của từng người nằm trong MEETY_VOICES_DIR (mặc định data/voices/<tên>.wav,
2–10 giây). Có mẫu giọng thì lượt nói được gắn đúng tên, biên bản biết ai nhận việc gì.
"""

import argparse
import asyncio
import contextlib
import re
import sys
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from meety.agent.llm import LLM
from meety.asr import base as asr
from meety.asr.openai_asr import MAX_KNOWN_SPEAKERS
from meety.glossary import Term, fix_terms
from meety.memory.store import MemoryStore, Utterance
from meety.minutes.writer import Line, Minutes, render_text, write_minutes

UNKNOWN_SPEAKER = "Không rõ"
STEPS = ("transcribing", "writing", "indexing")


@dataclass(frozen=True)
class ProcessedMeeting:
    meeting_id: str
    title: str
    held_on: date
    utterances: list[Utterance]
    minutes: Minutes

    def text(self) -> str:
        return render_text(self.title, self.held_on, self.minutes)


# gọi khi xong một cuộc họp (đã lưu biên bản), ví dụ để gửi biên bản đi
OnDone = Callable[[ProcessedMeeting], Awaitable[None]]


def new_meeting_id(held_on: date) -> str:
    return f"{held_on:%Y%m%d}-{uuid.uuid4().hex[:6]}"


def merge_turns(segments: list[asr.Utterance], max_gap_s: float = 1.0) -> list[Utterance]:
    """Gộp các đoạn liền nhau của cùng một người thành một lượt nói.

    Bộ chép lời cắt theo khoảng lặng, nên một câu dài hay bị chia làm nhiều đoạn; gộp lại để
    biên bản và trí nhớ đọc theo lượt nói như người thật.
    """
    turns: list[Utterance] = []
    for seg in segments:
        speaker = seg.speaker or UNKNOWN_SPEAKER
        text = seg.text.strip()
        if not text:
            continue
        last = turns[-1] if turns else None
        if last and last.speaker == speaker and seg.start_s - last.end_s <= max_gap_s:
            turns[-1] = Utterance(speaker, last.start_s, seg.end_s, f"{last.text} {text}")
        else:
            turns.append(Utterance(speaker, round(seg.start_s, 2), round(seg.end_s, 2), text))
    return turns


def clean_turns(turns: list[Utterance], terms: list[Term] | None) -> list[Utterance]:
    """Sửa tên riêng chép sai dấu trong từng lượt nói."""
    if not terms:
        return turns
    return [Utterance(u.speaker, u.start_s, u.end_s, fix_terms(u.text, terms)) for u in turns]


def voice_samples(voices_dir: Path, names: list[str] | None = None) -> dict[str, Path]:
    """Mẫu giọng cho các người dự họp. Không nêu tên thì lấy hết, nếu không quá 4 người."""
    files = sorted(voices_dir.glob("*.wav")) if voices_dir.exists() else []
    # cùng một tên có thể tới ở dạng Unicode dựng sẵn hoặc tổ hợp (NFC / NFD)
    available = {unicodedata.normalize("NFC", p.stem): p for p in files}
    names = [unicodedata.normalize("NFC", n) for n in names or []]
    if names:
        missing = [n for n in names if n not in available]
        if missing:
            raise ValueError(f"Chưa có mẫu giọng của: {', '.join(missing)} (trong {voices_dir}).")
        chosen = {n: available[n] for n in names}
    else:
        chosen = available if len(available) <= MAX_KNOWN_SPEAKERS else {}
    if len(chosen) > MAX_KNOWN_SPEAKERS:
        raise ValueError(f"Chỉ nhận diện được tối đa {MAX_KNOWN_SPEAKERS} người mỗi cuộc họp.")
    return chosen


async def process_recording(
    audio: Path,
    *,
    title: str,
    held_on: date,
    transcriber: asr.Transcriber,
    llm: LLM,
    store: MemoryStore,
    speakers: Mapping[str, Path] | None = None,
    terms: list[Term] | None = None,
    meeting_id: str | None = None,
    on_step: Callable[[str], None] | None = None,
    on_done: OnDone | None = None,
) -> ProcessedMeeting:
    meeting_id = meeting_id or new_meeting_id(held_on)
    step = on_step or (lambda _: None)

    step("transcribing")
    segments = await transcriber.transcribe_file(audio, "vi", speakers)
    utterances = clean_turns(merge_turns(segments), terms)
    if not utterances:
        raise ValueError("Không chép được lời nào từ ghi âm.")
    return await finish_meeting(
        meeting_id,
        title,
        held_on,
        utterances,
        llm,
        store,
        audio_path=str(audio),
        on_step=step,
        on_done=on_done,
    )


async def finish_meeting(
    meeting_id: str,
    title: str,
    held_on: date,
    utterances: list[Utterance],
    llm: LLM,
    store: MemoryStore,
    audio_path: str | None = None,
    on_step: Callable[[str], None] | None = None,
    on_done: OnDone | None = None,
) -> ProcessedMeeting:
    """Phần sau khi đã có bản chép lời: viết biên bản, lưu vào trí nhớ, rồi gọi `on_done`
    (ví dụ gửi biên bản qua Telegram: `meety.telegram.minutes_notifier()`)."""
    step = on_step or (lambda _: None)
    step("writing")
    lines = [Line(u.speaker, u.text) for u in utterances]
    minutes = await asyncio.to_thread(write_minutes, llm, held_on, title, lines)

    step("indexing")
    await asyncio.to_thread(store.setup)
    await asyncio.to_thread(store.add_meeting, meeting_id, title, held_on, utterances)
    await asyncio.to_thread(store.save_minutes, meeting_id, minutes.model_dump(), audio_path)
    result = ProcessedMeeting(meeting_id, title, held_on, utterances, minutes)
    if on_done is not None:
        await on_done(result)
    return result


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-process", description="Xử lý một ghi âm cuộc họp")
    parser.add_argument("audio", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="YYYY-MM-DD")
    parser.add_argument("--speakers", nargs="*", help="tên người dự họp (có mẫu giọng)")
    parser.add_argument("--id", help="mã cuộc họp; mặc định ngày + chuỗi ngẫu nhiên")
    parser.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
    args = parser.parse_args(argv)
    if not args.yes:
        print("Lệnh này gọi API chép lời, mô hình và embedding. Chạy lại với --yes.")
        return 2

    from meety.agent.llm import OpenAIChat
    from meety.asr.openai_asr import OpenAITranscriber
    from meety.config import get_settings
    from meety.glossary import load_terms
    from meety.memory.store import OpenAIEmbedder
    from meety.telegram import minutes_notifier

    settings = get_settings()
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
    llm = OpenAIChat(settings.llm_model, api_key=key)
    store = MemoryStore(settings.database_url, OpenAIEmbedder(api_key=key))
    result = asyncio.run(
        process_recording(
            args.audio,
            title=args.title,
            held_on=args.date,
            transcriber=OpenAITranscriber(api_key=key),
            llm=llm,
            store=store,
            speakers=voice_samples(settings.voices_dir, args.speakers),
            terms=load_terms(settings.database_url),
            meeting_id=args.id,
            on_step=lambda s: print(f"  ... {s}"),
            on_done=minutes_notifier(settings),
        )
    )
    print(f"\nĐã lưu cuộc họp {result.meeting_id}, {len(result.utterances)} lượt nói.\n")
    print(result.text())
    return 0


_SAFE = re.compile(r"[^\w.-]+")


def safe_name(name: str) -> str:
    """Tên file an toàn từ tên do người dùng gửi lên."""
    return _SAFE.sub("_", Path(name).name)[:80] or "audio"


if __name__ == "__main__":
    raise SystemExit(main())

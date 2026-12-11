"""Lệnh `meety-bench`: chép lời bộ cuộc họp bằng một hệ thống, rồi chấm điểm.

meety-bench transcribe --system faster-whisper
meety-bench transcribe --system openai --yes          (tách người nói, dùng mẫu giọng)
meety-bench transcribe --system openai --model gpt-transcribe --yes
meety-bench score --write bench/RESULTS.md
"""

import argparse
import asyncio
import contextlib
import sys
import time
from pathlib import Path

from meety.asr.base import Transcriber
from meety.bench.dataset import (
    Hypothesis,
    Meeting,
    Segment,
    load_hypotheses,
    load_meetings,
    result_path,
    save_hypothesis,
)
from meety.bench.score import aggregate, render_table, score_meeting

DEFAULT_MEETINGS = Path("bench/meetings")
DEFAULT_RESULTS = Path("bench/results")
DEFAULT_VOICES = Path("bench/voices")
PAID_SYSTEMS = {"openai"}


def build_transcriber(system: str, model: str | None) -> Transcriber:
    if system == "openai":
        from meety.asr.openai_asr import OpenAITranscriber
        from meety.config import get_settings

        key = get_settings().openai_api_key
        return OpenAITranscriber(
            model=model or "gpt-4o-transcribe-diarize",
            api_key=key.get_secret_value() if key else None,
        )
    if system == "faster-whisper":
        from meety.asr.faster_whisper_asr import FasterWhisperTranscriber

        return FasterWhisperTranscriber(model=model or "large-v3")
    raise ValueError(f"Hệ thống không hỗ trợ: {system}")


def voice_samples(meeting: Meeting, voices: Path) -> dict[str, Path]:
    """Mẫu giọng của những người có mặt trong cuộc họp (tên lấy từ đáp án)."""
    names = dict.fromkeys(u.speaker for u in meeting.reference.utterances if u.speaker)
    return {n: voices / f"{n}.wav" for n in names if (voices / f"{n}.wav").exists()}


async def _transcribe_all(
    transcriber: Transcriber, meetings: list[Meeting], results: Path, voices: Path
) -> None:
    for meeting in meetings:
        start = time.perf_counter()
        utterances = await transcriber.transcribe_file(
            meeting.audio, meeting.reference.language, voice_samples(meeting, voices)
        )
        elapsed = time.perf_counter() - start
        hypothesis = Hypothesis(
            system=transcriber.name,
            meeting_id=meeting.id,
            utterances=[
                Segment(speaker=u.speaker, start_s=u.start_s, end_s=u.end_s, text=u.text)
                for u in utterances
            ],
            elapsed_s=round(elapsed, 2),
        )
        save_hypothesis(results, hypothesis)
        print(f"  {meeting.id}: xong sau {elapsed:.1f} giây")


def cmd_transcribe(args: argparse.Namespace) -> int:
    meetings = load_meetings(args.meetings)
    if args.only:
        meetings = [m for m in meetings if m.id in set(args.only)]
    for m in meetings:
        if m.audio is None:
            print(f"Bỏ qua {m.id}: không có file audio.* trong {m.dir}")
    meetings = [m for m in meetings if m.audio is not None]
    if not meetings:
        print("Không có cuộc họp nào có ghi âm.")
        return 1

    transcriber = build_transcriber(args.system, args.model)
    pending = [
        m
        for m in meetings
        if args.force or not result_path(args.results, transcriber.name, m.id).exists()
    ]
    minutes = sum(m.reference.duration_s for m in pending) / 60
    print(f"{transcriber.name}: {len(pending)} cuộc họp cần chép, {minutes:.1f} phút âm thanh.")
    if not pending:
        return 0
    if args.system in PAID_SYSTEMS and not args.yes:
        print("Hệ thống này tính tiền theo phút âm thanh. Chạy lại với --yes để bắt đầu.")
        return 2
    asyncio.run(_transcribe_all(transcriber, pending, args.results, args.voices))
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    meetings = {m.id: m for m in load_meetings(args.meetings)}
    hypotheses = load_hypotheses(args.results)
    rows = []
    for system, by_meeting in hypotheses.items():
        scores = [
            score_meeting(meetings[mid].reference, hyp)
            for mid, hyp in sorted(by_meeting.items())
            if mid in meetings
        ]
        if not scores:
            continue
        rows.append(aggregate(system, scores))
        if args.detail:
            print(f"{system}:")
            for s in scores:
                numbers = f"{s.numbers_found:g}/{s.numbers}"
                print(f"  {s.meeting_id}: WER {s.wer * 100:.1f}%, số liệu {numbers}")
    if not rows:
        print("Chưa có kết quả chép lời nào khớp với bộ cuộc họp.")
        return 1
    table = render_table(rows)
    print(table)
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(f"# Kết quả bộ đo Meety\n\n{table}\n", encoding="utf-8")
        print(f"Đã ghi {args.write}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="meety-bench", description="Bộ đo chép lời của Meety")
    parser.add_argument("--meetings", type=Path, default=DEFAULT_MEETINGS)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    sub = parser.add_subparsers(dest="command", required=True)

    t = sub.add_parser("transcribe", help="chép lời các cuộc họp chưa có kết quả")
    t.add_argument("--system", required=True, choices=["openai", "faster-whisper"])
    t.add_argument("--model", help="tên model; mặc định gpt-4o-transcribe-diarize / large-v3")
    t.add_argument("--voices", type=Path, default=DEFAULT_VOICES, help="thư mục mẫu giọng")
    t.add_argument("--only", nargs="+", metavar="MÃ", help="chỉ chép các cuộc họp này")
    t.add_argument("--force", action="store_true", help="chép lại cả cuộc họp đã có kết quả")
    t.add_argument("--yes", action="store_true", help="đồng ý chạy hệ thống tính tiền")
    t.set_defaults(func=cmd_transcribe)

    s = sub.add_parser("score", help="chấm mọi kết quả đã lưu")
    s.add_argument("--detail", action="store_true", help="in điểm từng cuộc họp")
    s.add_argument("--write", type=Path, help="ghi bảng kết quả ra file Markdown")
    s.set_defaults(func=cmd_score)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Console Windows mặc định không in được tiếng Việt.
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

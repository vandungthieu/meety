"""Chấm cả luồng từ ghi âm: chép lời (tách người nói) → biên bản → trí nhớ → hỏi đáp.

Dùng 6 cuộc họp giả đã đọc thành giọng (meety-synth) và bản chép lời đã lưu của bộ đo
(meety-bench transcribe), rồi chấm bằng đúng đáp án của bộ biên bản và bộ trí nhớ.
So với điểm khi chạy trên văn bản viết tay là biết lỗi chép lời làm hỏng bao nhiêu.

Tên riêng được sửa theo danh sách cửa hàng và món (meety.glossary) như khi chạy thật.

Trích dẫn được chấm theo thời gian: đoạn được dẫn phải gối lên khoảng giây của các câu
chứa câu trả lời (lấy từ reference.json), vì số thứ tự lượt nói sau chép lời đã khác.

    meety-e2e run --yes      viết biên bản, nạp trí nhớ (thay bản văn bản m1–m6), hỏi 24 câu
    meety-e2e rescore        chấm lại biên bản đã lưu khi đổi bộ chấm (không gọi API)
"""

import argparse
import asyncio
import contextlib
import json
import sys
from pathlib import Path

from meety.bench.dataset import Hypothesis, Reference, load_meetings
from meety.glossary import load_terms
from meety.memory.eval import load_questions
from meety.memory.store import Hit
from meety.minutes.eval import load_meetings as load_gold
from meety.minutes.eval import matches, score_meeting, summarize, summary_line
from meety.minutes.writer import Minutes
from meety.pipeline import clean_turns, finish_meeting, merge_turns

BENCH = Path("bench/meetings")
RESULTS = Path("bench/results")
SYSTEM = "openai-gpt-4o-transcribe-diarize"
OUT = Path("evals/e2e/results")


def gold_window(reference: Reference, lines: list[int]) -> tuple[float, float]:
    first, last = lines
    return reference.utterances[first].start_s, reference.utterances[last].end_s


def cites_gold(hit: Hit, gold: list[dict], references: dict[str, Reference]) -> bool:
    for g in gold:
        if hit.meeting_id != g["meeting"]:
            continue
        start, end = gold_window(references[g["meeting"]], g["lines"])
        if hit.start_s < end and hit.end_s > start:
            return True
    return False


def summarize_answers(records: list[dict]) -> dict:
    found = [r for r in records if r["expect"] == "found"]
    missing = [r for r in records if r["expect"] == "not_found"]
    return {
        "answers": sum(r["answer_ok"] for r in found) / len(found) if found else 1.0,
        "citations": sum(bool(r["citation_ok"]) for r in found) / len(found) if found else 1.0,
        "not_found": sum(r["answer_ok"] for r in missing) / len(missing) if missing else 1.0,
    }


async def run(args: argparse.Namespace) -> int:
    from meety.agent.llm import OpenAIChat
    from meety.config import get_settings
    from meety.memory.agent import MemoryAgent
    from meety.memory.store import MemoryStore, OpenAIEmbedder

    settings = get_settings()
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
    model = args.model or settings.llm_model
    llm = OpenAIChat(model, api_key=key)
    embedder = OpenAIEmbedder(api_key=key)
    store = MemoryStore(settings.database_url, embedder)

    terms = load_terms(settings.database_url)
    bench = {m.id: m for m in load_meetings(BENCH)}
    gold = load_gold()
    minutes_scores, references = [], {}
    for g in gold:
        meeting = bench.get(g.id)
        hyp_file = RESULTS / args.system / f"{g.id}.json"
        if meeting is None or not hyp_file.exists():
            print(f"Thiếu ghi âm hoặc bản chép lời của {g.id}: chạy meety-synth và meety-bench.")
            return 1
        references[g.id] = meeting.reference
        hyp = Hypothesis.model_validate_json(hyp_file.read_text(encoding="utf-8"))
        # Segment có cùng trường với asr.Utterance
        turns = clean_turns(merge_turns(hyp.utterances), terms)
        done = await finish_meeting(
            g.id, g.title, g.date, turns, llm, store, audio_path=str(meeting.audio)
        )
        score = score_meeting(g, done.minutes)
        minutes_scores.append(score | {"minutes": done.minutes.model_dump()})
        print(f"  {g.id}: {len(turns)} lượt nói, biên bản xong")

    today, questions = load_questions()
    agent = MemoryAgent(llm, store)
    records = []
    for q in questions:
        a = await asyncio.to_thread(agent.ask, q.question, today)
        if q.expect == "not_found":
            verdict = {"answer_ok": not a.found, "citation_ok": None}
        else:
            verdict = {
                "answer_ok": a.found and matches(a.answer, q.keys),
                "citation_ok": any(cites_gold(c, q.gold, references) for c in a.citations),
            }
        records.append({
            "id": q.id, "expect": q.expect, "question": q.question, "found": a.found,
            "answer": a.answer,
            "citations": [[c.meeting_id, round(c.start_s, 1), round(c.end_s, 1)]
                          for c in a.citations],
            **verdict,
        })  # fmt: skip
        if not verdict["answer_ok"] or verdict["citation_ok"] is False:
            print(f"  {q.id} SAI: {a.text()}")

    minutes_summary = summarize(minutes_scores)
    answers_summary = summarize_answers(records)
    print("Biên bản:", summary_line(minutes_summary))
    print(
        f"Trí nhớ: trả lời {answers_summary['answers'] * 100:.0f}%, "
        f"trích dẫn {answers_summary['citations'] * 100:.0f}%, "
        f"nói không có {answers_summary['not_found'] * 100:.0f}%"
    )
    u = llm.usage
    print(
        f"Token: {u.calls} lần gọi mô hình, đầu vào {u.input:,} (cache {u.cached:,}), "
        f"đầu ra {u.output:,}; embedding {embedder.tokens:,}"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{model}.json"
    payload = {
        "model": model,
        "transcriber": args.system,
        "minutes": {"summary": minutes_summary, "meetings": minutes_scores},
        "memory": {"summary": answers_summary, "records": records},
        "usage": u.as_dict() | {"embedding": embedder.tokens},
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Đã ghi {out}")
    return 0


def rescore(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    gold = {g.id: g for g in load_gold()}
    scores = []
    for old in data["minutes"]["meetings"]:
        minutes = Minutes.model_validate(old["minutes"])
        scores.append(score_meeting(gold[old["id"]], minutes) | {"minutes": old["minutes"]})
    data["minutes"] = {"summary": summarize(scores), "meetings": scores}

    # câu trả lời trí nhớ: chấm lại câu chữ và trích dẫn đã lưu
    references = {m.id: m.reference for m in load_meetings(BENCH)}
    questions = {q.id: q for q in load_questions()[1]}
    for r in data["memory"]["records"]:
        q = questions[r["id"]]
        if q.expect == "not_found":
            r["answer_ok"] = not r["found"]
            continue
        r["answer_ok"] = r["found"] and matches(r["answer"], q.keys)
        r["citation_ok"] = any(
            cites_gold(Hit(mid, "", None, 0, 0, start, end, "", 0.0), q.gold, references)
            for mid, start, end in r["citations"]
        )
    data["memory"]["summary"] = summarize_answers(data["memory"]["records"])

    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    m = data["memory"]["summary"]
    print(f"{path.name}: {summary_line(data['minutes']['summary'])}")
    print(
        f"  trí nhớ: trả lời {m['answers'] * 100:.0f}%, trích dẫn {m['citations'] * 100:.0f}%, "
        f"nói không có {m['not_found'] * 100:.0f}%"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-e2e", description="Chấm cả luồng từ ghi âm")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--model", help="mặc định MEETY_LLM_MODEL")
    r.add_argument("--system", default=SYSTEM, help="bản chép lời đã lưu trong bench/results")
    r.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
    sub.add_parser("rescore")
    args = parser.parse_args(argv)
    if args.command == "rescore":
        return max((rescore(p) for p in sorted(OUT.glob("*.json"))), default=0)
    if not args.yes:
        print("Lệnh này gọi mô hình (6 biên bản, 24 câu hỏi) và embedding. Chạy lại với --yes.")
        return 2
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())

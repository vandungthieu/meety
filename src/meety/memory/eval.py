"""Chấm trí nhớ giữa các cuộc họp trên 6 cuộc họp giả (evals/minutes/meetings.json).

- Tìm đúng (recall@k): một đoạn tìm được gối lên khoảng lượt nói chứa câu trả lời.
  So ba cách tìm: vector, từ khoá, kết hợp. Chỉ cần embedding câu hỏi, rất rẻ.
- Trả lời đúng: agent nói là có, và câu trả lời có đủ từ khoá.
- Trích dẫn đúng: ít nhất một trích dẫn trỏ vào đúng cuộc họp và khoảng lượt nói.
- Nói "không có" đúng: với câu không có trong các cuộc họp.

Thời gian từng lượt nói được dựng từ độ dài câu (khoảng 14 ký tự mỗi giây), vì cuộc họp giả
không có ghi âm.

    meety-memory-eval index --yes        nạp 6 cuộc họp vào kho (embedding)
    meety-memory-eval retrieval --yes    so ba cách tìm, k = 3 và 6
    meety-memory-eval run --yes          hỏi agent mọi câu và chấm
"""

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from meety.memory.store import Embedder, Hit, MemoryStore, Utterance
from meety.minutes.eval import load_meetings, matches

EVAL_DIR = Path("evals/memory")
MEETINGS = Path("evals/minutes/meetings.json")
CHARS_PER_SECOND = 14


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    gold: list[dict] = field(default_factory=list)
    keys: list = field(default_factory=list)
    all_gold: bool = False
    expect: str = "found"


def load_questions(path: Path = EVAL_DIR / "questions.json") -> tuple[date, list[Question]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return date.fromisoformat(data["today"]), [Question(**q) for q in data["questions"]]


def timed(lines) -> list[Utterance]:
    """Gán thời gian cho lượt nói của cuộc họp giả theo độ dài câu."""
    out, clock = [], 0.0
    for line in lines:
        duration = max(3.0, len(line.text) / CHARS_PER_SECOND)
        out.append(Utterance(line.speaker, round(clock, 1), round(clock + duration, 1), line.text))
        clock += duration + 0.5
    return out


def index_meetings(store: MemoryStore, path: Path = MEETINGS) -> int:
    store.setup()
    return sum(
        store.add_meeting(m.id, m.title, m.date, timed(m.lines)) for m in load_meetings(path)
    )


def _covers(hit: Hit, gold: dict) -> bool:
    first, last = gold["lines"]
    return hit.meeting_id == gold["meeting"] and hit.first_idx <= last and hit.last_idx >= first


def retrieved(q: Question, hits: list[Hit]) -> bool:
    found = [any(_covers(h, g) for h in hits) for g in q.gold]
    return all(found) if q.all_gold else any(found)


def judge(q: Question, found: bool, answer: str, citations: list[Hit]) -> dict:
    if q.expect == "not_found":
        return {"answer_ok": not found, "citation_ok": None}
    return {
        "answer_ok": found and matches(answer, q.keys),
        "citation_ok": any(_covers(c, g) for c in citations for g in q.gold),
    }


def cmd_retrieval(store: MemoryStore, embedder: Embedder, questions: list[Question]) -> dict:
    answerable = [q for q in questions if q.expect == "found"]
    vectors = embedder.embed([q.question for q in answerable])
    table: dict[str, dict[int, float]] = {}
    for mode in ("vector", "text", "hybrid"):
        table[mode] = {}
        for k in (3, 6):
            hits = [
                store.search(q.question, k, mode, query_vector=v)
                for q, v in zip(answerable, vectors, strict=True)
            ]
            table[mode][k] = sum(
                retrieved(q, h) for q, h in zip(answerable, hits, strict=True)
            ) / len(answerable)
        r3, r6 = table[mode][3] * 100, table[mode][6] * 100
        print(f"  {mode:7s} recall@3 {r3:5.1f}%   recall@6 {r6:5.1f}%")
    return table


def summarize(records: list[dict]) -> dict:
    found_q = [r for r in records if r["expect"] == "found"]
    nf_q = [r for r in records if r["expect"] == "not_found"]
    ratio = lambda rows, key: sum(bool(r[key]) for r in rows) / len(rows) if rows else 1.0  # noqa: E731
    return {
        "retrieved": ratio(found_q, "retrieved"),
        "answer": ratio(found_q, "answer_ok"),
        "citation": ratio(found_q, "citation_ok"),
        "not_found": ratio(nf_q, "answer_ok"),
    }


def summary_line(s: dict) -> str:
    return (
        f"tìm đúng {s['retrieved'] * 100:.0f}%, trả lời đúng {s['answer'] * 100:.0f}%, "
        f"trích dẫn đúng {s['citation'] * 100:.0f}%, "
        f"nói 'không có' đúng {s['not_found'] * 100:.0f}%"
    )


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-memory-eval", description="Chấm trí nhớ cuộc họp")
    parser.add_argument("--eval-dir", type=Path, default=EVAL_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("index", "retrieval", "run"):
        p = sub.add_parser(name)
        p.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
        if name == "run":
            p.add_argument("--model", help="mặc định MEETY_LLM_MODEL")
            p.add_argument("--label")
            p.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args(argv)
    if not args.yes:
        print("Lệnh này gọi API (embedding / mô hình). Chạy lại với --yes.")
        return 2

    from meety.config import get_settings
    from meety.memory.store import OpenAIEmbedder

    settings = get_settings()
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
    embedder = OpenAIEmbedder(api_key=key)
    store = MemoryStore(settings.database_url, embedder)
    today, questions = load_questions(args.eval_dir / "questions.json")

    if args.command == "index":
        print(f"Đã nạp {index_meetings(store)} đoạn từ 6 cuộc họp.")
    elif args.command == "retrieval":
        table = cmd_retrieval(store, embedder, questions)
        (args.eval_dir / "retrieval.json").write_text(
            json.dumps(table, indent=2) + "\n", encoding="utf-8"
        )
    else:
        from meety.agent.llm import OpenAIChat
        from meety.memory.agent import MemoryAgent

        model = args.model or settings.llm_model
        llm = OpenAIChat(model, api_key=key)
        agent = MemoryAgent(llm, store)
        records = []
        for run in range(1, args.repeat + 1):
            for q in questions:
                a = agent.ask(q.question, today=today)
                verdict = judge(q, a.found, a.answer, a.citations)
                records.append({
                    "id": q.id, "run": run, "expect": q.expect, "question": q.question,
                    "found": a.found, "answer": a.answer,
                    "citations": [
                        [c.meeting_id, c.first_idx, c.last_idx, c.start_s] for c in a.citations
                    ],
                    "query": a.query, "date_from": str(a.date_from) if a.date_from else None,
                    "date_to": str(a.date_to) if a.date_to else None,
                    "retrieved": retrieved(q, a.hits) if q.expect == "found" else None,
                    **verdict,
                })  # fmt: skip
                if not verdict["answer_ok"] or verdict["citation_ok"] is False:
                    print(f"  {q.id}#{run} SAI: {a.text()}")
        s = summarize(records)
        print("Tổng:", summary_line(s))
        u = llm.usage
        print(
            f"Token: {u.calls} lần gọi mô hình, đầu vào {u.input:,} (cache {u.cached:,}), "
            f"đầu ra {u.output:,}; embedding {embedder.tokens:,}"
        )
        name = f"{model}@{args.label}" if args.label else model
        out = args.eval_dir / "results" / f"{name}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {"model": model, "label": args.label, "summary": s, "records": records}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Đã ghi {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

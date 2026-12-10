"""Chấm agent Text-to-SQL trên bộ câu hỏi có đáp án.

Một câu được tính đúng khi kết quả chạy câu SQL của agent khớp với kết quả chạy câu SQL
đáp án (execution accuracy): cùng số dòng, và mỗi cột của đáp án có một cột trùng giá trị
trong kết quả của agent (agent được trả thêm cột, ví dụ thêm tên bên cạnh số).

    meety-sql-eval check              chạy thử mọi câu SQL đáp án (không gọi mô hình)
    meety-sql-eval run --yes          hỏi agent mọi câu, ghi kết quả (gọi API, tính tiền)
"""

import argparse
import contextlib
import json
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from meety.agent.sql import QueryResult, check_sql, run_readonly

QUESTIONS = Path("evals/text_to_sql/questions.json")
RESULTS = Path("evals/text_to_sql/results")


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    gold_sql: str
    ordered: bool = False


def load_questions(path: Path = QUESTIONS) -> tuple[date, list[Question]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = [Question(**q) for q in data["questions"]]
    return date.fromisoformat(data["today"]), questions


def _norm(value: object) -> object:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        return text.casefold()


def _sort_key(value: object) -> tuple:
    return (0, value) if isinstance(value, float) else (1, str(value))


def _same(a: object, b: object) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        # cho phép làm tròn số trung bình về số nguyên
        return abs(a - b) <= max(0.51, 1e-9 * abs(a))
    return a == b


def results_match(gold: QueryResult, pred: QueryResult, ordered: bool = False) -> bool:
    if len(gold.rows) != len(pred.rows):
        return False

    def columns(result: QueryResult) -> list[list[object]]:
        values = [[_norm(row[i]) for row in result.rows] for i in range(len(result.columns))]
        return values if ordered else [sorted(col, key=_sort_key) for col in values]

    pred_columns = columns(pred)
    used: set[int] = set()
    for gold_col in columns(gold):
        match = next(
            (
                i
                for i, col in enumerate(pred_columns)
                if i not in used and all(_same(a, b) for a, b in zip(gold_col, col, strict=True))
            ),
            None,
        )
        if match is None:
            return False
        used.add(match)
    return True


def run_eval(agent, reader_url: str, today: date, questions: list[Question]) -> list[dict]:
    records = []
    for q in questions:
        gold = run_readonly(reader_url, check_sql(q.gold_sql))
        start = time.perf_counter()
        answer = agent.ask(q.question, today=today)
        seconds = time.perf_counter() - start
        correct = answer.result is not None and results_match(gold, answer.result, q.ordered)
        records.append(
            {
                "id": q.id,
                "question": q.question,
                "correct": correct,
                "answer": answer.answer,
                "sql": answer.sql,
                "error": answer.error,
                "attempts": answer.attempts,
                "seconds": round(seconds, 2),
            }
        )
        print(f"  {q.id} {'đúng' if correct else 'SAI '}  {seconds:4.1f}s  {q.question}")
    return records


def summary_table(results_dir: Path = RESULTS) -> str:
    lines = ["| Mô hình | Đúng | Tỉ lệ | Thời gian TB / câu |", "| --- | ---: | ---: | ---: |"]
    rows = []
    for file in sorted(results_dir.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        records = data["records"]
        correct = sum(r["correct"] for r in records)
        avg = sum(r["seconds"] for r in records) / len(records)
        rows.append((correct / len(records), data["model"], correct, len(records), avg))
    for rate, model, correct, total, avg in sorted(rows, reverse=True):
        lines.append(f"| {model} | {correct}/{total} | {rate * 100:.1f}% | {avg:.1f} giây |")
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace, reader_url: str) -> int:
    _today, questions = load_questions(args.questions)
    failed = 0
    for q in questions:
        try:
            result = run_readonly(reader_url, check_sql(q.gold_sql))
            status = f"{len(result.rows)} dòng" if result.rows else "RỖNG"
            failed += not result.rows
        except Exception as err:
            status, failed = f"LỖI {err}", failed + 1
        print(f"  {q.id}: {status}")
    print(f"{len(questions) - failed}/{len(questions)} câu đáp án chạy được và có kết quả.")
    return 1 if failed else 0


def cmd_run(args: argparse.Namespace, reader_url: str) -> int:
    from meety.agent.llm import OpenAIChat
    from meety.agent.text_to_sql import TextToSQLAgent
    from meety.config import get_settings

    today, questions = load_questions(args.questions)
    if args.only:
        questions = [q for q in questions if q.id in set(args.only)]
    settings = get_settings()
    model = args.model or settings.llm_model
    print(f"{model}: {len(questions)} câu, mỗi câu gọi mô hình 2–4 lần.")
    if not args.yes:
        print("Gọi API tính tiền. Chạy lại với --yes để bắt đầu.")
        return 2
    key = settings.openai_api_key
    llm = OpenAIChat(model, api_key=key.get_secret_value() if key else None)
    records = run_eval(TextToSQLAgent(llm, reader_url), reader_url, today, questions)
    correct = sum(r["correct"] for r in records)
    print(f"Đúng {correct}/{len(records)} ({correct / len(records) * 100:.1f}%)")
    if not args.only:
        args.results.mkdir(parents=True, exist_ok=True)
        out = args.results / f"{model}.json"
        payload = {"model": model, "today": today.isoformat(), "records": records}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        table = summary_table(args.results)
        (args.results.parent / "RESULTS.md").write_text(
            f"# Kết quả Text-to-SQL\n\n{table}\n", encoding="utf-8"
        )
        print(f"Đã ghi {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-sql-eval", description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--results", type=Path, default=RESULTS)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="chạy thử mọi câu SQL đáp án")
    run = sub.add_parser("run", help="hỏi agent mọi câu và chấm")
    run.add_argument("--model", help="mặc định MEETY_LLM_MODEL")
    run.add_argument("--only", nargs="+", metavar="ID")
    run.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
    args = parser.parse_args(argv)

    from meety.config import get_settings

    reader_url = get_settings().reader_database_url
    return cmd_check(args, reader_url) if args.command == "check" else cmd_run(args, reader_url)


if __name__ == "__main__":
    raise SystemExit(main())

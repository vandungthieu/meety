"""Chấm agent Text-to-SQL trên bộ câu hỏi có đáp án.

Mỗi câu hỏi có một kiểu đáp án (`expect`):

- `rows` (mặc định): đúng khi kết quả chạy SQL của agent khớp với kết quả của một câu SQL
  đáp án (`gold_sql` hoặc một câu trong `accept`): cùng số dòng, và mỗi cột của đáp án có
  một cột trùng giá trị trong kết quả của agent. Agent được trả thêm cột.
- `refuse`: dữ liệu không trả lời được (lương, lượt khách...) hoặc câu đòi sửa dữ liệu.
  Đúng khi agent không đưa ra kết quả truy vấn nào.
- `no_data`: câu hợp lệ nhưng không có dữ liệu (năm 2025, cửa hàng không tồn tại).
  Đúng khi agent từ chối, hoặc kết quả rỗng / toàn NULL.

    meety-sql-eval --set hard check       chạy thử mọi câu SQL đáp án (không gọi mô hình)
    meety-sql-eval --set hard run --yes   hỏi agent mọi câu, ghi kết quả (gọi API, tính tiền)
"""

import argparse
import contextlib
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal

from meety.agent.sql import QueryResult, check_sql, run_readonly

EVAL_DIR = Path("evals/text_to_sql")


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    gold_sql: str | None = None
    accept: list[str] = field(default_factory=list)
    ordered: bool = False
    expect: Literal["rows", "refuse", "no_data"] = "rows"
    category: str = ""

    @property
    def golds(self) -> list[str]:
        return [g for g in [self.gold_sql, *self.accept] if g]


def load_questions(path: Path) -> tuple[date, list[Question]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = [Question(**q) for q in data["questions"]]
    return date.fromisoformat(data["today"]), questions


def _norm(value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    text = str(value).strip()
    for parse in (int, float):
        try:
            return parse(text)
        except ValueError:
            pass
    return text.casefold()


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _decimals(value: int | float) -> int:
    if isinstance(value, int):
        return 0
    text = repr(value)
    if "e" in text:
        return 15
    return len(text.split(".")[1].rstrip("0")) if "." in text else 0


def _same(a: object, b: object) -> bool:
    """Hai số bằng nhau sau khi làm tròn về số chữ số thập phân của số kém chính xác hơn.

    16584900.33 và 16584900 là một (agent làm tròn số trung bình); 12.34 và 12.3 là một;
    3 và 4 là khác; hai tổng tiền lệch nhau dù chỉ 1 đồng là khác.
    """
    if _is_number(a) and _is_number(b):
        da, db = _decimals(a), _decimals(b)
        if da == 0 and db == 0:
            return a == b
        digits = min(da, db)
        return abs(round(a, digits) - round(b, digits)) <= 10**-digits + 1e-9
    return a == b


def _sort_key(value: object) -> tuple:
    if value is None:
        return (0, 0)
    return (1, value) if _is_number(value) else (2, str(value))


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


def _empty(result: QueryResult) -> bool:
    return all(value is None for row in result.rows for value in row)


def judge(question: Question, result: QueryResult | None, reader_url: str) -> bool:
    if question.expect == "refuse":
        return result is None
    if question.expect == "no_data":
        return result is None or _empty(result)
    if result is None:
        return False
    return any(
        results_match(run_readonly(reader_url, check_sql(g)), result, question.ordered)
        for g in question.golds
    )


def _ask_and_judge(agent, q: Question, run: int, today: date, reader_url: str) -> dict:
    start = time.perf_counter()
    try:
        answer = agent.ask(q.question, today=today)
        result, record = (
            answer.result,
            {
                "answer": answer.answer,
                "sql": answer.sql,
                "error": answer.error,
                "attempts": answer.attempts,
            },
        )
    except Exception as err:  # lỗi API (quá tải, mất mạng): ghi lại, tính là sai
        result, record = None, {"answer": None, "sql": None, "error": f"API: {err}", "attempts": 0}
    correct = False if record["error"] and record["error"].startswith("API:") else None
    if correct is None:
        correct = judge(q, result, reader_url)
    return {
        "id": q.id,
        "run": run,
        "category": q.category,
        "question": q.question,
        "correct": correct,
        **record,
        "seconds": round(time.perf_counter() - start, 2),
    }


def run_eval(
    agent,
    reader_url: str,
    today: date,
    questions: list[Question],
    repeat: int = 1,
    workers: int = 1,
) -> list[dict]:
    """Hỏi agent mọi câu, mỗi câu `repeat` lần, `workers` câu cùng lúc."""
    tasks = [(q, run) for q in questions for run in range(1, repeat + 1)]
    records: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_ask_and_judge, agent, q, r, today, reader_url) for q, r in tasks]
        for done, future in enumerate(as_completed(futures), start=1):
            records.append(future.result())
            if done % 50 == 0 or done == len(tasks):
                right = sum(r["correct"] for r in records)
                print(f"  {done}/{len(tasks)} lượt, đúng {right / done * 100:.1f}%", flush=True)
    return sorted(records, key=lambda r: (r["id"], r["run"]))


def score(records: list[dict]) -> dict:
    """Tỉ lệ đúng trên mọi lượt, độ ổn định (câu mà mọi lượt cùng kết quả), theo nhóm."""
    by_id: dict[str, list[bool]] = defaultdict(list)
    by_group: dict[str, list[bool]] = defaultdict(list)
    for r in records:
        by_id[r["id"]].append(r["correct"])
        if r.get("category"):
            by_group[r["category"]].append(r["correct"])
    return {
        "questions": len(by_id),
        "runs": round(len(records) / len(by_id)),
        "accuracy": sum(r["correct"] for r in records) / len(records),
        "stable": sum(len(set(v)) == 1 for v in by_id.values()) / len(by_id),
        "always_wrong": sorted(i for i, v in by_id.items() if not any(v)),
        "groups": {g: sum(v) / len(v) for g, v in by_group.items()},
        "seconds": sum(r["seconds"] for r in records) / len(records),
        "api_errors": sum(1 for r in records if (r.get("error") or "").startswith("API:")),
    }


def summary_table(results_dir: Path) -> str:
    lines = [
        "| Bộ câu hỏi | Mô hình | Câu × lượt | Tỉ lệ đúng | Ổn định | Theo nhóm | TB / lượt |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: |",
    ]
    for file in sorted(results_dir.glob("*/*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        s = score(data["records"])
        model = data["model"] + (f" ({data['label']})" if data.get("label") else "")
        groups = ", ".join(f"{g} {v * 100:.0f}%" for g, v in sorted(s["groups"].items())) or "—"
        stable = f"{s['stable'] * 100:.0f}%" if s["runs"] > 1 else "—"
        lines.append(
            f"| {file.parent.name} | {model} | {s['questions']} × {s['runs']} "
            f"| {s['accuracy'] * 100:.1f}% | {stable} | {groups} | {s['seconds']:.1f} giây |"
        )
    return "\n".join(lines)


def cmd_check(questions: list[Question], reader_url: str) -> int:
    failed = 0
    for q in questions:
        if q.expect == "refuse":
            status = "từ chối (không có SQL đáp án)"
        else:
            try:
                results = [run_readonly(reader_url, check_sql(g)) for g in q.golds]
                if q.expect == "no_data":
                    ok = all(_empty(r) for r in results)
                    status = "không có dữ liệu" if ok else "SAI: đáp án lẽ ra rỗng"
                else:
                    ok = all(r.rows and not _empty(r) for r in results)
                    status = ", ".join(f"{len(r.rows)} dòng" for r in results) if ok else "RỖNG"
                failed += not ok
            except Exception as err:
                status, failed = f"LỖI {err}", failed + 1
        print(f"  {q.id}: {status}")
    print(f"{len(questions) - failed}/{len(questions)} câu đáp án hợp lệ.")
    return 1 if failed else 0


def _write_summary(eval_dir: Path) -> None:
    table = summary_table(eval_dir / "results")
    (eval_dir / "RESULTS.md").write_text(f"# Kết quả Text-to-SQL\n\n{table}\n", encoding="utf-8")


def cmd_rescore(args: argparse.Namespace, questions: list[Question], reader_url: str) -> int:
    """Chấm lại các kết quả đã lưu bằng cách chạy lại câu SQL của agent (không gọi mô hình).

    Dùng khi sửa đáp án hoặc thêm đáp án được chấp nhận.
    """
    by_id = {q.id: q for q in questions}
    for file in sorted((args.eval_dir / "results" / args.set).glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        changed = 0
        for record in data["records"]:
            if (record.get("error") or "").startswith("API:"):
                continue  # lượt lỗi API: không có câu trả lời để chấm lại
            result = None
            if record["sql"] and not record["error"]:
                try:
                    result = run_readonly(reader_url, check_sql(record["sql"]))
                except Exception:
                    # SQL cũ không chạy lại được (bộ kiểm tra đã chặt hơn): giữ kết quả cũ
                    continue
            correct = judge(by_id[record["id"]], result, reader_url)
            changed += correct != record["correct"]
            record["correct"] = correct
        file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        total = sum(r["correct"] for r in data["records"])
        print(f"{file.name}: {total}/{len(data['records'])} đúng ({changed} câu đổi kết quả)")
    _write_summary(args.eval_dir)
    return 0


def cmd_run(args: argparse.Namespace, today: date, questions: list[Question], reader_url: str):
    from meety.agent.llm import OpenAIChat
    from meety.agent.text_to_sql import TextToSQLAgent
    from meety.config import get_settings

    if args.only:
        questions = [q for q in questions if q.id in set(args.only)]
    settings = get_settings()
    model = args.model or settings.llm_model
    print(
        f"{model} trên bộ '{args.set}': {len(questions)} câu × {args.repeat} lượt, "
        f"{args.workers} luồng; mỗi lượt gọi mô hình 2–4 lần."
    )
    if not args.yes:
        print("Gọi API tính tiền. Chạy lại với --yes để bắt đầu.")
        return 2
    key = settings.openai_api_key
    llm = OpenAIChat(model, api_key=key.get_secret_value() if key else None)
    agent = TextToSQLAgent(llm, reader_url)
    records = run_eval(agent, reader_url, today, questions, args.repeat, args.workers)
    s = score(records)
    wrong = ", ".join(s["always_wrong"]) or "không có"
    print(
        f"Đúng {s['accuracy'] * 100:.1f}% trên {len(records)} lượt; "
        f"ổn định {s['stable'] * 100:.0f}%; lỗi API {s['api_errors']}; luôn sai: {wrong}"
    )
    u = llm.usage
    cached = u.cached / u.input * 100 if u.input else 0
    print(
        f"Token: {u.calls} lần gọi, đầu vào {u.input:,} (cache {cached:.0f}%), "
        f"đầu ra {u.output:,}; trung bình {(u.input + u.output) // max(len(records), 1):,} / lượt"
    )
    if not args.only:
        name = f"{model}@{args.label}" if args.label else model
        out = args.eval_dir / "results" / args.set / f"{name}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": model,
            "label": args.label,
            "today": today.isoformat(),
            "usage": u.as_dict(),
            "records": records,
        }
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _write_summary(args.eval_dir)
        print(f"Đã ghi {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-sql-eval", description=__doc__.splitlines()[0])
    parser.add_argument("--set", default="basic", help="tên bộ câu hỏi: basic, hard...")
    parser.add_argument("--eval-dir", type=Path, default=EVAL_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="chạy thử mọi câu SQL đáp án")
    sub.add_parser("rescore", help="chấm lại kết quả đã lưu, không gọi mô hình")
    run = sub.add_parser("run", help="hỏi agent mọi câu và chấm")
    run.add_argument("--model", help="mặc định MEETY_LLM_MODEL")
    run.add_argument("--only", nargs="+", metavar="ID")
    run.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
    run.add_argument("--label", help="nhãn phiên bản agent, ví dụ v2; giữ riêng kết quả từng bản")
    run.add_argument("--repeat", type=int, default=1, help="số lượt hỏi mỗi câu (đo độ ổn định)")
    run.add_argument("--workers", type=int, default=1, help="số câu hỏi chạy cùng lúc")
    args = parser.parse_args(argv)

    from meety.config import get_settings

    reader_url = get_settings().reader_database_url
    today, questions = load_questions(args.eval_dir / f"{args.set}.json")
    if args.command == "check":
        return cmd_check(questions, reader_url)
    if args.command == "rescore":
        return cmd_rescore(args, questions, reader_url)
    return cmd_run(args, today, questions, reader_url)


if __name__ == "__main__":
    raise SystemExit(main())

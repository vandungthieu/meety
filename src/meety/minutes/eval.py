"""Chấm biên bản bằng code (không dùng mô hình để chấm), trên các cuộc họp giả có bẫy.

Chỉ số, gộp trên mọi cuộc họp:
- Kết luận bắt được: mỗi kết luận đáp án có một mục trong `decisions` chứa đủ từ khoá.
- Kết luận bịa: họp không chốt gì mà biên bản vẫn ghi kết luận.
- Dính bẫy: một mục `decisions` khớp bẫy (đề xuất bị bác, quyết định đã đổi) mà không khớp
  kết luận đúng nào.
- Việc cần làm bắt được, và trong số đó giao đúng người.
- Con số giữ được: con số quan trọng có trong biên bản (so theo giá trị: 3,5 triệu = 3.500.000).
- Số nói nhầm lọt vào biên bản; số bịa: số trong biên bản không có trong bản chép lời.

    meety-minutes-eval run --yes            gọi mô hình viết biên bản cho từng cuộc họp rồi chấm
    meety-minutes-eval rescore              chấm lại biên bản đã lưu (không gọi mô hình)
"""

import argparse
import contextlib
import json
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from meety.bench.metrics import canonical_number
from meety.minutes.writer import Line, Minutes, render_text, write_minutes
from meety.spoken import count_phrase, spoken_clauses, spoken_words

EVAL_DIR = Path("evals/minutes")
MULTIPLIERS = {"triệu": 1e6, "tr": 1e6, "tỷ": 1e9, "nghìn": 1e3, "ngàn": 1e3, "k": 1e3}
_NUMBER = re.compile(r"(\d+(?:[.,]\d+)*)(?:\s*(triệu|tr|tỷ|nghìn|ngàn|k)(?![^\W\d_]))?")
_UNKNOWN_OWNER = ("không rõ", "chưa rõ", "chưa có", "chưa giao", "ai đó", "chưa ai")

Key = str | list[str]


def _text(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


# "40 triệu 200 nghìn" là một số: 40.200.000
_COMPOUND = re.compile(r"(\d+)\s*(tỷ|triệu)\s+(\d{1,3})\s*(triệu|nghìn|ngàn)(?![^\W\d_])")


def _compound(m: re.Match) -> str:
    total = int(m[1]) * MULTIPLIERS[m[2]] + int(m[3]) * MULTIPLIERS[m[4]]
    return str(int(total)) if MULTIPLIERS[m[2]] > MULTIPLIERS[m[4]] else m[0]


def numbers_in(text: str) -> set[float]:
    """Giá trị các con số trong văn bản: '3,5 triệu' -> 3500000, '59k' -> 59000, '22h' -> 22,
    '40 triệu 200 nghìn' -> 40200000."""
    values = set()
    for raw, unit in _NUMBER.findall(_COMPOUND.sub(_compound, _text(text))):
        value = float(canonical_number(raw)) * MULTIPLIERS.get(unit, 1)
        values.add(round(value, 4))
    return values


_DATE = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
_NUMBER_WORDS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6, "bảy": 7, "tám": 8,
                 "chín": 9, "mười": 10}  # fmt: skip


def spoken_numbers(text: str) -> set[float]:
    """Số trong bản chép lời, kể cả số đọc bằng chữ ('ba ngày' -> 3)."""
    words = set(re.findall(r"[^\W\d_]+", _text(text)))
    return numbers_in(text) | {float(v) for w, v in _NUMBER_WORDS.items() if w in words}


def invented(body: str, transcript: str) -> list[float]:
    """Số trong biên bản không có trong bản chép lời. Bỏ qua ngày (mô hình được đổi 'thứ Hai
    tuần sau' ra ngày cụ thể)."""
    return sorted(numbers_in(_DATE.sub(" ", body)) - spoken_numbers(transcript))


def _as_number(key: str) -> float | None:
    """Giá trị nếu chuỗi chỉ là một con số (kèm đơn vị), ví dụ '40 kg', '2 triệu', '3%'."""
    match = _NUMBER.fullmatch(_text(key).strip().rstrip("%").removesuffix(" kg").strip())
    if not match:
        return None
    return round(float(canonical_number(match[1])) * MULTIPLIERS.get(match[2], 1), 4)


def has(text: str, key: Key) -> bool:
    """Văn bản có chứa từ khoá không. Danh sách = một trong các cách viết; số so theo giá trị."""
    if isinstance(key, list):
        return any(has(text, k) for k in key)
    number = _as_number(key)
    if number is not None and number in numbers_in(text):
        return True
    if number is None and _text(key) in _text(text):
        return True
    # cùng con số nhưng viết khác: "31/12" và "31 tháng 12", "3,5 triệu" và "ba phẩy năm triệu"
    phrase = spoken_words(key)
    return any(count_phrase(c, phrase) for c in spoken_clauses(text)) if phrase else False


def matches(text: str, keys: list[Key]) -> bool:
    return all(has(text, k) for k in keys)


def owner_ok(predicted: str, gold: str | list[str]) -> bool:
    golds = gold if isinstance(gold, list) else [gold]
    pred = _text(predicted or "")
    for g in golds:
        if _text(g) == "không rõ":
            if not pred or any(word in pred for word in _UNKNOWN_OWNER):
                return True
        elif _text(g) in pred:
            return True
    return False


@dataclass(frozen=True)
class Meeting:
    id: str
    title: str
    date: date
    lines: list[Line]
    decisions: list[dict]
    action_items: list[dict]
    numbers: list[str]
    traps: list[dict]
    wrong_numbers: list[str]


def load_meetings(path: Path = EVAL_DIR / "meetings.json") -> list[Meeting]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Meeting(
            id=m["id"],
            title=m["title"],
            date=date.fromisoformat(m["date"]),
            lines=[Line(speaker, text) for speaker, text in m["lines"]],
            decisions=m["decisions"],
            action_items=m["action_items"],
            numbers=m["numbers"],
            traps=m["traps"],
            wrong_numbers=m["wrong_numbers"],
        )
        for m in data["meetings"]
    ]


def score_meeting(meeting: Meeting, minutes: Minutes) -> dict:
    full = render_text(meeting.title, meeting.date, minutes)
    # số bịa: chỉ xét phần nội dung, không xét hạn (hạn do mô hình đổi "thứ Sáu này" ra ngày)
    body = " ".join(
        [*minutes.decisions, *minutes.to_verify, *(a.task for a in minutes.action_items)]
        + [f"{t.title} {t.summary}" for t in minutes.topics]
    )
    transcript = " ".join(line.text for line in meeting.lines)

    found_decisions = [
        g for g in meeting.decisions if any(matches(d, g["keys"]) for d in minutes.decisions)
    ]
    trap_hits = [
        t["note"]
        for t in meeting.traps
        for d in minutes.decisions
        if matches(d, t["keys"]) and not any(matches(d, g["keys"]) for g in meeting.decisions)
    ]
    found_actions, right_owner = 0, 0
    for g in meeting.action_items:
        # nhiều việc cùng chứa từ khoá (ví dụ "trà vải" và "nhập vải"): đúng người nếu một trong
        # các việc khớp được giao đúng người
        hits = [a for a in minutes.action_items if matches(a.task, g["keys"])]
        if hits:
            found_actions += 1
            right_owner += any(owner_ok(a.owner, g["owner"]) for a in hits)
    return {
        "id": meeting.id,
        "decisions": len(meeting.decisions),
        "decisions_found": len(found_decisions),
        "spurious_decisions": len(minutes.decisions) if not meeting.decisions else 0,
        "trap_hits": sorted(set(trap_hits)),
        "actions": len(meeting.action_items),
        "actions_found": found_actions,
        "owners_right": right_owner,
        "numbers": len(meeting.numbers),
        "numbers_kept": sum(has(full, n) for n in meeting.numbers),
        "wrong_numbers": [n for n in meeting.wrong_numbers if has(full, n)],
        "invented_numbers": invented(body, transcript),
    }


def summarize(scores: list[dict]) -> dict:
    def ratio(part: str, whole: str) -> float:
        total = sum(s[whole] for s in scores)
        return sum(s[part] for s in scores) / total if total else 1.0

    return {
        "decision_recall": ratio("decisions_found", "decisions"),
        "spurious_decisions": sum(s["spurious_decisions"] for s in scores),
        "trap_hits": sum(len(s["trap_hits"]) for s in scores),
        "action_recall": ratio("actions_found", "actions"),
        "owner_accuracy": ratio("owners_right", "actions_found"),
        "number_recall": ratio("numbers_kept", "numbers"),
        "wrong_numbers": sum(len(s["wrong_numbers"]) for s in scores),
        "invented_numbers": sum(len(s["invented_numbers"]) for s in scores),
    }


def summary_line(s: dict) -> str:
    return (
        f"kết luận {s['decision_recall'] * 100:.0f}%, bịa kết luận {s['spurious_decisions']}, "
        f"dính bẫy {s['trap_hits']}, việc cần làm {s['action_recall'] * 100:.0f}%, "
        f"đúng người {s['owner_accuracy'] * 100:.0f}%, giữ số {s['number_recall'] * 100:.0f}%, "
        f"số nói nhầm {s['wrong_numbers']}, số bịa {s['invented_numbers']}"
    )


def _results_table(results_dir: Path) -> str:
    lines = [
        "| Mô hình | Lượt | Kết luận | Dính bẫy | Bịa kết luận | Việc cần làm | Đúng người "
        "| Giữ số | Số nói nhầm | Số bịa |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for file in sorted(results_dir.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        s = summarize([r["score"] for r in data["runs"]])
        name = data["model"] + (f" ({data['label']})" if data.get("label") else "")
        lines.append(
            f"| {name} | {len(data['runs'])} | {s['decision_recall'] * 100:.0f}% "
            f"| {s['trap_hits']} | {s['spurious_decisions']} | {s['action_recall'] * 100:.0f}% "
            f"| {s['owner_accuracy'] * 100:.0f}% | {s['number_recall'] * 100:.0f}% "
            f"| {s['wrong_numbers']} | {s['invented_numbers']} |"
        )
    return "\n".join(lines)


def _write_results(eval_dir: Path) -> None:
    table = _results_table(eval_dir / "results")
    (eval_dir / "RESULTS.md").write_text(f"# Kết quả biên bản\n\n{table}\n", encoding="utf-8")


def cmd_run(args: argparse.Namespace) -> int:
    from meety.agent.llm import OpenAIChat
    from meety.config import get_settings

    meetings = load_meetings(args.eval_dir / "meetings.json")
    settings = get_settings()
    model = args.model or settings.llm_model
    print(f"{model}: {len(meetings)} cuộc họp × {args.repeat} lượt, mỗi lượt gọi mô hình 1 lần.")
    if not args.yes:
        print("Gọi API tính tiền. Chạy lại với --yes để bắt đầu.")
        return 2
    key = settings.openai_api_key
    llm = OpenAIChat(model, api_key=key.get_secret_value() if key else None)

    def one(task: tuple[Meeting, int]) -> dict:
        meeting, run = task
        minutes = write_minutes(llm, meeting.date, meeting.title, meeting.lines)
        return {
            "id": meeting.id,
            "run": run,
            "minutes": minutes.model_dump(),
            "score": score_meeting(meeting, minutes),
        }

    tasks = [(m, r) for m in meetings for r in range(1, args.repeat + 1)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        runs = list(pool.map(one, tasks))
    for r in runs:
        s = r["score"]
        flags = s["trap_hits"] + [f"số nói nhầm {n}" for n in s["wrong_numbers"]]
        print(
            f"  {r['id']}#{r['run']}: kết luận {s['decisions_found']}/{s['decisions']}, "
            f"việc {s['actions_found']}/{s['actions']} (đúng người {s['owners_right']}), "
            f"số {s['numbers_kept']}/{s['numbers']}" + (f"  ! {'; '.join(flags)}" if flags else "")
        )
    print("Tổng:", summary_line(summarize([r["score"] for r in runs])))
    u = llm.usage
    print(
        f"Token: {u.calls} lần gọi, đầu vào {u.input:,} (cache {u.cached:,}), đầu ra {u.output:,}"
    )
    name = f"{model}@{args.label}" if args.label else model
    out = args.eval_dir / "results" / f"{name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"model": model, "label": args.label, "usage": u.as_dict(), "runs": runs}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_results(args.eval_dir)
    print(f"Đã ghi {out}")
    return 0


def cmd_rescore(args: argparse.Namespace) -> int:
    meetings = {m.id: m for m in load_meetings(args.eval_dir / "meetings.json")}
    for file in sorted((args.eval_dir / "results").glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        for run in data["runs"]:
            run["score"] = score_meeting(meetings[run["id"]], Minutes(**run["minutes"]))
        file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{file.name}: {summary_line(summarize([r['score'] for r in data['runs']]))}")
    _write_results(args.eval_dir)
    return 0


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-minutes-eval", description="Chấm biên bản họp")
    parser.add_argument("--eval-dir", type=Path, default=EVAL_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="gọi mô hình viết biên bản rồi chấm")
    run.add_argument("--model", help="mặc định MEETY_LLM_MODEL")
    run.add_argument("--label", help="nhãn phiên bản, ví dụ v1")
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--workers", type=int, default=6)
    run.add_argument("--yes", action="store_true", help="đồng ý gọi API tính tiền")
    sub.add_parser("rescore", help="chấm lại biên bản đã lưu")
    args = parser.parse_args(argv)
    return cmd_run(args) if args.command == "run" else cmd_rescore(args)


if __name__ == "__main__":
    raise SystemExit(main())

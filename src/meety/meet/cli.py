"""Lệnh `meety-meet`: bot vào họp Google Meet, ghi âm, rồi viết biên bản.

    meety-meet login                    mở Chrome của bot để bạn tự đăng nhập tài khoản Google
    meety-meet join <link> --title "Họp tuần" --speakers Lan Minh --yes
    meety-meet join <link> --guest "Meety (ghi biên bản)"   vào như khách, không cần tài khoản

Không có --yes thì chỉ ghi âm, không gọi API; xử lý sau bằng `meety-process`.
"""

import argparse
import asyncio
import contextlib
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

CHROME_PATHS = [
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/usr/bin/google-chrome"),
]
REASONS = {
    "ended": "cuộc họp kết thúc hoặc bot bị mời ra",
    "silent": "im lặng quá lâu",
    "max_duration": "quá thời lượng tối đa",
    "stopped": "bạn dừng bằng Ctrl+C",
}


def find_chrome() -> Path:
    for path in CHROME_PATHS:
        if path.exists():
            return path
    raise SystemExit("Không tìm thấy Google Chrome. Cài Chrome rồi chạy lại.")


def cmd_login(profile: Path) -> int:
    """Mở Chrome thường (không qua Playwright: Google hay chặn đăng nhập từ trình duyệt bị điều
    khiển) với profile riêng của bot. Bạn tự đăng nhập, đóng cửa sổ là xong."""
    profile.mkdir(parents=True, exist_ok=True)
    print(
        "Đang mở Chrome với profile của bot. Hãy đăng nhập tài khoản Google DÀNH RIÊNG cho bot "
        "(không dùng tài khoản chính), nên đặt ngôn ngữ tài khoản là English, rồi đóng cửa sổ."
    )
    subprocess.run(
        [
            str(find_chrome()),
            f"--user-data-dir={profile.resolve()}",
            "--no-first-run",
            "--no-default-browser-check",
            "https://accounts.google.com/",
        ],
        check=False,
    )
    print(f"Đã lưu đăng nhập trong {profile}.")
    return 0


def cmd_join(args: argparse.Namespace, settings) -> int:
    from meety.meet.bot import MeetBot, MeetError

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    audio = settings.recordings_dir / f"meet-{stamp}.webm"
    bot = MeetBot(
        settings.meet_profile_dir,
        headless=args.headless,
        silence_limit_s=args.silence_minutes * 60,
        max_duration_s=args.max_minutes * 60,
        on_status=lambda s: print(f"  ... {s}", flush=True),
        guest_name=args.guest,
    )
    print("Bot đang vào họp. Bấm Ctrl+C để dừng ghi và rời họp.")
    try:
        result = asyncio.run(bot.run(args.url, audio))
    except MeetError as err:
        print(f"Lỗi: {err}")
        return 1
    except KeyboardInterrupt:
        from meety.meet.capture import finalize

        finalize(audio)
        print("Đã dừng.")
        result = None
    if result:
        print(
            f"Rời họp: {REASONS.get(result.reason, result.reason)}. "
            f"Ghi {result.seconds / 60:.1f} phút, {result.tracks} luồng âm thanh."
        )
    if not audio.exists() or audio.stat().st_size < 1000:
        print("Không ghi được âm thanh nào.")
        return 1
    print(f"Ghi âm: {audio}")

    title = args.title or f"Họp {date.today():%d/%m/%Y}"
    if not args.yes:
        print(
            "Chưa xử lý (cần --yes để gọi API). Xử lý sau bằng:\n"
            f'  uv run meety-process "{audio}" --title "{title}" --date {date.today()} --yes'
        )
        return 0

    from meety.pipeline import main as process

    argv = [str(audio), "--title", title, "--date", str(args.date or date.today()), "--yes"]
    if args.speakers:
        argv += ["--speakers", *args.speakers]
    return process(argv)


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-meet", description="Bot dự họp Google Meet")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="đăng nhập tài khoản Google của bot (bạn tự đăng nhập)")
    j = sub.add_parser("join", help="vào họp, ghi âm, rồi viết biên bản")
    j.add_argument("url", help="link Google Meet, ví dụ https://meet.google.com/abc-defg-hij")
    j.add_argument("--title", help="tên cuộc họp")
    j.add_argument("--date", type=date.fromisoformat, help="ngày họp YYYY-MM-DD, mặc định hôm nay")
    j.add_argument("--speakers", nargs="*", help="người dự họp có mẫu giọng (tối đa 4)")
    j.add_argument("--silence-minutes", type=float, default=5, help="im lặng bao lâu thì rời")
    j.add_argument("--max-minutes", type=float, default=180, help="ghi tối đa bao nhiêu phút")
    j.add_argument("--headless", action="store_true", help="chạy Chrome ẩn (Meet hay chặn)")
    j.add_argument(
        "--guest",
        metavar="TÊN",
        help="vào như khách với tên này, không cần tài khoản (chủ phòng phải duyệt; Meet hay chặn)",
    )
    j.add_argument("--yes", action="store_true", help="đồng ý gọi API chép lời và viết biên bản")
    args = parser.parse_args(argv)

    from meety.config import get_settings

    settings = get_settings()
    if args.command == "login":
        return cmd_login(settings.meet_profile_dir)
    if not args.url.startswith("https://meet.google.com/"):
        print("Link phải bắt đầu bằng https://meet.google.com/")
        return 2
    return cmd_join(args, settings)


if __name__ == "__main__":
    raise SystemExit(main())

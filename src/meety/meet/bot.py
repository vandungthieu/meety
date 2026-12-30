"""Bot vào họp Google Meet bằng Chrome (Playwright), ghi âm cả cuộc họp rồi rời đi.

Bot dùng một tài khoản Google riêng, đăng nhập sẵn trong profile Chrome của nó
(`meety-meet login`, người dùng tự đăng nhập). Chủ phòng nên mời email của bot vào lịch họp:
Meet ưu tiên người có trong lời mời, người lạ dễ bị đưa vào hàng chờ "đáng ngờ".

Bot không bao giờ dùng micrô hay camera của máy: mọi hộp thoại xin quyền bị từ chối, và tiếng
họp không phát ra loa (tránh vọng lại micrô của người đang ngồi cùng máy).

Giao diện Meet thay đổi thường xuyên: mọi chỗ dựa vào chữ trên nút đều gom ở phần TEXT bên dưới
(tiếng Anh và tiếng Việt). Nên đặt ngôn ngữ tài khoản bot là English cho ổn định.
"""

import asyncio
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from meety.meet.capture import AudioCapture, finalize

BROWSER_ARGS = [
    "--autoplay-policy=no-user-gesture-required",
    "--mute-audio",
    "--deny-permission-prompts",
]


def _any(*names: str) -> re.Pattern:
    return re.compile("|".join(re.escape(n) for n in names), re.IGNORECASE)


TEXT = {
    "join": _any("Join now", "Ask to join", "Tham gia ngay", "Yêu cầu tham gia"),
    "leave": _any("Leave call", "Rời khỏi cuộc gọi"),
    "no_media": _any(
        "Continue without microphone and camera", "Tiếp tục mà không cần micrô và máy ảnh"
    ),
    "guest_name": _any("Your name", "Tên của bạn"),
    "chat": _any("Chat with everyone", "Trò chuyện với mọi người"),
    "chat_input": _any("Send a message", "Gửi tin nhắn"),
    "refused": _any(
        "You can't join this video call",
        "Someone in the call denied your request",
        "No one responded to your request",
        "Bạn không thể tham gia",
        "từ chối yêu cầu",
    ),
    "ended": _any(
        "You've been removed",
        "The call has ended",
        "You left the meeting",
        "Bạn đã bị xoá",
        "Cuộc gọi đã kết thúc",
        "Bạn đã rời khỏi cuộc họp",
    ),
}

ANNOUNCE = (
    "Xin chào, mình là Meety, trợ lý AI. Mình đang ghi âm cuộc họp này để viết biên bản. "
    "Ai không đồng ý xin nhắn ở đây hoặc mời mình ra khỏi phòng."
)


class MeetError(RuntimeError):
    pass


@dataclass(frozen=True)
class MeetResult:
    audio: Path
    reason: str  # ended / silent / max_duration / stopped
    seconds: float
    tracks: int


class MeetBot:
    def __init__(
        self,
        profile_dir: Path,
        *,
        headless: bool = False,
        announce: str | None = ANNOUNCE,
        admit_timeout_s: float = 600,
        silence_limit_s: float = 300,
        max_duration_s: float = 3 * 3600,
        on_status: Callable[[str], None] | None = None,
        channel: str | None = "chrome",
        guest_name: str | None = None,
    ) -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self.announce = announce
        self.admit_timeout_s = admit_timeout_s
        self.silence_limit_s = silence_limit_s
        self.max_duration_s = max_duration_s
        self.status = on_status or (lambda _: None)
        self.channel = channel  # "chrome": Chrome thật trên máy; None: Chromium của Playwright
        # vào như khách: không cần tài khoản, gõ tên rồi chờ chủ phòng duyệt. Meet hay chặn
        # trình duyệt tự động vào theo cách này, nên chỉ là cách thử khi chưa có tài khoản bot.
        self.guest_name = guest_name
        self._last_stats: dict | None = None

    async def run(self, url: str, audio_path: Path) -> MeetResult:

        if self.guest_name:
            # profile trống, xoá sau khi họp: khách không mang theo đăng nhập hay cookie nào
            temp = tempfile.TemporaryDirectory(prefix="meety-guest-", ignore_cleanup_errors=True)
            profile = Path(temp.name)
        else:
            temp = None
            profile = self.profile_dir
            if not profile.exists():
                raise MeetError(
                    f"Chưa có profile của bot ({profile}): chạy `meety-meet login`, "
                    "hoặc thử vào như khách với --guest."
                )
        try:
            return await self._run(url, audio_path, profile)
        finally:
            if temp is not None:
                temp.cleanup()

    async def _run(self, url: str, audio_path: Path, profile: Path) -> MeetResult:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(
                str(profile),
                channel=self.channel,
                headless=self.headless,
                args=BROWSER_ARGS,
                no_viewport=True,
            )
            capture = AudioCapture(audio_path)
            await capture.install(context)
            page = context.pages[0] if context.pages else await context.new_page()
            started = time.monotonic()
            reason = "stopped"
            try:
                self.status("mở trang họp")
                await page.goto(url, wait_until="domcontentloaded")
                try:
                    await self._join(page)
                except MeetError:
                    await self._safe(self._dump(page, audio_path), None)
                    raise
                await capture.start(page)
                started = time.monotonic()
                self.status("đang ghi âm")
                await self._say(page)
                reason = await self._wait_until_over(page, capture, started)
            except asyncio.CancelledError:
                reason = "stopped"  # Ctrl+C: vẫn lưu phần đã ghi rồi rời họp
            finally:
                info = await self._safe(capture.info(page), {"tracks": 0})
                stats = self._last_stats
                if stats:
                    total = sum(x["bytes"] for x in stats["inbound"])
                    energy = sum(x["energy"] for x in stats["inbound"])
                    self.status(
                        f"WebRTC: nhận {total / 1024:.0f} KB âm thanh, năng lượng {energy:.3f}, "
                        f"luồng tắt tiếng {sum(t['muted'] for t in stats['tracks'])}"
                        f"/{len(stats['tracks'])}"
                    )
                await self._safe(capture.stop(page), None)
                await self._safe(self._leave(page), None)
                await self._safe(context.close(), None)
        finalize(audio_path)
        return MeetResult(audio_path, reason, time.monotonic() - started, info.get("tracks", 0))

    @staticmethod
    async def _safe(coro, default):
        try:
            return await coro
        except Exception:
            return default

    async def _join(self, page) -> None:
        join = page.get_by_role("button", name=TEXT["join"])
        no_media = page.get_by_role("button", name=TEXT["no_media"])
        guest = page.get_by_role("textbox", name=TEXT["guest_name"])
        leave = page.get_by_role("button", name=TEXT["leave"])
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            # tài khoản đã được mời hoặc đã được cho vào trước đó: Meet có thể đưa thẳng vào
            # phòng, không qua màn hình chờ có nút tham gia
            if await leave.count():
                self.status("đã vào họp (Meet cho vào thẳng)")
                return
            if await guest.count():
                if not self.guest_name:
                    raise MeetError(
                        "Bot chưa đăng nhập (Meet hỏi tên khách): chạy `meety-meet login` để "
                        "đăng nhập tài khoản Google của bot, hoặc vào như khách với --guest."
                    )
                if await guest.first.input_value() != self.guest_name:
                    self.status(f"vào như khách: {self.guest_name}")
                    await guest.first.fill(self.guest_name)
            if await no_media.count():
                await no_media.first.click()
            if await join.count():
                break
            if await page.get_by_text(TEXT["refused"]).count():
                raise MeetError(self._refused_message())
            await asyncio.sleep(1)
        else:
            raise MeetError("Không thấy nút tham gia sau 60 giây (giao diện Meet có thể đã đổi).")

        self.status("xin vào họp")
        await join.first.click()
        deadline = time.monotonic() + self.admit_timeout_s
        while time.monotonic() < deadline:
            if await leave.count():
                self.status("đã vào họp")
                return
            if await page.get_by_text(TEXT["refused"]).count():
                raise MeetError(self._refused_message())
            await asyncio.sleep(1)
        raise MeetError("Chờ quá lâu mà chưa được cho vào họp.")

    async def _dump(self, page, audio_path: Path) -> None:
        """Không vào được họp: lưu ảnh màn hình và tên các nút, để sửa chữ trong TEXT."""
        await page.screenshot(path=str(audio_path.with_suffix(".debug.png")))
        names = await page.evaluate(
            "() => [...document.querySelectorAll('button,[role=button],input,textarea')]"
            ".map(e => e.getAttribute('aria-label') || e.innerText || e.placeholder || '')"
            ".map(t => t.trim()).filter(Boolean)"
        )
        audio_path.with_suffix(".debug.txt").write_text("\n".join(names), encoding="utf-8")
        self.status(f"đã lưu ảnh màn hình và tên các nút: {audio_path.with_suffix('.debug.png')}")

    def _refused_message(self) -> str:
        if self.guest_name:
            return (
                "Meet không cho bot vào như khách (chủ phòng từ chối, hoặc Meet chặn khách từ "
                "trình duyệt tự động). Cần tài khoản Google cho bot: `meety-meet login`."
            )
        return "Chủ phòng không cho bot vào, hoặc Meet chặn bot."

    async def _say(self, page) -> None:
        """Gửi lời báo đang ghi âm vào khung chat của cuộc họp."""
        if not self.announce:
            return
        try:
            box = page.get_by_role("textbox", name=TEXT["chat_input"])
            if not await box.count():
                await page.get_by_role("button", name=TEXT["chat"]).first.click()
                await box.first.wait_for(timeout=10_000)
            await box.first.fill(self.announce)
            await box.first.press("Enter")
        except Exception:
            self.status("không gửi được lời báo ghi âm vào chat: hãy báo mọi người bằng lời")

    async def _wait_until_over(self, page, capture: AudioCapture, started: float) -> str:
        leave = page.get_by_role("button", name=TEXT["leave"])
        while True:
            await asyncio.sleep(2)
            if await page.get_by_text(TEXT["ended"]).count() or not await leave.count():
                return "ended"
            if time.monotonic() - started > self.max_duration_s:
                return "max_duration"
            info = await capture.info(page)
            # đọc khi còn trong họp: họp kết thúc thì kết nối WebRTC đóng, không đọc được nữa
            self._last_stats = await self._safe(capture.stats(page), self._last_stats)
            if info["silentSeconds"] > self.silence_limit_s:
                return "silent"

    async def _leave(self, page) -> None:
        leave = page.get_by_role("button", name=TEXT["leave"])
        if await leave.count():
            await leave.first.click()

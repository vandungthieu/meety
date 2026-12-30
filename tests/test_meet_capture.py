"""Thu âm WebRTC trong trình duyệt thật (Chromium của Playwright), không cần Google Meet:
trang thử nối hai RTCPeerConnection với nhau, một bên phát tiếng bíp 440 Hz."""

import array
import asyncio
import math
import shutil
import subprocess

import pytest

playwright = pytest.importorskip("playwright.async_api")

from meety.meet.bot import BROWSER_ARGS  # noqa: E402
from meety.meet.capture import AudioCapture, ChunkWriter, finalize  # noqa: E402

PAGE = """<!doctype html><html><body><script>
window.call = async () => {
  const ctx = new AudioContext();
  const osc = ctx.createOscillator();
  osc.frequency.value = 440;
  const out = ctx.createMediaStreamDestination();
  osc.connect(out);
  osc.start();
  const a = new RTCPeerConnection(), b = new RTCPeerConnection();
  a.onicecandidate = (e) => e.candidate && b.addIceCandidate(e.candidate);
  b.onicecandidate = (e) => e.candidate && a.addIceCandidate(e.candidate);
  out.stream.getTracks().forEach((t) => a.addTrack(t, out.stream));
  await a.setLocalDescription(await a.createOffer());
  await b.setRemoteDescription(a.localDescription);
  await b.setLocalDescription(await b.createAnswer());
  await a.setRemoteDescription(b.localDescription);
};
</script></body></html>"""


def test_chunk_writer_orders_chunks(tmp_path):
    writer = ChunkWriter(tmp_path / "a.webm")
    writer.add(1, b"B")
    writer.add(0, b"A")
    writer.add(3, b"D")
    writer.close()
    assert (tmp_path / "a.webm").read_bytes() == b"ABD"


def rms_of(path) -> float:
    """Độ lớn trung bình của tiếng trong file (giải mã bằng ffmpeg ra PCM 16 bit)."""
    raw = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-"],
        capture_output=True,
        check=True,
    ).stdout
    samples = array.array("h", raw)
    return math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0


async def record(path, seconds: float):
    async with playwright.async_playwright() as p:
        try:
            browser = await p.chromium.launch(args=BROWSER_ARGS)
        except Exception as err:  # chưa cài trình duyệt: uv run playwright install chromium
            pytest.skip(f"Không mở được Chromium: {err}")
        context = await browser.new_context()
        capture = AudioCapture(path)
        await capture.install(context)
        await context.route(
            "https://meety.test/", lambda route: route.fulfill(body=PAGE, content_type="text/html")
        )
        page = await context.new_page()
        await page.goto("https://meety.test/")
        await page.evaluate("window.call()")
        await page.wait_for_function("window.__meety.info().tracks > 0", timeout=10_000)
        await capture.start(page, timeslice_ms=250)
        await asyncio.sleep(seconds)
        info = await capture.info(page)
        await capture.stop(page)
        await browser.close()
        return info


def test_records_remote_webrtc_audio(tmp_path):
    path = tmp_path / "meeting.webm"
    info = asyncio.run(record(path, 2.0))
    assert info["tracks"] == 1 and info["recording"]
    assert info["silentSeconds"] < 1.5  # đang có tiếng bíp
    assert path.stat().st_size > 2000
    assert path.read_bytes()[:4] == b"\x1a\x45\xdf\xa3"  # phần đầu file webm
    if shutil.which("ffmpeg"):
        finalize(path)
        assert rms_of(path) > 500, "file ghi được toàn im lặng"


# Trang Meet giả: chỉ để kiểm luồng của bot (tìm nút, xin vào, chat, phát hiện họp kết thúc),
# không thay được việc thử trên Meet thật.
FAKE_MEET = """<!doctype html><html><body>
<div id="prejoin">%s<button id="ask" onclick="join()">Ask to join</button></div>
<script>
function join() {
  document.getElementById("prejoin").remove();
  document.body.insertAdjacentHTML("beforeend",
    '<button id="leave" aria-label="Leave call">x</button>' +
    '<button aria-label="Chat with everyone" onclick="openChat()">c</button>');
  setTimeout(() => {  // chủ phòng kết thúc cuộc họp sau 3 giây
    document.getElementById("leave").remove();
    document.body.insertAdjacentHTML("beforeend", "<p>The call has ended</p>");
  }, 3000);
}
function openChat() {
  document.body.insertAdjacentHTML("beforeend",
    '<textarea aria-label="Send a message" ' +
    'onkeydown="if (event.key === \\'Enter\\') window.sent = this.value"></textarea>');
}
</script></body></html>"""


async def run_fake_meet(
    tmp_path, guest: bool, statuses: list | None = None, guest_name: str | None = None
):
    from meety.meet.bot import MeetBot

    # khách: nút xin vào chỉ bấm được sau khi gõ tên, như Meet thật
    guest_box = (
        '<input aria-label="Your name" '
        "oninput=\"document.getElementById('ask').disabled = !this.value\">"
        "<script>document.addEventListener('DOMContentLoaded', () => "
        "document.getElementById('ask').disabled = true)</script>"
    )
    html = FAKE_MEET % (guest_box if guest else "")
    bot = MeetBot(
        tmp_path / "profile",
        headless=True,
        channel=None,
        admit_timeout_s=10,
        on_status=(statuses if statuses is not None else []).append,
        guest_name=guest_name,
    )
    if not guest_name:
        (tmp_path / "profile").mkdir()

    real_install = AudioCapture.install

    async def install(self, context):  # thêm route trang giả trước khi bot mở link
        await context.route(
            "https://meet.google.com/**",
            lambda route: route.fulfill(body=html, content_type="text/html"),
        )
        await real_install(self, context)

    AudioCapture.install = install
    try:
        return await bot.run("https://meet.google.com/abc-defg-hij", tmp_path / "m.webm")
    finally:
        AudioCapture.install = real_install


def test_bot_joins_announces_and_leaves_when_call_ends(tmp_path):
    statuses = []
    result = asyncio.run(run_fake_meet(tmp_path, guest=False, statuses=statuses))
    assert result.reason == "ended"
    assert "đang ghi âm" in statuses
    assert not any("không gửi được" in s for s in statuses)  # đã gửi lời báo ghi âm
    assert 2 < result.seconds < 15
    assert (tmp_path / "m.webm").exists()


def test_bot_refuses_to_join_as_guest(tmp_path):
    from meety.meet.bot import MeetError

    with pytest.raises(MeetError, match="chưa đăng nhập"):
        asyncio.run(run_fake_meet(tmp_path, guest=True))


def test_bot_joins_as_guest_without_account(tmp_path):
    statuses = []
    result = asyncio.run(
        run_fake_meet(tmp_path, guest=True, statuses=statuses, guest_name="Meety (ghi biên bản)")
    )
    assert result.reason == "ended"
    assert "vào như khách: Meety (ghi biên bản)" in statuses
    assert not (tmp_path / "profile").exists()  # khách dùng profile tạm, không cần đăng nhập


def test_bot_already_in_call_without_prejoin_screen(tmp_path):
    """Meet có thể đưa tài khoản đã được mời vào thẳng phòng, không có nút tham gia."""
    from meety.meet.bot import MeetBot

    html = FAKE_MEET.replace("%s", "").replace(
        "</script></body>", "join();</script></body>"
    )  # gọi join() ngay khi tải trang: không có màn hình chờ
    (tmp_path / "profile").mkdir()
    statuses = []
    bot = MeetBot(tmp_path / "profile", headless=True, channel=None, on_status=statuses.append)
    real_install = AudioCapture.install

    async def install(self, context):
        await context.route(
            "https://meet.google.com/**",
            lambda route: route.fulfill(body=html, content_type="text/html"),
        )
        await real_install(self, context)

    AudioCapture.install = install
    try:
        result = asyncio.run(bot.run("https://meet.google.com/abc-defg-hij", tmp_path / "m.webm"))
    finally:
        AudioCapture.install = real_install
    assert result.reason == "ended"
    assert "đã vào họp (Meet cho vào thẳng)" in statuses

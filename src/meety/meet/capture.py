"""Thu âm cuộc họp ngay trong trang Meet: bắt các luồng âm thanh WebRTC, ghi ra file webm/opus.

Không cần thu âm loa máy tính hay thiết bị ảo: script `capture.js` được chèn vào trang trước
khi Meet chạy, móc vào RTCPeerConnection để lấy từng luồng giọng nói gửi tới bot, trộn lại
và ghi bằng MediaRecorder. Mỗi giây một đoạn được gửi về Python và ghi nối vào file, nên trình
duyệt có sập thì phần đã ghi vẫn còn.
"""

import base64
import shutil
import subprocess
from importlib import resources
from pathlib import Path

CAPTURE_JS = resources.files("meety.meet").joinpath("capture.js").read_text("utf-8")


class ChunkWriter:
    """Ghi các đoạn âm thanh theo đúng số thứ tự, kể cả khi chúng về không theo thứ tự."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("wb")
        self._next = 0
        self._waiting: dict[int, bytes] = {}
        self.bytes = 0

    def add(self, seq: int, data: bytes) -> None:
        self._waiting[seq] = data
        while self._next in self._waiting:
            chunk = self._waiting.pop(self._next)
            self._file.write(chunk)
            self.bytes += len(chunk)
            self._next += 1
        self._file.flush()

    def close(self) -> None:
        for seq in sorted(self._waiting):  # đoạn bị thiếu ở giữa: ghi nốt phần còn lại
            self._file.write(self._waiting.pop(seq))
        self._file.close()


class AudioCapture:
    """Gắn vào một BrowserContext của Playwright trước khi mở trang họp."""

    def __init__(self, path: Path) -> None:
        self.writer = ChunkWriter(path)

    async def install(self, context) -> None:
        await context.expose_function("meetyAudioChunk", self._on_chunk)
        await context.add_init_script(CAPTURE_JS)

    def _on_chunk(self, seq: int, payload: str) -> None:
        self.writer.add(seq, base64.b64decode(payload))

    async def start(self, page, timeslice_ms: int = 1000) -> None:
        await page.evaluate("ms => window.__meety.start(ms)", timeslice_ms)

    async def info(self, page) -> dict:
        return await page.evaluate("() => window.__meety.info()")

    async def stats(self, page) -> dict:
        return await page.evaluate("() => window.__meety.stats()")

    async def stop(self, page) -> Path:
        try:
            await page.evaluate("() => window.__meety.stop()")
        finally:
            self.writer.close()
        return self.writer.path


def finalize(webm: Path) -> Path:
    """File của MediaRecorder không ghi độ dài; có ffmpeg thì đóng gói lại cho chuẩn (không
    nén lại). Không có ffmpeg thì dùng nguyên file: API chép lời vẫn đọc được webm."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or webm.stat().st_size == 0:
        return webm
    fixed = webm.with_suffix(".fixed.webm")
    done = subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(webm), "-c", "copy", str(fixed)],
        check=False,
    )
    if done.returncode != 0:
        return webm
    fixed.replace(webm)
    return webm

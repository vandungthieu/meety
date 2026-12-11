"""API và trang demo của Meety.

    uv run uvicorn meety.api.app:app --reload     rồi mở http://127.0.0.1:8000

- POST /meetings        tải ghi âm lên: chép lời → biên bản → lưu trí nhớ (chạy nền)
- GET  /jobs/{id}       tiến độ xử lý
- GET  /meetings        danh sách cuộc họp; GET /meetings/{id} bản chép lời và biên bản
- POST /ask             hỏi về các cuộc họp trước, có trích dẫn đúng giây
- POST /data            hỏi số liệu kinh doanh (Text-to-SQL, chỉ đọc)
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Annotated, Any

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from meety import __version__
from meety.agent.llm import LLM
from meety.asr.base import Transcriber
from meety.glossary import Term
from meety.memory.agent import MemoryAgent, cite
from meety.memory.store import MemoryStore
from meety.minutes.writer import Minutes, render_text
from meety.pipeline import OnDone, new_meeting_id, process_recording, safe_name, voice_samples

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


@dataclass
class Services:
    """Những thứ API cần; test thay bằng bản giả."""

    transcriber: Transcriber
    llm: LLM
    store: MemoryStore
    voices_dir: Path
    recordings_dir: Path
    reader_url: str | None = None
    today: date | None = None
    terms: list[Term] = field(default_factory=list)
    # gọi khi xử lý xong một cuộc họp (gửi biên bản qua Telegram nếu đã cấu hình bot)
    on_done: OnDone | None = None
    checkpoint_url: str | None = None  # lưu lịch sử trò chuyện trong Postgres
    _sql_agent: Any = field(default=None, repr=False)
    _memory_agent: Any = field(default=None, repr=False)

    def memory_agent(self) -> MemoryAgent:
        if self._memory_agent is None:
            from meety.memory.agent import postgres_checkpointer

            checkpointer = (
                postgres_checkpointer(self.checkpoint_url) if self.checkpoint_url else None
            )
            self._memory_agent = MemoryAgent(self.llm, self.store, checkpointer=checkpointer)
        return self._memory_agent

    def sql_agent(self):
        if self._sql_agent is None:
            from meety.agent.text_to_sql import TextToSQLAgent

            self._sql_agent = TextToSQLAgent(self.llm, self.reader_url)
        return self._sql_agent


def default_services() -> Services:
    from meety.agent.llm import OpenAIChat
    from meety.asr.openai_asr import OpenAITranscriber
    from meety.config import get_settings
    from meety.glossary import load_terms
    from meety.memory.store import OpenAIEmbedder
    from meety.telegram import minutes_notifier

    s = get_settings()
    key = s.openai_api_key.get_secret_value() if s.openai_api_key else None
    return Services(
        transcriber=OpenAITranscriber(s.asr_model, api_key=key),
        llm=OpenAIChat(s.llm_model, api_key=key),
        store=MemoryStore(s.database_url, OpenAIEmbedder(api_key=key)),
        voices_dir=s.voices_dir,
        recordings_dir=s.recordings_dir,
        reader_url=s.reader_database_url,
        today=s.today,
        checkpoint_url=s.database_url,
        terms=load_terms(s.database_url),
        on_done=minutes_notifier(s),
    )


class Question(BaseModel):
    question: str
    # cuộc trò chuyện trên trang demo: cùng mã thì hỏi nối tiếp được; bỏ trống thì hỏi riêng
    thread_id: str | None = None


def create_app(services: Services | None = None) -> FastAPI:
    app = FastAPI(title="Meety", version=__version__)
    holder: dict[str, Services] = {}
    jobs: dict[str, dict] = {}

    def svc() -> Services:
        if "s" not in holder:
            holder["s"] = services or default_services()
        return holder["s"]

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return resources.files("meety.api").joinpath("static/index.html").read_text("utf-8")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/voices")
    def voices() -> list[str]:
        folder = svc().voices_dir
        return sorted(p.stem for p in folder.glob("*.wav")) if folder.exists() else []

    async def run_job(job_id: str, audio: Path, title: str, held_on: date, names: list[str]):
        job = jobs[job_id]
        s = svc()

        def step(name: str) -> None:
            job["status"] = name

        try:
            await process_recording(
                audio,
                title=title,
                held_on=held_on,
                transcriber=s.transcriber,
                llm=s.llm,
                store=s.store,
                speakers=voice_samples(s.voices_dir, names or None),
                terms=s.terms,
                meeting_id=job["meeting_id"],
                on_step=step,
                on_done=s.on_done,
            )
            job["status"] = "done"
        except Exception as err:  # lỗi gì cũng báo về trang demo thay vì im lặng
            job["status"], job["error"] = "error", str(err)

    @app.post("/meetings", status_code=202)
    async def upload(
        background: BackgroundTasks,
        file: Annotated[UploadFile, File()],
        title: Annotated[str, Form()],
        held_on: Annotated[date, Form()],
        participants: Annotated[str, Form()] = "",
    ) -> dict:
        names = [n.strip() for n in participants.split(",") if n.strip()]
        s = svc()
        try:
            voice_samples(s.voices_dir, names or None)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        data = await file.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File quá 25 MB: đổi sang mp3 / m4a mono.")
        meeting_id = new_meeting_id(held_on)
        audio = s.recordings_dir / f"{meeting_id}-{safe_name(file.filename or 'audio.wav')}"
        audio.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(audio.write_bytes, data)

        job_id = uuid.uuid4().hex[:12]
        jobs[job_id] = {"id": job_id, "meeting_id": meeting_id, "status": "queued", "error": None}
        background.add_task(run_job, job_id, audio, title.strip(), held_on, names)
        return jobs[job_id]

    @app.get("/jobs/{job_id}")
    def job(job_id: str) -> dict:
        if job_id not in jobs:
            raise HTTPException(404, "Không có việc này.")
        return jobs[job_id]

    @app.get("/meetings")
    def meetings() -> list[dict]:
        s = svc()
        s.store.setup()
        return s.store.list_meetings()

    def _meeting(meeting_id: str) -> dict:
        found = svc().store.get_meeting(meeting_id)
        if found is None:
            raise HTTPException(404, "Không có cuộc họp này.")
        return found

    @app.get("/meetings/{meeting_id}")
    def meeting(meeting_id: str) -> dict:
        m = _meeting(meeting_id)
        minutes = Minutes.model_validate(m["minutes"]) if m["minutes"] else None
        return {
            "id": m["id"],
            "title": m["title"],
            "held_on": m["held_on"],
            "has_audio": bool(m["audio_path"]) and Path(m["audio_path"]).exists(),
            "utterances": [
                {"speaker": u.speaker, "start_s": u.start_s, "end_s": u.end_s, "text": u.text}
                for u in m["utterances"]
            ],
            "minutes": minutes.model_dump() if minutes else None,
            "minutes_text": render_text(m["title"], m["held_on"], minutes) if minutes else None,
        }

    @app.get("/meetings/{meeting_id}/audio")
    def meeting_audio(meeting_id: str) -> FileResponse:
        path = _meeting(meeting_id)["audio_path"]
        if not path or not Path(path).exists():
            raise HTTPException(404, "Cuộc họp này không có ghi âm.")
        return FileResponse(path)

    @app.post("/ask")
    def ask(q: Question) -> dict:
        s = svc()
        a = s.memory_agent().ask(q.question, today=s.today, thread_id=q.thread_id)
        return {
            "found": a.found,
            "answer": a.answer,
            "standalone": a.standalone,
            "citations": [
                {
                    "meeting_id": c.meeting_id,
                    "title": c.title,
                    "held_on": c.held_on,
                    "start_s": c.start_s,
                    "end_s": c.end_s,
                    "label": cite(c),
                    "text": c.text,
                }
                for c in a.citations
            ],
        }

    @app.post("/data")
    def data(q: Question) -> dict:
        s = svc()
        a = s.sql_agent().ask(q.question, today=s.today)
        result = a.result
        return {
            "answer": a.answer,
            "sql": a.sql,
            "columns": result.columns if result else [],
            "rows": [list(r) for r in result.rows[:50]] if result else [],
            "error": a.error,
        }

    return app


app = create_app()

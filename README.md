# Meety

Trợ lý AI dự họp Google Meet cho tiếng Việt: chép lời, trả lời bằng dữ liệu, biên bản có số liệu đúng.

> **Trạng thái:** đang thiết kế, chưa có code chạy được.

## Meety sẽ làm gì

- Tự vào họp Google Meet theo link, báo cho mọi người là đang ghi âm.
- Chép lời tiếng Việt theo từng người nói, giữ đúng số, mã, số tiền, ngày.
- Trả lời câu hỏi trong họp bằng dữ liệu công ty (Text-to-SQL, chỉ đọc).
- Sau họp: chép lại từ ghi âm, viết biên bản (kết luận, việc cần làm, cần kiểm lại), gửi qua Telegram.
- Nhớ các cuộc họp trước, trả lời kèm link nhảy đúng giây trong ghi âm.

## Bộ đo

Meety đi kèm một bộ đo công khai trên các cuộc họp tiếng Việt có đáp án: tỉ lệ lỗi từ (WER), tỉ lệ số liệu chép đúng, gắn đúng người nói, độ trễ và chi phí, so với faster-whisper và gpt-4o-transcribe. Kết quả sẽ được đặt ở đây khi có.

## Công nghệ dự kiến

Python, FastAPI, Playwright, OpenAI Realtime / faster-whisper, LangGraph, PostgreSQL + pgvector, Docker Compose, GitHub Actions.

## Cấu trúc thư mục

```
src/meety/
  meet/     vào họp, bắt âm thanh
  asr/      chép lời trực tiếp và chép lại
  agent/    trả lời, Text-to-SQL
  memory/   trí nhớ cuộc họp
  api/      FastAPI, Telegram
  bench/    chỉ số chấm (WER, số liệu đúng)
bench/      dữ liệu và kết quả bộ đo
tests/
```

## Chạy thử

Cần [uv](https://docs.astral.sh/uv/) và Docker.

```bash
cp .env.example .env
docker compose up -d db
uv sync
uv run pytest
uv run uvicorn meety.api.app:app --reload   # http://localhost:8000/health
```

## Dữ liệu

Meety chạy trên dữ liệu của một công ty giả lập. Không có dữ liệu thật, khoá API hay ghi âm của người khác trong repo này.

## Giấy phép

[MIT](LICENSE)

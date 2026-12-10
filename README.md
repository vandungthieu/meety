# Meety

Trợ lý AI dự họp Google Meet cho tiếng Việt: chép lời, trả lời bằng dữ liệu, biên bản có số liệu đúng.

> **Trạng thái:** đã có agent trả lời bằng dữ liệu (Text-to-SQL) và khung bộ đo chép lời. Bot vào Meet, biên bản và trí nhớ chưa làm.

## Meety sẽ làm gì

- Tự vào họp Google Meet theo link, báo cho mọi người là đang ghi âm.
- Chép lời tiếng Việt theo từng người nói, giữ đúng số, mã, số tiền, ngày.
- Trả lời câu hỏi trong họp bằng dữ liệu công ty (Text-to-SQL, chỉ đọc).
- Sau họp: chép lại từ ghi âm, viết biên bản (kết luận, việc cần làm, cần kiểm lại), gửi qua Telegram.
- Nhớ các cuộc họp trước, trả lời kèm link nhảy đúng giây trong ghi âm.

## Trả lời bằng dữ liệu (Text-to-SQL)

Hỏi bằng tiếng Việt, Meety viết câu SQL, kiểm tra, chạy trên dữ liệu công ty rồi trả lời. Luồng agent viết bằng LangGraph: viết SQL → kiểm tra và chạy → trả lời; câu SQL lỗi hoặc không an toàn được gửi lại cho mô hình sửa, tối đa 3 lần.

Câu SQL do mô hình sinh ra bị chặn ở ba lớp, không dựa vào lời dặn trong prompt:

1. Phân tích cú pháp (sqlglot): chỉ một câu SELECT, chỉ các bảng của schema `company`, chặn hàm hệ thống.
2. Chạy trong giao dịch READ ONLY, giới hạn 5 giây và 200 dòng.
3. User Postgres `meety_reader` chỉ có quyền SELECT trên schema `company`.

Bộ chấm: [30 câu hỏi](evals/text_to_sql/questions.json) có câu SQL đáp án; một câu đúng khi kết quả chạy SQL của agent khớp với kết quả của đáp án.

| Mô hình | Đúng | Thời gian TB / câu |
| --- | ---: | ---: |
| gpt-5.4-mini | 30/30 | 2,7 giây |

Bộ 30 câu này còn dễ (hỏi thẳng, một bước). Bộ tiếp theo sẽ có câu mơ hồ, câu nhiều bước và câu dữ liệu không trả lời được.

## Bộ đo chép lời

Meety đi kèm một bộ đo công khai trên các cuộc họp tiếng Việt có đáp án: tỉ lệ lỗi từ (WER), tỉ lệ số liệu chép đúng, gắn đúng người nói, độ trễ và chi phí, so với faster-whisper và gpt-4o-transcribe. Kết quả sẽ được đặt ở đây khi có.

## Công nghệ dự kiến

Python, FastAPI, Playwright, OpenAI Realtime / faster-whisper, LangGraph, PostgreSQL + pgvector, Docker Compose, GitHub Actions.

## Cấu trúc thư mục

```
src/meety/
  meet/     vào họp, bắt âm thanh
  asr/      chép lời trực tiếp và chép lại
  agent/    trả lời: agent LangGraph, kiểm tra và chạy SQL, bộ chấm
  company/  schema và dữ liệu chuỗi cà phê giả lập
  memory/   trí nhớ cuộc họp
  api/      FastAPI, Telegram
  bench/    chỉ số chấm chép lời (WER, số liệu đúng)
bench/      dữ liệu và kết quả bộ đo chép lời
evals/      bộ câu hỏi và kết quả chấm Text-to-SQL
tests/
```

## Chạy thử

Cần [uv](https://docs.astral.sh/uv/) và Docker.

```bash
cp .env.example .env              # điền MEETY_OPENAI_API_KEY
docker compose up -d db           # Postgres ở cổng 5433
uv sync
uv run meety-seed                 # nạp dữ liệu chuỗi cà phê giả lập
uv run pytest
uv run meety-sql-eval check       # chạy thử mọi câu SQL đáp án
uv run meety-sql-eval run --yes   # hỏi agent 30 câu và chấm (gọi API, tính tiền)
uv run uvicorn meety.api.app:app --reload   # http://localhost:8000/health
```

## Dữ liệu

Meety chạy trên dữ liệu của một công ty giả lập. Không có dữ liệu thật, khoá API hay ghi âm của người khác trong repo này.

## Giấy phép

[MIT](LICENSE)

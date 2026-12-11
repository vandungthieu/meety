# Bộ đo Meety

Bộ cuộc họp tiếng Việt có đáp án, dùng để so các hệ thống chép lời. Hiện có 6 cuộc họp giả (`m1`–`m6`): các cuộc họp viết tay của phần biên bản, đọc thành giọng bằng `meety-synth` (mỗi người một giọng, mẫu giọng ở `voices/`). Giọng máy sạch hơn họp thật, nên kết quả ở đây là mức trần. Chưa có cuộc họp thật nào; `meetings/_example/` chỉ là mẫu định dạng và không được chấm.

```bash
uv run meety-synth --yes    # tạo audio.wav, reference.json cho m1–m6 và mẫu giọng voices/<tên>.wav
```

## Thêm một cuộc họp

```
bench/meetings/<mã>/
  reference.json   đáp án (đưa vào git)
  audio.mp3        ghi âm (không đưa vào git, xem dưới)
```

`reference.json` (xem [mẫu](meetings/_example/reference.json)):

| Trường | Nội dung |
| --- | --- |
| `meeting_id` | Trùng tên thư mục |
| `duration_s` | Độ dài ghi âm, giây |
| `utterances` | Các lượt nói đã sửa tay: `speaker`, `start_s`, `end_s`, `text` |
| `numbers` | Mọi con số phải chép đúng (số tiền, số lượng, ngày, mã), viết như trong lời nói |
| `decisions`, `action_items` | Kết luận và việc cần làm, để chấm biên bản sau này |

Ghi âm: lưu dạng mp3 hoặc m4a mono để một cuộc họp 20 phút dưới 25 MB (giới hạn của API OpenAI). File âm thanh không vào git; sẽ công khai riêng khi bộ đo hoàn chỉnh.

Mọi người tham gia ghi âm phải đồng ý bằng văn bản cho công khai giọng nói.

## Chạy

```bash
# chép lời trên máy, miễn phí (lần đầu tải model khoảng 3 GB)
uv sync --extra whisper
uv run meety-bench transcribe --system faster-whisper

# chép lời bằng API OpenAI, tính tiền theo phút: phải thêm --yes
# mặc định gpt-4o-transcribe-diarize, dùng mẫu giọng trong voices/ để gắn tên người nói
uv run meety-bench transcribe --system openai --yes
uv run meety-bench transcribe --system openai --model gpt-transcribe --yes

# chấm mọi kết quả đã lưu, ghi bảng ra file
uv run meety-bench score --detail --write bench/RESULTS.md
```

Kết quả chép lời được lưu ở `bench/results/<hệ thống>/<mã>.json` và đưa vào git, nên chấm lại không tốn tiền. Cuộc họp đã có kết quả sẽ được bỏ qua, trừ khi thêm `--force`.

## Chỉ số

| Chỉ số | Cách tính |
| --- | --- |
| WER | Tỉ lệ lỗi từ trên toàn cuộc họp, sau khi bỏ dấu câu, viết thường và đổi mọi con số sang cách đọc ("120 kg" = "một trăm hai mươi ki lô gam") |
| Số liệu đúng | Tỉ lệ con số trong `numbers` xuất hiện trọn vẹn trong bản chép, viết bằng số hay chữ đều được; ngày, giờ, phần trăm, "397 triệu" tính là một số |
| Người nói đúng | Tỉ lệ lượt nói được gắn đúng tên, so với lượt chép trùng thời gian nhiều nhất; "—" khi hệ thống không gắn người nói |
| RTF | Thời gian chép chia độ dài ghi âm; dưới 1 là nhanh hơn thời gian thực |

Viết tắt "59k", "2tr", "30p" được đổi ra chữ trước khi so. Chưa có: cách nói tắt ("một triệu rưỡi", "40 triệu 2") chưa được hiểu; độ trễ trả lời và chi phí sẽ thêm sau. Chấm biên bản và hỏi đáp trên bản chép lời: `meety-e2e` (xem README chính).

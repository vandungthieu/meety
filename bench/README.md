# Bộ đo Meety

Bộ cuộc họp tiếng Việt có đáp án, dùng để so các hệ thống chép lời. Chưa có cuộc họp thật nào; `meetings/_example/` chỉ là mẫu định dạng và không được chấm.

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
uv sync --extra openai
uv run meety-bench transcribe --system openai --yes

# chấm mọi kết quả đã lưu, ghi bảng ra file
uv run meety-bench score --detail --write bench/RESULTS.md
```

Kết quả chép lời được lưu ở `bench/results/<hệ thống>/<mã>.json` và đưa vào git, nên chấm lại không tốn tiền. Cuộc họp đã có kết quả sẽ được bỏ qua, trừ khi thêm `--force`.

## Chỉ số

| Chỉ số | Cách tính |
| --- | --- |
| WER | Tỉ lệ lỗi từ trên toàn cuộc họp, sau khi bỏ dấu câu, viết thường và chuẩn hoá cách viết số |
| Số liệu đúng | Tỉ lệ con số trong `numbers` xuất hiện trong bản chép; "1.500.000", "1,500,000" và "1500000" là một |
| Người nói đúng | Tỉ lệ lượt nói được gắn đúng tên, so với lượt chép trùng thời gian nhiều nhất; "—" khi hệ thống không gắn người nói |
| RTF | Thời gian chép chia độ dài ghi âm; dưới 1 là nhanh hơn thời gian thực |

Chưa có: số đọc thành chữ ("một triệu rưỡi") chưa được đổi sang chữ số; chấm biên bản, độ trễ trả lời và chi phí sẽ thêm sau.

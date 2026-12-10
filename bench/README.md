# Bộ đo Meety

Bộ cuộc họp tiếng Việt có đáp án, dùng để chấm bản chép lời và biên bản. Chưa có dữ liệu.

## Cấu trúc dự kiến của một cuộc họp

```
bench/meetings/<mã cuộc họp>/
  audio.*            ghi âm (không đưa vào git; tải từ nơi lưu riêng)
  reference.json     đáp án
```

`reference.json` gồm:

- `utterances`: các lượt nói đã sửa tay (`speaker`, `start_s`, `end_s`, `text`).
- `numbers`: các con số phải chép đúng (số, mã, số tiền, ngày).
- `decisions`, `action_items`: kết luận và việc cần làm, để chấm biên bản.

## Chỉ số

Cài đặt trong `src/meety/bench/metrics.py`: tỉ lệ lỗi từ (WER) và tỉ lệ số liệu đúng. Gắn đúng người nói, biên bản, độ trễ và chi phí sẽ thêm sau.

Mọi người tham gia ghi âm phải đồng ý bằng văn bản cho công khai giọng nói.

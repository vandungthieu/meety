# Meety

Trợ lý AI dự họp Google Meet cho tiếng Việt: chép lời, trả lời bằng dữ liệu, biên bản có số liệu đúng.

> **Trạng thái:** chạy được trọn luồng từ file ghi âm: chép lời có tách người nói → biên bản → trí nhớ giữa các cuộc họp có trích dẫn đúng giây, cùng agent trả lời bằng dữ liệu (Text-to-SQL), trang demo và bot Telegram. Đã có bot vào Google Meet. Trả lời bằng giọng nói trong họp chưa làm.

## Meety sẽ làm gì

- Tự vào họp Google Meet theo link, báo cho mọi người là đang ghi âm.
- Chép lời tiếng Việt theo từng người nói, giữ đúng số, mã, số tiền, ngày.
- Trả lời câu hỏi trong họp bằng dữ liệu công ty (Text-to-SQL, chỉ đọc).
- Sau họp: chép lại từ ghi âm, viết biên bản (kết luận, việc cần làm, cần kiểm lại), gửi qua Telegram.
- Nhớ các cuộc họp trước, trả lời kèm link nhảy đúng giây trong ghi âm.

## Luồng hệ thống

**Sau cuộc họp:** từ ghi âm đến biên bản và trí nhớ.

```mermaid
flowchart LR
  meet["Bot Google Meet<br/>Playwright, thu âm WebRTC trong trang"]
  upload["Tải file ghi âm<br/>trang demo, meety-process"]
  asr["Chép lời, tách người nói<br/>gpt-4o-transcribe-diarize"]:::openai
  clean["Gộp lượt nói<br/>sửa tên riêng sai dấu"]
  minutes["Viết biên bản<br/>JSON: kết luận, việc, cần kiểm lại"]:::openai
  index["Lưu trí nhớ<br/>đoạn 3 lượt nói + embedding"]:::openai
  bot[("Postgres: schema bot<br/>cuộc họp, biên bản, đoạn + vector")]
  notify["Gửi biên bản<br/>vào Telegram"]
  meet --> asr
  upload --> asr --> clean --> minutes --> index --> bot
  index --> notify
  classDef openai fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
```

**Hỏi lại:** hai agent LangGraph, gọi từ Telegram hoặc trang demo.

```mermaid
flowchart TB
  subgraph MEM["Agent trí nhớ: hỏi về các cuộc họp (Telegram /hoi, /moi · demo /ask)"]
    direction LR
    plan["plan: đọc lịch sử,<br/>viết lại câu cụt"]:::openai
    retrieve["retrieve: theo nghĩa + từ khoá<br/>(RRF), lọc ngày"]
    answer["answer: chỉ dựa trên 6 đoạn,<br/>trích dẫn đúng giây"]:::openai
    compact["compact: tóm tắt<br/>khi quá 6 lượt"]:::openai
    bot[("Postgres: schema bot")]
    threads[("Postgres: lịch sử trò chuyện<br/>PostgresSaver")]
    plan --> retrieve --> answer --> compact
    bot -. "6 đoạn" .-> retrieve
    compact <--> threads
  end
  subgraph SQL["Agent Text-to-SQL: hỏi số liệu kinh doanh (Telegram /so · demo /data)"]
    direction LR
    write["write_sql:<br/>một câu SELECT"]:::openai
    check["Kiểm tra sqlglot:<br/>chỉ schema company"]
    run["run_sql:<br/>READ ONLY, 5 giây"]
    sqlanswer["answer<br/>kèm bảng"]:::openai
    company[("Postgres: schema company<br/>user chỉ đọc meety_reader")]
    write --> check --> run --> sqlanswer
    company -. "đọc" .-> run
    run -. "lỗi: viết lại, tối đa 3 lần" .-> write
  end
  MEM ~~~ SQL
  classDef openai fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
```

Khối xanh đậm viền: bước gọi OpenAI (tốn tiền; mô hình ngôn ngữ là gpt-6-luna). Các khối còn lại: code chạy trên máy. Trụ: bảng trong Postgres 17 + pgvector.

## Trả lời bằng dữ liệu (Text-to-SQL)

Hỏi bằng tiếng Việt, Meety viết câu SQL, kiểm tra, chạy trên dữ liệu công ty rồi trả lời. Luồng agent viết bằng LangGraph: viết SQL → kiểm tra và chạy → trả lời; câu SQL lỗi hoặc không an toàn được gửi lại cho mô hình sửa, tối đa 3 lần.

Câu SQL do mô hình sinh ra bị chặn ở ba lớp, không dựa vào lời dặn trong prompt:

1. Phân tích cú pháp (sqlglot): chỉ một câu SELECT, chỉ các bảng của schema `company`, chặn hàm hệ thống.
2. Chạy trong giao dịch READ ONLY, giới hạn 5 giây và 200 dòng.
3. User Postgres `meety_reader` chỉ có quyền SELECT trên schema `company`.

Các bộ chấm, mỗi câu có câu SQL đáp án; một câu đúng khi kết quả chạy SQL của agent khớp với kết quả của đáp án:

- [basic](evals/text_to_sql/basic.json): 30 câu hỏi thẳng, một bước.
- [hard](evals/text_to_sql/hard.json): 34 câu gồm câu nhiều bước (so sánh, tỉ lệ, dự báo), mốc thời gian tương đối, câu không dấu / viết tắt, 6 câu agent phải từ chối (lương, lượt khách, lợi nhuận, xoá dữ liệu...) và 2 câu không có dữ liệu. Dùng để sửa prompt.
- [heldout](evals/text_to_sql/heldout.json): 250 câu **giữ riêng**, sinh từ 23 mẫu câu bằng `meety-sql-evalgen` (seed cố định), mỗi đáp án được kiểm trên DB, câu "đứng đầu" bị hoà thì bỏ. 200 câu trả lời được (15% viết không dấu / viết tắt), 30 câu phải từ chối, 20 câu không có dữ liệu. Chỉ dùng để đo, không dùng khi sửa prompt.

### So sánh mô hình trên bộ giữ riêng

Agent bản v3, 250 câu × 3 lượt mỗi mô hình (750 lượt), chạy 12 luồng song song. "Ổn định" là tỉ lệ câu mà cả 3 lượt cùng kết quả.

| Mô hình | Tỉ lệ đúng | Ổn định | Từ chối đúng | Không dấu / viết tắt | TB / câu |
| --- | ---: | ---: | ---: | ---: | ---: |
| gpt-6.1-terra | **99,2%** | 100% | 100% | 100% | 5,1 giây |
| gpt-5.4 | 97,3% | 97% | 100% | 94% | 3,0 giây |
| gpt-5.4-mini | 95,6% | 93% | 82% | 94% | 2,0 giây |
| gpt-4.1-mini | 88,4% | 89% | 77% | 81% | 3,0 giây |
| gpt-5.4-nano | 77,6% | 78% | 100% | 56% | 2,3 giây |

Những gì đọc được ([kết quả từng lượt](evals/text_to_sql/results/heldout/)):

- **Bộ hard bị thổi phồng, đúng như lo ngại:** gpt-5.4-mini đạt 33/34 trên hard nhưng chỉ từ chối đúng 82% trên bộ giữ riêng. Khi câu hỏi diễn đạt khác ("lợi nhuận nửa đầu tháng", "nhân viên chăm chỉ nhất", "anh Minh bán được bao nhiêu ly"), nó lại dùng đại lượng thay thế.
- **gpt-5.4 sai 3 câu "ngày X bán được bao nhiêu tiền":** câu SQL quên `SUM` (hiểu `daily_sales` là một dòng mỗi ngày) và trả từng món. Bước trả lời tự cộng nên con số cuối vẫn đúng, nhưng dựa vào mô hình cộng là rủi ro, nên vẫn chấm sai.
- **Câu mơ hồ thật:** "Trà đào ở Cầu Giấy còn tồn bao nhiêu?" — "Trà đào" vừa là món vừa là nguyên liệu; gpt-6.1-terra chọn từ chối. Đây là lỗi thiết kế dữ liệu, không hẳn lỗi mô hình.
- gpt-5.4-nano từ chối rất tốt (100%) nhưng yếu ở câu không dấu (56%) và xếp hạng (63%): mô hình nhỏ thận trọng hơn chứ không giỏi hơn.

### Mô hình mặc định: gpt-6-luna

Đo trên một bộ giữ riêng **mới** ([heldout2](evals/text_to_sql/heldout2.json): 250 câu, `--seed 2028`, không trùng câu nào với bộ trước), 1 lượt:

| Agent | basic | hard | heldout2 | Token / câu | Đầu vào lấy từ cache |
| --- | ---: | ---: | ---: | ---: | ---: |
| v3 + gpt-6-luna | — | — | 250/250 | — | — |
| v4 + gpt-6-luna | 30/30 | 34/34 | 250/250 | ~1.900 | 84–90% |

- gpt-6-luna không mắc 3 lỗi của các mô hình nhỏ hơn (đại lượng thay thế, quên `SUM`, nhầm "Trà đào"), kể cả với bản v3. Bộ sinh từ mẫu không còn đủ khó để phân biệt; bước tiếp theo là câu hỏi lấy từ các cuộc họp thật.
- v4 chỉ đổi những chỗ an toàn: ghi chú `daily_sales` là một dòng mỗi món (phải `SUM`), ghi chú "Trà đào" trong kho là nguyên liệu, và đưa phần prompt cố định (quy tắc + schema) lên đầu để OpenAI cache (84–90% token đầu vào được tính giá rẻ hơn).
- Ghi chú "không có doanh số từng nhân viên" làm gpt-6-luna từ chối nhầm câu "doanh thu trên mỗi nhân viên" (hard h12); sửa câu chữ ("vẫn tính được theo cửa hàng") thì đúng lại 34/34. Từ chối quá tay cũng là lỗi, không chỉ trả lời bừa. Lần đo heldout2 của v4 chạy trước sửa đổi nhỏ này.
- Mỗi lần chạy giờ in số token (đầu vào, phần lấy từ cache, đầu ra) và lưu vào file kết quả, để theo dõi chi phí.

Kết quả với gpt-5.4-mini qua từng phiên bản agent ([chi tiết](evals/text_to_sql/RESULTS.md)):

| Bản | basic | hard | Thay đổi |
| --- | ---: | ---: | --- |
| v1 | 30/30 | 31/34 | Bản đầu |
| v2 | 30/30 | 28/34 | Tính sẵn mốc ngày bằng code; chặn CURRENT_DATE / now(); trả số dạng số |
| v3 | 30/30 | 33/34 | Ghi rõ dữ liệu *không có* trong mô tả schema; thêm "cuối tuần trước"; quy ước trung bình theo ngày và NULL |

Những gì đọc được từ các lần chạy:

- Để mô hình tự tính "tuần này" bằng SQL thì sai (v1 lấy cả Chủ nhật tuần trước). Mốc ngày được tính bằng Python rồi đưa vào prompt.
- Một câu quy tắc chung "không dùng đại lượng thay thế" không đủ: v2 vẫn coi số ly là lượt khách. Ghi rõ dữ liệu không có trong mô tả schema thì chặn được.
- Kết quả dao động giữa các lần chạy (v2 sai 3 câu mà v1 làm đúng), nên mỗi thay đổi được chạy lại cả hai bộ. v3 chạy lại lần hai vẫn 33/34.
- Còn sai: "Lợi nhuận tháng 11" vẫn bị tính bằng doanh thu trừ tiền nhập hàng.
- Hạn chế: các bản được sửa dựa trên chính bộ hard, nên 33/34 cao hơn thực tế; bộ giữ riêng ở trên đo lại cho đúng.

## Biên bản sau họp

Từ bản chép lời, mô hình trả về biên bản theo khuôn JSON cố định ([writer.py](src/meety/minutes/writer.py)): kết luận đã chốt, từng vấn đề kèm đủ con số, việc cần làm (ai làm, hạn), mục cần kiểm lại. Biên bản được đổi thành văn bản để gửi Telegram.

Bộ chấm ([6 cuộc họp](evals/minutes/meetings.json), viết tay) cài sẵn các bẫy thường gặp trong họp thật: đề xuất bị bác, con số nói nhầm rồi sửa, quyết định chốt rồi đổi lại, việc không ai nhận, chuyện bóng đá ngoài lề, và một cuộc họp không chốt gì. Chấm **hoàn toàn bằng code**, không dùng mô hình chấm mô hình: so từ khoá, con số so theo giá trị ("3,5 triệu" = "3.500.000"), số bịa là số không có trong bản chép lời.

| Mô hình | Lượt | Kết luận bắt được | Dính bẫy | Bịa kết luận | Việc cần làm | Đúng người | Giữ số | Số nói nhầm | Số bịa |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| gpt-6-luna | 18 | 95% | 0 | 0 | 100% | 100% | 100% | 0 | 0 |
| gpt-5.4-nano | 6 | 62% | 0 | 0 | 92% | 100% | 100% | 1 | 0 |

- gpt-6-luna không dính bẫy nào trong 18 lượt; lỗi duy nhất: 2/3 lượt không ghi "hạn giao 20/01/2027" vào kết luận.
- gpt-5.4-nano thận trọng quá: coi phân bổ 120 kg cho 3 cửa hàng là "dự kiến" nên không ghi kết luận nào cho cuộc họp nhập hàng Tết; và chép cả "thiếu khoảng 20 triệu" (đã được sửa thành 18,2 triệu).
- Lần chấm đầu có 3 lỗi nằm ở **bộ chấm**, không phải mô hình: lấy việc đầu tiên chứa từ khoá ("trà vải" khớp nhầm với "nhập vải"), tính ngày mô hình tự đổi ("thứ Hai tuần sau" → 14/12/2026) và số đọc bằng chữ ("ba ngày" → 3) là số bịa. Đã sửa, có test, và chấm lại bằng `rescore` không tốn API.
- Hạn chế: 6 cuộc họp ngắn, viết tay, nên chưa đủ để kết luận chắc. Bước tiếp theo là chạy trên bản chép lời của các cuộc họp thật trong bộ đo chép lời.

```bash
uv run meety-minutes-eval run --yes --repeat 3   # 6 cuộc họp × 3 lượt (gọi API)
uv run meety-minutes-eval rescore                # chấm lại biên bản đã lưu
```

## Trí nhớ giữa các cuộc họp

Hỏi lại các cuộc họp trước, trả lời kèm trích dẫn cuộc họp và đúng giây (khi có ghi âm, trích dẫn là link nhảy tới giây đó).

- **Lưu trữ** ([store.py](src/meety/memory/store.py)): bản chép lời chia thành đoạn 3 lượt nói, gối nhau 1 lượt; mỗi đoạn kèm tiêu đề và ngày họp, lưu trong Postgres với embedding (pgvector, `text-embedding-3-small`) và chỉ mục từ khoá (tsvector trên chữ đã bỏ dấu, bỏ âm tiết phổ biến).
- **Tìm kiếm**: theo ý nghĩa, theo từ khoá, hoặc kết hợp hai cách bằng Reciprocal Rank Fusion; lọc được theo khoảng ngày họp.
- **Agent** ([agent.py](src/meety/memory/agent.py), graph LangGraph): (1) mô hình đọc câu hỏi cùng lịch sử trò chuyện, viết lại câu cụt thành câu đầy đủ ("Còn Cầu Giấy?" → "Doanh thu tháng 11 của Cầu Giấy là bao nhiêu?"), viết câu tìm kiếm và khoảng ngày ("tuần trước" lấy từ các mốc tính sẵn bằng code); (2) tìm 6 đoạn; (3) trả lời câu đã viết lại, chỉ dựa trên các đoạn, kèm số thứ tự đoạn đã dùng làm trích dẫn. Không thấy thì nói không có; lọc ngày ra rỗng thì tìm lại không lọc.
- **Nhớ cuộc trò chuyện**: lịch sử mỗi cuộc trò chuyện (một chat Telegram, một phiên trên trang demo) được checkpointer `PostgresSaver` của LangGraph lưu trong Postgres, khởi động lại vẫn nhớ. Bước (1) nhận 4 lượt gần nhất; dài hơn 6 lượt thì các lượt cũ được tóm tắt (một lời gọi mô hình). Hỏi nối tiếp không tốn thêm lời gọi nào: việc viết lại câu hỏi gộp vào bước lập kế hoạch tìm kiếm sẵn có. Telegram có `/moi`, trang demo có nút "Cuộc trò chuyện mới" để bắt đầu lại.

Bộ chấm ([24 câu](evals/memory/questions.json) trên 6 cuộc họp của phần biên bản, gồm câu cần ghép hai cuộc họp, câu lọc "tuần trước", và 3 câu không có trong các cuộc họp):

| Agent (gpt-6-luna, 2 lượt) | Tìm đúng đoạn | Trả lời đúng | Trích dẫn đúng | Nói "không có" đúng |
| --- | ---: | ---: | ---: | ---: |
| v1 | 100% | 95% | 95% | 100% |
| v2 | 98% | 98% | 98% | 100% |
| v3 (nhớ cuộc trò chuyện, 1 lượt) | 100% | 100% | 100% | 100% |

Hỏi nối tiếp ([10 hội thoại, 29 lượt](evals/memory/conversations.json)): lượt đầu hỏi đầy đủ, các lượt sau hỏi cụt ("Giá bao nhiêu?", "Còn Hoàn Kiếm thì sao?", "Từ khi nào?", "Ai lo vụ sửa máy?"). Câu trả lời liệt kê mọi con số trong các cuộc họp không được tính đúng (`not_keys`).

| Agent (gpt-6-luna, 1 lượt) | Lượt nối tiếp: trả lời đúng | Trích dẫn đúng | Lượt đầu: trả lời đúng |
| --- | ---: | ---: | ---: |
| v2 (mỗi câu đứng riêng) | 79% | 84% | 89% |
| v3 (nhớ cuộc trò chuyện) | **100%** | **100%** | 100% |

- Không có ngữ cảnh, v2 vẫn đúng 79% câu nối tiếp vì kho nhỏ, nhiều chuyện chỉ xuất hiện một lần ("Sửa hết bao nhiêu?" chỉ có một chỗ nói về sửa). Bộ đầu tiên (21 lượt) cho v2 tới 86% vì một câu trả lời "kể hết mọi mức giá" vẫn được tính đúng; đã thêm `not_keys` và 3 hội thoại có câu cụt thật sự mơ hồ.
- v2 sai ở đúng những chỗ cần ngữ cảnh: "Còn Hoàn Kiếm thì sao?" trả lời về món mới thay vì doanh thu, "Láng Hạ thì được bao nhiêu?" trả lời tiền sửa máy thay vì số kg cà phê Tết.
- v3 cũng thêm quy tắc "trả lời đúng điều được hỏi, không kể thêm con số khác". Mỗi bản mới chạy 1 lượt trên kho 6 cuộc họp: 100% là trên bộ đề nhỏ, chưa phải bằng chứng chắc.
- Bộ chấm trí nhớ chạy trên database riêng `meety_eval`, không ghi đè dữ liệu demo.

- v1 sai câu "Ai nhận kiểm tra máy xay?": trả lời đúng ý "chưa ai nhận" nhưng đánh dấu là không tìm thấy. v2 thêm quy tắc "chưa ai nhận, chưa quyết cũng là câu trả lời".
- v2 sai 1/2 lượt câu "Giá nhập cà phê hạt": mô hình viết câu tìm "giá nhập cà phê hạt", trùng với quá nhiều đoạn có "cà phê hạt", nên đoạn báo giá "335.000 một kg" rơi khỏi top 6. Kết quả tìm kiếm phụ thuộc vào cách mô hình viết lại câu hỏi.
- Ba cách tìm cho cùng kết quả (recall@3 95%, recall@6 100%) vì kho mới có 34 đoạn. Cần nhiều cuộc họp hơn (thật, hoặc thêm cuộc họp gây nhiễu) mới so được cách nào tốt hơn.
- Thời gian từng lượt nói được dựng từ độ dài câu, vì cuộc họp giả không có ghi âm.

```bash
uv run meety-memory-eval index --yes       # nạp 6 cuộc họp (embedding)
uv run meety-memory-eval retrieval --yes   # so ba cách tìm
uv run meety-memory-eval run --yes         # hỏi agent (câu đơn và hội thoại nối tiếp) và chấm
```

## Từ ghi âm đến biên bản (luồng đầu-cuối)

Tải một file ghi âm lên, Meety chạy cả luồng ([pipeline.py](src/meety/pipeline.py)):

1. **Chép lời có tách người nói** (`gpt-4o-transcribe-diarize`). Mỗi người có một mẫu giọng ngắn (2–10 giây, tối đa 4 người mỗi cuộc họp), nên lượt nói được gắn đúng tên chứ không phải "A", "B". Biên bản cần tên để biết ai nhận việc.
2. **Gộp lượt nói**: bộ chép lời cắt theo khoảng lặng, một câu dài thành nhiều đoạn; các đoạn liền nhau của cùng một người được gộp lại.
3. **Sửa tên riêng** ([glossary.py](src/meety/glossary.py)): "lãng hạ" → "Láng Hạ", "hoàng kiếm" → "Hoàn Kiếm", theo danh sách cửa hàng và món trong dữ liệu công ty. Luật so khắt khe để không sửa nhầm câu thường: tên cửa hàng phải trùng mọi âm tiết khi bỏ dấu, chỉ cho lệch "n" / "ng" ở cuối một âm tiết ("nhu cầu giảm" không thành "nhu Cầu Giấy"); tên món chỉ sửa khi sai dấu thanh ("cà phê đến" không thành "cà phê đen"). Tên người không đưa vào vì "Gia Hân" bỏ dấu trùng "gia hạn".
4. **Viết biên bản** và **lưu vào trí nhớ** (như hai phần trên).

### Ghi âm giả để đo

Chưa có ghi âm cuộc họp thật, nên 6 cuộc họp viết tay của phần biên bản được đọc thành giọng bằng `gpt-4o-mini-tts` ([synth.py](src/meety/bench/synth.py)): mỗi người một giọng cố định, các câu ghép nối nên biết chính xác giây bắt đầu, kết thúc và người nói của từng câu. Tổng 6,9 phút âm thanh, 78 câu.

Câu đưa cho giọng máy đã được viết số thành chữ ([spoken.py](src/meety/spoken.py): "20/01/2027" → "hai mươi tháng một năm hai nghìn không trăm hai mươi bảy"), vì giọng máy đọc sai ngày tháng. Giọng máy sạch, không ồn, không ai nói chồng: kết quả trên bộ này **tốt hơn họp thật**, chỉ dùng để kiểm luồng chạy đúng và so các cách làm với nhau.

### Kết quả chép lời

| Hệ thống | WER | Số liệu đúng | Người nói đúng | Thời gian / độ dài ghi âm |
| --- | ---: | ---: | ---: | ---: |
| gpt-transcribe | 1,8% | 100% | không tách người nói | 0,04 |
| gpt-4o-transcribe-diarize (có mẫu giọng) | 5,9% | 95,5% | 93,5% | 0,34 |

- Mô hình chép lời viết số lúc bằng chữ số, lúc bằng chữ ("một trăm hai mươi ki lô gam"). Lần chấm đầu cho WER 32,8% và số liệu đúng 0% vì bộ chấm chỉ so chữ số. Giờ cả đáp án và bản chép được đổi về cách đọc trước khi so, nên "335.000" và "ba trăm ba mươi lăm nghìn" là một.
- Bản tách người nói chép kém hơn: sai số ("18,2 triệu" → "mười tám bảy hai triệu", "8,5" → "87 năm"), mất tên riêng ("Minh hỏi lại" → "Mình hỏi lại", "Láng Hạ" mất hẳn ở một câu).

### Kết quả cả luồng

Chấm bằng đúng đáp án của phần biên bản và trí nhớ, trên bản chép lời từ ghi âm thay cho bản viết tay (gpt-6-luna, 1 lượt; [kết quả](evals/e2e/results/gpt-6-luna.json)). Trích dẫn được chấm theo giây.

| | Từ văn bản viết tay | Từ ghi âm |
| --- | ---: | ---: |
| Biên bản: kết luận bắt được | 95% | 92% |
| Biên bản: dính bẫy / bịa kết luận | 0 / 0 | 0 / 0 |
| Biên bản: việc cần làm / đúng người | 100% / 100% | 92% / 100% |
| Biên bản: giữ số / số bịa | 100% / 0 | 91% / 2 |
| Trí nhớ: trả lời đúng | 98% | 95% |
| Trí nhớ: trích dẫn đúng / nói "không có" đúng | 98% / 100% | 100% / 100% |

- Cả 2 "số bịa" và câu trả lời sai duy nhất đều do chép lời sai số (18,72 triệu, 87 kg). Biên bản tự ghi cả hai số vào mục "Cần kiểm lại" vì không khớp với các số khác trong họp.
- Việc cần làm bị sót là "Minh hỏi lại giảm 3%": chép lời nghe thành "Mình", nên không còn ai nhận việc.
- Agent phản biện ([.claude/agents/critic.md](.claude/agents/critic.md)) tìm ra 6 lỗi ở bước sửa tên riêng và bộ chấm số (sửa nhầm "nhu cầu giảm", coi "năm" trong "2 năm" là chữ số, "20-25" chặn nhau, không hiểu "59k"...). Đã sửa, thêm 26 test; chấm lại kết quả đã lưu không đổi điểm nào.
- Lần chạy đầu chỉ được 76% câu trả lời đúng. Ba sửa đổi đưa lên 95%: bộ chấm so cả cách đọc số ("31 tháng 12" = "31/12"), prompt dặn viết lại số bằng chữ số, và bước sửa tên riêng.

### Trang demo

`uv run uvicorn meety.api.app:app` rồi mở http://127.0.0.1:8000: tải ghi âm lên và theo dõi tiến độ, xem biên bản và bản chép lời (bấm câu nào thì phát ghi âm từ câu đó), hỏi về các cuộc họp (bấm trích dẫn thì nhảy tới đúng giây), hỏi số liệu kinh doanh (kèm bảng kết quả và câu SQL).

```bash
uv run meety-synth --yes                               # đọc 6 cuộc họp thành giọng (~4.600 ký tự)
uv run meety-bench transcribe --system openai --yes    # chép lời có tách người nói
uv run meety-bench score --detail --write bench/RESULTS.md
uv run meety-e2e run --yes                             # biên bản + trí nhớ từ bản chép lời, chấm
uv run meety-process cuoc_hop.wav --title "Họp tuần" --date 2026-12-14 --speakers Lan Minh --yes
```

`gpt-4o-transcribe-diarize` và `gpt-4o-mini-tts` đã được OpenAI báo ngừng (26/02/2027 và 06/01/2027); khi có mô hình thay thế tách được người nói thì đổi `MEETY_ASR_MODEL` và chạy lại bộ đo.

## Bot dự họp Google Meet

`meety-meet join <link>` mở Chrome bằng tài khoản Google riêng của bot, xin vào họp, gửi lời báo đang ghi âm vào khung chat, ghi âm cả cuộc họp, rồi tự rời khi cuộc họp kết thúc, im lặng quá 5 phút hoặc khi bạn bấm Ctrl+C. Ghi âm đi tiếp vào luồng phía trên: chép lời, biên bản, trí nhớ.

- **Thu âm ngay trong trang** ([capture.js](src/meety/meet/capture.js)): script chèn vào trang trước khi Meet chạy, móc vào `RTCPeerConnection` để lấy từng luồng giọng nói gửi tới bot, trộn lại và ghi bằng `MediaRecorder` (webm/opus 32 kbps, khoảng 14 MB một giờ). Không cần thiết bị âm thanh ảo hay thu tiếng loa. Mỗi giây một đoạn được gửi về Python và ghi nối vào file, nên trình duyệt có sập thì phần đã ghi vẫn còn.
- **Không đụng micrô, camera của máy**: mọi hộp thoại xin quyền bị từ chối, tiếng họp không phát ra loa.
- **Đăng nhập**: Google hay chặn đăng nhập từ trình duyệt bị điều khiển, nên `meety-meet login` mở Chrome thường với profile riêng của bot để bạn tự đăng nhập; bot dùng lại profile đó.
- **Vì sao không dùng API chính thức**: Meet Media API (lấy âm thanh trực tiếp) chỉ có bản thử nghiệm, đã đóng đăng ký và được báo sẽ ngừng; Meet REST API chỉ trả bản ghi sau họp và cần Workspace trả phí.

Giới hạn và rủi ro:

- Google lọc bot ở phòng chờ: người không có trong lời mời dễ bị xếp vào hàng "đáng ngờ" và bị từ chối nếu chủ phòng không tự cho vào. Hãy mời email của bot vào lịch họp.
- Tài khoản bot có thể bị Google khoá. Dùng tài khoản riêng cho bot, không dùng tài khoản chính.
- Giao diện Meet đổi thường xuyên: mọi chữ trên nút mà bot dựa vào nằm ở `TEXT` trong [bot.py](src/meety/meet/bot.py) (tiếng Anh và tiếng Việt). Nên đặt ngôn ngữ tài khoản bot là English.
- Test chạy trong Chromium thật nhưng trên trang giả: kiểm được việc thu âm WebRTC (file có tiếng, không im lặng) và luồng vào họp, báo ghi âm, rời họp.

```bash
uv sync --extra meet
uv run playwright install chromium     # cho test; bot dùng Chrome cài sẵn trên máy
uv run meety-meet login                # tự đăng nhập tài khoản Google của bot
uv run meety-meet join https://meet.google.com/abc-defg-hij --title "Họp tuần" --speakers Lan Minh --yes
```

Chưa có tài khoản cho bot thì thử vào như khách: `meety-meet join <link> --guest "Meety (ghi biên bản)"`. Bot dùng một profile Chrome trống (xoá sau khi họp), gõ tên rồi chờ chủ phòng duyệt. Cuộc họp tạo từ Gmail cá nhân thường cho khách xin vào, nhưng Meet hay chặn trình duyệt tự động theo cách này.

## Telegram

Bot Telegram để hỏi Meety ngoài cuộc họp và nhận biên bản ngay khi xử lý xong ([telegram/](src/meety/telegram)). Bot chạy long polling, không cần địa chỉ công khai.

1. Trong Telegram, nhắn [@BotFather](https://t.me/BotFather) lệnh `/newbot`, đặt tên, nhận token.
2. Điền vào `.env` (không commit file này):
   - `MEETY_TELEGRAM_BOT_TOKEN`: token vừa nhận.
   - `MEETY_TELEGRAM_CHAT_IDS`: các chat được dùng bot, cách nhau bằng dấu phẩy (nhóm có mã âm). Chưa biết mã thì chạy bot, nhắn `/start`: bot từ chối và báo mã chat của bạn.
3. `uv run meety-telegram`

| Lệnh | Việc |
|---|---|
| `/hoi <câu hỏi>` | hỏi về các cuộc họp trước, trả lời kèm nguồn (cuộc họp, đúng giây); hỏi nối tiếp được ("/hoi còn Cầu Giấy thì sao?") |
| `/moi` | quên các câu hỏi trước, bắt đầu cuộc trò chuyện mới |
| `/so <câu hỏi>` | hỏi số liệu kinh doanh, kèm bảng ngắn (Text-to-SQL, chỉ đọc) |
| `/hop` | các cuộc họp gần đây và mã |
| `/bienban <mã>` | biên bản một cuộc họp |

Bot chỉ trả lời các chat trong danh sách vì có dữ liệu công ty và mỗi câu hỏi tốn tiền gọi mô hình; danh sách trống thì từ chối hết. Khi đã có token và danh sách chat, `meety-process` và trang demo tự gửi biên bản tới các chat đó sau mỗi cuộc họp; gửi lỗi chỉ ghi log, cuộc họp vẫn được lưu. Bot Google Meet (`meety-meet join ... --yes`) xử lý ghi âm qua `meety-process` nên cũng tự gửi biên bản; luồng khác gọi `finish_meeting(..., on_done=minutes_notifier())`.

## Công nghệ dự kiến

Python, FastAPI, python-telegram-bot, Playwright, OpenAI Realtime / faster-whisper, LangGraph, PostgreSQL + pgvector, Docker Compose, GitHub Actions.

## Cấu trúc thư mục

```
src/meety/
  meet/     bot vào Google Meet, thu âm WebRTC trong trang
  asr/      chép lời trực tiếp và chép lại
  agent/    trả lời: agent LangGraph, kiểm tra và chạy SQL, bộ chấm
  minutes/  biên bản sau họp và bộ chấm
  company/  schema và dữ liệu chuỗi cà phê giả lập
  memory/   trí nhớ cuộc họp: lưu, tìm kết hợp, trả lời có trích dẫn, bộ chấm
  api/      FastAPI và trang demo
  telegram/ bot Telegram: hỏi đáp, gửi biên bản sau họp
  bench/    chỉ số chấm chép lời (WER, số liệu đúng), tạo ghi âm giả
  pipeline.py  luồng ghi âm → chép lời → biên bản → trí nhớ
  glossary.py  sửa tên riêng chép sai dấu
  spoken.py    đổi số sang cách đọc tiếng Việt
  e2e.py       chấm cả luồng từ ghi âm
bench/      dữ liệu và kết quả bộ đo chép lời (ghi âm không vào git)
evals/      bộ chấm Text-to-SQL, biên bản, trí nhớ; kết quả từng lượt
tests/
```

## Chạy thử

Cần [uv](https://docs.astral.sh/uv/) và Docker.

```bash
cp .env.example .env              # điền MEETY_OPENAI_API_KEY
docker compose up -d db           # Postgres ở cổng 5433
uv sync
uv run meety-seed                 # nạp dữ liệu chuỗi cà phê giả lập
uv run pytest                     # test dùng database riêng meety_test
uv run meety-sql-eval --set hard check     # chạy thử mọi câu SQL đáp án
uv run meety-sql-eval --set heldout2 run --yes --workers 12   # đo trên bộ giữ riêng (gọi API, ~1.900 token / câu)
MEETY_TODAY=2026-12-15 uv run uvicorn meety.api.app:app   # trang demo ở http://127.0.0.1:8000
```

## Dữ liệu

Meety chạy trên dữ liệu của một công ty giả lập. Không có dữ liệu thật, khoá API hay ghi âm của người khác trong repo này. Ghi âm của bộ đo là giọng máy đọc các cuộc họp viết tay, tạo lại được bằng `meety-synth`.

## Giấy phép

[MIT](LICENSE)

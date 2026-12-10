# Kết quả Text-to-SQL

| Bộ câu hỏi | Mô hình | Câu × lượt | Tỉ lệ đúng | Ổn định | Theo nhóm | TB / lượt |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| basic | gpt-5.4-mini (v1) | 30 × 1 | 100.0% | — | — | 2.7 giây |
| basic | gpt-5.4-mini (v2) | 30 × 1 | 100.0% | — | — | 2.3 giây |
| basic | gpt-5.4-mini (v3) | 30 × 1 | 100.0% | — | — | 2.2 giây |
| basic | gpt-6-luna (v4) | 30 × 1 | 100.0% | — | — | 3.9 giây |
| hard | gpt-5.4-mini (v1) | 34 × 1 | 91.2% | — | cách viết 100%, không có dữ liệu 100%, nhiều bước 100%, thời gian 80%, từ chối 67% | 2.9 giây |
| hard | gpt-5.4-mini (v2) | 34 × 1 | 82.4% | — | cách viết 100%, không có dữ liệu 50%, nhiều bước 94%, thời gian 80%, từ chối 50% | 2.5 giây |
| hard | gpt-5.4-mini (v3) | 34 × 1 | 97.1% | — | cách viết 100%, không có dữ liệu 100%, nhiều bước 100%, thời gian 100%, từ chối 83% | 2.1 giây |
| hard | gpt-6-luna (v4) | 34 × 1 | 100.0% | — | cách viết 100%, không có dữ liệu 100%, nhiều bước 100%, thời gian 100%, từ chối 100% | 3.5 giây |
| heldout | gpt-4.1-mini (v3) | 250 × 3 | 88.4% | 89% | chỉ tiêu 100%, cách viết 81%, doanh thu 84%, kho, nhập hàng 100%, không có dữ liệu 100%, món 97%, nhân sự 100%, so sánh 74%, từ chối 77%, xếp hạng 86% | 3.0 giây |
| heldout | gpt-5.4-mini (v3) | 250 × 3 | 95.6% | 93% | chỉ tiêu 100%, cách viết 94%, doanh thu 93%, kho, nhập hàng 100%, không có dữ liệu 100%, món 97%, nhân sự 100%, so sánh 95%, từ chối 82%, xếp hạng 100% | 2.0 giây |
| heldout | gpt-5.4-nano (v3) | 250 × 3 | 77.6% | 78% | chỉ tiêu 75%, cách viết 56%, doanh thu 75%, kho, nhập hàng 92%, không có dữ liệu 97%, món 73%, nhân sự 100%, so sánh 65%, từ chối 100%, xếp hạng 63% | 2.3 giây |
| heldout | gpt-5.4 (v3) | 250 × 3 | 97.3% | 97% | chỉ tiêu 100%, cách viết 94%, doanh thu 89%, kho, nhập hàng 94%, không có dữ liệu 100%, món 100%, nhân sự 100%, so sánh 96%, từ chối 100%, xếp hạng 100% | 3.0 giây |
| heldout | gpt-6.1-terra (v3) | 250 × 3 | 99.2% | 100% | chỉ tiêu 100%, cách viết 100%, doanh thu 100%, kho, nhập hàng 91%, không có dữ liệu 100%, món 100%, nhân sự 100%, so sánh 100%, từ chối 100%, xếp hạng 100% | 5.1 giây |
| heldout2 | gpt-6-luna (v3) | 250 × 1 | 100.0% | — | chỉ tiêu 100%, cách viết 100%, doanh thu 100%, kho, nhập hàng 100%, không có dữ liệu 100%, món 100%, nhân sự 100%, so sánh 100%, từ chối 100%, xếp hạng 100% | 3.0 giây |
| heldout2 | gpt-6-luna (v4) | 250 × 1 | 100.0% | — | chỉ tiêu 100%, cách viết 100%, doanh thu 100%, kho, nhập hàng 100%, không có dữ liệu 100%, món 100%, nhân sự 100%, so sánh 100%, từ chối 100%, xếp hạng 100% | 3.1 giây |

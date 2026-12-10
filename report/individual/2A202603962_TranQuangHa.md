# Báo cáo Day 24 · Track 3 · Tran Quang Ha · 2A202603962

Fork: https://github.com/tranha1764/K5-L3B-Track3-Day24-TranQuangHa-2A202603962-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: (xem mã commit tạo mục 0 này trong `git log` trước lần chạy `fault=...` đầu tiên)

Cơ sở tính toán trước khi chạy thí nghiệm: trên bộ 100 case ở lần chạy kiểm thử phát triển không lỗi (`--note "dev"`), `workflow.solve_case` tạo tổng cộng `requests = 342` lời gọi MCP logic (trung bình `3,42` lời gọi/case, không có lời gọi trùng nên `cache_hits = 0`). `ResilientGateway` sử dụng `RetryPolicy(max_attempts=3)` (tức tối đa 1 lần gọi đầu + 2 lần retry cho lỗi tạm thời `503 service unavailable, try again`). Với xác suất lỗi độc lập $F$ trên mỗi `server_call`:
- Kỳ vọng số lần retry trên một request là $F + F^2$, nên trên $342$ requests kỳ vọng xấp xỉ $342 \times (F + F^2)$.
- Một request chỉ thất bại hoàn toàn (ném `GatewayError(transient)` và làm case rơi vào `fallback_cases`) khi cả 3 lần gọi liên tiếp đều gặp lỗi 503, có xác suất $F^3$.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503 ($F = 0$), cả 342 lời gọi đều thành công ngay ở lần thử đầu tiên (`server_calls = requests = 342`), không kích hoạt retry hay fallback. |
| `fault=0.05` | `15 – 22` (kỳ vọng `~18`) | `0` (xác suất có 1 case rất thấp) | Với $F = 0,05$, kỳ vọng số lần retry là $342 \times (0,05 + 0,05^2) \approx 18,0$. Xác suất một request thất bại cả 3 lần thử chỉ là $0,05^3 = 0,000125$, nên kỳ vọng số lỗi không cứu được trên toàn bộ 342 requests chỉ khoảng $342 \times 0,000125 \approx 0,043 \ll 1$; cơ chế retry che được hầu hết lỗi tạm thời. |
| `fault=0.2` | `70 – 95` (kỳ vọng `~82`) | `2 – 4` (kỳ vọng `~3`) | Với $F = 0,20$, kỳ vọng retry lý thuyết trên 342 requests là $342 \times (0,20 + 0,20^2) \approx 82,1$ (thực tế có thể thấp hơn đôi chút nếu vài case bị lỗi ngay từ bước gọi tool đầu nên dừng sớm). Xác suất thất bại cả 3 lần thử tăng theo bậc ba lên $0,20^3 = 0,008$, khiến xác suất một case (trung bình `3,42` tool calls) có ít nhất một tool hết quota retry là $1 - (1 - 0,008)^{3,42} \approx 2,7\%$, tương ứng kỳ vọng khoảng `3` case rơi về `fallback_cases`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

Không thực hiện phần bonus.

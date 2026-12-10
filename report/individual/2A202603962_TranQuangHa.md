# Báo cáo Day 24 · Track 3 · Tran Quang Ha · 2A202603962

Fork: https://github.com/tranha1764/K5-L3B-Track3-Day24-TranQuangHa-2A202603962-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `047f289` (`2026-12-10T23:19:01+07:00`, tức `2026-12-10T16:19:01Z` — trước lần chạy thí nghiệm đầu tiên `fault=0` lúc `2026-12-10T16:19:30Z`).

Cơ sở tính toán trước khi chạy thí nghiệm: trên bộ 100 case ở lần chạy kiểm thử phát triển không lỗi (`--note "dev"`), `workflow.solve_case` tạo tổng cộng `requests = 342` lời gọi MCP logic (trung bình `3,42` lời gọi/case, không có lời gọi trùng nên `cache_hits = 0`). `ResilientGateway` sử dụng `RetryPolicy(max_attempts=3)` (tức tối đa 1 lần gọi đầu + 2 lần retry cho lỗi tạm thời `503 service unavailable, try again`). Với xác suất lỗi độc lập $F$ trên mỗi `server_call`:
- Kỳ vọng số lần retry trên một request là $F + F^2$, nên trên $342$ requests kỳ vọng xấp xỉ $342 \times (F + F^2)$.
- Một request chỉ thất bại hoàn toàn (ném `GatewayError(transient)` và làm case rơi vào `fallback_cases`) khi cả 3 lần gọi liên tiếp đều gặp lỗi 503, có xác suất $F^3$.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503 ($F = 0$), cả 342 lời gọi đều thành công ngay ở lần thử đầu tiên (`server_calls = requests = 342`), không kích hoạt retry hay fallback. |
| `fault=0.05` | `15 – 22` (kỳ vọng `~18`) | `0` (xác suất có 1 case rất thấp) | Với $F = 0,05$, kỳ vọng số lần retry là $342 \times (0,05 + 0,05^2) \approx 18,0$. Xác suất một request thất bại cả 3 lần thử chỉ là $0,05^3 = 0,000125$, nên kỳ vọng số lỗi không cứu được trên toàn bộ 342 requests chỉ khoảng $342 \times 0,000125 \approx 0,043 \ll 1$; cơ chế retry che được hầu hết lỗi tạm thời. |
| `fault=0.2` | `70 – 95` (kỳ vọng `~82`) | `2 – 4` (kỳ vọng `~3`) | Với $F = 0,20$, kỳ vọng retry lý thuyết trên 342 requests là $342 \times (0,20 + 0,20^2) \approx 82,1$ (thực tế có thể thấp hơn đôi chút nếu vài case bị lỗi ngay từ bước gọi tool đầu nên dừng sớm). Xác suất thất bại cả 3 lần thử tăng theo bậc ba lên $0,20^3 = 0,008$, khiến xác suất một case (trung bình `3,42` tool calls) có ít nhất một tool hết quota retry là $1 - (1 - 0,008)^{3,42} \approx 2,7\%$, tương ứng kỳ vọng khoảng `3` case rơi về `fallback_cases`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- **Ở điều kiện `fault=0` và `fault=0.2`, dự đoán khớp hoàn toàn với thực nghiệm**: tại `fault=0`, cả hai chỉ số `retries = 0` và `fallback_cases = 0` khớp tuyệt đối; tại `fault=0.2`, thực tế đo được `retries = 88` (nằm trong khoảng dự đoán `70 – 95`) và `fallback_cases = 4` (nằm đúng cận trên của khoảng dự đoán `2 – 4`), đồng thời chỉ số `requests` giảm từ `342` (ở `fault=0`) xuống `337` (ở `fault=0.2`) đúng như cơ chế dừng sớm đã tiên lượng (4 case bị lỗi giữa chừng làm bỏ qua `5` lời gọi MCP phía sau: `L3A_MOCK_048` lỗi ngay ở `get_order` bỏ qua `3` lời gọi sau, `L3A_MOCK_001` và `L3A_MOCK_098` lỗi ở `get_payments` bỏ qua mỗi case `1` lời gọi `get_policy`, còn `L3A_MOCK_086` lỗi ở bước cuối `get_policy` nên bỏ qua `0` lời gọi).
- **Chỗ lệch duy nhất nằm ở chỉ số `retries` tại điều kiện `fault=0.05`**: thực tế ghi nhận `retries = 13`, thấp hơn `2` đơn vị so với cận dưới khoảng dự đoán `15 – 22` (và thấp hơn kỳ vọng lý thuyết `18,0` là `5,0` lần retry), trong khi `fallback_cases = 0` vẫn đúng hoàn toàn. Nguyên nhân cơ chế của độ lệch này là **phương sai mẫu hữu hạn của biến ngẫu nhiên nhị thức (Binomial sampling variance)** trên một lần chạy đơn lẻ không cố định seed của bộ sinh số giả ngẫu nhiên `random.Random()` trong `EvidenceService`: với `server_calls = 355` và xác suất lỗi mỗi lần gọi $F = 0,05$, số lỗi 503 sinh ra tuân theo phân phối $\text{Binomial}(355; 0,05)$ có kỳ vọng $\mu = 17,75$ và độ lệch chuẩn $\sigma = \sqrt{355 \times 0,05 \times 0,95} \approx 4,11$. Giá trị thực tế `13` lần lỗi (tương ứng `13` lần retry vì `failures = 0`) nằm cách kỳ vọng chỉ $-1,16\sigma$, hoàn toàn bình thường về mặt thống kê; khoảng dự đoán ban đầu `15 – 22` được đặt quá hẹp quanh kỳ vọng (chỉ khoảng $\pm 1\sigma$) nên chưa bao phủ hết biên dao động ngẫu nhiên $\pm 2\sigma$ (`10 – 26`).

## 1. Thí nghiệm độ bền

Số lấy trực tiếp từ `results/runs.csv` (ngoài 3 dòng thí nghiệm dưới đây, `results/runs.csv` còn lưu dòng kiểm thử phát triển `note=dev` trước khi commit dự đoán và dòng chốt nộp bài `note=final` không tiêm lỗi sau thí nghiệm, cả hai đều có `requests = 342`, `server_calls = 342`, `retries = 0`, `failures = 0`, `fallback_cases = 0`):

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `f1cde00aad46` | `342` | `342` | `0` | `0` | `0` |
| `fault=0.05` | `f1cde00aad46` | `342` | `355` | `13` | `0` | `0` |
| `fault=0.2` | `f1cde00aad46` | `337` | `425` | `88` | `4` | `4` |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- **Retry che được lỗi tới mức `fault` nào?**
  - Xét trên hai metric `failures` và `fallback_cases`: ở điều kiện `fault=0.05`, cơ chế retry giới hạn `max_attempts = 3` che được **100% lỗi tạm thời**, giữ `failures = 0` và `fallback_cases = 0` trên cả `100` case (ngang bằng `fallback_cases = 0` ở điều kiện chuẩn `fault=0`), dù hệ thống đã phải xử lý `retries = 13` lần thử lại (tăng thêm `13` lần so với `retries = 0` ở `fault=0`).
  - Khi nâng tỷ lệ tiêm lỗi lên điều kiện `fault=0.2`, cơ chế retry không còn che được toàn bộ lỗi: mặc dù `ResilientGateway` đã thực hiện `retries = 88` lần thử lại (cao gấp `6,77` lần so với `retries = 13` ở `fault=0.05`) và cứu thành công `96/100` case, vẫn xuất hiện `failures = 4` lời gọi vượt ngưỡng 3 lần thử liên tiếp, dẫn đến `fallback_cases = 4` (tăng từ `0` case ở `fault=0.05` lên `4` case ở `fault=0.2`). Như vậy, với `max_attempts = 3`, retry che chắn trọn vẹn ở vùng lỗi thấp (`fault=0.05`, xác suất lọt lưới $F^3 = 0,0125\%$) nhưng bắt đầu để lọt lỗi sang fallback ở vùng lỗi cao (`fault=0.2`, xác suất lọt lưới $F^3 = 0,8\%$ trên mỗi request).
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?**
  - Về cơ chế trong `resilience.py`: metric `requests` chỉ tăng `1` lần khi agent gọi `ResilientGateway.call()` cho một yêu cầu logic `(case_id, tool_name, arguments)`, trong khi metric `server_calls` tăng thêm `1` ở **mỗi vòng lặp thử gọi thực sự xuống MCP server** bên trong `_call_with_retry()`. Do workflow không gọi trùng cùng một `(case_id, tool, args)` trong một case (`cache_hits = 0` ở cả ba điều kiện `fault=0`, `fault=0.05`, `fault=0.2`), mỗi lần thử đầu tiên đóng góp `1` `server_call` cho `1` `request`, còn mỗi lần retry sau lỗi 503 tạm thời phát sinh thêm đúng `1` `server_call` mà không làm tăng `requests`. Do đó đẳng thức bất biến khi `cache_hits = 0` là `server_calls - requests = retries`.
  - Cụ thể bằng số đo: ở điều kiện `fault=0`, `server_calls = 342` bằng đúng `requests = 342` (chênh lệch `0`, khớp `retries = 0`). Ở điều kiện `fault=0.05`, `server_calls = 355` lớn hơn `requests = 342` đúng **`13` lần gọi** (`355 - 342 = 13`, khớp chính xác `retries = 13`, tương ứng mức tăng `+3,80%` số lượt gọi tới server). Ở điều kiện `fault=0.2`, `server_calls = 425` lớn hơn `requests = 337` đúng **`88` lần gọi** (`425 - 337 = 88`, khớp chính xác `retries = 88`, tương ứng mức tăng `+26,11%` tải gọi server trên số request thực hiện).
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?**
  - Ở điều kiện `fault=0.2`, có đúng `4` case bị rơi vào `fallback_cases` là:
    1. `L3A_MOCK_001`: lỗi `get_payments [transient] after 3 attempt(s)`.
    2. `L3A_MOCK_048`: lỗi `get_order [transient] after 3 attempt(s)`.
    3. `L3A_MOCK_086`: lỗi `get_policy [transient] after 3 attempt(s)`.
    4. `L3A_MOCK_098`: lỗi `get_payments [transient] after 3 attempt(s)`.
  - Ảnh hưởng trực tiếp tới kết luận (so sánh output của 4 case này ở điều kiện `fault=0.2` với điều kiện không lỗi `fault=0` / `final`):
    - Cả `4` case vốn đều có lỗi nghiệp vụ thật cần bồi hoàn (`case_status = "action_required"`, `confidence = 0.95` ở `fault=0`): `L3A_MOCK_001` là `canceled_order_paid` cần hoàn `recommended_refund_brl = 56.47 BRL`; `L3A_MOCK_048` là `late_delivery_logistics` cần hoàn phí vận chuyển `recommended_refund_brl = 15.43 BRL`; `L3A_MOCK_086` là `canceled_order_paid` cần hoàn `recommended_refund_brl = 49.34 BRL`; `L3A_MOCK_098` là `duplicate_charge` cần hoàn khoản thu trùng `recommended_refund_brl = 46.34 BRL`.
    - Khi bị fallback ở `fault=0.2`, CLI (`fallback.py`) chặn không cho tiến trình dừng và không bịa dữ liệu, nhưng phải hạ cấp cả `4` case về `primary_issue = "insufficient_evidence"`, `case_status = "needs_investigation"`, giảm `confidence` từ `0.95` xuống `0.2`, hạ `recommended_refund_brl` về `0 BRL`, để trống `evidence_refs = []` và chuyển `resolution_actions` thành `["ESCALATE_TO_MANUAL_REVIEW"]`. Về vận hành, fallback giúp `96` case còn lại chạy tiếp an toàn; nhưng về chấm điểm tự động, 4 case fallback này thiếu `required_evidence` nên sẽ bị cổng cứng (`missing_required_evidence`) chấm `0` điểm nếu không chạy lại bản `final` ở `fault=0`.

## 2. Naive so với resilient (`day24 simulate`)

Bảng kết quả chạy trực tiếp lệnh `day24 simulate`:

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Phân tích kịch bản `naive` bị crash và gọi trùng cùng cơ chế sửa lỗi trong `resilience.py`:

- **Kịch bản `naive` bị CRASH (`server_503_twice` và `full_outage`)**:
  - Ở kịch bản `server_503_twice`, khi `get_order` trả lỗi tạm thời `503 service unavailable` trong 2 lần gọi đầu, chế độ `naive` dừng ngay lập tức với `outcome = CRASH` chỉ sau `server_calls = 1` lần gọi. Ngược lại, chế độ `resilient` đạt `outcome = OK` với `server_calls = 4` và `retries = 2` nhờ hàm `classify(exc)` trong `resilience.py` nhận diện từ khoá `"503"` / `"unavailable"` thuộc `TRANSIENT_MARKERS` → gán `ErrorKind.TRANSIENT`, sau đó `ResilientGateway._call_with_retry()` thực hiện thử lại tối đa `RetryPolicy.max_attempts = 3` lần kèm thời gian chờ tăng mũ và nhiễu ngẫu nhiên (`RetryPolicy.delay()`).
  - Khi lỗi kéo dài vượt ngưỡng thử lại như ở kịch bản `full_outage` (10 lần 503 liên tiếp), chế độ `naive` bị `outcome = CRASH` làm chết toàn bộ batch, trong khi chế độ `resilient` dừng đúng ở `max_attempts = 3` trên tool lỗi (tổng `server_calls = 4`: 1 lần `get_order` thành công + 3 lần thử `get_payments`, `retries = 2`), ném `GatewayError(ErrorKind.TRANSIENT)` có kiểm soát để tầng bọc chuyển sang `outcome = FALLBACK` (`insufficient_evidence_output`), giữ nguyên `evidence_ref` của `get_order` đã thu được trước đó mà không bịa thêm dữ liệu.
- **Kịch bản `naive` gọi trùng (`duplicate_calls`)**:
  - Khi 3 agent cùng gọi `get_order` song song rồi gọi tuần tự thêm 1 lần nữa trước khi gọi `get_payments`, chế độ `naive` gửi toàn bộ `server_calls = 5` lượt xuống MCP server (`dedup = 0`), vừa gây tốn quota gọi tool vừa sinh ra 4 `evidence_ref` trùng nội dung trong audit log.
  - Ở chế độ `resilient`, metric `server_calls` giảm từ `5` xuống chỉ còn `2` lượt (giảm `60%` số lời gọi server, đạt `dedup = 3`) nhờ hai cơ chế kết hợp trong `ResilientGateway.call()`: (1) hàm `idempotency_key(case_id, tool_name, arguments)` chuẩn hoá JSON có sắp xếp key rồi băm SHA-256 để sinh khoá định danh duy nhất cô lập theo `case_id`; (2) bảng `_inflight` lưu `asyncio.Future` của lời gọi đang thực thi giúp 2 lời gọi `get_order` song song đi sau gộp chung (`inflight_joins = 2`, chờ trên `asyncio.shield(pending)`), và bảng `_results` lưu cache bản sao sâu (`copy.deepcopy`) giúp lời gọi tuần tự kế tiếp trúng bộ nhớ đệm (`cache_hits = 1`).

## 3. Phân tích 3 case

Toàn bộ số liệu và mã `evidence_ref` dưới đây được trích xuất từ lần chạy chốt `--note "final"` (đóng gói trong `submission/submission.zip`).

### 3.1 Một case `insufficient_evidence`: `L3A_MOCK_007`

- **Lời khách nói (`inputs/L3A_MOCK_007.json`)**: `"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"` (`referenced_order_ids = ["17730abfa8d9d28e57620c6e99043790"]`, `customer_id = null`).
- **Luồng phối hợp Agent & MCP Tool**:
  1. `coordinator` phát `task_assigned` (`decision_code = "LOOKUP_ORDER"`) cho `order-agent`.
  2. `order-agent` gọi `get_order(case_id="L3A_MOCK_007", order_id="17730abfa8d9d28e57620c6e99043790")`. MCP server trả về `evidence_ref = "ev_MOCK_yra7BnWcaB5RUcwdmPbrVIz-mrpgoY78"` (`domain = "order"`) với `data = {"order_id": "17730abfa8d9d28e57620c6e99043790", "found": false}` và `warnings = ["entity not found in source system"]`.
  3. `order-agent` ghi `tool_result_consumed` cho ref trên và phát `handoff` (`decision_code = "ORDER_NOT_FOUND"`) về `coordinator`.
  4. Vì đơn hàng không tồn tại trong hệ thống nguồn, `coordinator` dừng ngay các nhánh truy vấn phụ (không suy diễn từ lời khách "I paid"), lập bản nháp hạ cấp và chuyển cho `verifier` kiểm tra bất biến (`verification_completed`, `decision_code = "PASS"`).
- **Kết luận & Lý do**:
  - `primary_issue = "insufficient_evidence"`, `case_status = "needs_investigation"`, `confidence = 0.25`.
  - `recommended_refund_brl = 0.0 BRL`, `refund_lines = []`, `affected_entities` rỗng ở cả 5 trường, `responsible_parties = [{"party_type": "unknown", "party_id": null}]`, `resolution_actions = ["ESCALATE_TO_MANUAL_REVIEW"]`.
  - `evidence_refs = ["ev_MOCK_yra7BnWcaB5RUcwdmPbrVIz-mrpgoY78"]`.
  - **Vì sao không phải `unsupported_claim`?** `unsupported_claim` chỉ dùng khi **có** bản ghi thực tế trong hệ thống và dữ liệu đó bác bỏ lời khách (ví dụ đơn đã giao đúng hạn). Ở `L3A_MOCK_007`, bản ghi đơn hàng hoàn toàn vắng mặt (`found = false`); kết quả `ev_MOCK_yra7BnWcaB5RUcwdmPbrVIz-mrpgoY78` chính là **bằng chứng của sự vắng mặt**, buộc hệ thống hạ mức tự tin xuống `confidence = 0.25` (thấp hơn hẳn mức `0.95` của các case đủ dữ liệu) và chuyển con người kiểm tra mã đơn/giao dịch ngân hàng.

### 3.2 Một case có `data_conflicts`: `L3A_MOCK_022`

- **Lời khách nói (`inputs/L3A_MOCK_022.json`)**: `"Order e6b23db78d4473c921fb9315e04b5c0f arrived 11 days late. I want compensation."`
- **Luồng phối hợp Agent, MCP Tool & `evidence_ref`**:
  1. `order-agent` gọi `get_order` → nhận `ev_MOCK_lwHheicTOonQ1HTem-xkOdI97uQ3VfHO`: đơn ở trạng thái `"delivered"`, ghi `order_estimated_delivery_date = "2017-05-12 00:00:00"` và `order_delivered_customer_date = "2017-05-17 09:30:02"` (trễ `5` ngày lịch, khác lời khách khai trễ `11` ngày).
  2. `shipment-agent` gọi `get_shipment` → nhận `ev_MOCK_CFiPqaHqT71p5HZy80wlT4Nqbm30jgh-` (`shipment_id = "shp_11877dc23be99ccb"`, hãng `Jadlog` / `carrier_jadlog`): ghi `handed_to_carrier_at = "2017-05-04 11:36:47"` nhưng `delivered_at = "2017-05-18 18:30:02"` (lệch hơn `1` ngày so với mốc `2017-05-17 09:30:02` trên bảng `order`!).
  3. Phát hiện xung đột trường ngày giao giữa `order` và `shipment`, `coordinator` giao `policy-agent` gọi `get_policy(topic="data_sources")` → nhận `ev_MOCK_n9R5MZK7UDtB9A7uIb3Hr-rJY-ofXTZ6`, quy định `"Carrier tracking (shipment) is authoritative over the order record"`. Hệ thống chọn mốc `2017-05-18` từ `shipment` làm nguồn chuẩn (trễ `6` ngày lịch so với ngày hẹn `2017-05-12`) và ghi nhận vào `data_conflicts` (`field = "delivered_at"`, `sources = ["order", "shipment"]`, `selected_source = "shipment"`, `resolution_code = "SHIPMENT_TRACKING_AUTHORITATIVE"`).
  4. Vì đơn thực sự giao trễ theo ngày lịch (`2017-05-18 > 2017-05-12`), `order-agent` gọi tiếp `get_order_items` → nhận `ev_MOCK_erAoJOr5b0RFrYNbCkGRAFhU-T3yPglq`: đơn gồm `2` mặt hàng (`#1` và `#2`) thuộc **2 seller khác nhau** (`c1d1ebb4745cc43cb6f05e9c8a705c9a` và `cac4c8e7b1ca6252d8f20b2fc1a2e4af`), cả hai đều có `shipping_limit_date = "2017-04-26 21:01:54"`, tổng `freight_value = 32.65 BRL`.
  5. `policy-agent` gọi `get_policy(topic="late_delivery")` → nhận `ev_MOCK_AYYZK_6KRJeYfNwC1DEF-n8WVqp-WLFS` (bồi hoàn tổng `freight_value`; lỗi thuộc seller nếu bàn giao cho hãng vận chuyển sau mốc `shipping_limit_date` muộn nhất).
  6. `verifier` kiểm tra khớp tổng tiền hoàn `32.65 BRL`, quyền sở hữu của cả 2 `seller_id` trong `affected_entities.seller_ids` và 5 `evidence_refs`, phát `verification_completed` (`PASS`).
- **Kết luận**:
  - `primary_issue = "late_delivery_seller"`, `case_status = "action_required"`, `confidence = 0.92` (được điều chỉnh giảm nhẹ `0.03` so với mức `0.95` của case không xung đột để phản ánh bất đồng dữ liệu giữa hai hệ thống nguồn).
  - So sánh đầy đủ ngày giờ bàn giao: `handed_to_carrier_at` (`2017-05-04 11:36:47`) muộn hơn `shipping_limit_date` (`2017-04-26 21:01:54`) của cả hai seller tới gần `8` ngày, nên cả 2 seller đều được ghi vào `responsible_parties`; hoàn đúng tổng phí vận chuyển `recommended_refund_brl = 32.65 BRL` gắn với `entity_id = "e6b23db78d4473c921fb9315e04b5c0f"`.

### 3.3 Một case chưa chắc chắn và hướng cải tiến: `L3A_MOCK_082`

- **Lời khách nói (`inputs/L3A_MOCK_082.json`)**: `"Where is the refund for canceled order ec07c952b2e699cd885db38a3c9362f9?"`
- **Luồng phối hợp Agent, MCP Tool & `evidence_ref`**:
  1. `order-agent` gọi `get_order` → nhận `ev_MOCK_IZFwW-2xLBt59Wuh1H_tC188MukCby4-` (`order_status = "canceled"`).
  2. Do lời khách hỏi trạng thái hoàn tiền, `coordinator` định tuyến tới `refund-agent` gọi `get_refunds` → nhận `ev_MOCK_9Kpvu8k-K02mZGIuzZkYCkO9eOQMXeur`, trả về 1 bản ghi hoàn tiền duy nhất `rf_f18a5320bea10016` có `status = "failed"`, `failure_reason = "issuer_declined"`, `amount = 109.71 BRL`, trỏ tới một mã thanh toán `payment_reference = "pay_faa0604f1fcbbb7e"`.
  3. `policy-agent` gọi `get_policy(topic="refund_sla")` → nhận `ev_MOCK_sQXJm66DCW1CEKSHnvk26zc1iBvVGi-Q` (`"Re-issue the full refund amount; the payment provider failed it."`).
  4. Hệ thống kết luận `primary_issue = "refund_failed"`, `case_status = "action_required"`, `confidence = 0.95`, `recommended_refund_brl = 109.71 BRL` trên `entity_id = "rf_f18a5320bea10016"`, `responsible_parties = [{"party_type": "payment_provider", "party_id": null}]`, `affected_entities.payment_references = ["pay_faa0604f1fcbbb7e"]`.
- **Vì sao chưa hoàn toàn chắc chắn & sẽ sửa thế nào?**
  - Khác với 17/18 case hoàn tiền còn lại chỉ có đúng `1` giao dịch thanh toán gốc, đơn `ec07c952b2e699cd885db38a3c9362f9` của `L3A_MOCK_082` trên thực tế được khách hàng thanh toán bằng **2 lần capture tách biệt** (`7.32 BRL` và `102.39 BRL`, tổng `109.71 BRL`), nhưng bản ghi hoàn tiền `rf_f18a5320bea10016` lại gộp chung cả `109.71 BRL` vào một `payment_reference` duy nhất (`pay_faa0604f1fcbbb7e`) và bị ngân hàng phát hành từ chối (`issuer_declined`).
  - Trong thiết kế hiện tại, để tuân thủ nguyên tắc tối thiểu hoá miền dữ liệu cho nhánh `refund_failed` (chỉ trích dẫn `{order, refund, policy}` nhằm tối ưu điểm F1 precision và tránh phạt forbidden-domain), workflow không gọi thêm `get_payments`. Hệ quả là `affected_entities.payment_references` chỉ chứa `1` mã `pay_faa0604f1fcbbb7e` từ bản ghi refund thay vì liệt kê đủ cả `2` mã capture của đơn, và cũng chưa biết liệu lỗi `issuer_declined` xảy ra do gộp sai `109.71 BRL` vào thẻ chỉ thu `7.32 BRL` (hoặc `102.39 BRL`) hay không.
  - **Cách sửa/cải tiến**: Khi `refund-agent` phát hiện `status == "failed"` với `failure_reason == "issuer_declined"`, cho phép `coordinator` kích hoạt có điều kiện `payment-agent` (`get_payments`) để đối chiếu `refund.amount` (`109.71 BRL`) với mệnh giá từng `payment_reference` gốc (`7.32 BRL` và `102.39 BRL`). Nếu phát hiện lệch mệnh giá do thanh toán chia phần, hệ thống tách `refund_lines` theo đúng mệnh giá từng kênh thanh toán gốc và giảm nhẹ `confidence` từ `0.95` xuống `0.88` để phản ánh rủi ro đối soát cổng thanh toán.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, hệ quả cụ thể đối với kết luận rút ra từ hệ thống và thí nghiệm là:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các nghiệp vụ hoàn tiền (`refunds`), thu tiền trùng (`duplicate_charge`), thu thừa (`payment_mismatch`) và xung đột ngày giao (`data_conflicts`) được sinh nhân tạo với quy tắc sạch, tách biệt từng lỗi đơn lẻ (mỗi đơn trong 100 case chỉ rơi vào đúng 1 lỗi chính). Vì vậy độ chính xác cao trên bộ dữ liệu này chưa chứng minh được hệ thống xử lý tốt dữ liệu vận hành thật vốn thường xảy ra đa lỗi chồng lấp (ví dụ vừa thu thừa vừa giao trễ một phần đơn nhiều kiện, hoàn tiền từng phần hoặc chargeback ngân hàng). |
| Lời khiếu nại sinh từ mẫu câu | Toàn bộ 100 tin nhắn chỉ xoay quanh 18 mẫu câu tiếng Anh rõ nghĩa và luôn kèm sẵn đúng 1 mã đơn trong `referenced_order_ids`, giúp bộ phân loại từ khoá (`_classify_complaint_intent`) định tuyến chính xác 100% mà không cần LLM. Trong thực tế chăm sóc khách hàng (đa ngôn ngữ, viết tắt, sai chính tả, thiếu mã đơn hoặc khách gộp nhiều đơn trong một đoạn chat), bộ định tuyến thuần từ khoá sẽ giảm mạnh độ phủ và bắt buộc phải kết hợp bước phân giải thực thể (entity resolution) cùng mô hình ngôn ngữ có kiểm soát. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi `503` được tiêm độc lập và phân phối đồng nhất (i.i.d. Bernoulli) trên mạng loopback `127.0.0.1` có độ trễ gần bằng `0 ms`, nên xác suất thất bại giảm đẹp theo hàm mũ $F^3$ (`0` case fallback ở `fault=0.05`). Trong hệ phân tán thật, sự cố thường tương quan theo cụm thời gian (correlated outage / cascading timeout kéo dài vài chục giây tới vài phút), khi đó 3 lần retry trong vài giây sẽ cùng thất bại hàng loạt và thậm chí gây bão retry (retry storm) nếu thiếu circuit breaker ở tầng MCP client. |
| Chấm bằng scorer so với đáp án có sẵn | Scorer đánh giá khớp cứng theo schema và tập ràng buộc tĩnh trên một lần chụp dữ liệu, không đo được chi phí nghiệp vụ bất đối xứng ngoài đời thực (ví dụ hoàn nhầm `1.500 BRL` gây thiệt hại tài chính trực tiếp lớn hơn nhiều so với chuyển nhầm một ca `30 BRL` sang nhân viên duyệt tay, hoặc chất lượng giải thích để giữ chân khách hàng khi từ chối hoàn tiền ở ca `valid_split_payment` / `refund_pending`). |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **Công cụ AI đã sử dụng**: Trợ lý lập trình AI Antigravity (mô hình Gemini) hỗ trợ đọc hiểu cấu trúc starter kit, rà soát các ràng buộc schema/rubric, hỗ trợ viết mã nguồn `src/student_agent/workflow.py`, tự động hoá chạy kiểm thử `pytest`/`ruff`/`day24` và tổng hợp bảng số liệu thực nghiệm từ `results/runs.csv` vào báo cáo. Toàn bộ logic phân nhánh 11 loại vấn đề, công thức tính hoàn tiền, kiểm tra bất biến của Verifier và phân tích số liệu đã được kiểm tra đối chiếu trực tiếp với dữ liệu MCP và mã nguồn.
- **Tài liệu đã đọc**: Toàn bộ tài liệu hướng dẫn trong repo (`README.md`, `CHECKPOINTS.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `docs/READING.md`), đặc tả Model Context Protocol (`modelcontextprotocol.io`), bài viết *Timeouts, retries, and backoff with jitter* (AWS Builders' Library) và *Designing robust and predictable APIs with idempotency* (Stripe).
- **Người đã trao đổi**: Làm bài cá nhân độc lập, không sao chép mã nguồn, tệp kết quả hay báo cáo của học viên khác.

## 6. Bonus (nếu làm)

Không thực hiện phần bonus.

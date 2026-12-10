# Architecture Record · Day 24 · Track 3

Tài liệu này mô tả kiến trúc thực tế của hệ thống điều tra khiếu nại thương mại điện tử đa tác tử (Multi-Agent MCP + AI Gateway) được hiện thực trong `src/student_agent/workflow.py` cùng các lớp hạ tầng chịu lỗi của dự án.

## 1. System overview

Hệ thống tiếp nhận từng hồ sơ khiếu nại `inputs/<case_id>.json`, điều phối các tác tử chuyên trách truy xuất bằng chứng qua `ResilientGateway` tới MCP Evidence Gateway (`day24 mock-server`), kiểm chứng chéo tại `verifier`, sau đó xuất kết quả ra `outputs/<case_id>.json`, ghi nhật ký sự kiện quan sát được vào `traces/trace.jsonl` và thống kê vận hành vào `results/runs.csv`.

```mermaid
flowchart TB
    IN["inputs/<case_id>.json"] --> CLI["day24 run (cli.py)<br/>emit case_received / case_finalized"]
    CLI --> COORD["Coordinator (workflow.py)<br/>phân loại lời khiếu nại, điều phối theo nhánh"]

    COORD -- "task_assigned" --> ORD["order-agent<br/>get_order, get_order_items, get_seller"]
    COORD -- "task_assigned" --> PAY["payment-agent<br/>get_payments"]
    COORD -- "task_assigned" --> SHP["shipment-agent<br/>get_shipment"]
    COORD -- "task_assigned" --> REF["refund-agent<br/>get_refunds"]
    COORD -- "task_assigned" --> POL["policy-agent<br/>get_policy"]

    ORD & PAY & SHP & REF & POL -- "gateway.call()" --> RG["ResilientGateway (resilience.py)<br/>idempotency cache · inflight join · bounded retry"]
    RG -- "Streamable HTTP + Bearer MCP_API_KEY" --> MCP["MCP Evidence Gateway<br/>9 tools · per-case scope · audit log"]

    ORD & PAY & SHP & REF & POL -- "tool_result_consumed + handoff" --> COORD
    COORD -- "draft output + CaseContext" --> VER["verifier (_verify_and_finalize)<br/>kiểm tra bất biến & hạ cấp an toàn"]
    VER -- "verification_completed" --> OUT["outputs/<case_id>.json · traces/trace.jsonl"]
```

Nguyên tắc phân tách trung tâm:
- Lời khách hàng (`customer_message`) chỉ dùng để định tuyến nhánh điều tra ban đầu, tuyệt đối không dùng làm dữ liệu kết luận.
- Không tác tử nào đọc tệp dữ liệu cục bộ của server; 100% dữ liệu nghiệp vụ và quy tắc chính sách đều lấy qua giao thức MCP và gắn với `evidence_ref` do server cấp.

## 2. Agent ownership

Mỗi tác tử chỉ được cấp quyền gọi đúng tập MCP tool thuộc miền nghiệp vụ của mình (nguyên tắc đặc quyền tối thiểu — least privilege), tránh truy vấn thừa vào các miền không liên quan như `customer` hoặc `product` khi không phục vụ kết luận:

| Actor | Input | Trách nhiệm & Quyền gọi MCP tool | Output / Handoff (`decision_code`) |
| --- | --- | --- | --- |
| `coordinator` | `case` (`case_id`, `referenced_order_ids`, `customer_message`, `received_at`) | Không gọi MCP tool. Phân loại sơ bộ nhóm khiếu nại bằng luật từ khoá (`_classify_complaint_intent`), giao việc theo thứ tự cho các specialist, tổng hợp kết quả thành bản nháp output. | Phát `task_assigned` tới specialist; chuyển bản nháp cho `verifier`. |
| `order-agent` | `case_id`, `order_id` (và `seller_id` từ item của đơn `unavailable` nếu có) | Chỉ được gọi `get_order`, `get_order_items`, và `get_seller` (chỉ khi đơn `unavailable` có bản ghi item chứa `seller_id`). Xác minh sự tồn tại của đơn, trạng thái đơn, danh sách mặt hàng, tổng `price + freight_value`, và mốc `shipping_limit_date`. | `ORDER_FOUND`, `ORDER_NOT_FOUND`, `ITEMS_FOUND`, `NO_ITEMS_RECORDED`, `SELLER_FOUND`. |
| `payment-agent` | `case_id`, `order_id` | Chỉ được gọi `get_payments`. Thu thập danh sách các lần `captured`, đối chiếu `authorization_id` và tổng tiền thu với giá trị đơn hàng để phát hiện thu trùng, thu thừa hoặc thanh toán chia nhiều phần hợp lệ. | `PAYMENTS_ANALYZED` kèm danh sách bản ghi thanh toán và `evidence_ref`. |
| `shipment-agent` | `case_id`, `order_id` | Chỉ được gọi `get_shipment`. Kiểm tra vận đơn, hãng vận chuyển (`carrier_id`), thời điểm bàn giao `handed_to_carrier_at`, ngày giao thực tế `delivered_at` và ngày dự kiến giao `estimated_delivery_date`. | `SHIPMENT_FOUND` hoặc `SHIPMENT_NOT_FOUND` kèm dữ liệu vận chuyển và `evidence_ref`. |
| `refund-agent` | `case_id`, `order_id` | Chỉ được gọi `get_refunds`. Kiểm tra các yêu cầu hoàn tiền đã phát hành, trạng thái `pending` (đối chiếu `received_at` với `expected_by`) hoặc `failed` (`failure_reason`). | `REFUNDS_FOUND` hoặc `NO_REFUNDS_FOUND` kèm danh sách refund và `evidence_ref`. |
| `policy-agent` | `case_id`, `topic` (`refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources`) | Chỉ được gọi `get_policy(topic)`. Truy xuất quy tắc bồi hoàn, SLA xử lý hoàn tiền, quy định phân định lỗi giao trễ và quy tắc chọn nguồn dữ liệu chuẩn khi xung đột. | Phát `policy_decided` và `handoff` (`POLICY_<TOPIC>_APPLIED`) kèm nội dung policy và `evidence_ref`. |
| `verifier` | `CaseContext` (tập thực thể hợp lệ & `consumed_refs`), bản nháp `draft` | Không gọi MCP tool. Kiểm tra chéo tất cả bất biến về schema, phạm vi thực thể, quyền sở hữu bằng chứng, tổng tiền hoàn, tính nhất quán hành động/trách nhiệm và ngưỡng `confidence`. | Phát `verification_completed` với `PASS` hoặc hạ cấp về `insufficient_evidence` (`DEGRADED_<REASON>`). |

## 3. Giao tiếp giữa các agent

- **Cấu trúc ngữ cảnh chung theo từng hồ sơ (`CaseContext`)**: Mỗi lần gọi `solve_case` khởi tạo một đối tượng `CaseContext` độc lập gắn chặt với `case_id` hiện tại. `CaseContext` đóng vai trò sổ cái (ledger) lưu danh sách `consumed_refs` và các tập thực thể đã xác thực từ bằng chứng (`known_orders`, `known_items`, `known_sellers`, `known_payments`, `known_shipments`, `known_refunds`).
- **Luồng giao việc một chiều, hữu hạn (DAG), không vòng lặp**:
  1. `coordinator` luôn giao `LOOKUP_ORDER` cho `order-agent` trước tiên. Nếu `found=false`, quy trình dừng nhánh chuyên môn và chuyển thẳng sang `verifier` với kết luận `insufficient_evidence`.
  2. Nếu đơn tồn tại, `coordinator` định tuyến theo trạng thái đơn và nhóm khiếu nại (`refund_inquiry` → `refund-agent`; đơn `canceled`/`unavailable` → `order-agent` + `payment-agent`; khiếu nại `payment` → `order-agent` + `payment-agent`; khiếu nại `delivery` → `shipment-agent`, và chỉ gọi thêm `get_order_items` qua `order-agent` khi xác nhận đơn thực sự giao trễ theo ngày lịch).
  3. Mỗi nhánh gọi `policy-agent` đúng 1 lần cho chủ đề chính sách tương ứng (và gọi thêm `topic="data_sources"` nếu phát hiện lệch ngày giao giữa `order` và `shipment`). Số bước giao tiếp của một hồ sơ bị chặn trên chặt ở tối đa 5 lời gọi MCP, loại bỏ hoàn toàn nguy cơ lặp vô hạn.
- **Quy ước ghi Trace**: Mọi tương tác giữa các agent chỉ ghi các trường quan sát được (`event_type`, `actor`, `target`, `decision_code`, `tool_name`, `evidence_refs`), tuyệt đối không ghi nội dung suy luận nội bộ, lời nhắn khách hàng hay dữ liệu nhạy cảm.

## 4. Evidence lifecycle

1. **Xác thực hợp đồng ngay tại biên MCP (`mcp_gateway.py`)**: Mọi phản hồi từ MCP server đều được `EvidenceGateway.call()` kiểm tra tức thời bằng JSON Schema `contracts/schemas/mcp-evidence-response-v1.schema.json` (`schema_version="day24-mcp-evidence-v1"`, định dạng `evidence_ref`, `result_hash`, `domain`, `data`). Phản hồi sai hợp đồng bị chặn ngay lập tức dưới dạng `ErrorKind.INVALID_RESPONSE`.
2. **Định danh Idempotency cô lập theo `case_id` (`resilience.py`)**: Khoá `idempotency_key(case_id, tool_name, arguments)` băm SHA-256 trên bộ ba chuẩn hoá có chứa `case_id`. Các yêu cầu trùng trong cùng một case nhận bản sao sâu (`copy.deepcopy`) từ bộ nhớ đệm hoặc gộp vào cùng một `Future` đang bay (`_inflight`). Ngay khi kết thúc mỗi case, `cli.py` gọi `gateway.forget_case(case_id)` trong khối `finally` để xoá sạch cache của case đó, đảm bảo không bao giờ tái sử dụng `evidence_ref` chéo giữa hai case.
3. **Liên kết 1-1 giữa tiêu thụ bằng chứng và đầu ra (`CaseContext.consume`)**: Ngay khi một specialist nhận và sử dụng dữ liệu từ MCP tool, hàm `ctx.consume(actor, tool_name, evidence)` lập tức ghi `evidence_ref` vào `ctx.consumed_refs` đồng thời phát sự kiện `tool_result_consumed` lên trace. Chỉ những `evidence_ref` thực sự đóng góp vào kết luận mới được đưa vào `output["evidence_refs"]`, đảm bảo đối khớp 100% giữa `output["evidence_refs"]`, các sự kiện `tool_result_consumed` trong trace và bản ghi provenance của server.
4. **Bằng chứng của sự vắng mặt (`found=false`)**: Khi đơn hàng không tồn tại trong hệ thống nguồn, MCP server vẫn cấp một `evidence_ref` hợp lệ kèm `data.found=false`. `order-agent` tiêu thụ và trích dẫn chính `evidence_ref` này để chứng minh cho kết luận `insufficient_evidence`.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 (`"503 service unavailable, try again"`) | Có: tối đa 3 lần (`max_attempts=3`), exponential backoff (`base_delay=0.5s`, `max_delay=8.0s`) + jitter `±25%`, `call_timeout=60s` (`resilience.py`) | Hết 3 lần thử thì ném `GatewayError(transient)`; CLI bắt lỗi để không làm dừng 99 case còn lại và xuất `insufficient_evidence` (`confidence=0.2`, hoàn `0 BRL`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found (lỗi mức transport/tool khớp `NOT_FOUND_MARKERS`, hoặc entity trả `data.found=false`) | Không: lỗi `ErrorKind.NOT_FOUND` không retry và được negative-cache theo idempotency key | Nếu `get_order` trả `data.found=false`, `workflow.py` trả `insufficient_evidence` (`confidence=0.25`) kèm ref vắng mặt; nếu tool ném lỗi `not_found`, CLI fallback an toàn | `ORDER_NOT_FOUND` + `PASS` (khi có evidence `found=false`) hoặc `FALLBACK_TOOL_NOT_FOUND` |
| Truy cập ngoài phạm vi case (`"... outside the scope of case ..."`) | Không: phân loại `ErrorKind.INVALID_REQUEST` và negative-cache | Chỉ truy vấn `order_id` từ `referenced_order_ids` và `seller_id` trích trực tiếp từ `get_order_items` đã xác thực; nếu vẫn phát sinh lỗi thì rơi về fallback an toàn | `FALLBACK_TOOL_INVALID_REQUEST` |
| Response sai evidence contract | Không: phân loại `ErrorKind.INVALID_RESPONSE` | Từ chối dữ liệu hỏng, hạ cấp hồ sơ về `insufficient_evidence`, hoàn `0 BRL` | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua danh sách provider, đi kèm `CircuitBreaker` (`threshold=3`, `cooldown=30s`) (`llm_gateway.py`) | Bắt buộc rơi về hàm phân loại bằng luật xác định (`rule_fallback`); hệ thống mặc định vận hành ở chế độ rules-only (`LLM_PROVIDER=""`) nên hoàn toàn miễn nhiễm lỗi LLM | Không ghi prompt/output LLM vào trace |
| Source conflict (`order.order_delivered_customer_date != shipment.delivered_at`) | Không (đây là xung đột dữ liệu giữa hai hệ thống nguồn, không phải lỗi mạng) | `policy-agent` gọi `get_policy(topic="data_sources")`, chọn nguồn chuẩn `shipment` theo chính sách, ghi nhận bản ghi vào `data_conflicts` (`selected_source="shipment"`) và giảm nhẹ `confidence` từ `0.95` xuống `0.92` | `FETCH_POLICY_DATA_SOURCES`, `RESOLVE_DELIVERY_DATE_CONFLICT`, `POLICY_DATA_SOURCES_APPLIED` |
| Invalid specialist result (sai lệch tổng tiền, thiếu hành động, thực thể ngoài scope, thiếu ref) | Không | `_verify_and_finalize` từ chối bản nháp bị lỗi, không tự đoán hay sửa số liệu mà hạ cấp toàn bộ kết luận về `insufficient_evidence_output` chỉ giữ lại các `consumed_refs` hợp lệ | `verification_completed` với `DEGRADED_<VIOLATION_CODE>` |

Kiểm thử offline: `day24 simulate` và `pytest -q` (xem `docs/resilience.md`). Mọi cơ chế retry đều có giới hạn trên và idempotent; thiếu bằng chứng luôn dẫn tới hạ cấp an toàn chứ không bao giờ suy đoán dữ liệu.

## 6. Verification invariants

Trước khi trả kết quả về cho CLI ghi `case_finalized`, hàm `_verify_and_finalize(ctx, draft)` kiểm tra tất định 6 nhóm bất biến:

1. **Schema & Confidence bounds**: Cấu trúc đầu ra tuân thủ `day24-l3a-output-v2`; `0.0 <= confidence <= 1.0`; riêng `primary_issue == "insufficient_evidence"` bắt buộc `confidence <= 0.4`, `recommended_refund_brl == 0.0` và toàn bộ danh sách trong `affected_entities` phải rỗng.
2. **Entity scope**: Mọi định danh trong `affected_entities` (`order_ids`, `item_ids`, `seller_ids`, `payment_references`, `shipment_ids`) phải là tập con của các tập `ctx.known_*` thu được trực tiếp từ bằng chứng MCP trong chính hồ sơ đó.
3. **Evidence ownership & Trace linkage**: `output["evidence_refs"]` không rỗng, không trùng lặp, và mọi phần tử đều phải nằm trong `ctx.consumed_refs` (tức đã nhận từ `gateway` cho đúng `case_id` hiện tại và đã phát sự kiện `tool_result_consumed` trên trace).
4. **Money totals**: `recommended_refund_brl >= 0` và khớp chính xác (sai số `< 1e-6` sau làm tròn 2 chữ số thập phân) với `sum(line["amount_brl"] for line in refund_lines)`.
5. **Responsibility / Status / Action consistency**:
   - `case_status == "no_action"` hoặc `"needs_investigation"` bắt buộc `recommended_refund_brl == 0.0` và `refund_lines == []`.
   - `case_status == "action_required"` bắt buộc `recommended_refund_brl > 0`, `len(refund_lines) >= 1` và `len(resolution_actions) >= 1`.
   - `resolution_actions` không chứa mã hành động trùng lặp.
   - Nếu `responsible_parties` có `party_type == "seller"`, thì `party_id` bắt buộc khác rỗng và phải nằm trong `affected_entities["seller_ids"]`.
6. **Quy tắc hạ cấp**: Bất kỳ vi phạm nào ở trên đều kích hoạt nhánh hạ cấp về `insufficient_evidence` (`case_status="needs_investigation"`, `confidence=0.2`, hoàn `0 BRL`) kèm mã `DEGRADED_<REASON>`.

## 7. Reproducibility

- **Môi trường & Phiên bản**: Python `3.12.10` (tương thích chuẩn `>=3.11`), quản lý trong `.venv` cục bộ với các ràng buộc gói trong `pyproject.toml` (`mcp>=2,<3`, `httpx2>=2,<3`, `jsonschema[format]>=4.25,<5`, `python-dotenv>=1.1,<2`, `pytest>=8.4,<9`, `ruff>=0.12,<1`).
- **Cấu hình mô hình / suy luận**: Chạy hoàn toàn bằng luật xác định (`LLM_PROVIDER=""` — rules-only mode), không phụ thuộc mô hình sinh xác suất bên ngoài, đảm bảo kết quả phân loại và tính toán tài chính tái lập 100% qua mọi lần chạy không lỗi.
- **Mức độ đồng thời & Giới hạn tài nguyên**: Xử lý tuần tự từng hồ sơ trong tập 100 case (`cli.py`), xoá bộ nhớ đệm mỗi khi xong một case (`forget_case`), giới hạn `max_attempts=3`, `call_timeout=60.0s`, kích thước mỗi tệp đóng gói `< 1 MB` và tổng dung lượng giải nén `submission.zip < 12 MB`.
- **Quy trình lệnh tái lập chuẩn**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\download_data.ps1
  day24 validate-inputs
  day24 mock-server
  day24 run --note "final"
  day24 validate
  day24 package
  day24 verify --mssv 2A202603962
  ```

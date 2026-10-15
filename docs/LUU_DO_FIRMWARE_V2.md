# Lưu đồ firmware SmartCart V2 — bản đang sửa

Đối chiếu mã nguồn tại workspace ngày **06/10/2026**. Điểm chạy: `pi/run_v2_3tof.sh` → `pi/gm65_tof_dual_online_v2.py`.

Tài liệu này mô tả **V2: một camera giỏ, một camera ngang, hai model, ba ToF, HX711 và GM65**. Bản dual-side thử nghiệm đã bỏ khi dọn thư mục. `main()` tạo `ToFWorker` với ba XSHUT và chế độ gate tuyệt đối. Các helper của file cũ đã tách sang module V2; xem bản đồ file cuối tài liệu.

**Cập nhật cân SQL:** mặc định Pi yêu cầu cân chuẩn/dung sai theo SKU từ catalog;
AI và GM65 đều phải khớp delta của một món. AI có HX711 gửi `fusion` để server
xác minh lại. Catalog tải lại nền mỗi 30 s khi idle/chờ GM65; xem [đồng bộ SQL](DONG_BO_CAN_SQL_V2.md).

**ADD nhanh:** thử một CAM0 BEFORE, một AFTER và một CAM2 đúng passage, cùng SKU,
số lượng phù hợp giỏ khóa và cân khớp SQL. Đủ thì tạo Decision ngay; thiếu thì dùng
buffer nhiều frame. Kiểm lại phần cứng sau AI và trước POST. Xem [ADD nhanh](FAST_ADD_V2.md).

Đây là mô tả từ code và các điều kiện đang cấu hình, không phải chứng nhận hệ thống thực tế không bao giờ bỏ sót. Tên module/import và link hàm đã cập nhật. ADD có đường thử nhanh mới; model, ngưỡng confidence, REMOVE và GM65 giữ cấu hình hiện tại. Các lưu đồ rút gọn vòng lặp nhỏ; đọc điều kiện và các hàm được dẫn để biết nhánh lỗi chi tiết.

## Đọc code theo thứ tự này

| Bước | File / đoạn cần mở | Tập trung hiểu gì | Tương đương cách nghĩ trong C |
|---|---|---|---|
| 1 | `fusion_core.py`: `Policy`, `CartEvent`, `Decision` | Các cấu trúc dữ liệu của một giao dịch | `struct` cấu hình, trạng thái, kết quả |
| 2 | `fusion_weight.py`: `WeightTracker.after`, `before_info` | Vì sao cân đủ điều kiện mới cho hướng tăng/giảm | Buffer mẫu + lọc + điều kiện trả kết quả |
| 3 | `fusion_core.py`: `tof_edge`, `weight_observation`, `tick` | ENTER tạo event; cân/AI điền dữ liệu; tick quyết định | State machine + hàm xử lý event |
| 4 | `fusion_hardware.py`: `RangeGate.update`, `BurstCollector._run` | Ba ToF ghép thành một gate; chốt mốc RAW | GPIO/I2C + debounce + producer queue |
| 5 | `gate_buffer.py` và helper AI trong file chính | Vì sao không cần đoán người dùng nhanh/chậm | Ring buffer có timestamp + chọn mẫu |
| 6 | `fusion_core.scan` + `ScanPlacementGuard.check` | Khóa GM65, xác nhận đặt lại/giữ ngoài | State machine chờ xác nhận vật lý |
| 7 | `fusion_backend.py` | Khi nào thực sự gửi và xác nhận giỏ | Request, lưu pending, ACK, retry |
| 8 | `gm65_tof_dual_online_v2.py`: `main` | Nối các phần đã hiểu thành chương trình | `main()` điều phối task và hàng đợi |
| 9 | Hai detector và `model_contract.py` | BGR/RGB, tensor, output YOLO, NMS | Tiền xử lý → gọi model → hậu xử lý |
| 10 | Các file `backend/` | Giỏ thật, session và chống áp dụng lặp | Server transaction, database, idempotency |

**Đừng bắt đầu bằng cách đọc liên tục toàn bộ file main.** Hãy theo dõi một event cụ thể qua log và ba struct, rồi đọc đúng hàm xử lý nó.

## Những cú pháp Python cần để đọc firmware này

| Python gặp trong code | Cách hiểu nếu đã biết C |
|---|---|
| `def tick(self, now):` | Định nghĩa hàm; `self` giống con trỏ tới instance/struct hiện tại |
| `class CartEvent`, `@dataclass` | Khai báo kiểu có các trường dữ liệu; dataclass tự tạo hàm khởi tạo |
| `event.state = "pending_scan"` | Gán trường trạng thái; tương tự `event->state = WAIT_SCAN` |
| `None` | Không có kết quả/giá trị; tương tự ý nghĩa `NULL`, nhưng không phải địa chỉ |
| `return None` | Chưa có Decision; thường chờ vòng tiếp theo, không mặc định là lỗi |
| `if`, `elif`, `else` | `if`, `else if`, `else`; block nhận biết bằng thụt dòng, không dùng `{}` |
| `deque(maxlen=512)` | Hàng đợi hữu hạn, phần tử cũ bị bỏ khi đầy |
| `Counter({'sua Vina': 2})` | Bảng đếm theo key/class, không phải một detection |
| `with lock:` | Vào vùng bảo vệ rồi tự giải phóng khóa khi ra khỏi block |
| `with ExitStack() as stack:` | Gom cleanup tài nguyên để đóng khi thoát, kể cả exception |
| `try / except / finally` | Xử lý lỗi và cleanup; đọc loại exception trước khi kết luận nguyên nhân |
| `future.done()` / `future.result()` | Kiểm tác vụ nền đã xong rồi nhận kết quả |
| `from x import Y` | Dùng đối tượng Y của module x; không tự chạy hàm `main()` của x |
| `if __name__ == "__main__":` | Chỉ chạy đoạn này khi file là entry point, không chạy khi được import |
| `time.monotonic()` | Đồng hồ thời gian trôi dùng so tuổi mẫu, không phải giờ lịch |

## Sơ đồ ai chạy ở đâu

```mermaid
flowchart LR
    A[CameraWorker CAM0] -->|FramePacket| R0[Ring CAM0]
    B[CameraWorker CAM2] -->|FramePacket| R2[Ring CAM2]
    H[HX711Worker] -->|WeightReading| W[WeightTracker]
    T[ToFWorker: 3 sensor] -->|raw + confirmed edges| C[BurstCollector]
    R0 --> C
    R2 --> C
    W --> C
    C -->|baseline + clips + bursts| M[main: điều phối, CAM2 AI, Scanner, UI]
    R0 --> P[CAM0 executor: BEFORE / AFTER]
    P -->|BasketView future| M
    Q[Session GET executor] --> M
    W --> M
    M --> F[FusionCoordinator: core thuần logic]
    F -->|Decision| M
    M --> K[BackendClient + pending SQLite trên Pi]
    K --> API[HTTP server + DB]
    API -->|cart authoritative| K
```

Đây là luồng dữ liệu, không phải tất cả công việc chạy lần lượt. Cân/camera/ToF tiếp tục đọc trong khi model bận. Hai interpreter tách biệt; CAM0 có thể chạy song song CAM2. Session poll có executor riêng. Một số HTTP preflight/POST vẫn làm main chờ mạng.

## Các mốc và loại dữ liệu không được nhầm

| Tên | Nghĩa | Nơi tạo / dùng |
|---|---|---|
| `raw_enter_at` | Mẫu đầu của chuỗi phát hiện vật trong vùng | RangeGate / collector chốt BEFORE |
| `started` / ENTER xác nhận | Đã đủ debounce ENTER | Core tạo event_id và khóa snapshot giỏ |
| `raw_clear_at` | Mẫu đầu của chuỗi ngoài vùng | Chọn bằng chứng outward sát lúc vật ra |
| `clear_at` | Đã đủ 5 mẫu CLEAR | Bắt đầu nhánh settle và AFTER |
| `FramePacket` | Ảnh + timestamp + sequence | Camera worker; không phải kết quả AI |
| `GateObservation` | Label + confidence + thời gian + liên hệ tay | Main helper; core lưu bằng chứng |
| `WeightResult` | BEFORE / AFTER / delta / hướng / spread | WeightTracker; core nhận hướng |
| `CartEvent` | Tất cả bằng chứng của một giao dịch | FusionCoordinator |
| `Decision` | Đề xuất action + barcode + nguồn xác minh | Core; chưa phải giỏ đã đổi |
| `backend.cart` | Snapshot giỏ backend đã xác nhận | BackendClient |
| `scan_at` | Mốc nhận barcode hợp lệ | Kiểm plateau xác nhận phải mới sau quét |

## Cấu hình cần nhớ

| Thành phần | Cấu hình đang dùng |
|---|---|
| CAM0 | Logitech Brio, `models/best_4.tflite`, ngưỡng xác nhận 0,90 |
| CAM2 | Jieli, `models/gate_v5_candidate.tflite`, ngưỡng xác nhận 0,80 |
| Nhãn | 10 loại sản phẩm + `tay`, đúng thứ tự metadata model |
| Camera | Yêu cầu 640×480@30 MJPG; FPS thực tế do driver |
| ToF | XSHUT BCM17/27/22; I2C 0x30/0x31/0x32; bất kỳ `<500 mm` mở gate |
| Debounce | ENTER 2 mẫu trong vùng; CLEAR 5 mẫu liên tiếp tất cả ngoài vùng |
| Cân | DT BCM23/chân 16; SCK BCM24/chân 18; factor -208,674 raw/g |
| Hướng cân | `delta >= +10 g`: ADD; `delta <= -10 g`: REMOVE |
| Ổn định | ≥5 mẫu trải ≥0,35 s; spread ≤5 g; kiểm tuổi mẫu |
| CAM2 passage | Pre-roll 0,4 s; tail 0,45…2 s; 96 frame/96 MiB mỗi clip |
| AI phục hồi | Tối đa 6 invoke bổ sung và ngân sách mềm 2,5 s mỗi event |
| GM65 | Khóa vô thời hạn; ADD nhấc ra-quét-đặt lại; REMOVE giữ ngoài |
| Xác nhận sau GM65 | Cân mới ổn định trong ±10 g mốc khóa + hướng đúng + ToF CLEAR |
| Session | Theo active session; poll nền 1 s và kiểm ngay trước POST |

## Theo dõi một ví dụ trước khi đọc hết code

**ADD một hộp sữa:**

1. Một ToF thấy tay/vật `<500 mm`. Collector dùng RAW ENTER lấy plateau cân BEFORE và ảnh CAM0 trước thao tác.
2. Core tạo `CartEvent`; snapshot giỏ backend được khóa cho event đó.
3. CAM2 cung cấp bằng chứng sản phẩm/tay. CLEAR đến khi cả ba sensor ngoài vùng đủ số mẫu.
4. Cân AFTER ổn định cho `delta≈+198 g`; đây là hướng ADD, chưa phải đã xác định sữa.
5. CAM0 cho +1 `sua Vina` qua các frame nhất quán, hoặc một nhánh fallback có đủ bằng chứng riêng. `tick()` trả `Decision`.
6. Main kiểm session. `submit()` lưu payload rồi POST. Backend accepted và trả snapshot: lúc đó mới ghi “ĐÃ THÊM”.
7. Nếu danh tính chưa đủ: chuyển `pending_scan`; khách nhấc ra quét và đặt lại. Guard kiểm plateau mới, mốc ±10 g và hướng đúng trước khi gửi.

**REMOVE:** hướng cân giảm từ 10 g; danh tính chính từ clip CAM2 outward và SKU đã có trong giỏ khóa. Nếu cần GM65 thì món giữ ngoài giỏ, không đặt lại như ADD.

## Cách tìm bug từ log

| Log / triệu chứng | Mở trước | Kiểm điều kiện nào |
|---|---|---|
| Không có ENTER | `RangeGate.update`, `ToFWorker._run` | Khoảng cách từng sensor, `<500`, 2 mẫu, lỗi reader |
| Có ENTER, không CLEAR | `RangeGate.update` | Có sensor cứ trong vùng? Có đủ 5 mẫu ngoài liên tiếp? |
| `HX711 BEFORE: không ổn định` | `WeightTracker.before_info`, `diagnose_before` | Plateau trước RAW ENTER, spread, sample age, xác nhận mốc cũ |
| `weight_unavailable` | `WeightTracker.after`, `FusionCoordinator.tick` | BEFORE/AFTER nào thiếu, cân rung, clock_faults, quá hạn event |
| `three CAM0 frames disagree` | `BasketObserver.sample_packets` | Đếm từng class trong 3 ảnh; che khuất, duplicate box, threshold |
| `cam2_outward_unconfirmed` | `analyze_remove_exit`, `select_remove_clip` | Vật gần tay, frame đúng thời gian outward, label có trong cart |
| `cam0_before_unavailable_add` | `add_without_baseline_label` | 2 frame có tay, một label, POST/backend+1; không tự bịa BEFORE |
| `multiple_or_conflicting_items` | `tick`, `_unexpected_gate_items` | +2/multiple SKU/món khác được cầm; không chỉ một bbox sai yếu |
| Barcode rồi vẫn khóa | `scan`, `ScanPlacementGuard.check` | Barcode hợp lệ? ADD đã nhấc ra? Đặt lại/giữ ngoài? Mẫu sau scan? ToF clear? |
| `BACKEND PENDING` | `BackendClient.deliver_pending`, main | Pending SQLite hay ready_decision RAM; mạng, response/event_id |
| `SESSION CHANGED` | `poll_session`, `reset_frontend_observations` | Phiên active backend/frontend thay đổi; event chưa gửi bị hủy |
| `LAST CONFIRMED` khác `DETECTED` | `PreviewState.confirmed`, `render` | Một cái là giao dịch đã ACK trước, một cái là snapshot hiện tại |

Để debug: chọn **một event_id**, tìm từ ENTER → BEFORE → CLEAR → AFTER → bằng chứng → notice/Decision → backend. Không trộn log hai event khi suy luận nguyên nhân.


## Danh sách lưu đồ

1. Toàn hệ thống V2 hiện tại
2. Máy trạng thái giao dịch
3. File chính: khởi tạo
4. File chính: vòng lặp điều phối
5. ADD nhanh: hai camera và cân SQL
6. fusion_core.py: quyết định ADD / REMOVE
7. GM65: khóa → quét → cân → backend
8. Đồng bộ phiên frontend
9. run_v2_3tof.sh: điểm bắt đầu
10. fusion_hardware.py: CameraWorker
11. fusion_hardware.py: 3 ToF và BurstCollector
12. fusion_weight.py: đọc cân và tìm hướng
13. gate_buffer.py: không cần đoán thao tác nhanh/chậm
14. File chính: CAM0 / CAM2 tạo bằng chứng
15. fusion_backend.py: gửi chắc chắn và retry
16. fusion_backend.py: popup khóa GM65
17. Ctrl+C: reset giỏ server và GM65
18. cart_detector.py: model CAM0
19. gate_detector.py: model CAM2
20. model_contract.py: kiểm model và tensor
21. image_utils.py: helper ảnh
22. gm65_scanner.py: Scanner
23. gm65_scanner.py: tìm cổng scanner
24. product_labels.py: bảng nhãn V2
25. fusion_preview.py: màn hình debug
26. Các file dữ liệu firmware
27. backend/main.py: HTTP API
28. backend/database.py: quyết định giỏ thật
29. backend/config.py: cấu hình server
30. backend/thingsboard.py: telemetry nền

## 1. Toàn hệ thống V2 hiện tại

**File:** [pi/gm65_tof_dual_online_v2.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py)

ToF mở cửa sổ giao dịch; cân xác định hướng; AI xác định món; backend xác nhận giỏ.

**Mở code tại:** [main](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:1013) · [FusionCoordinator.tick](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:661)

```mermaid
flowchart TD
    s_idle(["IDLE: đọc cảm biến và giữ buffer"])
    s_enter{"3 ToF: bất kỳ cảm biến < 500 mm, đủ 2 mẫu? "}
    s_freeze["RAW ENTER: chốt cân BEFORE, ảnh CAM0 và giỏ backend"]
    s_observe["CAM2: tay + sản phẩm trong passage; lưu bằng chứng"]
    s_clear["Cả 3 ngoài vùng, đủ 5 mẫu: CLEAR"]
    s_weight["Cân AFTER ổn định: hướng tăng / giảm / không đổi"]
    s_evidence{"FusionCoordinator: AI đủ, đúng hướng và khớp cân SQL?"}
    s_gm65["Thiếu/lệch: khóa GM65 → quét → kiểm vị trí và cân SQL"]
    s_session["Kiểm tra session frontend trước POST"]
    s_post["SQLite pending → POST quyết định → backend trả giỏ"]
    s_ui(["Accepted: cập nhật giỏ; frontend đọc giỏ cùng session"])
    s_idle --> s_enter
    s_enter -->|"Không"| s_idle
    s_enter -->|"Có"| s_freeze
    s_freeze --> s_observe
    s_observe --> s_clear
    s_clear --> s_weight
    s_weight -->|"±10 g"| s_evidence
    s_weight -->|"Không đổi / lỗi"| s_idle
    s_evidence -->|"Đủ"| s_session
    s_evidence -->|"Thiếu"| s_gm65
    s_gm65 -->|"Đã kiểm tra"| s_session
    s_session -->|"Đúng phiên"| s_post
    s_post -->|"Accepted"| s_ui
    s_ui -->|"ToF clear"| s_idle
```

**Cách đọc / điều kiện cần nhớ:**

- Lưu đồ này thể hiện đường giao dịch chính; các nhánh lỗi, mâu thuẫn và retry được tách ở lưu đồ từng phần.
- Cân không nhận dạng SKU. Tăng từ 10 g là hướng ADD, giảm từ 10 g là hướng REMOVE; AI/GM65 xác định danh tính, cân chuẩn SQL kiểm lại một món.
- Camera thấy vật không đồng nghĩa giỏ đã thay đổi. Backend là nơi xác nhận số lượng.
- Frontend không nằm trong mã nguồn này. Sơ đồ frontend đọc API là ranh giới tích hợp, không khẳng định đã có SSE/WebSocket.

## 2. Máy trạng thái giao dịch

**File:** [pi/fusion_core.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py)

CartEvent là struct lưu toàn bộ bằng chứng và trạng thái của một lần thao tác.

**Mở code tại:** [CartEvent](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:159) · [ScanHold](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:201) · [FusionCoordinator.scan_locked](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:303) · [FusionCoordinator.scan](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:880) · [FusionCoordinator.scan_placement_confirmed](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:919) · [FusionCoordinator.reset_for_session](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:977)

```mermaid
flowchart TD
    s_idle(["Không có event: IDLE"])
    s_observe["observing: thu ToF, cân, CAM0, CAM2"]
    s_scan["pending_scan: khóa, chờ mã hợp lệ vô thời hạn"]
    s_place["await_scan_placement: chờ cân và ToF xác nhận sau quét"]
    s_back["await_backend: có Decision, chờ kết quả backend"]
    s_end(["Kết thúc event; GM65 hold chỉ mở khi ToF CLEAR"])
    s_idle -->|"ENTER"| s_observe
    s_observe -->|"AI + cân SQL đủ"| s_back
    s_observe -->|"Cần GM65"| s_scan
    s_scan -->|"Mã hợp lệ"| s_place
    s_place -->|"Vị trí + cân SQL đúng"| s_back
    s_place -->|"Cân SQL sai/thiếu"| s_scan
    s_back -->|"Cần kiểm lại"| s_place
    s_back -->|"Accepted / rejected"| s_end
    s_observe -->|"Không đổi / mâu thuẫn"| s_end
    s_scan -->|"Phiên đổi"| s_end
    s_place -->|"Phiên đổi"| s_end
    s_end -->|"Sẵn sàng"| s_idle
```

**Cách đọc / điều kiện cần nhớ:**

- pending_scan không tự hết hạn sau 15 giây. Policy.scan_seconds=15 chỉ giới hạn tuổi barcode quét sớm.
- Khóa logic: không tạo giao dịch AI mới; camera, cân, ToF và theo dõi phiên vẫn hoạt động.
- Đổi session hủy event CHƯA gửi. Payload đã nằm trong pending store phải xử lý đúng phiên gốc.

## 3. File chính: khởi tạo

**File:** [pi/gm65_tof_dual_online_v2.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py)

main() lắp các module thành hệ thống chạy thực tế.

**Mở code tại:** [arguments](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:51) · [main](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:1013)

```mermaid
flowchart TD
    s_n0["arguments(): đọc CLI, tạo Policy"]
    s_n1["BackendClient.connect(): session, catalog, cart, pending cũ"]
    s_n2["HX711Worker: bắt đầu đọc cân nền"]
    s_n3["ProductDetector CAM0 + LiteRTDetector CAM2: kiểm metadata"]
    s_n4["CameraWorker × 2: bắt đầu đọc ảnh nền"]
    s_n5["Chờ 1,1 s để đủ pre-buffer; kiểm camera và cân"]
    s_n6["ToFWorker: 3 XSHUT, đổi địa chỉ I2C, RangeGate"]
    s_n7["BurstCollector: chốt RAW ENTER, giữ clip và hàng đợi"]
    s_n8["Scanner + PreviewState + các executor"]
    s_n9["Vào vòng lặp main; ExitStack đóng tài nguyên khi thoát"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
    s_n5 --> s_n6
    s_n6 --> s_n7
    s_n7 --> s_n8
    s_n8 --> s_n9
```

**Cách đọc / điều kiện cần nhớ:**

- Mỗi model có một interpreter riêng. CAM0 có thể chạy trong worker trong lúc CAM2 chạy ở main.
- Không gọi đồng thời invoke() trên cùng một interpreter.
- Ctrl+C sau kết nối: complete phiên active → tạo/kiểm giỏ mới trống → tắt GM65; q giữ phiên.
- Đọc phần main sau khi đã hiểu fusion_core.py và fusion_weight.py; đây là file điều phối dài nhất.

## 4. File chính: vòng lặp điều phối

**File:** [pi/gm65_tof_dual_online_v2.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py)

Main đọc kết quả từ worker, đưa bằng chứng vào core và gửi Decision ở một chỗ chung.

**Mở code tại:** [main](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:1013) · [attempt_fast_add](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:472) · [adaptive_gate_reason](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:851) · [apply_gate_buffer](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:953)

```mermaid
flowchart TD
    s_poll["Retry pending + xử lý kết quả poll session"]
    s_input["Đọc phím, GM65; kiểm ScanPlacementGuard"]
    s_ready{"Đã có ready_decision?"}
    s_send["Kiểm session → kiểm lại cân GM65 / ADD nhanh → submit"]
    s_hold{"Đang GM65 hold / backend pending?"}
    s_pause["Hiển thị trạng thái; bỏ burst lúc khóa; tiếp tục đọc cảm biến"]
    s_frames["Kiểm camera và warmup; xử lý burst ENTER / CLEAR"]
    s_prepare["CAM2 live/clip; HX711 AFTER ổn định"]
    s_fast{"ADD nhanh: 1 BEFORE + 1 AFTER + 1 CAM2 + SQL đủ?"}
    s_ai["Fallback: CAM0 nhiều frame + CAM2 burst"]
    s_recover["Yếu bằng chứng: phục hồi từ buffer trong ngân sách"]
    s_tick["coordinator.tick(): Decision hoặc notice"]
    s_preview["Log latency; PreviewState.show(); lặp lại"]
    s_poll --> s_input
    s_input --> s_ready
    s_ready -->|"Có"| s_send
    s_ready -->|"Không"| s_hold
    s_send --> s_hold
    s_hold -->|"Có"| s_pause
    s_pause -->|"Lặp"| s_poll
    s_hold -->|"Không"| s_frames
    s_frames -->|"Camera tốt"| s_prepare
    s_frames -->|"Lỗi / warmup"| s_poll
    s_prepare --> s_fast
    s_fast -->|"Đủ: ready_decision"| s_ready
    s_fast -->|"Không đủ / REMOVE"| s_ai
    s_ai --> s_recover
    s_recover --> s_tick
    s_tick --> s_preview
    s_preview -->|"Lặp"| s_poll
```

**Cách đọc / điều kiện cần nhớ:**

- Lưu đồ gom các block theo chức năng; main còn kiểm trạng thái/future ở nhiều vị trí để tránh dùng kết quả cũ.
- Thread capture vẫn đọc khi AI hoặc HTTP bận. HTTP preflight và POST vẫn có thể làm main chờ mạng.
- Kết quả CAM0 gắn event_id và CLEAR tương ứng; không lấy future của event cũ cho event mới.

## 5. ADD nhanh: hai camera và cân SQL

**File:** [pi/gm65_tof_dual_online_v2.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py)

Thử trước worker 3+3 frame; vẫn gửi Decision qua bước kiểm phiên chung.

**Mở code tại:** [attempt_fast_add](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:472) · [sample_fast_cart_views](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:466) · [sample_single_cart_view](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:369) · [select_fast_gate_packets](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:417) · [single_gate_observation](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:409) · [FusionCoordinator.fast_add_observation](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:231)

```mermaid
flowchart TD
    s_start["Một passage, CLEAR, cân ADD ổn định và chưa thử nhanh"]
    s_gate["Tìm tối đa 3 ứng viên CAM2; dừng khi một frame đủ"]
    s_cart["Song song: một CAM0 BEFORE + một AFTER; chờ cả hai model xong"]
    s_fresh{"Sau AI: ToF/camera/cân còn hợp lệ?"}
    s_match{"Đúng một +1 SKU, inventory khóa khớp, cân SQL khớp?"}
    s_ready["Decision fusion: await_backend"]
    s_preflight["GET session frontend; kiểm lại ToF/camera/cân SQL"]
    s_send(["POST chung → accepted mới đổi giỏ"])
    s_fallback(["Dùng buffer nhiều frame hiện tại"])
    s_start --> s_gate
    s_gate -->|"Đủ"| s_cart
    s_gate -->|"Yếu"| s_fallback
    s_cart --> s_fresh
    s_fresh -->|"Có"| s_match
    s_fresh -->|"Không"| s_fallback
    s_match -->|"Đủ"| s_ready
    s_match -->|"Thiếu / xung đột"| s_fallback
    s_ready --> s_preflight
    s_preflight -->|"Đúng phiên + phần cứng hợp lệ"| s_send
    s_preflight -->|"Trạng thái vật lý đổi"| s_fallback
```

**Cách đọc / điều kiện cần nhớ:**

- Mặc định hai CAM0 và tối đa ba CAM2, tìm gate trong 1,25 s mềm; CAM0 và CAM2 chạy song song. Một CAM2 đủ thì dừng tìm.
- ADD lấy edge buffer -0,35 s trước raw ENTER đến +0,45 s sau confirmed CLEAR, sau ảnh BEFORE; REMOVE vẫn theo raw CLEAR riêng.
- BEFORE không được coi là empty nếu chưa có ảnh; SKU cũ có trong backend phải thấy đủ số lượng trước và sau tăng đúng một.
- Đổi phiên hủy Decision chưa gửi, không chuyển sang giỏ phiên mới. Kết quả yếu dùng fallback, tái dùng detections cùng frame.
- Không giảm ngưỡng 0,90/0,80. --no-fast-add dùng để đối chiếu tốc độ trên Pi.

## 6. fusion_core.py: quyết định ADD / REMOVE

**File:** [pi/fusion_core.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py)

Core thuần logic: không đọc GPIO, không infer, không gọi HTTP.

**Mở code tại:** [FusionCoordinator.tick](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:661) · [FusionCoordinator._resolve](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:579) · [basket_changes](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:64) · [FusionCoordinator._occluded_add](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:499) · [FusionCoordinator.add_without_baseline_label](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_core.py:463)

```mermaid
flowchart TD
    s_tick["tick(now): kiểm event và state"]
    s_weight{"Đã có hướng cân hợp lệ?"}
    s_wait["Chờ cân; quá hạn: weight_unavailable, kết thúc"]
    s_direction{"Hướng ADD hay REMOVE?"}
    s_remove["REMOVE: CAM2 outward gần RAW CLEAR + tay + SKU trong giỏ khóa"]
    s_add["ADD: CAM0 tăng đúng 1 món; đối chiếu backend / che khuất"]
    s_fallback["CAM0 yếu: cân ADD + bằng chứng CAM2; hoặc CAM2 + CAM0 POST"]
    s_resolve{"_resolve(): một barcode, đủ AI và khớp cân SQL?"}
    s_decision(["Decision → await_backend"])
    s_scan(["Thiếu danh tính / cân SQL lệch: pending_scan → GM65"])
    s_warn(["Mâu thuẫn / nhiều món: notice; giỏ không đổi"])
    s_tick -->|"observing"| s_weight
    s_weight -->|"Chưa"| s_wait
    s_weight -->|"Có"| s_direction
    s_direction -->|"Giảm"| s_remove
    s_direction -->|"Tăng"| s_add
    s_direction -->|"Không đổi"| s_warn
    s_remove -->|"Danh tính đủ"| s_resolve
    s_remove -->|"Không rõ"| s_scan
    s_add -->|"Một +1"| s_resolve
    s_add -->|"CAM0 yếu"| s_fallback
    s_add -->|"Mâu thuẫn"| s_warn
    s_fallback -->|"Đủ"| s_resolve
    s_fallback -->|"Thiếu"| s_scan
    s_resolve -->|"Có"| s_decision
    s_resolve -->|"Không"| s_scan
```

**Cách đọc / điều kiện cần nhớ:**

- Đường chuẩn ADD: BEFORE/AFTER đồng thuận, +1 một loại, confidence CAM0 ≥0,90, hướng cân ADD và số lượng phù hợp giỏ backend.
- REMOVE không bắt buộc CAM0 thấy số lượng giảm: vật bị che có thể không thấy ở cả hai ảnh. Cần bằng chứng cầm vật đi ra và barcode có trong giỏ khóa.
- CAM2-only ADD có điều kiện riêng: confidence ≥0,80, đủ hit, tay đi cùng qua ≥2 frame hoặc một frame với confidence ≥0,95; không mơ hồ.
- BEFORE mất ổn định: nhánh CAM2+POST cần cùng một label qua ít nhất 2 frame khác nhau có tay, POST ≥0,90 và số lượng label bằng backend+1.
- Vật cũ bị che không tự biến thành REMOVE. _occluded_add kiểm SKU cũ đã khóa và bằng chứng CAM2 hoặc vùng che qua nhiều frame.
- Một Decision hiện tại thay đổi một đơn vị. Cùng lúc +2 hoặc nhiều SKU có thể vào multiple_or_conflicting_items; cân không suy ra số lượng từng SKU.
- Các nhánh cảnh báo mâu thuẫn có thể kết thúc event và giữ giỏ cũ; không phải mọi lỗi đều chuyển sang GM65.

## 7. GM65: khóa → quét → cân → backend

**File:** [pi/fusion_weight.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py)

Barcode xác minh danh tính; ScanPlacementGuard xác minh thao tác vật lý sau quét.

**Mở code tại:** [ScanPlacementGuard.check](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:92)

```mermaid
flowchart TD
    s_lock["pending_scan: lưu AFTER; khóa giao dịch; gửi anomaly true ở worker"]
    s_scan{"Scanner đọc được barcode hợp lệ?"}
    s_place["await_scan_placement: giữ barcode, chưa POST"]
    s_action{"Giao dịch ADD hay REMOVE?"}
    s_lift{"ADD: đã thấy nhấc ra ≥10 g, 2 mẫu cách ≥50 ms?"}
    s_keep["REMOVE: món giữ ngoài; cân ở mốc đã giảm"]
    s_stable{"Sau quét: cân ổn định, ToF CLEAR, trong ±10 g mốc khóa?"}
    s_net{"Hướng so BEFORE đúng ≥10 g và khớp cân SKU SQL?"}
    s_session["Kiểm session; sau GET kiểm lại vị trí/cân"]
    s_post["submit(): lưu pending, POST; chờ accepted / rejected"]
    s_unlock(["Backend accepted + ToF CLEAR: mở lại; gửi anomaly false"])
    s_lock --> s_scan
    s_scan -->|"Sai / chưa có"| s_scan
    s_scan -->|"Có"| s_place
    s_place --> s_action
    s_action -->|"ADD"| s_lift
    s_action -->|"REMOVE"| s_keep
    s_lift -->|"Chưa"| s_lift
    s_lift -->|"Có, đặt lại"| s_stable
    s_keep --> s_stable
    s_stable -->|"Chưa"| s_stable
    s_stable -->|"Đúng"| s_net
    s_net -->|"Sai"| s_stable
    s_net -->|"Đúng"| s_session
    s_session -->|"Cân đã đổi"| s_stable
    s_session -->|"Vẫn đúng"| s_post
    s_post -->|"accepted"| s_unlock
    s_post -->|"rejected: vẫn khóa"| s_scan
```

**Cách đọc / điều kiện cần nhớ:**

- ADD phải có bằng chứng lấy ra để quét rồi đặt lại; chỉ quét một barcode khi món vẫn trong giỏ chưa đủ để mở khóa.
- Mốc ưu tiên là AFTER ổn định của giao dịch ban đầu. Nếu khách đã lấy món ra trước khi kiểm guard, không dùng cân đang thấp làm mốc mới.
- Mẫu xác nhận phải sau scan_at, mới ≤0,20 s, ≥5 mẫu trải ≥0,35 s và spread ≤5 g. Biên ±10 g được chấp nhận.
- Không có timeout chờ khách. Barcode sai/không thuộc catalog, REMOVE món không trong giỏ: vẫn khóa.
- API anomaly đồng bộ popup ở worker riêng; backend từ chối GM65 vẫn giữ khóa. Quét mã đơn thuần không tắt popup.
- Mất mạng: giữ khóa và retry. Đổi phiên frontend trước POST: hủy giao dịch chưa gửi, không chuyển món sang phiên khác.
- GM65 không tự đồng bộ toàn bộ vật đang có trong giỏ. Chỉ xử lý event đang được yêu cầu quét.

## 8. Đồng bộ phiên frontend

**File:** [pi/fusion_backend.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py)

Pi theo active session của backend/ frontend; Pi không tự tạo phiên mới.

**Mở code tại:** [BackendClient.connect](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:303) · [BackendClient.require_frontend_session](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:354) · [BackendClient.poll_session](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:409)

```mermaid
flowchart TD
    s_get["GET /sessions/active: poll nền mỗi 1 s"]
    s_pending{"Đang có payload SQLite chưa rõ kết quả?"}
    s_old["Retry payload với client_event_id và session gốc"]
    s_change{"Active session có đổi?"}
    s_reset["connect(): lấy catalog + cart; hủy event chưa gửi, reset buffer"]
    s_clear["Chờ ToF clear; bỏ dữ liệu trước mốc resume"]
    s_ready["Decision mới: require_frontend_session() ngay trước POST"]
    s_same{"Còn đúng session của Decision?"}
    s_post(["POST đúng phiên; phản hồi thay giỏ local"])
    s_get --> s_pending
    s_pending -->|"Có"| s_old
    s_old -->|"Xử lý xong"| s_get
    s_pending -->|"Không"| s_change
    s_change -->|"Có"| s_reset
    s_reset --> s_clear
    s_clear -->|"Sẵn sàng"| s_ready
    s_change -->|"Không"| s_ready
    s_ready --> s_same
    s_same -->|"Đổi"| s_reset
    s_same -->|"Đúng"| s_post
```

**Cách đọc / điều kiện cần nhớ:**

- Cấu hình mặc định của run_v2_3tof.sh theo active session. --session-id là chế độ cố định riêng, không phải mặc định.
- Payload đã gửi nhưng chưa rõ kết quả được retry nguyên phiên và event_id; không đổi session_id cho nó.
- Sau preflight mới, bỏ kết quả poll cũ để nó không kéo Pi ngược về phiên trước.
- GET session rồi POST chưa phải thao tác nguyên tử. Backend triển khai thực tế vẫn cần quy tắc phiên phù hợp; mã frontend/ngrok đang chạy không được kiểm thử trong tài liệu này.

## 9. run_v2_3tof.sh: điểm bắt đầu

**File:** [pi/run_v2_3tof.sh](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/run_v2_3tof.sh)

Script đặt cấu hình thiết bị rồi chạy đúng main V2.

```mermaid
flowchart TD
    s_n0["Nhận BACKEND_URL; thiếu đối số thì thoát"]
    s_n1["cd vào thư mục pi; source virtualenv smartcart-litert"]
    s_n2["Chọn Brio CAM0 + Jieli CAM2 + cổng USBKey GM65"]
    s_n3["CAM0 best_4.tflite; CAM2 gate_v5_candidate.tflite"]
    s_n4["3 ToF: BCM17 / 27 / 22; <500 mm; 2 ENTER / 5 CLEAR"]
    s_n5["HX711 calibration; CAM0 conf 0,90; CAM2 conf 0,80"]
    s_n6["exec python -u gm65_tof_dual_online_v2.py; nối option bổ sung"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
    s_n5 --> s_n6
```

**Cách đọc / điều kiện cần nhớ:**

- 640×480@30 là cấu hình yêu cầu; FPS thật phụ thuộc driver/camera. Capture FPS không phải inference FPS.
- Runner dual-side là bản thử nghiệm khác, không chạy trong lưu đồ V2 này.

## 10. fusion_hardware.py: CameraWorker

**File:** [pi/fusion_hardware.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py)

Đọc camera liên tục vào ring buffer có timestamp/sequence; không chạy AI.

**Mở code tại:** [FramePacket](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:16) · [CameraWorker._open_usb](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:56) · [CameraWorker._run](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:84) · [CameraWorker.window](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:136)

```mermaid
flowchart TD
    s_open["_open_usb(): VideoCapture, MJPG, độ phân giải và FPS"]
    s_read{"_run(): camera.read()"}
    s_packet["FramePacket(sequence, stamp, frame)"]
    s_ring["Cập nhật latest + FPS + deque ring có khóa ngắn"]
    s_consumer["snapshot() / window(): cung cấp ảnh cho main và collector"]
    s_retry["Lỗi USB: xóa ring, tăng restart counter, mở lại sau 1 s"]
    s_open --> s_read
    s_read -->|"Ảnh tốt"| s_packet
    s_packet --> s_ring
    s_ring --> s_consumer
    s_consumer -->|"Tiếp tục"| s_read
    s_read -->|"Lỗi"| s_retry
    s_retry -->|"Thử lại"| s_open
```

**Cách đọc / điều kiện cần nhớ:**

- Mỗi camera một worker. main không chờ AI xong mới lấy ảnh tiếp.
- Event observing có thể bị hủy khi camera lỗi; GM65 đang khóa được giữ để khách vẫn quét/kiểm cân.

## 11. fusion_hardware.py: 3 ToF và BurstCollector

**File:** [pi/fusion_hardware.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py)

Đọc 3 khoảng cách, chống rung tín hiệu, chốt mốc sớm và tạo các clip cho AI.

**Mở code tại:** [RangeGate.update](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:161) · [ToFWorker.__init__](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:279) · [ToFWorker._run](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:368) · [BurstCollector._run](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_hardware.py:465)

```mermaid
flowchart TD
    s_init["XSHUT tất cả LOW → bật lần lượt → địa chỉ 0x30 / 0x31 / 0x32"]
    s_read["ToFWorker._run(): đọc 3 sensor, lưu snapshot"]
    s_inside{"Bất kỳ 0 < distance < 500 mm?"}
    s_enter["Đếm present liên tiếp; đủ 2: ENTER, giữ RAW ENTER"]
    s_clear["Đếm absent liên tiếp; đủ 5: CLEAR, giữ RAW CLEAR"]
    s_queue["ToF edge → BurstCollector._run()"]
    s_freeze["RAW ENTER: cân BEFORE + ảnh CAM0 pre-event"]
    s_clip["Clip ENTER / CLEAR, outward .8 s; passage buffer riêng"]
    s_main(["main drain(): đưa đúng event vào core / AI"])
    s_init --> s_read
    s_read --> s_inside
    s_inside -->|"Có"| s_enter
    s_inside -->|"Không"| s_clear
    s_enter -->|"Khi có edge"| s_queue
    s_clear -->|"Khi có edge"| s_queue
    s_queue -->|"ENTER"| s_freeze
    s_queue -->|"CLEAR"| s_clip
    s_freeze --> s_clip
    s_clip --> s_main
```

**Cách đọc / điều kiện cần nhớ:**

- Trong chế độ hiện tại: 8190/8191 không có khoảng cách dùng được, được xem là ngoài vùng để CLEAR; không dùng làm baseline khoảng cách.
- 500 mm chính xác cũng ngoài vùng vì phép so sánh là <500, không phải ≤500.
- RAW ENTER/RAW CLEAR là mốc mẫu bắt đầu chuỗi debounce; edge xác nhận đến sau. Chốt cân theo mốc RAW tránh lấy mốc khi tay đã làm cân rung.
- BurstCollector không infer. Nó chạy độc lập để AI chậm không làm mất cửa sổ ảnh/cân.
- MultiRangeGate/calibrate_tof_baselines phục vụ nhánh khoảng cách hiệu chuẩn; V2 runner đang dùng RangeGate tuyệt đối, không cần baseline 690 mm.
- tof-poll 0,05 s là thời gian yêu cầu; tổng vòng còn gồm thời gian đọc I2C. Lỗi I2C thực sự cần xử lý, không đồng nghĩa ngoài vùng hợp lệ.

## 12. fusion_weight.py: đọc cân và tìm hướng

**File:** [pi/fusion_weight.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py)

Tách đọc bit HX711 khỏi việc chọn plateau BEFORE / AFTER và kiểm đặt lại sau GM65.

**Mở code tại:** [HX711Worker._read_one](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:406) · [HX711Worker._clock](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:382) · [WeightTracker.append](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:166) · [WeightTracker.before_info](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:206) · [WeightTracker.after](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:306) · [WeightTracker.current](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:175) · [ScanPlacementGuard](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:77) · [product_weight_check](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_weight.py:14)

```mermaid
flowchart TD
    s_ready["HX711Worker: chờ DOUT sẵn sàng, đọc 24 bit + gain pulse"]
    s_clock{"Clock HIGH quá 50 µs?"}
    s_fault["Bỏ mẫu lỗi, reset HX711; tăng clock_faults"]
    s_samples["Đổi số signed 24 bit → WeightTracker.append(raw, stamp)"]
    s_before["RAW ENTER: before_info() lấy plateau trước tay vào"]
    s_after["CLEAR: after() tìm plateau mới ổn định"]
    s_delta["delta_g = (after_raw - before_raw) / factor"]
    s_dir["delta ≥+10: ADD; ≤-10: REMOVE; còn lại unchanged"]
    s_core(["WeightResult → coordinator.weight_observation()"])
    s_ready --> s_clock
    s_clock -->|"Có"| s_fault
    s_fault -->|"Đọc lại"| s_ready
    s_clock -->|"Không"| s_samples
    s_samples -->|"Theo event"| s_before
    s_before --> s_after
    s_after -->|"Đủ ổn định"| s_delta
    s_delta --> s_dir
    s_dir --> s_core
```

**Cách đọc / điều kiện cần nhớ:**

- DT = BCM23, chân vật lý 16; SCK = BCM24, chân vật lý 18.
- Factor hiện tại -208,674 raw/g. Ví dụ BEFORE=-403562, AFTER=-411456: delta≈+37,8 g. Dấu âm của factor không phải lỗi.
- Plateau ổn định: ≥5 mẫu trải ≥0,35 s trong cửa sổ gần nhất 0,55 s, spread ≤5 g. Số mẫu nhiều nhưng chỉ dài 50 ms vẫn chưa đủ.
- BEFORE tìm plateau gần RAW ENTER; chỉ dùng plateau event trước khi có mẫu mới chứng minh cân chưa đổi, không lấy mốc cũ tùy tiện.
- AFTER bỏ phần rung ngay sau CLEAR và chờ thời điểm hợp lệ; không đủ plateau trả None, main tiếp tục đợi.
- Cân đọc liên tục; cân chưa ổn định khác với thread không đọc. Xem DIAGNOSTIC, latest sample age và clock_faults để phân biệt.
- zero_offset dùng cho cân tuyệt đối trong công cụ hiệu chuẩn; hiệu khối lượng AFTER-BEFORE tự triệt tiêu offset.

## 13. gate_buffer.py: không cần đoán thao tác nhanh/chậm

**File:** [pi/gate_buffer.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py)

Giữ toàn passage theo thời gian, giới hạn RAM, phục hồi AI chỉ khi cần.

**Mở code tại:** [PassageFrames.append](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py:46) · [GatePassageCapture.edge](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py:126) · [GatePassageCapture.advance](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py:158) · [temporal_packets](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py:7) · [GateRecoveryBudget.remaining](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_buffer.py:198)

```mermaid
flowchart TD
    s_enter["ENTER: bắt đầu clip từ RAW ENTER -0,4 s"]
    s_collect["Thu ảnh liên tục bằng timestamp / sequence"]
    s_full{"Vượt 96 frame hoặc 96 MiB / clip?"}
    s_compact["Giảm mật độ ảnh cũ, giữ đầu/cuối; nhường ảnh mới"]
    s_clear["CLEAR: thu đuôi ≥0,45 s; đến cân ổn định hoặc tối đa 2 s"]
    s_finish["Lưu clip đã xong gần nhất; không trộn passage sau"]
    s_choose["temporal_packets(): phủ các khoảng thời gian chưa có AI"]
    s_budget["GateRecoveryBudget: tối đa 6 invoke bổ sung / 2,5 s mềm"]
    s_out(["main chọn anchor tay + vật và kiểm nhất quán"])
    s_enter --> s_collect
    s_collect --> s_full
    s_full -->|"Có"| s_compact
    s_compact -->|"Tiếp tục"| s_collect
    s_full -->|"Khi CLEAR"| s_clear
    s_clear --> s_finish
    s_finish -->|"Bằng chứng yếu"| s_choose
    s_choose --> s_budget
    s_budget --> s_out
```

**Cách đọc / điều kiện cần nhớ:**

- Nếu full=False và chưa CLEAR, vẫn tiếp tục thu. Lưu đồ rút gọn nhánh lặp này để dễ đọc.
- Đây là giới hạn cho từng clip, không phải trần tổng RAM toàn chương trình; còn ring của hai camera, cache và clip active/completed.
- Không infer cả 96 frame. Chọn một số frame phân bố theo thời gian, tái dùng cache, rồi mới mở rộng quanh anchor sản phẩm/tay.
- Ngân sách tính cho event, không reset sau mỗi CLEAR trong cùng event. Invoke đang chạy có thể vượt mốc 2,5 s mềm.
- Khóa GM65/reset phiên xóa clip và các burst chờ; không phát lại thao tác khách đã làm trong thời gian khóa.

## 14. File chính: CAM0 / CAM2 tạo bằng chứng

**File:** [pi/gm65_tof_dual_online_v2.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py)

Model trả detections; các helper lọc theo thời gian, tay, vị trí và số lượng.

**Mở code tại:** [BasketObserver.sample_packets](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:262) · [gate_candidate](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:537) · [select_remove_clip](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:564) · [analyze_gate_buffer](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:881) · [record_gate_evidence](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:757) · [clean_add_label](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:832)

```mermaid
flowchart TD
    s_source["Lấy FramePacket thuộc đúng event"]
    s_cam{"CAM0 hay CAM2?"}
    s_cart["BasketObserver: fallback 3 frame cách nhau ≥0,12 s; tái dùng cache"]
    s_counts["Lọc ≥0,90; đếm class, score, bbox; kiểm đồng thuận"]
    s_gate["CAM2: infer/cache; gate_candidate kiểm tay gần sản phẩm"]
    s_exit["select_remove_clip: vật được cầm, gần RAW CLEAR"]
    s_weak["Yếu: analyze_gate_buffer phủ thời gian, tìm anchor/neighbor"]
    s_record["record_gate_evidence / basket_observation / exit_observation"]
    s_core(["Core nhận bằng chứng; không cập nhật giỏ từ một bbox"])
    s_source --> s_cam
    s_cam -->|"CAM0"| s_cart
    s_cart --> s_counts
    s_counts -->|"Ổn định"| s_record
    s_cam -->|"CAM2"| s_gate
    s_gate -->|"REMOVE"| s_exit
    s_gate -->|"Chưa rõ"| s_weak
    s_gate -->|"Đủ"| s_record
    s_exit --> s_record
    s_weak --> s_record
    s_record --> s_core
```

**Cách đọc / điều kiện cần nhớ:**

- Confidence hiển thị ≥0,40 chỉ là ứng viên. Xác nhận CAM2 vẫn dùng ngưỡng 0,80 và các điều kiện tay/thời gian.
- CAM0 BEFORE cần số lượng đồng thuận. POST có thể dung sai chập chờn của SKU cũ đã khóa, nhưng món mới phải nhất quán trong ba ảnh.
- Nhánh phục hồi ưu tiên frame có vật gần tay và frame lân cận; không chọn món chỉ vì nó nét nhất hay confidence cao nhất.
- Snapshot AI có thể cũ vì không infer liên tục lúc idle. LIVE FPS là camera, không phải model.

## 15. fusion_backend.py: gửi chắc chắn và retry

**File:** [pi/fusion_backend.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py)

Chuyển Decision thành JSON, lưu pending trước POST và thay cart bằng phản hồi backend.

**Mở code tại:** [BackendClient.connect](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:303) · [BackendClient.submit](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:369) · [BackendClient.deliver_pending](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:394) · [PendingStore.put](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:265) · [request_json](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:107) · [BackendClient._firmware_request](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:292)

```mermaid
flowchart TD
    s_connect["connect(): GET phiên + catalog + giỏ"]
    s_preflight["main gọi require_frontend_session() cho Decision"]
    s_payload["submit(): barcode, action, event_id, session_id, mode, cân; AI nếu dùng"]
    s_store["PendingStore.put(): commit payload SQLite trước gửi"]
    s_post["deliver_pending(): POST /cart/decisions"]
    s_response{"event_id khớp, decision accepted/rejected và có cart?"}
    s_done["Thay cart local; clear pending; core nhận kết quả"]
    s_retry["Lỗi mạng / phản hồi thiếu: giữ pending, khóa, retry đúng payload"]
    s_connect --> s_preflight
    s_preflight -->|"Đúng phiên"| s_payload
    s_payload --> s_store
    s_store --> s_post
    s_post --> s_response
    s_response -->|"Có"| s_done
    s_response -->|"Không / lỗi"| s_retry
    s_retry -->|"Mỗi ~2 s"| s_post
```

**Cách đọc / điều kiện cần nhớ:**

- SQLite pending chỉ có một quyết định đang chờ. V2 khóa thao tác mới khi kết quả giao hàng không chắc chắn.
- AI + HX711 gửi fusion kèm class/confidence/delta; vision-only gửi ai_only. barcode_only gửi delta HX711 nhưng không giả lập AI.
- request_json timeout 5 s. Vì HTTP còn chạy ở main tại một số bước, đường mạng chậm vẫn tăng latency.
- GET preflight lỗi trước khi lưu pending: ready_decision giữ trong RAM để retry. Nó khác payload đã bền vững trong SQLite.
- Firmware chặn ghi catalog sản phẩm; chỉ đọc cân SQL. GET có cân thay đổi sẽ log SQL CATALOG CHANGE; delta không trở thành cân chuẩn.
- Rejected cũng là kết quả rõ: cart trả về vẫn là nguồn thật, pending được xóa; không tự coi món là đã thêm.

## 16. fusion_backend.py: popup khóa GM65

**File:** [pi/fusion_backend.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py)

AnomalyReporter dùng cùng backend URL; chỉ gửi trạng thái, không đổi giỏ.

**Mở code tại:** [AnomalyReporter.lock](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:157) · [AnomalyReporter.poll](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:205) · [AnomalyReporter._send](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:189) · [AnomalyReporter.unlock](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:166) · [AnomalyReporter.reset_session](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:175)

```mermaid
flowchart TD
    s_hold["Core yêu cầu GM65 → lock(): detected true"]
    s_poll["poll(): đọc future; dedupe; submit worker riêng"]
    s_session{"GET active: đúng phiên và job còn hiện hành?"}
    s_post["POST /api/iot/set-weight-anomaly"]
    s_ack["HTTP/JSON hợp lệ: ghi acknowledged"]
    s_retry["Lỗi: chờ 2 s; giữ trạng thái mong muốn"]
    s_resolve["Barcode + vị trí/cân + cart accepted + ToF CLEAR"]
    s_clear["unlock(): detected false → poll worker"]
    s_drop(["Job cũ: bỏ POST; đổi phiên queue false nếu Pi sở hữu alert"])
    s_hold --> s_poll
    s_poll -->|"Cần gửi"| s_session
    s_session -->|"Có"| s_post
    s_session -->|"Không"| s_drop
    s_post -->|"Thành công"| s_ack
    s_post -->|"Lỗi"| s_retry
    s_retry --> s_poll
    s_ack -->|"Giao dịch GM65"| s_resolve
    s_resolve -->|"Đủ"| s_clear
    s_clear --> s_poll
```

**Cách đọc / điều kiện cần nhớ:**

- Chỉ gửi detected/code/reason/message theo hợp đồng; session/event dùng nội bộ để loại job cũ.
- Khởi động/q không tự xóa alert. Ctrl+C reset toàn phiên và gửi false sau xác nhận giỏ mới trống. Retry alert nằm trong RAM.
- API global chưa kiểm phiên nguyên tử: đổi phiên trong lúc POST trên mạng vẫn cần backend xử lý theo xe/phiên.

## 17. Ctrl+C: reset giỏ server và GM65

**File:** [pi/fusion_backend.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py)

Người vận hành yêu cầu reset toàn phiên khi Ctrl+C; không áp dụng cho q.

**Mở code tại:** [BackendClient.reset_active_cart](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_backend.py:421) · [reset_cart_on_ctrl_c](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_tof_dual_online_v2.py:34)

```mermaid
flowchart TD
    s_stop["KeyboardInterrupt → dừng sender anomaly"]
    s_active["GET phiên active → POST complete"]
    s_done{"Đúng id và status completed?"}
    s_journal["Hủy pending journal của phiên vừa completed"]
    s_create["POST sessions → GET giỏ mới"]
    s_empty{"Phiên mới active và items rỗng?"}
    s_clear["POST anomaly detected false; kiểm response"]
    s_ok(["CTRL+C RESET OK: thoát; lần chạy sau lấy active mới"])
    s_fail(["RESET FAILED: exit 1; chưa xác nhận reset đầy đủ"])
    s_stop --> s_active
    s_active -->|"ACK"| s_done
    s_active -->|"Lỗi/mất ACK"| s_fail
    s_done -->|"Có"| s_journal
    s_done -->|"Không"| s_fail
    s_journal --> s_create
    s_create -->|"ACK"| s_empty
    s_create -->|"Lỗi/mất ACK"| s_fail
    s_empty -->|"Có"| s_clear
    s_empty -->|"Không"| s_fail
    s_clear -->|"ACK"| s_ok
    s_clear -->|"Lỗi"| s_fail
```

**Cách đọc / điều kiện cần nhớ:**

- Không retry ngầm POST tạo phiên khi mất ACK; không chuyển pending cũ sang session mới.
- Phiên cũ giữ lịch sử completed. Reset server không lấy hàng vật lý ra và không tare cân.

## 18. cart_detector.py: model CAM0

**File:** [pi/cart_detector.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/cart_detector.py)

ProductDetector.detect() nhận một ảnh BGR và trả bbox/class/confidence.

**Mở code tại:** [ProductDetector.__init__](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/cart_detector.py:11) · [ProductDetector.detect](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/cart_detector.py:34)

```mermaid
flowchart TD
    s_n0["Khởi tạo interpreter; check_metadata() với class_names được truyền"]
    s_n1["detect(frame): letterbox về kích thước input model"]
    s_n2["BGR → RGB; float /255; sắp NHWC hoặc NCHW"]
    s_n3["encode_input(): đổi dtype/quantization theo tensor"]
    s_n4["set_tensor → invoke → get_tensor"]
    s_n5["decode_output + prediction_rows: raw YOLO theo class"]
    s_n6["Lọc confidence, đổi xywh → xyxy, bỏ padding và scale"]
    s_n7["class_aware_nms(): loại bbox trùng cùng class"]
    s_n8["Trả detections cho BasketObserver; chưa có ADD/REMOVE"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
    s_n5 --> s_n6
    s_n6 --> s_n7
    s_n7 --> s_n8
```

**Cách đọc / điều kiện cần nhớ:**

- cart_detector.py chỉ chứa ProductDetector dùng cho CAM0; runner camera cũ đã được bỏ.
- V2 truyền CLASS_NAMES_11 cho CAM0; bảng nhãn ở product_labels.py, helper ảnh không quyết định số class.

## 19. gate_detector.py: model CAM2

**File:** [pi/gate_detector.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_detector.py)

gate_detector.py chỉ chứa LiteRTDetector và helper tensor cho CAM2.

**Mở code tại:** [LiteRTDetector.__init__](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_detector.py:39) · [LiteRTDetector.detect](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gate_detector.py:74)

```mermaid
flowchart TD
    s_n0["LiteRTDetector.__init__: đọc nhãn và kiểm metadata"]
    s_n1["Tạo interpreter riêng, cấp tensor, lấy kích thước input"]
    s_n2["detect(frame): letterbox, BGR → RGB, chuẩn hóa"]
    s_n3["Chuẩn bị layout và dtype tensor"]
    s_n4["invoke(): infer một ảnh CAM2"]
    s_n5["Decode raw YOLO, lọc score, đổi tọa độ về ảnh gốc"]
    s_n6["NMS từng class; detections gồm SKU và tay"]
    s_n7["Main dùng detections tạo bằng chứng cầm món qua mép giỏ"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
    s_n5 --> s_n6
    s_n6 --> s_n7
```

**Cách đọc / điều kiện cần nhớ:**

- Model mặc định runner là gate_v5_candidate.tflite. Cần nhãn/thứ tự khớp CLASS_NAMES_11.
- Model chỉ nhận diện ảnh. Hướng ADD/REMOVE của cấu hình hiện tại do HX711, không do model đoán.
- Hai model không đồng nghĩa infer 30 FPS. Main giới hạn số ảnh phân tích theo event và ngân sách.

## 20. model_contract.py: kiểm model và tensor

**File:** [pi/model_contract.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py)

Chặn class order/format sai trước khi biến output thành tên sản phẩm.

**Mở code tại:** [check_metadata](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py:7) · [encode_input](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py:36) · [decode_output](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py:47) · [prediction_rows](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py:57) · [quantization](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/model_contract.py:25)

```mermaid
flowchart TD
    s_meta{"check_metadata(): có metadata.json hợp lệ?"}
    s_labels["names đúng thứ tự; task=detect; raw output, không end2end"]
    s_encode["encode_input(): float trực tiếp hoặc quantize INT8/UINT8"]
    s_decode["decode_output(): dequantize, kiểm số hữu hạn"]
    s_rows["prediction_rows(): batch=1, số cột=4 + số class"]
    s_good(["Trả tensor/rows hợp lệ"])
    s_bad(["Sai hợp đồng model: raise ValueError; cần model/mapping đúng"])
    s_meta -->|"Có"| s_labels
    s_meta -->|"Không"| s_bad
    s_labels -->|"Đúng"| s_encode
    s_labels -->|"Sai"| s_bad
    s_encode --> s_decode
    s_decode --> s_rows
    s_rows -->|"Đúng shape"| s_good
    s_rows -->|"Sai shape"| s_bad
```

**Cách đọc / điều kiện cần nhớ:**

- Thay model không chỉ đổi filename; phải kiểm output shape, class order và preprocessing tương thích.
- Per-axis quantization input/output chưa được hỗ trợ trong helper này. Model không hợp lệ bị từ chối thay vì đoán nhãn.

## 21. image_utils.py: helper ảnh

**File:** [pi/image_utils.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/image_utils.py)

Helper ảnh đã tách riêng; không chứa CLI hay model interpreter.

**Mở code tại:** [letterbox](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/image_utils.py:6) · [xywh_to_xyxy](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/image_utils.py:20) · [class_aware_nms](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/image_utils.py:29)

```mermaid
flowchart TD
    s_n0["Ảnh gốc width × height → letterbox(image, size)"]
    s_n1["Resize giữ tỉ lệ + padding; trả scale, pad_x, pad_y"]
    s_n2["Output xywh → xywh_to_xyxy()"]
    s_n3["Theo class_id → class_aware_nms()"]
    s_n4["Chọn chỉ số bbox giữ lại cho detector CAM0"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
```

**Cách đọc / điều kiện cần nhớ:**

- CLASS_NAMES_10 là mặc định trong product_labels.py; V2 truyền CLASS_NAMES_11 cho detector CAM0.
- Đọc letterbox trước nếu bạn khó hiểu tại sao box model phải trừ padding rồi chia scale.

## 22. gm65_scanner.py: Scanner

**File:** [pi/gm65_scanner.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py)

Module GM65 riêng: đọc barcode, dedupe và reconnect; không có engine giao dịch cũ.

**Mở code tại:** [Scanner.read](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py:37) · [Scanner.begin_transaction](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py:71) · [Scanner.close](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py:82)

```mermaid
flowchart TD
    s_port["Scanner.read(): nếu chưa có serial, tìm port và mở"]
    s_line["readline(): lấy dòng từ USBKey GM65"]
    s_valid{"Chuỗi số, độ dài 8–14, không trùng vừa quét?"}
    s_code(["Trả barcode cho coordinator.scan()"])
    s_ignore["Không có dữ liệu / sai / trùng: trả None; lần sau đọc lại"]
    s_port --> s_line
    s_line -->|"Có dữ liệu"| s_valid
    s_line -->|"Không"| s_ignore
    s_valid -->|"Có"| s_code
    s_valid -->|"Không"| s_ignore
    s_ignore -->|"Lặp"| s_port
```

**Cách đọc / điều kiện cần nhớ:**

- Scanner chỉ đọc/kiểm định dạng/dedupe. Catalog, action và vật có trong giỏ được kiểm ở fusion_core.scan().
- Serial lỗi được đóng và thử nối lại. KeyboardInterrupt khi Ctrl+C là người dùng dừng chương trình.
- begin_transaction() xóa dedupe và input serial khi reset phiên; không tự tạo giao dịch mua hàng.

## 23. gm65_scanner.py: tìm cổng scanner

**File:** [pi/gm65_scanner.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py)

find_gm65_port() thuộc gm65_scanner.py; cùng module với Scanner.

**Mở code tại:** [find_gm65_port](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/gm65_scanner.py:12)

```mermaid
flowchart TD
    s_preferred{"Có preferred port đang tồn tại?"}
    s_byid["Tìm USBKey trong /dev/serial/by-id"]
    s_fallback["Nếu thiếu: thử /dev/ttyACM*, rồi /dev/ttyUSB*"]
    s_return(["Trả đường dẫn serial cho Scanner"])
    s_error(["Không tìm thấy: báo lỗi; Scanner thử kết nối sau"])
    s_preferred -->|"Có"| s_return
    s_preferred -->|"Không"| s_byid
    s_byid -->|"Có USBKey"| s_return
    s_byid -->|"Không"| s_fallback
    s_fallback -->|"Có"| s_return
    s_fallback -->|"Không"| s_error
```

**Cách đọc / điều kiện cần nhớ:**

- Ưu tiên by-id để reboot không đổi nhầm scanner sang thiết bị tty khác.

## 24. product_labels.py: bảng nhãn V2

**File:** [pi/product_labels.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/product_labels.py)

Bảng nhãn độc lập, không import engine hoặc camera của bản cũ.

```mermaid
flowchart TD
    s_n0["CLASS_NAMES_11: 10 sản phẩm + tay theo thứ tự index"]
    s_n1["Main truyền danh sách cho ProductDetector CAM0"]
    s_n2["So sánh thứ tự nhãn model CAM2 với danh sách"]
    s_n3["class_id → label; tay là bằng chứng, không là SKU"]
    s_n4["Mapping barcode + catalog → tên món / backend_class"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
```

**Cách đọc / điều kiện cần nhớ:**

- Không sửa thứ tự labels để chữa nhận diện nhầm khi chưa kiểm metadata của model.
- Module nhãn chỉ chứa dữ liệu; không kéo dependency của các runner cũ.

## 25. fusion_preview.py: màn hình debug

**File:** [pi/fusion_preview.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py)

Hiển thị LIVE và snapshot AI đã tính; không chạy thêm inference.

**Mở code tại:** [PreviewState.begin_event](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:43) · [PreviewState.cart_sample](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:76) · [PreviewState.gate_sample](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:83) · [PreviewState.confirmed](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:95) · [PreviewState.render](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:101) · [PreviewState.show](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/fusion_preview.py:136)

```mermaid
flowchart TD
    s_n0["begin_event(): gắn snapshot với event_id hiện tại"]
    s_n1["cart_sample() / gate_sample(): lưu ảnh và detections đã infer"]
    s_n2["confirmed(): ghi giao dịch gần nhất backend accepted"]
    s_n3["render(): ghép LIVE, bbox snapshot, tuổi ảnh, trạng thái"]
    s_n4["show(): cv2.imshow; reset_session() xóa bằng chứng phiên cũ"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
```

**Cách đọc / điều kiện cần nhớ:**

- LAST CONFIRMED là giao dịch trước, không phải sản phẩm đang nằm trong DETECTED hiện tại.
- AI SNAPSHOT 20 s ago không có nghĩa camera đứng: đó là tuổi lần infer/snapshot gần nhất.
- GLib/QStandardPaths là cảnh báo UI; nguyên nhân không ADD phải tìm trong EVENT/notice/cân/bằng chứng.

## 26. Các file dữ liệu firmware

**File:** [pi/ai_10products_mapping.json](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/pi/ai_10products_mapping.json)

Ba nhóm dữ liệu phải nhất quán: model class, barcode catalog và hiệu chuẩn HX711.

```mermaid
flowchart TD
    s_n0["models/*.tflite: trọng số, input/output, metadata nhãn"]
    s_n1["ai_10products_mapping.json: barcode → model_class"]
    s_n2["Backend catalog: barcode → tên, giá, backend_class"]
    s_n3["BackendClient.connect(): nối catalog với class model"]
    s_n4["hx711_calibration.json: DT23, SCK24, factor -208,674"]
    s_n5["data/fusion_pending.sqlite3: payload chưa có kết quả rõ"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
```

**Cách đọc / điều kiện cần nhớ:**

- Tên món hiển thị lấy từ catalog backend, không phải ghi trực tiếp vào model.
- Một class ánh xạ nhiều barcode tạo ambiguous_sku: AI chưa đủ để chọn SKU, cần GM65.
- Không xóa file pending để bỏ qua lỗi mạng nếu chưa biết backend đã áp dụng event hay chưa.

## 27. backend/main.py: HTTP API

**File:** [backend/main.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/main.py)

Phần server nhận request từ Pi/frontend và gọi domain logic của Database.

**Mở code tại:** [lifespan](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/main.py:24) · [CartDecisionIn](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/main.py:81)

```mermaid
flowchart TD
    s_n0["lifespan(): initialize database, start ThingsBoardWorker"]
    s_n1["Frontend tạo/chọn phiên qua API; Pi GET /sessions/active"]
    s_n2["GET /products và /cart: catalog và snapshot"]
    s_n3["POST /cart/decisions: CartDecisionIn kiểm dữ liệu"]
    s_n4["database.process_cart_decision(): kiểm/ghi giao dịch"]
    s_n5["Trả accepted/rejected + reasons + cart + client_event_id"]
    s_n6["Frontend lấy cart cùng session; shutdown dừng telemetry worker"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
    s_n4 --> s_n5
    s_n5 --> s_n6
```

**Cách đọc / điều kiện cần nhớ:**

- Đây là server, không chạy trong process firmware Pi.
- API realtime/status trong BAN_GIAO_FRONTEND_REALTIME.md là đề xuất tích hợp nếu chưa có route tương ứng; không dùng như bằng chứng đang có SSE.

## 28. backend/database.py: quyết định giỏ thật

**File:** [backend/database.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/database.py)

Xử lý một quyết định trong transaction DB; dùng event_id chống áp dụng lặp.

**Mở code tại:** [Database.process_cart_decision](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/database.py:578) · [Database.latest_active_session](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/database.py:460) · [Database.cart_snapshot](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/database.py:798) · [Database._queue_telemetry](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/database.py:329)

```mermaid
flowchart TD
    s_begin["process_cart_decision(): bắt đầu transaction"]
    s_dup{"client_event_id đã xử lý?"}
    s_cached(["Trả response lưu trước đó, duplicate=True"])
    s_verify["Kiểm session active, SKU, mode, AI, hướng cân, REMOVE có món"]
    s_accept{"Không có reasons?"}
    s_mutate["ADD +1 / REMOVE -1; xóa dòng khi số lượng về 0"]
    s_reject["Rejected: quantity_delta=0; giữ cart"]
    s_record["Ghi cart_event + snapshot + telemetry outbox"]
    s_commit(["Lưu response theo client_event_id; commit; trả cart"])
    s_begin --> s_dup
    s_dup -->|"Có"| s_cached
    s_dup -->|"Không"| s_verify
    s_verify --> s_accept
    s_accept -->|"Có"| s_mutate
    s_accept -->|"Không"| s_reject
    s_mutate --> s_record
    s_reject --> s_record
    s_record --> s_commit
```

**Cách đọc / điều kiện cần nhớ:**

- AI confidence server mặc định 0,80 nhưng có thể đổi qua env; Pi vẫn có ngưỡng CAM0/CAM2 riêng.
- Pi có HX711 gửi fusion cho AI và barcode_only cho GM65. Server kiểm dung sai SQL cho fusion và barcode_only có HX711 delta; client vision-only cũ không có delta giữ hành vi cũ.
- latest_active_session lấy phiên active mới nhất. Việc Pi theo phiên không tự dọn tất cả phiên active cũ.

## 29. backend/config.py: cấu hình server

**File:** [backend/config.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/config.py)

Đọc .env và environment; cung cấp Settings cho API, DB và ThingsBoard.

**Mở code tại:** [load_env_file](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/config.py:14) · [get_settings](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/config.py:46) · [Settings](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/config.py:36)

```mermaid
flowchart TD
    s_n0["load_env_file(): đọc .env nếu tồn tại; không ghi đè env đã có"]
    s_n1["get_settings(): chọn DATABASE_URL / PostgreSQL / SQLite"]
    s_n2["Đọc SMARTCART_AI_THRESHOLD, mặc định 0,80"]
    s_n3["Đọc ThingsBoard URL/token/enabled/chu kỳ"]
    s_n4["Trả Settings cho main.py và ThingsBoardWorker"]
    s_n0 --> s_n1
    s_n1 --> s_n2
    s_n2 --> s_n3
    s_n3 --> s_n4
```

**Cách đọc / điều kiện cần nhớ:**

- Không nhúng mật khẩu/token vào firmware hoặc tài liệu. Server có cấu hình riêng với CLI trên Pi.

## 30. backend/thingsboard.py: telemetry nền

**File:** [backend/thingsboard.py](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/thingsboard.py)

Outbox server gửi ThingsBoard độc lập với đường xác nhận giỏ.

**Mở code tại:** [ThingsBoardWorker._run](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/thingsboard.py:80) · [ThingsBoardWorker.sync_once](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/thingsboard.py:88) · [ThingsBoardClient.send_telemetry_json](E:/SmartRetailCart_RaspberryPi/release_tof_dual_v2/backend/thingsboard.py:29)

```mermaid
flowchart TD
    s_start["ThingsBoardWorker.start(): thread nền"]
    s_enabled{"configured: enabled và có token?"}
    s_wait["Đợi sync interval"]
    s_rows["sync_once(): lấy các outbox đến hạn"]
    s_send["send_telemetry_json(): HTTP POST ThingsBoard"]
    s_ok{"Gửi thành công?"}
    s_sent["mark_outbox_sent()"]
    s_retry["mark_outbox_retry(): attempts/error; giữ bản ghi"]
    s_start --> s_enabled
    s_enabled -->|"Không"| s_wait
    s_enabled -->|"Có"| s_rows
    s_rows --> s_send
    s_send --> s_ok
    s_ok -->|"Có"| s_sent
    s_ok -->|"Không"| s_retry
    s_sent --> s_wait
    s_retry --> s_wait
    s_wait -->|"Lặp"| s_enabled
```

**Cách đọc / điều kiện cần nhớ:**

- Không cần chờ ThingsBoard gửi xong mới accepted giỏ. DB đã ghi telemetry outbox cùng giao dịch.
- Outbox server và pending SQLite trên Pi là hai hàng đợi khác nhau, ở hai máy/process khác nhau.

## Bản đồ file sau khi dọn V2

`pi/` chỉ chứa firmware, cấu hình và model. Test nằm trong `tests/`, công cụ chạy riêng trong `tools/`.
Runner V1, AI-only, dual-side đã bỏ sau khi tách helper V2; không còn cần import engine cũ.

### Firmware trong pi/

| File | Chức năng |
|---|---|
| `run_v2_3tof.sh` | Cấu hình và exec main V2 |
| `gm65_tof_dual_online_v2.py` | Điều phối, BasketObserver, helper CAM2, session, GM65 |
| `fusion_core.py` | Struct, bằng chứng và state machine ra Decision |
| `fusion_hardware.py` | CameraWorker, 3 ToF, gate, BurstCollector |
| `fusion_weight.py` | HX711, plateau, ScanPlacementGuard và product_weight_check đối chiếu SQL |
| `gate_buffer.py` | Passage, chọn theo thời gian, ngân sách recovery |
| `fusion_backend.py` | HTTP/catalog cân SQL/cart/session, payload fusion và pending SQLite |
| `fusion_preview.py` | LIVE và snapshot AI đã có |
| `cart_detector.py` | ProductDetector CAM0 |
| `gate_detector.py` | LiteRTDetector CAM2 |
| `model_contract.py` | Metadata và tensor CAM0 |
| `image_utils.py` | Letterbox, đổi box, NMS |
| `gm65_scanner.py` | Scanner + find_gm65_port, định dạng/dedupe/reconnect |
| `product_labels.py` | Nhãn, không kéo engine cũ |
| `ai_10products_mapping.json` | Barcode ↔ model class |
| `hx711_calibration.json` | GPIO/offset/factor |
| `models/*.tflite` | Model và metadata; model đối chiếu được ghi rõ ở README |
| `requirements.txt` | Dependency Pi |
| `data/fusion_pending.sqlite3` | Sinh khi chạy: payload chưa có ACK |

Backend giữ `main.py`, `database.py`, `config.py`, `thingsboard.py`, requirements và `.env.example`; lưu đồ server nằm cuối tài liệu.

### Công cụ riêng trong tools/

| File | Chức năng |
|---|---|
| `tof_i2c_three.py` | Test 3 ToF raw/absolute/baseline |
| `probe_dual_camera_fps.py` | Đo capture FPS |
| `benchmark_add_inference.py` | Benchmark hai model của ADD |
| `verify_release.py` | Kiểm model/metadata/checksum nếu có/mapping |
| `verify_runtime_layout.py` | Kiểm syntax và chuỗi dependency runtime |
| `runtime_paths.py` | Thêm pi/ vào import path |

Không chạy tool sử dụng camera/GPIO đồng thời với firmware.

### Tests trong tests/

| File | Phần kiểm |
|---|---|
| `test_fusion_core.py` | State machine |
| `test_event_basket.py` | CAM0 trước/sau, số lượng |
| `test_auto_remove.py` | REMOVE/outward |
| `test_weight_fusion.py` | Plateau và hướng cân |
| `test_product_weight_contract.py` | Cân chuẩn SQL, dung sai, SKU/GM65 và payload fusion |
| `test_fusion_hardware.py` | Gate/collector/camera |
| `test_gate_buffer.py` | Buffer và recovery |
| `test_fusion_backend.py` | HTTP/pending/session với DB test |
| `test_gm65_lock.py` | Khóa và bỏ dữ liệu lúc khóa |
| `test_gm65_placement.py` | Đặt lại/giữ ngoài và session |
| `test_gm65_runner.py` | Main thật, phần cứng/network giả lập |
| `test_event_messages.py` | Log/notice |
| `test_fusion_preview.py` | Snapshot/state |
| `test_runtime_modules.py` | GM65 mới và bảng nhãn độc lập |
| `runtime_paths.py` | Import bootstrap |

Test phần mềm không chứng minh cảm biến/model thực tế luôn đúng.

### Tài liệu

README mô tả cấu trúc/chạy hiện tại. `HOC_CODE_SMARTCART_V2.md`, `DOC_CODE_DE_DEBUG_V2.md`,
`TOI_UU_V2_EDGE_AI.md`, `KNOWN_LIMITATIONS.md`, `TESTING.md` nằm trong docs.
`DON_DEP_V2.md` và `V2_CLEANUP_MANIFEST.json` ghi các file đã dọn.
`CHANGELOG.md` giữ lịch sử, có thể nhắc tên file cũ. Các file build/template/JSON lưu đồ
trong docs là công cụ tài liệu, không là firmware.

## Tự đọc một hàm

Hỏi: nhận vào gì, đọc/sửa biến nào, trả ra gì, điều kiện nào return None?
Theo một event_id: ENTER → BEFORE → CLEAR → AFTER → bằng chứng → Decision/notice → backend.
None thường là chưa đủ bằng chứng; Decision là đề xuất, backend mới xác nhận.

## Dựng lại tài liệu

```bash
python docs/build_firmware_flowcharts.py --docs-only
```

Script kiểm node/edge/symbol/link dòng code. Nội dung thuật toán vẫn phải được người sửa đối chiếu.
--docs-only cập nhật Markdown/JSON; preview trong hội thoại trước là bản ở thời điểm đã hiển thị.

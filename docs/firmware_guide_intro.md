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

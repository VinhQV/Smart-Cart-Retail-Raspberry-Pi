# Đọc code SmartCart V2 để tự tìm và sửa bug

**Sau khi dọn V2 (06/10/2026):** tên module và vị trí test đã đổi; mở [lưu đồ hiện tại](LUU_DO_FIRMWARE_V2.md) để tới đúng hàm/dòng. GM65 chờ quét và xác nhận cân sau quét; không có timeout 15 s.

Tài liệu này dùng cho bản chạy `pi/gm65_tof_dual_online_v2.py` với ToF, HX711, CAM0, CAM2, GM65 và backend. Mục tiêu là **lần theo dữ liệu trong code**, không chỉ nhớ quy trình nghiệp vụ. Số dòng bên dưới là mốc tìm kiếm; nếu code đổi, hãy tìm tên hàm bằng VS Code (`Ctrl+Shift+F`).

## 1. Mở code và đọc theo thứ tự

Mở thư mục `release_tof_dual_v2` trong VS Code. Dùng `Ctrl+P` để mở file, `Ctrl+F` để tìm trong file, `F12` để đến định nghĩa, `Shift+F12` để xem nơi gọi. Mỗi khi thấy một dòng log, tìm nguyên văn **phần cố định** của dòng đó bằng `Ctrl+Shift+F`; đừng tìm event ID vì ID thay đổi mỗi lần.

Đọc theo tuyến sau, rồi quay lại các hàm phụ khi cần:

1. `pi/gm65_tof_dual_online_v2.py`: `arguments()`, `main()`, vòng `while True` (khoảng 745), xử lý `pending_bursts`, `coordinator.tick()`, `backend.submit()`.
2. `pi/fusion_hardware.py`: `CameraWorker`, `RangeGate.update()`, `ToFWorker`, `BurstCollector._run()`. Đây là nơi dữ liệu thô trở thành frame và cạnh ENTER/CLEAR.
3. `pi/fusion_weight.py`: `HX711Worker._run()`, `WeightTracker.before_info()`, `WeightTracker.after()`. Đọc cách chọn hai mặt bằng cân ổn định.
4. `pi/gm65_tof_dual_online_v2.py`: `BasketObserver.sample_packets()`, `select_remove_clip()`, `analyze_remove_exit()`, `record_gate_evidence()`. Đây là lớp biến frame thành bằng chứng.
5. `pi/fusion_core.py`: các cấu trúc `Policy`, `GateObservation`, `CartEvent`; sau đó `FusionCoordinator.tof_edge()`, `exit_observation()`, `basket_observation()`, `weight_observation()`, `tick()`, `_resolve()`.
6. `pi/fusion_backend.py`: `BackendClient.submit()`, `deliver_pending()`. Cuối cùng đọc endpoint `/api/v1/cart/decisions` trong `backend/main.py` và phần ghi dữ liệu trong `backend/database.py`.

**Đừng đọc toàn bộ file chạy chính từ trên xuống rồi cố nhớ.** Hãy bám một event trong log và theo các lời gọi. Mỗi lần đọc một hàm, ghi lại: đầu vào, biến trạng thái bị thay đổi, kết quả trả về, và hàm nào gọi nó.

## 2. Sơ đồ lời gọi thực tế

```text
main()
 ├─ khởi tạo CameraWorker × 2, ToFWorker, BurstCollector, HX711Worker
 ├─ khởi tạo hai model AI, BackendClient, FusionCoordinator
 └─ while True
     ├─ bursts.drain() -> pending_bursts
     ├─ ENTER -> chụp CAM0 trước + weight.before_info() + coordinator.tof_edge()
     ├─ CLEAR -> giữ mốc thời gian và clip CAM2
     ├─ clip CAM2 -> analyze_remove_exit() -> coordinator.exit_observation()
     ├─ burst CAM2 -> record_gate_evidence() / gate_batch_processed()
     ├─ weight.after() -> coordinator.weight_observation()
     ├─ ADD nhanh -> attempt_fast_add() -> coordinator.fast_add_observation()
     │             -> đủ: Decision; thiếu: tiếp tục buffer
     ├─ CAM0 trước/sau -> BasketObserver -> coordinator.baseline_observation()
     │                                      -> coordinator.basket_observation()
     ├─ coordinator.tick() -> Decision hoặc None
     └─ backend.submit(Decision) -> accepted/rejected/pending -> giỏ chính thức
```

Camera và cảm biến chạy ở các worker riêng. Vòng chính nhận **bản chụp đã có timestamp** rồi gọi AI. Vì vậy cần phân biệt thời điểm frame được chụp với thời điểm AI xử lý frame: AI chậm vẫn có thể phân tích clip đã lưu, nhưng sẽ làm quyết định lên frontend trễ.

## 3. Những biến phải hiểu trước khi đọc `tick()`

**ADD nhanh:** đọc `attempt_fast_add()` và `fast_add_observation()` trước nhánh
ADD trong `tick()`. Thử 1 BEFORE + 1 AFTER + 1 CAM2, khớp SKU/cân SQL/số lượng
khóa thì trả Decision; thiếu thì không sửa event và dùng luồng cũ. Xem
[hướng dẫn ADD nhanh](FAST_ADD_V2.md).

**Cập nhật cân SQL:** đọc `product_weight_check()` trong `fusion_weight.py`,
`FusionCoordinator._resolve()` và `scan_placement_confirmed()`. Catalog giữ
`expected_weight_g`/`weight_tolerance_g`; cân sai/thiếu giữ khóa. AI có HX711
gửi `fusion`; GM65 gửi `barcode_only` kèm delta. Xem [hướng dẫn đồng bộ](DONG_BO_CAN_SQL_V2.md).

`FusionCoordinator.event` là `CartEvent` hiện tại; một event có thể trải qua nhiều lần ENTER/CLEAR nếu người dùng đưa tay qua mép giỏ nhiều lần. `event.state` thường là `observing` (đang gom bằng chứng), `pending_scan` (chờ GM65 không giới hạn thời gian), `await_scan_placement` (đã quét, chờ cân xác nhận ADD đặt lại hoặc REMOVE giữ ngoài), hoặc đang chờ kết quả backend. `event.clear_at`, `started`, các `stamp` đều dùng để kiểm tra bằng chứng có thuộc đúng cửa sổ thời gian không.

`event.cart_before` là **giỏ backend bị khóa lúc bắt đầu event**. Đây là số lượng đã tính tiền, khác với vật CAM0 đang thấy. `event.baseline` và `event.post` là `Counter` số vật CAM0 thấy trước/sau. Ví dụ `Counter({'giay uot': 1})` là CAM0 thấy một gói; việc không thấy gói bị che **không tự xóa** nó khỏi `cart_before`.

`event.crossing`/`gate_hints` chứa bằng chứng CAM2 quanh mép giỏ. `event.exit_evidence` là vật gần tay trong clip lúc rút ra; `exit_processed` cho biết clip đã được xử lý, **không có nghĩa** đã xác nhận REMOVE. `event.weight_direction` nhận `add`, `remove`, `unchanged` hoặc `None`; `delta_weight_g` chỉ xác định hướng tải, không đoán SKU.

`Decision` là **đề xuất**, không phải giao dịch đã ghi. Chỉ khi `BackendClient.submit()` nhận `accepted`, backend và frontend mới có giỏ mới. `backend.cart` là bản giỏ ứng dụng Pi đồng bộ từ backend.

## 4. Lần theo một event REMOVE trong code

1. Trong `BurstCollector._run()` ở `pi/fusion_hardware.py`, ToF tạo ENTER/CLEAR và đóng băng frame CAM2 quanh CLEAR. Vòng `pending_bursts` ở file chạy chính lấy các gói này ra.
2. Ở nhánh ENTER của file chạy chính, hệ thống lưu CAM0 trước, `before_info(enter_at, last_weight_clear)` tìm mặt bằng cân **trước** lúc tay chạm giỏ, rồi `coordinator.tof_edge('enter', ...)` khóa `cart_before`.
3. Ở CLEAR, `WeightTracker.after(clear_at, before_raw, now)` đợi cân ổn định rồi tính chênh. Nếu âm đủ ngưỡng, `coordinator.weight_observation()` ghi `weight_direction='remove'`. Nếu không lấy được mặt bằng trước/sau, trạng thái vẫn `None` và về sau xuất `weight_unavailable`.
4. `analyze_remove_exit()` chọn frame có vật gần tay và gần CLEAR; hàm này dùng cache AI để tránh chạy lại một frame. `coordinator.exit_observation()` ghi vật, confidence, timestamp, số frame và cờ mơ hồ vào event.
5. Trong `FusionCoordinator.tick()` ở `pi/fusion_core.py`, REMOVE tự động cần: CLEAR đã xảy ra, clip exit đã xử lý, cân báo giảm, nhãn CAM2 **duy nhất và không mơ hồ**, đủ `gate_hits` và `hand_hits`, bằng chứng đủ gần CLEAR, sản phẩm tồn tại trong `cart_before` qua `_barcodes(label, 'remove')`. Khi đủ, `_resolve('remove', ...)` tạo `Decision`.
6. Nếu cân giảm nhưng CAM2 thiếu một điều kiện ở bước 5, `tick()` chuyển sang chờ GM65 với lý do `cam2_outward_unconfirmed`. CAM0 thấy giảm **không thay thế** bằng chứng vật đang đi ra ở CAM2.
7. `backend.submit()` gửi quyết định. `accepted` thì Pi gọi `coordinator.backend_accepted()` và in `XÁC NHẬN | ĐÃ XÓA`.

Muốn biết tại sao **CAM2 có box mà vẫn không REMOVE**, đừng chỉ nhìn overlay. So sánh dòng `CAM2 EXIT` với từng điều kiện ở bước 5: nhãn có trong giỏ đã khóa không, confidence/hits/gần tay/độ gần CLEAR, `ambiguous`, và cân có thực sự ra `remove` không.

## 5. Lần theo một event ADD trong code

1. ENTER khóa `cart_before`, cân trước và frame CAM0 trước.
2. Sau CLEAR, `WeightTracker.after()` xác nhận tải tăng. `BasketObserver.sample_packets()` chạy model CAM0 trên các frame trước/sau; Đồng thuận số lượng được kiểm ngay trong BasketObserver; StableBasket là helper core được test nhưng không dùng trực tiếp ở main V2. `sample_add_views()` có thể chạy bằng `ThreadPoolExecutor`, nên log từ CAM0 và CAM2 không nhất thiết in đúng thứ tự chụp.
3. CAM2 qua `record_gate_evidence()` ghi vật gần tay ở mép giỏ. Với đường ADD nhanh, hệ thống có thể hoãn phân tích clip exit để dành CPU cho CAM0; nếu thiếu gợi ý thì mới phân tích lại clip đã lưu.
4. Trong `FusionCoordinator.tick()`, nếu cân tăng và CAM0 thấy đúng một vật mới `+1`, hệ thống xem xét nhãn mới, số lượng đã khóa và các vật khác CAM2 thấy ở mép giỏ. `_unexpected_gate_items()` chặn tình huống có một vật mới khác thật sự đi qua mép. `_occluded_add()` xét trường hợp vật mới che món cũ: số lượng CAM0 của món cũ giảm nhưng món cũ vẫn ở backend; nếu bằng chứng hợp lệ, chỉ ADD món mới.
5. Nếu CAM0 không nhìn rõ món mới, nhánh `weight_cam2_only` có thể dùng **một nhãn CAM2 duy nhất, gần tay, không mơ hồ**. Nếu vẫn chưa xác định được thì chờ GM65 với `cam2_add_identity_unconfirmed`.
6. `_resolve('add', ...)` tạo quyết định; backend nhận và cập nhật giỏ.

Với lỗi `multiple_or_conflicting_items`, đặt mắt vào `changes`, `added`, `hidden`, `event.gate_hints`, `event.occluded_add_reject_reason` trong `tick()`. Đây là nơi phân biệt **món mới che món cũ** với **hai món mới cùng đi qua mép giỏ**. Không sửa bằng cách tắt chung cảnh báo này; hãy xác định nhãn gây mâu thuẫn đến từ frame nào.

## 6. Từ log đến đúng nơi cần debug

| Log hoặc hiện tượng | Tìm code ở đâu | Câu hỏi kiểm tra |
|---|---|
| `HX711 BEFORE: không ổn định`, `weight_unavailable` | `WeightTracker.before_info()`, `after()`, `FusionCoordinator.tick()` | Có đủ mẫu trước ENTER không? `spread`, tuổi mẫu, thời gian ổn định và `reader_error` bao nhiêu? |
| `HX711 AFTER ... add/remove` nhưng không ra quyết định | `weight_observation()`, `tick()` | Cân đã có hướng; bằng chứng danh tính còn thiếu gì? |
| `CAM2 EXIT ...` nhưng `cam2_outward_unconfirmed` | `select_remove_clip()`, `analyze_remove_exit()`, `exit_observation()`, nhánh REMOVE trong `tick()` | Box có **gần tay**, gần CLEAR, đủ hit, duy nhất và thuộc món trong giỏ không? |
| `CAM0 AFTER thử ... three CAM0 frames disagree` | `BasketObserver.sample_packets()` | Frame nào mất box hoặc đổi nhãn, model có nhận ổn định không? |
| `multiple_or_conflicting_items` | `_occluded_add()`, `_unexpected_gate_items()`, phần `changes` của `tick()` | CAM0 có `+1/-1` nào, CAM2 gợi ý vật mới khác nào? |
| `ĐỀ XUẤT` nhưng frontend chưa đổi | `BackendClient.submit()`, `deliver_pending()`, endpoint backend | Có `accepted` hay `BACKEND PENDING`/`rejected`? `client_event_id` có bị gửi lại không? |
| Khóa GM65 chưa mở | `FusionCoordinator.scan()`, `ScanPlacementGuard.check()` | Mã hợp lệ, ADD đã nhấc ra rồi đặt lại/REMOVE giữ ngoài, cân mới ổn định và ToF clear? Chờ khách không timeout. |
| `ADD/REMOVE LATENCY` cao | `log_decision_latency()` trong file chạy chính | Chậm ở `weight_stable`, `cam0_post_stable`, `cam2_exit_analysis_done` hay backend? |

Ví dụ nếu log có `HX711 AFTER ... remove`, `CAM2 EXIT ... thô: giay uot 0.93 gần tay 0 frame`, rồi `cam2_outward_unconfirmed`: lỗi không ở backend; `tick()` không có `hand_hits` cho khăn ướt. Xem `gate_candidate()`/`select_remove_clip()` và ảnh của những frame đó trước khi hạ ngưỡng.

## 7. Bài thực hành đầu tiên (khoảng 45 phút)

1. Mở `pi/gm65_tof_dual_online_v2.py` ở `main()`. Liệt kê ra giấy 5 đối tượng: `cart_camera`, `gate_camera`, `scale`, `coordinator`, `backend`. Dùng `F12` xem lớp của từng đối tượng.
2. Tìm chuỗi `HX711 BEFORE`. Từ chỗ log, xem `before_info()` trả về gì. Tìm `HX711 AFTER`, xem `after()` trả về gì và giá trị đó đi vào `weight_observation()` ra sao.
3. Tìm chuỗi `CAM2 EXIT`; theo `analyze_remove_exit()` sang `exit_observation()`. Trong `CartEvent`, tìm nơi lưu `exit_evidence`.
4. Mở `FusionCoordinator.tick()`. Với log REMOVE thật, đánh dấu trên bản in/code từng điều kiện ở mục 4 bằng `đúng/sai/chưa biết`. Điều kiện sai đầu tiên là đầu mối debug.
5. Dùng `F12` từ `_resolve()` sang `BackendClient.submit()`, rồi tìm endpoint backend. Ghi rõ nơi giao dịch thực sự được chấp nhận.

Khi định sửa bug, tạo một test cho **tình huống cụ thể** trong `tests/test_fusion_core.py`, `tests/test_weight_fusion.py` hoặc `tests/test_auto_remove.py`, chạy test đó trước và sau sửa. Chạy toàn bộ test trên máy phát triển từ thư mục gốc:

```powershell
python -m unittest discover -s tests -p 'test_*.py' -q
```

Test chỉ chứng minh các trường hợp đã mô phỏng; với lỗi camera/cân thực, vẫn cần chạy lại cùng kịch bản trên Pi và so các mốc log của **cùng event ID**.

## Lỗi dừng ngay lúc khởi động

Nếu chương trình chỉ hiện XNNPACK rồi thoát, cần đọc lỗi khởi động đầy đủ;
đó chưa phải bằng chứng lỗi xác nhận ADD/REMOVE. Bản mới in hai dòng ngắn:
bước nạp model nếu có, nguyên nhân tiếng Việt, loại lỗi và vị trí mã nguồn.
Chi tiết được lưu tại `pi/data/last_error.log` trên Pi.

Từ `~/release_tof_dual_v2/pi`, chạy:

```bash
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --technical-log
```

Gửi phần cuối có `Traceback` để xác định nguyên nhân. Khi chưa cập nhật bản mới,
`--technical-log` cũng bỏ bộ lọc log tiếng Việt và hiển thị exception gốc.
Không đổi model/ngưỡng nhận diện chỉ để bỏ qua lỗi kiểm tra model.

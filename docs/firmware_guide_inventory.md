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
| `fusion_weight.py` | HX711, plateau, kiểm tra 0 g khi đổi phiên, ScanPlacementGuard và đối chiếu SQL |
| `fusion_console.py` | Rút gọn log trình bày tiếng Việt; gom thông báo lặp, dịch lỗi nội bộ |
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

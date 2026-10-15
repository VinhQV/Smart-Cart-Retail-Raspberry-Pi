# Dọn thư mục V2 — 06/10/2026

Đã bỏ các bản V1, AI-only, dual-side, camera runner cũ, model dual-side và thư mục release/zip/venv lồng trong pi/.
Trước khi bỏ, đã lưu ZIP kiểm CRC thành công ở ngoài workspace:

[smartcart-before-v2-cleanup-20261006.zip](C:/Users/vinhv/.codex/visualizations/2026/09/26/01a0dddd-a2ab-7e70-b67f-a85ef6413b11/smartcart-before-v2-cleanup-20261006.zip)

## Phần dùng chung được giữ bằng module mới

| File cũ | Module V2 mới |
|---|---|
| gm65_ai_backend_offline_v2.py + gm65_backend.py | gm65_scanner.py: Scanner và find_gm65_port |
| gm65_ai_hand_flow.py | product_labels.py: bảng nhãn |
| detect_10products_image.py | image_utils.py: letterbox, tọa độ, NMS |
| product_detector_offline.py | cart_detector.py: ProductDetector |
| model_backend.py | gate_detector.py: LiteRTDetector |

Các thuật toán helper/model được copy nguyên và so AST; logic core, cân, ToF, buffer, GM65 placement và session giữ nguyên.
Chỉ thay import, vị trí công cụ/test và tài liệu. Các file cấu hình/hiệu chuẩn, backend và model V2 được giữ.
best_taycamvat.tflite được giữ để đối chiếu; gate_v5_candidate.tflite là model đang chọn nhưng chưa có trên Windows.

## File/thư mục đã xóa

- `pi/ai_first_engine.py`
- `pi/ai_only_dual_engine.py`
- `pi/ai_only_presence_engine.py`
- `pi/benchmark_dual_side_model.py`
- `pi/benchmark_v1.py`
- `pi/benchmark_v1_plan.csv`
- `pi/BENCHMARK_V1.md`
- `pi/detect_10products_image.py`
- `pi/dual_camera.py`
- `pi/dual_side_core.py`
- `pi/dual_side_vision.py`
- `pi/gm65_ai_backend_offline_v2.py`
- `pi/gm65_ai_hand_flow.py`
- `pi/gm65_ai_presence_online.py`
- `pi/gm65_backend.py`
- `pi/gm65_tof_dual_side_online.py`
- `pi/model_backend.py`
- `pi/product_detector_offline.py`
- `pi/online_presence.py`
- `pi/REMOVE_FLOW.md`
- `pi/run_dual_side_3tof.sh`
- `pi/stream_one_camera.py`
- `pi/stream_one_camera_tof.py`
- `pi/tof_i2c_binary.py`
- `pi/usb_camera.py`
- `pi/test_dual_side.py`
- `pi/test_online_presence.py`
- `pi/models/best_dual_side.tflite`
- `docs/ARCHITECTURE.md`
- `docs/DUAL_SIDE_TRIAL.md`
- `docs/V2_EVENT_FLOW.md`
- `scripts/run_pi_v1.sh`
- `scripts/run_pi_v2.sh`
- `pi/SmartRetailCart_RaspberryPi`

## Các file chuyển chỗ

- `pi/test_auto_remove.py` → `tests/test_auto_remove.py`
- `pi/test_event_basket.py` → `tests/test_event_basket.py`
- `pi/test_event_messages.py` → `tests/test_event_messages.py`
- `pi/test_fusion_backend.py` → `tests/test_fusion_backend.py`
- `pi/test_fusion_core.py` → `tests/test_fusion_core.py`
- `pi/test_fusion_hardware.py` → `tests/test_fusion_hardware.py`
- `pi/test_fusion_preview.py` → `tests/test_fusion_preview.py`
- `pi/test_gate_buffer.py` → `tests/test_gate_buffer.py`
- `pi/test_gm65_lock.py` → `tests/test_gm65_lock.py`
- `pi/test_gm65_placement.py` → `tests/test_gm65_placement.py`
- `pi/test_gm65_runner.py` → `tests/test_gm65_runner.py`
- `pi/test_weight_fusion.py` → `tests/test_weight_fusion.py`
- `pi/benchmark_add_inference.py` → `tools/benchmark_add_inference.py`
- `pi/probe_dual_camera_fps.py` → `tools/probe_dual_camera_fps.py`
- `pi/tof_i2c_three.py` → `tools/tof_i2c_three.py`
- `pi/verify_release.py` → `tools/verify_release.py`
- `pi/TOI_UU_V2_EDGE_AI.md` → `docs/TOI_UU_V2_EDGE_AI.md`

Cache __pycache__ được dọn. Không xóa .codex/.git hay dữ liệu pending/hiệu chuẩn.
Copy cả bộ pi/ mới khi cập nhật Pi, không chỉ main. Các lần kiểm tra ở máy Windows dùng mock,
không xác nhận timing GPIO hoặc độ chính xác model thực tế trên Pi.

## Kết quả kiểm tra sau khi dọn

- 195 bài test V2 qua, gồm kiểm tra import/scanner sau khi tách module.
- 13 module firmware đều nằm trong chuỗi import của V2; không còn import engine cũ.
- Các file Python biên dịch được; entry point V2 mở được `--help`.
- Metadata và SHA256 của `best_4.tflite`, `best_taycamvat.tflite` khớp bản đã lưu.
- 27 lưu đồ được tạo lại; 87 tham chiếu hàm và 114 liên kết code được kiểm tra.
- Chưa kiểm tra `gate_v5_candidate.tflite` tại Windows vì file này chưa có trong bản local từ trước khi dọn.

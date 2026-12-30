# SmartCart V3 Final — tích hợp nhận diện V3 và giao dịch V2

Mã V3 hiện hành nằm trên nhánh **`v3-final`**. Xem
[cài đặt từ GitHub và tạo gói triển khai](docs/V3_GITHUB.md).

## Cập nhật 30/10/2026

Bản `final_realtime_20261030` giữ hai camera, ba ToF, cân HX711 và GM65.
AI loại kết quả đến muộn của lượt trước. Khi máy chủ xác nhận thêm hoặc
xóa món, Pi phát [tiếng báo](v3/BUZZER.md). Dùng `--no-buzzer` để tắt.
Nhân viên có thể [hủy lượt chưa xác nhận](v3/CANCEL_UNKNOWN_ITEM.md)
bằng phím `C` sau khi lấy món ra và chờ cân ổn định.

- [Pin Waveshare UPS HAT 2S](v3/UPS_BATTERY.md) được theo dõi khi bật `--ups-battery`.
- [Xem log giao dịch](docs/V3_READABLE_LOG.md) và [ghi dữ liệu kiểm thử](docs/V3_RESEARCH_PROTOCOL.md).
- [Thay đổi xử lý ảnh theo lượt](docs/V3_REALTIME_FIX_20261021.md).

## Lịch sử tích hợp

**Cập nhật độ trễ 15/10/2026:** V3 Final đọc catalog và giỏ đồng thời trước
GET kiểm phiên, thêm log `V3 FINAL LATENCY` tách bằng chứng/GET/POST.
[Đo độ trễ và cập nhật Pi](docs/V3_FINAL.md#đo-độ-trễ-addremove--cập-nhật-15102026).

**Model mới 14/10/2026 đã được chuyển và chọn mặc định:**
`pi/models/gate_v3_final_320.tflite`, YOLO11n 5 sản phẩm + tay.
[Cập nhật model V3 Final](docs/V3_FINAL_MODEL_20261014.md) có gói triển khai,
hash, kiểm thử chuyển đổi và cách chọn model Poca cũ để so sánh.

**Bản tích hợp `integrated_final_20261014`:** nhận diện V3 realtime bằng một
model YOLO11n 320 cho hai camera; cân DMA trên Pi 4; giữ catalog SQL,
giỏ backend, GM65 và nhật ký gửi lại của V2. Hướng dẫn hiện hành:
[V3 Final](docs/V3_FINAL.md). Đã tích hợp và kiểm thử phần mềm tại máy phát
triển; cần nghiệm thu lại trên Pi và frontend thật trước khi bàn giao.

```bash
cd ~/release_tof_dual_v2
bash v3/setup_hx711_dma.sh
bash v3/run_v3_final.sh "https://URL-BACKEND-HIEN-TAI" --show-ai
```

Không truyền URL vào `v3/run_v3.sh` vẫn chạy V3 offline. Dừng V2 trước khi
chạy V3; hai chương trình dùng chung phần cứng và nhật ký chờ ACK.
Phần bên dưới mô tả V2 giữ lại để đối chiếu/quay lại.

[V3: hai camera + ba ToF trigger + một model](docs/V3_SINGLE_MODEL.md):
runner riêng `v3/run_v3.sh`, AI realtime theo trigger, giữ kiểm cân/GM65/backend.
Mặc định V3 chạy offline để thử hai camera/ToF/AI; thêm `--backend-url` khi
cần bật giao dịch online.

Một camera toàn giỏ + một camera ngang, hai model TFLite, ba ToF, HX711 và GM65.
Điểm chạy duy nhất: **pi/run_v2_3tof.sh** → **pi/gm65_tof_dual_online_v2.py**.

## Thư mục

| Thư mục | Nội dung |
|---|---|
| `pi/` | Firmware, model, mapping và hiệu chuẩn cân |
| `tests/` | Kiểm thử V2, không dùng chạy giỏ |
| `tools/` | Chẩn đoán ToF/camera, benchmark AI và kiểm release |
| `backend/` | API, database, session và giỏ được xác nhận |
| `scripts/` | Khởi động backend trên Windows |
| `docs/` | Lưu đồ, học code, debug và lịch sử dọn |

[Lưu đồ từng file](docs/LUU_DO_FIRMWARE_V2.md) · [Học code](docs/HOC_CODE_SMARTCART_V2.md) ·
[Đọc code để debug](docs/DOC_CODE_DE_DEBUG_V2.md) · [Các file đã dọn](docs/DON_DEP_V2.md).

[Đồng bộ cân chuẩn từ SQL với Pi](docs/DONG_BO_CAN_SQL_V2.md): cấu hình sản phẩm, payload và bàn giao backend.
[Cân chuẩn 10 sản phẩm theo số đo](docs/10_PRODUCT_WEIGHTS.md): đã cập nhật và xác minh trên server.
[ADD nhanh bằng hai camera + cân SQL](docs/FAST_ADD_V2.md): điều kiện xác nhận, cập nhật Pi và đo latency.
[Bản thử ADD 2/3](docs/FAST_ADD_2OF3.md): runner riêng, cân SQL ±5 g và một frame CAM0 hoặc CAM2; ít bằng chứng hơn V2 thường.
[Popup khóa GM65 trên frontend](docs/GM65_FRONTEND_ANOMALY.md): API cảnh báo, điều kiện mở khóa và cập nhật Pi.
[Quét REMOVE sớm và phím C](docs/GM65_REMOVE_VA_MO_KHOA.md): cân ổn định sớm, dừng AI khi quét mã và hủy giao dịch lỗi.
[Cân HX711 nhanh và phục hồi tín hiệu](docs/HX711_NHAY_VA_ON_DINH.md): cụm mẫu mới, nhận tín hiệu chậm và công cụ đo cân trên Pi.

## Chạy trên Pi

Dùng virtualenv `~/smartcart-litert/.venv` đã cài các gói trong `pi/requirements.txt`:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Runner dùng đường camera/scanner by-id đã cấu hình cho giỏ của bạn. `s` xem giỏ.
**C/c hủy giao dịch chưa gửi và mở khóa lỗi**, giữ nguyên giỏ và phiên; đợi
ACK tắt cảnh báo và ToF CLEAR. Không hủy POST đang chờ ACK hoặc bỏ kiểm tra
giỏ trống của phiên mới.
**Ctrl+C kết thúc phiên active, tạo giỏ server mới trống và tắt popup GM65** theo
yêu cầu vận hành. Chờ `CTRL+C RESET OK` trước khi chạy lại. `q` thoát và giữ phiên.
Lấy hết hàng vật lý ra trước khi bắt đầu giỏ mới; reset server không tare cân.

| Thiết bị | Cấu hình |
|---|---|
| CAM0 | `models/best_4.tflite`, confidence 0,90 |
| CAM2 | `models/gate_v5_candidate.tflite`, confidence 0,80 |
| Model CAM2 đối chiếu | `models/best_taycamvat.tflite` |
| ToF | XSHUT BCM17/27/22, I2C 0x30/0x31/0x32, bất kỳ `<500 mm`; ENTER 2 / CLEAR 5 mẫu |
| HX711 | DT BCM23/chân 16, SCK BCM24/chân 18; `hx711_calibration.json` |
| Nhãn | `product_labels.py`: 10 sản phẩm + tay, đúng thứ tự metadata |
| SKU | `ai_10products_mapping.json` nối class model với catalog backend |

**gate_v5_candidate.tflite chưa có trong workspace Windows này.** Runner vẫn chọn model đó theo cấu hình bạn đang dùng trên Pi. Cần giữ/copy model hiện có trên Pi vào `pi/models/` khi triển khai. Để chủ động thử model đối chiếu, thêm `--gate-model models/best_taycamvat.tflite` vào lệnh trên.

## Logic

Camera/cân/ToF đọc liên tục; AI theo event. RAW ENTER chốt BEFORE và giỏ backend. CLEAR mở nhánh AFTER: tăng từ 10 g là hướng ADD, giảm từ 10 g là REMOVE. CAM0/CAM2 xác minh danh tính; mỗi Decision cập nhật một đơn vị.

Danh tính chưa đủ thì khóa GM65 vô thời hạn. ADD phải nhấc ra-quét-đặt lại; REMOVE giữ ngoài. Chỉ gửi khi cân sau quét mới ổn định trong ±10 g mốc khóa, hướng đúng và ToF CLEAR. Kiểm phiên frontend trước POST; pending được retry cùng event/session. Giỏ chỉ thay sau accepted của backend.

Nếu khách quét chủ động trong lúc lấy hàng, mã thuộc giỏ và cân giảm ổn định
khớp SQL thì xác nhận REMOVE bằng barcode, dừng AI còn dư. Đường này dùng
plateau mới sau CLEAR còn tươi, kiểm lại phần cứng và phiên trước POST.

V2 có HX711 mặc định yêu cầu `expected_weight_g` và `weight_tolerance_g` hợp lệ từ
`GET /api/v1/products`. Danh tính AI/GM65 phải khớp khối lượng một món trong dung sai SQL.
AI gửi `verification_mode=fusion`; GM65 giữ `barcode_only` kèm delta HX711.
Thiếu/sai cấu hình hoặc cân lệch thì giữ khóa GM65, không cập nhật giỏ.
Catalog tự tải lại nền mỗi 30 s lúc rảnh/chờ GM65, không đổi giữa lúc AI đang quan sát event.
`--allow-missing-product-weight` chỉ dành cho catalog cũ có cả hai trường chưa khai báo;
không bỏ qua sai số của sản phẩm đã có cân chuẩn.

**ADD nhanh bật mặc định với HX711:** thử 1 frame CAM0 BEFORE, 1 AFTER và 1 CAM2
trong passage. CAM0 phải tăng đúng một món, CAM2 thấy cùng SKU gần tay, cân khớp SQL
và số lượng phù hợp giỏ đã khóa. Kiểm lại cân/ToF/camera sau AI và trước POST.
Đủ thì gửi ngay, không đợi bộ 3+3 frame; thiếu/mâu thuẫn thì dùng buffer hiện tại.
Cache tái dùng detections của cùng frame. Thêm `--no-fast-add` để đối chiếu luồng cũ.
CAM0 chạy song song với tìm CAM2; mặc định thử tối đa 3 ứng viên CAM2 và dừng sớm
khi một frame đủ. HTTP giữ kết nối TLS riêng mỗi thread để giảm việc kết nối lại.
Log latency tách thời gian GET kiểm phiên và POST quyết định.

CAM0 chuẩn bị một ảnh AFTER trong lúc chờ cân ổn định nếu thấy hướng tăng tạm
thời; hướng tạm thời chỉ dùng để lên lịch AI. Ảnh được dùng lại khi cân đã ổn
định, đúng event/CLEAR và camera chưa kết nối lại. Khi CAM2 bổ sung đủ bằng
chứng, đường nhanh xét cache ngay cả khi worker đồng thuận CAM0 chưa chạy hết;
worker dừng giữa hai lượt inference sau khi có quyết định.
Log `ẢNH | Món sát mép ảnh trước: ...; ảnh sau: ...` cho biết sản phẩm nào
đang chặn đường nhanh. Món mới bị cắt hoặc che vẫn cần xác minh bổ sung/GM65.

## Kiểm thử và công cụ

Từ thư mục gốc, với Python đã cài dependency:

```bash
python -B -m unittest discover -s tests -p 'test_*.py'
python -B tools/verify_runtime_layout.py
```

Dừng firmware trước khi chạy tool dùng cùng camera/GPIO. Trên Pi, từ thư mục gốc dự án:

```bash
source ~/smartcart-litert/.venv/bin/activate
python tools/tof_i2c_three.py --xshut 17 27 22 --raw-only
python tools/probe_dual_camera_fps.py --cam0 /dev/video0 --cam2 /dev/video2
python tools/benchmark_add_inference.py --gate-model pi/models/gate_v5_candidate.tflite
python tools/verify_release.py --gate-model pi/models/gate_v5_candidate.tflite
```

Backend chạy riêng, dùng `backend/requirements.txt`, `backend/.env.example`, `scripts/start_backend.ps1`.
Frontend không nằm trong workspace; xem [bàn giao frontend](BAN_GIAO_FRONTEND_REALTIME.md).

**Khi cập nhật Pi sau lần dọn này, copy cả bộ thư mục pi/ mới**, gồm các module vừa tách. Copy riêng main sẽ thiếu dependency. Giữ hiệu chuẩn, model đang dùng và database pending hiện có trên Pi.

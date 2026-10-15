# V3 Final: nhận diện V3 và giao dịch V2

**Cập nhật model mới:** xem [V3 Final model 14/10/2026](V3_FINAL_MODEL_20261014.md).
V3 hiện chọn `gate_v3_final_320.tflite` mặc định. Gói tích hợp và hash Poca
trong tài liệu này là mốc trước cập nhật; luồng cân/GM65/backend vẫn áp dụng.

Build: `integrated_final_20261014`, Raspberry Pi 4. Bản này tích hợp bộ
nhận diện offline `reliable_candidate_20261013` vào catalog, phiên, giỏ,
GM65 và gửi giao dịch của V2. Không gọi lại thuật toán hai model V2.

## Phần đã tích hợp

| Thành phần | Hành vi của bản final |
|---|---|
| Camera | Hai luồng USB 640×480, yêu cầu 30 FPS, buffer driver 4; tốc độ thực tùy camera |
| ToF | Ba cảm biến BCM17/27/22; bất kỳ cảm biến <500 mm đủ ENTER kích hoạt AI |
| Model | Một interpreter YOLO11n float32 320 dùng chung cả hai góc |
| Ảnh | Chọn ảnh gốc gần thời điểm vật đi qua; ring và phục hồi ROI có ngân sách giới hạn |
| Danh tính | Một ảnh sản phẩm đủ mạnh có thể xác nhận; không bắt buộc thấy tay hoặc đủ cả hai góc |
| Cân | HX711 process riêng, clock pigpio DMA; BEFORE/AFTER thật, mới và ổn định |
| Hướng | Tăng ít nhất 10 g → ADD; giảm ít nhất 10 g → REMOVE |
| SKU | Nhãn model → mapping barcode → sản phẩm hoạt động trong SQL |
| Xác minh | Cân chênh lệch phải khớp khối lượng đóng gói và dung sai SQL |
| REMOVE | Barcode phải có trong giỏ server trước thao tác |
| Giỏ | Chỉ cập nhật sau ACK `accepted`; mỗi sự kiện thay đổi đúng một đơn vị |
| Gửi lại | Giữ nguyên event ID, session và payload trong SQLite khi mất ACK |
| GM65 | ADD lấy ra–quét–đặt lại; REMOVE quét và giữ ngoài; cân, CLEAR và ACK vẫn bắt buộc |

Nhãn model: `BIMBIMPOCA`, `CAFEG7`, `giay uot`, `sua Vina`, `sua dac`,
`tay`. ID tay là 5, lấy từ metadata. SHA256 model:
`f2c99550cfd3a97f755028fcfd9011da1c7996341eb54b546758c2c6cf519ecf`.
GM65 có thể xử lý các SKU khác đã tồn tại trong mapping/catalog V2; AI hiện
chỉ nhận năm sản phẩm trên. Không đoán sản phẩm từ số gram.

## Luồng chốt giao dịch

1. Đọc phiên active và giỏ server. Khởi động/restart phải có cân mới ổn
   định, ToF CLEAR và giỏ vật lý khớp giỏ server. Giỏ mới cần 0 g ±10 g.
   Không tự tare, tự tạo phiên hoặc tự xóa nhật ký khi khởi động.
2. ENTER chốt mốc BEFORE, phiên, giỏ trước thao tác và thế hệ camera/ADC.
   AI bắt đầu khi hàng đang đi qua, dùng cả hai camera qua cùng interpreter.
3. Giữ nhãn đủ mạnh trong cùng lượt; cân AFTER ổn định xác định ADD/REMOVE.
   Nếu danh tính, hướng, SKU và cân SQL phù hợp thì có thể gửi trước CLEAR.
4. Worker backend đọc lại catalog và giỏ đồng thời, rồi kiểm phiên bằng GET
   cuối cùng; main kiểm lại cân/camera.
   Worker chỉ gửi khi main vừa xác nhận bằng chứng còn mới. HTTP không
   chạy trên vòng thu ảnh; SQLite nhật ký có đúng một worker sở hữu.
5. POST ghi nhật ký trước khi gửi. Khi ACK không xác định, giữ khóa giao
   dịch và gửi lại đúng payload; không nhận thêm lượt và không cộng giỏ cục bộ.
6. ACK accepted mới hiện `ĐÃ THÊM`/`ĐÃ XÓA` cùng tên và gram. Chờ CLEAR,
   cân còn ở mức đã xác nhận và ACK tắt popup trước khi nhận món tiếp theo.
7. AI yếu/mâu thuẫn, SKU không rõ hoặc cân SQL không khớp chuyển GM65.
   Thiếu BEFORE, ADC reset hoặc camera reconnect không thể được chữa bằng
   quét mã: khôi phục giỏ vật lý rồi bấm C để lấy mốc mới.

Một lượt giả do ToF nhưng không đổi cân không tạo giao dịch sản phẩm.
Nếu bỏ/lấy nhiều món cùng lúc, hệ thống có thể yêu cầu xác minh thay vì
tự đoán số lượng. Các nguồn bằng chứng chỉ có hiệu lực trong chính lượt đó.

## Đo độ trễ ADD/REMOVE — cập nhật 15/10/2026

Sau khi AI và HX711 đủ bằng chứng, bản cũ gọi tuần tự GET products, GET cart,
GET active session rồi POST decision. Bản mới cho GET products và GET cart
chạy đồng thời trên hai kết nối HTTP riêng; GET active vẫn chạy sau khi cả
hai đọc xong, trước khi main kiểm lại bằng chứng và gửi POST. Không bỏ bước
đọc cân chuẩn SQL, đối chiếu giỏ hay kiểm phiên. Thời gian cụm hai GET thay
từ tổng hai lượt thành thời gian của lượt chậm hơn, tùy mạng và server thật.

Log `V3 FINAL LATENCY` dùng cùng `event` với ACK để tách:

- `evidence`: ENTER đến khi danh tính/hướng/cân đủ tạo quyết định; GM65 tính
  cả thời gian chờ quét và đặt lại.
- `preflight`: thời gian worker kiểm catalog/giỏ/phiên, đến lúc main nhận kết quả.
- `post`: thời gian gửi và nhận ACK, gồm ghi/xóa journal và vòng main nhận kết quả.
- `enter_to_now`: tổng thời gian từ ENTER tại mốc nhận kết quả worker.
- `candidate_to_now`: thời gian từ quyết định hợp lệ gần nhất đến mốc đó.
- `result`: `ready`, `accepted`, `rejected` hoặc `error`; `retry` được đo
  riêng khi mất ACK. Các khoảng dùng đồng hồ monotonic trên Pi.

`evidence` không phải riêng thời gian model: nó gồm thao tác vật lý, chọn ảnh,
inference và chờ cân. Các log trên không đo được thời gian browser hiển thị.
Nếu `post` đã `accepted` mà UI còn chậm, cần đo polling/push và render tại
frontend. Frontend không có trong repo; backend hiện có REST, chưa có stream
SSE/WebSocket. Chưa có số đo giảm độ trễ trên Pi/frontend thật.

Gói cập nhật: `output/v3_final_latency_20261015.zip`, chứa cùng model hiện tại
và firmware đã sửa. Dừng V3 và giải quyết POST đang chờ ACK trước khi cập nhật.
Chép ZIP vào thư mục dự án trên Pi, giữ calibration/database/journal hiện có:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_final_latency_20261015.zip .
python3 tools/verify_v3_final.py
bash v3/run_v3_final.sh "https://URL-BACKEND-HIEN-TAI" --show-ai
```

Tạo lại gói tại thư mục gốc workspace sau khi có log kiểm thử đầy đủ:

```bash
python tools/build_v3_final.py --output output/v3_final_latency_20261015.zip --validation output/v3_final_latency_verified_tests.txt --build-name integrated_final_latency_20261015
```

## Triển khai trên Pi đang có V2/V3

Gói `output/v3_final_20261014.zip` gồm firmware, model, tài liệu và backend
nguồn. Không chứa calibration, database, journal, `.env`, virtualenv hoặc
dataset. Giữ hiệu chuẩn cân và catalog đang dùng; không chép file cân từ Windows.

Trước khi cập nhật: dừng V2/V3, giải quyết giao dịch chờ ACK nếu có, lưu
bản sao thư mục `v3`, các file Python trong `pi`, mapping và model đang dùng.
Không chạy hai firmware đồng thời vì cùng đọc GPIO, camera và journal.

Chép gói từ PowerShell Windows (mỗi dòng là một lệnh riêng):

```powershell
Set-Location "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2"
scp .\output\v3_final_20261014.zip vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên terminal Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_final_20261014.zip .
python3 tools/verify_v3_final.py
bash v3/setup_hx711_dma.sh
bash v3/run_v3_final.sh "https://URL-BACKEND-HIEN-TAI" --show-ai --trace-passages --save-failed-clips
```

Thay URL bằng server/frontend đang dùng. Giữ cân hiện có
`pi/hx711_calibration.json`. Runner dùng virtualenv
`~/smartcart-litert/.venv`; đường camera/scanner by-id như V2 hiện tại.
`setup_hx711_dma.sh` kiểm/cấu hình daemon pigpio, cần chạy lại sau reboot
nếu daemon chưa chạy. Cần module Python pigpio trong virtualenv.

Chỉ thử offline:

```bash
bash v3/run_v3.sh --show-ai
```

Phím terminal hoặc cửa sổ camera: Q/ESC thoát giữ phiên; S xem giỏ server;
C hủy lượt chưa gửi khi giỏ vật lý đã khôi phục đúng. C không xóa POST
chờ ACK. Ctrl+C giữ hành vi V2 đã thống nhất: kết thúc phiên active,
tạo giỏ server mới trống và tắt cảnh báo; phải thấy `CTRL+C RESET OK`.
Lấy hết hàng vật lý trước khi mua trong phiên mới; reset server không tare.

## Backend và frontend

Firmware không ghi cân chuẩn vào SQL. Server phải có cả năm SKU hoạt động,
barcode đúng mapping, `expected_weight_g` là khối lượng cả bao bì đo thật,
`weight_tolerance_g` là dung sai đã nghiệm thu. Thiếu cấu hình sẽ chặn READY.
Tên `vision_class` SQL có thể khác tên model: nối bằng barcode.

Backend trong gói bổ sung hợp đồng V3 nhưng giữ endpoint V2:

- `GET /health`: `cart_decision_contract.version=3`,
  `current_session_guard=true`, `session_bound_anomaly=true`.
- `POST /api/v1/cart/decisions`: thêm `require_current_session=true`.
  Server kiểm phiên mới nhất trong cùng transaction SQL. Replay một event
  đã xử lý vẫn trả ACK cũ, kể cả frontend đã đổi phiên, không cộng thêm lần nữa.
- `POST /api/iot/set-weight-anomaly`: nhận `detected`, `session_id`,
  `client_event_id`, `code`, `reason`, `message`; từ chối cảnh báo phiên cũ.
- `GET /api/iot/weight-anomaly` và `GET /api/v1/cart/{session_id}` trả
  `hasUnscannedProduct`. Frontend cần hiển thị/mở khóa theo trạng thái này.
- Guarded V3 phải gửi cân HX711 thật, delta có dấu và cân chuẩn SQL hợp lệ;
  barcode-only không được bỏ cân. Client V2 cũ giữ hợp đồng cũ.

Nếu server hiện tại là bản V2 khác (ví dụ backend/frontend do thành viên
khác quản lý), firmware vẫn dùng endpoint V2 và kiểm phiên tại Pi. Muốn
kiểm phiên nguyên tử phía server cần tích hợp các trường/endpoint trên
vào server đó. Không ghi đè ứng dụng frontend ngoài workspace. Mã backend
đã cập nhật cục bộ; chưa triển khai lên ngrok/server đang vận hành.

Backend cùng repository: giữ `.env` và database hiện có, cài
`backend/requirements.txt`, restart bằng cách đang vận hành. Schema mới
chỉ thêm bảng `cart_anomalies`; không xóa giỏ, catalog hay lịch sử.
Trên Windows có thể dùng `scripts/start_backend.ps1` nếu backend/.venv
đã sẵn sàng. Không tự seed lại số gram của năm SKU từ file offline.

## Nghiệm thu và giới hạn

Kiểm thử tự động sử dụng camera/GPIO mô phỏng, SQLite thật và HTTP API
cục bộ: ADD/REMOVE năm SKU, một ảnh không có tay, chốt trước CLEAR,
GM65 cả hai hướng, mất ACK/replay, đổi phiên/giỏ, cân reset, camera
reconnect, thay đổi cân trong preflight và popup tắt chưa có ACK.
Bộ kiểm thử cũ V2 cũng được chạy lại. Kiểm ảnh ghi thật bằng model hiện
có cho thấy ROI cứu được một lượt Poca lấy ra; đó không phải đo latency Pi.

Nhật ký nghiệm thu phần mềm: `output/v3_final_verified_tests.txt` —
666 kiểm thử qua trong 22,968 giây tại Windows; có kiểm thử FastAPI thật
với SQLite tạm. Model replay và kiểm gói có JSON riêng trong `output`.
Các ca bổ sung kiểm ACK trả nhầm giỏ/phiên, restart khi mất ACK và
Ctrl+C chỉ tắt popup của phiên mới đã được xác nhận.

Chưa có số liệu nghiệm thu độ chính xác năm SKU của bản final trên phần
cứng thật, chưa thử PostgreSQL trực tiếp và frontend thật ngoài workspace.
Một ảnh có thể nhầm nhãn, nhất là hai SKU có khối lượng gần nhau; cân SQL
không phân biệt được hai món có cùng gram. Không cam kết 90%/100% trước khi đo.

Đề xuất nghiệm thu: mỗi SKU ít nhất 20 ADD và 20 REMOVE, gồm nhanh/chậm,
các mặt bao bì và vị trí tay khác nhau; ghi đúng tên + đúng hướng + đúng
giỏ sau ACK, tỷ lệ yêu cầu GM65, không ra kết quả và ENTER→ACK. Tách tỷ
lệ tự động đúng khỏi tỷ lệ đúng sau GM65; không loại lượt thất bại khỏi mẫu.
Thử thêm rút USB, mất mạng sau POST, frontend đổi phiên, tay không mang
hàng, hai món cùng lúc và giữ tay lâu. Chỉ tăng phạm vi SKU sau nghiệm thu này.

Bản sao trước tích hợp tại Windows:
`backups/v3_integration_before_20261014.zip`. V2 vẫn chạy bằng
`pi/run_v2_3tof.sh` với model V2 đang có trên Pi. Khi quay lại V2 vẫn phải
giải quyết journal chờ ACK; không xóa journal để mở khóa.

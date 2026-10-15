# V3: hai camera, ba ToF kích hoạt, một model

**Hướng dẫn hiện hành: [V3 Final](V3_FINAL.md).** Build tích hợp
`integrated_final_20261014` dùng realtime, một ảnh mạnh, HX711 DMA và
model năm sản phẩm; thêm URL bật giao dịch V3 Final, không gọi engine V2.
Không truyền URL vẫn chạy offline. Mô tả buffer nhiều ảnh bên dưới là
lịch sử phát triển; cấu hình nghiệm thu mới nằm trong V3_FINAL.md.

V3 có runner riêng `v3/run_v3.sh` → `v3/run.py`. **Mặc định chạy offline**,
không cần URL, không gọi HTTP và không cần server đang chạy. Dùng ba ToF
BCM17/27/22 và hai camera USB 640×480 yêu cầu 30 FPS. Mặc định có HX711
để hiện khối lượng và kết quả bỏ vào/lấy ra cục bộ; không khởi tạo GM65
hay giỏ giao dịch backend. Thêm `--no-weight` để chỉ thử AI/ToF.
Khi thêm `--backend-url`, runner bật engine cân/GM65/backend hiện tại.

HX711 offline mặc định chạy **process riêng + clock DMA pigpio trên Pi 4**.
Sau khi cập nhật, chạy `bash v3/setup_hx711_dma.sh` một lần và sau reboot
nếu daemon chưa chạy. DMA tạo 25 xung A/128; dữ liệu lấy từ notification
GPIO có timestamp, không lấy 24 bit bằng các lần đọc GPIO Python trễ.
Dành lõi CPU cuối cho cân khi có ít nhất 3 lõi cho ứng dụng; AI/camera/ToF
thừa hưởng các lõi còn lại. Xung lỗi, mất notification hoặc reset vẫn chặn
xác nhận; giữ hệ số, chân GPIO, dung sai và điều kiện ổn định hiện tại.
Chỉ một chương trình đọc cân; không dùng chung wave engine pigpio với
chương trình khác. Theo dõi `clock_faults/resets/saturated` khi chạy AI.
Tùy chọn cũ: `--weight-clock native` (cần build C) hoặc `python`;
`--weight-reader thread` dùng Python. V3 Final dùng process + DMA như offline;
runner V2 cũ vẫn giữ bộ đọc Python trước đó.
Chi tiết cài đặt và kiểm tra: `docs/V3_DMA_PASSAGE_FIX.md`.
Model mặc định hiện tại **`pi/models/gate_v3_final_320.tflite`**, YOLO11n
float32 input 320 từ lần train 14/10/2026, dùng chung cho hai góc.
Model Poca trước đó giữ ở `gate_v3_5products_320.tflite` để so sánh.
Thứ tự nhãn lấy từ metadata:
`BIMBIMPOCA, CAFEG7, giay uot, sua Vina, sua dac, tay`; tay ID 5.
Kết quả, preview và buffer dùng cùng thứ tự; khối lượng tra theo tên nhãn.
V3 offline hỗ trợ tập con các sản phẩm đã có mapping và đúng một nhãn tay,
kể cả model 2 nhãn, 6 nhãn hoặc 11 nhãn. Nhãn lạ/trùng/mất tay bị từ chối.
Input lấy từ tensor/metadata, không ép size của model khác.
Có thể chọn model cũ bằng `--model`; không tự fallback khi thiếu model.

Online V3 Final cũng mặc định model 6 nhãn này. Barcode mapping nối năm
nhãn sản phẩm với SQL; không ép thành 11 nhãn V2. Nhãn tay ID 5 được
giữ đúng cả offline/online. Xem `V3_FINAL.md` cho gói triển khai mới.

Hai camera hiện cùng quan sát vùng hàng đi qua: cùng model nhận diện sản
phẩm và tay trên cả hai ảnh. Góc cam không yêu cầu crop/xoay bằng code khi
chưa đo vùng nhìn thực tế; công cụ giữ toàn ảnh để tránh cắt mất hàng sát
mép. Chỉ đổi model không tự bổ sung kiến thức về góc mới; cần đánh giá
candidate V5 trên ảnh cả hai góc, rồi train thêm nếu nhận diện chưa tốt.

## Luồng hoạt động

V3 offline đã có **AI phân tích lại buffer lượt ToF**, ngoài nhận diện live.
Camera giữ ring 12 frame để chốt đoạn trước ENTER; mỗi lượt lưu mẫu cách
nhau ít nhất 100 ms, tối đa 24 ảnh/camera. Giữ ảnh đầu lượt, cuối lượt và
lân cận thời điểm model đã thấy sản phẩm. Đoạn lưu từ RAW ENTER −0,35 s
đến CLEAR +0,35 s; buffer driver 4 frame chỉ là cấu hình thu ảnh riêng.

Khi live có ứng viên nhưng chưa đủ bằng chứng, có thể chạy tối đa hai
lượt buffer ngay trong đoạn ToF đang chắn, sau khi cả hai góc có đủ ảnh.
Sau CLEAR chọn thêm ảnh chưa phân tích, khác thời điểm và cân bằng hai
góc. Ưu tiên vùng thời gian đã có nhãn sản phẩm/tay và vùng có chuyển động,
rồi độ phủ thời gian và độ nét. Các điểm chọn ảnh chỉ xếp lịch, không
được dùng làm bằng chứng nhận diện. Tổng tối đa **6 lượt AI bổ sung / 3 giây
soft budget**, kiểm giữa các invoke; một invoke đang chạy có thể vượt
budget. Tất cả vẫn dùng đúng một interpreter trong owner thread.

Xác nhận danh tính cần ít nhất **hai ảnh hỗ trợ cùng nhãn** (≥0,65), trong
đó có ít nhất một ảnh đạt `--result-confidence` (mặc định 0,80). Hai ảnh
cùng camera phải khác timestamp ít nhất 0,12 s; hai góc có thể bổ trợ nhau.
Một ảnh infer/cache lặp lại không được tính thêm lượt hỗ trợ. Nhãn mạnh
mâu thuẫn, nhiều món, lỗi cân hoặc reset ADC vẫn chặn xác nhận. Không
chọn một nhãn chỉ vì nó có confidence cao nhất rồi bỏ qua bằng chứng khác.

```bash
bash v3/run_v3.sh --show-ai --weight-reader process
# Điều chỉnh ngân sách nếu cần:
bash v3/run_v3.sh --show-ai --buffer-frames 24 --buffer-ai-calls 6 --buffer-ai-seconds 3
```

`V3 BUFFER` in số ảnh đã lưu, camera/frame được infer lại, nhãn/confidence
và số lượt bổ sung. Khi đủ danh tính thì dừng phục hồi, chờ cân mới ổn định.
Ảnh buffered chỉ dùng khi token khớp chính lượt đó; reconnect camera hủy
clip. Mặc định archive hai góc 640×480 BGR tối đa khoảng 42,2 MiB, ngoài
ring camera, cache AI và bộ nhớ model. Lượt mới/hủy giải phóng archive.
Buffer AI không khắc phục lỗi clock/saturation HX711; cần kiểm riêng log
`V3 HX711` nếu kết quả vẫn bị chặn do ADC reset.

1. Khởi động: nạp đúng **một ProductDetector / một interpreter** trong
   thread `v3-single-model`; allocate một lần và chạy một ảnh warmup.
2. Camera, ToF và cân đọc liên tục. Khi chưa có trigger/giao dịch cần AI,
   model không invoke thêm. ToF vẫn debounce ENTER 2 mẫu / CLEAR 5 mẫu.
3. Bất kỳ ToF nào dưới 500 mm đủ điều kiện ENTER kích hoạt luồng nhận diện
   live của **cả hai camera**. ToF phát hiện vật chắn, chưa chứng minh đó là
   hàng hóa hoặc hướng đi vào. Cân và bằng chứng hình ảnh xác định ADD/REMOVE.
4. AI lấy ảnh mới nhất ở CAM0/CAM2 luân phiên; bỏ ảnh trên 250 ms và ảnh đã
   phân tích. Không xếp hàng toàn bộ 30 frame/giây. Giữ tail ngắn 450 ms
   sau khi ToF hết chắn, giúp lấy ảnh sản phẩm vừa đặt xuống.
5. Yêu cầu xác minh BEFORE/AFTER/gate của giao dịch được ưu tiên trước live.
   BEFORE là ảnh đóng băng trước ENTER, phải giữ nguyên timestamp; không
   thay BEFORE bằng ảnh live. Cùng một ảnh được tái dùng kết quả qua cache
   tối đa 24 ảnh. Chỉ owner thread được invoke interpreter, hai camera
   không gọi đồng thời vào LiteRT.
6. Offline: kết quả lên preview và log, không cập nhật giỏ. V3 Final online
   đưa bằng chứng nhận diện V3 và delta cân sang `final_online.py`, nối catalog,
   GM65, phiên frontend và ACK của V2 qua `BackendClient`; không chạy lại
   nhận diện hai model V2. Candidate chưa phải món được thêm vào giỏ.

Chế độ online không bỏ kiểm tra cân hay quy tắc quét GM65 để rút ngắn thời gian. Hai
camera nhận diện mâu thuẫn vẫn phải quét; REMOVE bằng GM65 vẫn giữ. `q`
thoát giữ phiên, Ctrl+C kết thúc phiên/reset giỏ theo quy tắc hiện tại.

## Cập nhật sang Pi

Dùng gói code `output/v3_dma_passage_fix.zip` và lệnh cài đặt trong
`docs/V3_DMA_PASSAGE_FIX.md` để cập nhật đồng thời các helper của cân/AI.
Dừng V3 rồi chạy `bash v3/setup_hx711_dma.sh` trước khi dùng bản mới.

Dừng firmware trước khi copy. Chạy PowerShell Windows tại thư mục dự án:

```powershell
Set-Location "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2"
scp -r .\v3 vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
scp .\pi\models\gate_v3_5products_320.tflite vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/pi/models/
```

Giữ các module V2 đã cập nhật, model, mapping và **hiệu chuẩn HX711 trên Pi**.
Không copy hiệu chuẩn Windows để thay file của Pi. V3 dùng một file
`gate_v3_5products_320.tflite` cho cả hai adapter; không cần nạp hai model.

Trên desktop Pi, chạy nhận diện offline:

```bash
cd ~/release_tof_dual_v2
bash v3/run_v3.sh --show-ai
# Không GUI: chỉ log, q/Ctrl+C để thoát:
bash v3/run_v3.sh
# Chọn model mới đã train từ cả hai góc:
bash v3/run_v3.sh --model /home/vinh/release_tof_dual_v2/pi/models/model_v3.tflite --show-ai
# Chọn buffer riêng nếu một camera bị reconnect:
bash v3/run_v3.sh --cam0-buffers 4 --cam2-buffers 1 --show-ai
# Chỉ khi muốn kết nối lại backend:
bash v3/run_v3.sh --backend-url "URL_BACKEND_DANG_DUNG" --show-ai
```

Offline: cửa sổ xem hai góc cạnh nhau, cập nhật 15 FPS để giảm tải vẽ;
luồng thu camera vẫn yêu cầu 30 FPS. Box chỉ vẽ trên đúng ảnh đã infer,
ảnh AI quá 750 ms được thay bằng ảnh live không box. Space/S không chụp
dataset trong runner này; dùng công cụ dataset riêng nếu cần. Q/Esc trong
cửa sổ hoặc q ở terminal để thoát; Ctrl+C chỉ đóng thiết bị, không reset giỏ.

Tùy chọn `--backend-url` là lựa chọn rõ ràng để bật online; khi không có URL,
V3 không cần mapping hay state SQLite của engine giao dịch. HX711 dùng
hiệu chuẩn hiện có trên Pi; `--no-weight` mới bỏ kiểm/khởi tạo cân.
Lệnh cũ truyền URL ở vị trí đầu vẫn bật online để tương thích.

## Kết quả sản phẩm + cân offline

```bash
cd ~/release_tof_dual_v2
bash v3/run_v3.sh --show-ai
# Chỉ AI/ToF, không cân:
bash v3/run_v3.sh --show-ai --no-weight
```

Khởi động đọc HX711 liên tục, hiển thị số gram và trạng thái ổn định.
Chờ cân ổn định trước món đầu tiên. Không tự tare và không thay file hiệu
chuẩn. Mốc BEFORE lấy từ mẫu ổn định trước RAW ENTER của ToF, không lấy
lại mốc cân khi hàng đã đặt xuống. Kết quả AI hiện ngay khi có; xác nhận
`KẾT QUẢ #... | BỎ VÀO/LẤY RA: nhãn | ±gram | AI | ENTER→kết quả` chỉ khi:

- ToF đã CLEAR, HX711 có mẫu mới và ổn định sau CLEAR.
- Cả hai góc đã được phân tích; một góc có thể chỉ thấy tay/không thấy hàng.
- Chỉ một nhãn sản phẩm đạt confidence xác nhận (mặc định 0,80), có ít nhất
  hai ảnh hỗ trợ cùng nhãn ở ngưỡng 0,65, không có
  mâu thuẫn nhãn hay nhiều món. Nếu có tay, chỉ lấy sản phẩm gần tay.
- Delta cân ≥10 g và khớp một đơn vị của nhãn AI trong bảng local.

`v3/product_weights.json` là bản sao số đo người dùng trong
`tools/measured_product_weights.json`, không phải catalog SQL tự cập nhật.
Dung sai offline mặc định ±10 g, điều chỉnh bằng `--weight-tolerance-g`;
confidence xác nhận bằng `--result-confidence`. Cân chỉ đối chiếu nhãn AI,
không suy SKU từ gram. Bao bì/khối lượng đổi cần cập nhật bảng local.

AI hiện tại trong log Pi mất khoảng 0,3–0,5 giây/ảnh; hai góc luân phiên
cần khoảng 0,6–1 giây cộng overhead. Khi CLEAR, công cụ tiếp tục AI tối đa
1,5 giây để có góc còn lại, song song với chờ cân ổn định (tối thiểu 5 mẫu
trải 0,35 giây). Không thêm thời gian đợi cố định sau khi đủ dữ liệu.
Nhìn thấy hàng nhưng cân chưa đổi sẽ tiếp tục chờ hàng chạm cân, không
vội kết luận delta 0; nhãn yếu hoặc buffer còn chờ cũng chặn kết luận
không thay đổi. Lỗi/mâu thuẫn quá 8 giây sau CLEAR thì báo chưa xác nhận;
mỗi lượt có giới hạn tuyệt đối 12 giây. CLEAR rồi ENTER luôn tạo lượt mới,
không gộp danh tính và mốc cân qua nhiều lần bỏ/lấy. Mốc trước lượt mới
phải nằm sau CLEAR trước đó. Mỗi lượt chỉ in một kết quả hoàn tất.
Không gửi hay cộng giỏ backend.

## Khi cân nhảy hàng trăm gram hoặc mất mẫu trong lúc chạy AI

Không tare để xử lý lỗi này: tare chỉ đổi mốc 0. Bản offline hiện có:

- GPIO clock HX711 chạy trong process riêng, không cùng Python GIL với ToF/AI/UI.
- Mốc ổn định lúc idle được lưu; chỉ dùng lại nếu còn mới, có hai mẫu trước
  ENTER khớp mốc và không có reset ADC ở giữa. Không dùng mốc sau khi hàng
  đã đặt xuống, không tự coi cân trống là 0 khi thiếu dữ liệu.
- Màn hình dùng plateau ổn định hoặc median ba mẫu mới cho phần hiển thị.
  Kiểm tra xác nhận vẫn dùng lịch sử mẫu thật, không dùng số đã lọc UI.
- Mỗi 5 giây có `V3 HX711`: lỗi clock, timeout DOUT, số reset, saturation,
  mẫu settling bỏ đi, packet IPC mất và lỗi cụ thể.

```bash
bash v3/run_v3.sh --show-ai --weight-reader process
# So sánh không GUI:
bash v3/run_v3.sh --weight-reader process
# So sánh bộ đọc cũ:
bash v3/run_v3.sh --show-ai --weight-reader thread
```

Nếu clock_faults/reset tăng nhanh, vẫn có vấn đề thời gian xung/đọc GPIO.
Nếu timeout tăng, kiểm tra DOUT/GND/nguồn và chân DT/SCK trong hiệu chuẩn.
Nếu counters thấp nhưng raw vẫn nhảy khi bỏ hàng, kiểm tra dây load cell,
HX711, nguồn, GND và cơ cấu cân; cần đo thực tế trước khi kết luận nguyên nhân.
Dừng các chương trình dùng cân khác trước khi chạy, chỉ một process sở hữu
DT/SCK. Copy cả `pi/fusion_weight.py` mới và `v3/` khi cập nhật; giữ hiệu
chuẩn hiện tại trên Pi. Kiểm thử process IPC trên Windows không thay thế
kiểm tra chất lượng tín hiệu GPIO trên Pi.

Tham khảo: [driver HX711 của Linux](https://github.com/torvalds/linux/blob/master/drivers/iio/adc/hx711.c)
và [datasheet HX711](https://www.mouser.com/datasheet/2/813/hx711_english-1022875.pdf).

Mặc định V3 dùng 4 buffer mỗi camera, dựa trên kết quả camera 30 FPS người
dùng đã xác nhận. `CameraWorker` in số buffer requested/driver/accepted.
V2 mặc định vẫn 1 buffer mỗi camera. Camera bị reconnect và ảnh cũ không
được xem là bằng chứng hợp lệ trong kiểm tra giao dịch.

Các control phơi sáng trên camera giữ theo cấu hình hiện có của Pi; runner
V3 không tự đặt gain hoặc exposure. Nếu mở lại camera làm đổi control,
dùng công cụ camera report để kiểm tra trước khi thu dataset/chạy firmware.

## Đọc độ trễ thật

Nếu bản process báo `queue.Empty` lúc khởi động, cập nhật lại `v3/` và
`pi/fusion_weight.py`. Bản mới kiểm tra API worker trước khi spawn, giữ
thông báo lỗi process con khi thoát, và chỉ nạp thư viện AI/GUI ở process
chính. Khởi động chờ tối đa 45 giây, nhưng nếu process con chết thì báo ngay
exit code/traceback; không tự chuyển sang thread và giả vờ process đã chạy.
Log `V3 HX711 CHILD | GPIO init` giúp biết đã tới bước cấu hình GPIO hay
chưa. Không có log này cần kiểm tra child startup; có log nhưng đứng lâu
cần kiểm tra GPIO/library và chương trình khác đang giữ chân cân.

Log mỗi camera tối đa khoảng một dòng/giây:

```text
V3 LIVE | CAM0 | sua Vina 0.96 | AI 180ms | capture->result 205ms
```

Đây là **ví dụ**, không phải kết quả benchmark Pi. `AI` gồm chuẩn bị ảnh,
invoke và hậu xử lý; cache hit có thể gần 0 ms. `capture->result` tính từ
timestamp phần mềm lúc đọc frame, không phải thời điểm sensor bắt đầu
phơi sáng. Thời gian ENTER debounce và độ trễ trước khi driver trả ảnh
không nằm trong số đó. Log xác nhận giao dịch vẫn có `ENTER->decision`,
`CLEAR->weight_stable`, `CLEAR->backend` khi đủ dữ liệu.

Camera 30 FPS không có nghĩa AI 30 FPS. Với một interpreter chạy hai góc
tuần tự, nếu mỗi ảnh mất T ms thì chu kỳ hai góc xấp xỉ 2T cộng overhead
và yêu cầu xác minh đang chờ. Một model giảm số interpreter/RAM, nhưng
không đảm bảo nhanh hơn hai interpreter chạy song song. Cần đo trên Pi
trước khi gọi là realtime. Nếu vẫn chậm, so sánh `--threads 2`/`3`/`4`,
đánh giá model 320×320 hoặc INT8 export đúng chuẩn trên dataset hai góc;
không ép resize 416 model thành 320 nếu tensor input vẫn cố định 416.

Candidate V5 cần được kiểm đủ class và đánh giá chính xác ở cả hai góc.
Dataset mới nên bao gồm cả hai camera, nhiều phiên/góc/ánh sáng và tình
huống tay che hàng. Chia train/val/test theo phiên chụp và đo độ chính xác
ở từng góc trước khi thay model sản xuất. Không tự học thêm khi firmware chạy.

## Kiểm thử

Tests giả lập kiểm một owner/interpreter, invoke trên cùng thread, warmup,
không AI idle, trigger cả hai góc, bỏ ảnh cũ, cache đúng ảnh, lỗi invoke,
shutdown và nối engine GM65/cân/backend. Chưa benchmark model hoặc chạy
phần cứng V3 trên Pi từ workspace Windows này.

# V3 selected capture: bắt thao tác nhanh, chọn ảnh rồi nhận diện

Bản mới nhất cho geometry ToF ở trên camera và cân đổi trước CLEAR là
`output/v3_weight_timed_fix.zip`. Xem [V3_WEIGHT_TIMED_CAPTURE.md](V3_WEIGHT_TIMED_CAPTURE.md)
cho cửa sổ ADD trước chạm cân / REMOVE sau nhấc hàng và kiểm tra cân đã
ổn định trước CLEAR. Các gói và lịch phase cố định bên dưới là lịch sử.

## Luồng mặc định mới

1. Camera 640×480 thu liên tục, ring 32 ảnh mỗi góc. Model dùng một
   interpreter, warmup ba lần trước khi mở camera. Không invoke lúc idle.
2. Ba ToF VL53L0X đo continuous với timing budget 20 ms. Reader poll
   readiness mỗi 10 ms, không gọi range để chờ một phép đo chưa sẵn sàng.
   Mẫu đầu tiên dưới ngưỡng mở lượt tạm và giữ ảnh ngay; chưa xác nhận hàng.
3. Lấy ảnh từ tối đa 0.65 giây trước lượt. Selected mode lưu các frame
   cách nhau ít nhất 25 ms, tránh bỏ mất sản phẩm chỉ đi qua trong 50 ms.
   Ring và archive dùng tham chiếu frame; archive tối đa 32 ảnh mỗi góc.
4. Xếp ảnh theo chuyển động, độ sáng và chi tiết trong vùng thay đổi;
   không ưu tiên độ nét nền toàn ảnh. Infer ảnh tốt từng góc ngay trong
   lượt, không đợi CLEAR hoặc một nhãn live có trước. Không crop ảnh đưa
   vào model, giữ nguyên hình học và tiền xử lý của model đã train.
5. Detections sản phẩm chỉ được tính nếu box có đủ vùng thay đổi so với
   ảnh nền đầu clip; đồ cũ đứng yên trong nền không trở thành bằng chứng
   cho món mới. Nhãn tay giữ để kiểm quan hệ tay/hàng. Motion chỉ lọc
   bằng chứng và xếp lịch, không chọn SKU hay tăng confidence của model.
6. Khi đủ danh tính ở hai ảnh độc lập và đã kiểm hai góc, dừng xếp AI.
   Nếu chưa đủ, chọn thêm ảnh khác thời điểm; budget thông thường sáu
   calls mỗi lượt. Bản capture_verify dành thêm tối đa hai calls chỉ khi
   đã tìm thấy nhãn mạnh và cần ảnh độc lập gần thời điểm đó (±0.45s).
   Không tăng calls khi toàn bộ kết quả rỗng; vẫn dừng ngay khi đủ danh tính.
   Mặc định hai calls đầu thăm dò hai góc; tối đa hai
   calls tiếp chỉ chạy khi cảnh đổi rõ so với ảnh đã infer (ít nhất 2%
   vùng ảnh nhỏ, cách ảnh trước trên 120 ms). Giữ hai calls cho đoạn cuối,
   không tiêu hết ngân sách khi người dùng mới đưa tay vào mà chưa có hàng.
   Nếu đã qua một lượt chậm, cần ảnh hỗ trợ cùng nhãn trong 1.5 giây trước
   CLEAR hoặc sau CLEAR; không chốt chỉ từ danh tính cũ ở đầu lượt.
   Owner thread vẫn thực hiện mọi invoke; Future cũ không được chuyển
   sang lượt mới. Giới hạn mặc định 30 giây, cấu hình bằng
   `--passage-max-seconds` (5–120 giây); không có thời gian chờ cố định.
7. HX711 DMA đọc song song. Sau CLEAR, mốc cân mới phải đủ mẫu ổn định,
   liên tục và khớp khối lượng của nhãn AI. Delta dương xác nhận BỎ VÀO,
   delta âm xác nhận LẤY RA. Tay vào/rút mà cân không đổi không tạo ADD/REMOVE.

V3 nhận dạng cục bộ; không khởi tạo backend hay GM65. Code không phải
firmware Amazon và không có dữ liệu nội bộ Amazon. Đây là thiết kế cho
phần cứng hai webcam + ba ToF + HX711 + Pi 4 đang có của người dùng.

## Hai điểm chống bỏ lỡ và xác nhận sai

**First-hit ToF chỉ mở lượt tạm.** Capture không chờ debounce ENTER hai
mẫu nữa. CLEAR chỉ tính khi cả ba cảm biến đã cung cấp một batch mới;
không lặp lại giá trị cached để đủ năm mẫu CLEAR. Cảm biến mất mẫu quá
500 ms báo lỗi, không coi khoảng trống dữ liệu là vùng đã CLEAR.

**Weight wake** phục hồi khi ToF vẫn CLEAR nhưng cân đổi ít nhất 10 g
trong hai mẫu mới liên tiếp cùng dấu. Phải có plateau ổn định trước đó;
reset/gap đọc cân làm mất mốc này. Không đếm hai lần cùng một sample,
không mở từ một spike rồi quay về mốc cũ. Mốc trước được đóng băng, lấy
ảnh prebuffer và tiếp tục đợi cân sau ổn định; không suy SKU từ gram.
Nếu không có ảnh đúng, kết quả vẫn là CHƯA XÁC NHẬN.

Mỗi CLEAR→ENTER thường tách lượt. Bản phase capture chỉ RESUME khi gap
≤350ms và chưa có plateau mới, như phần cập nhật bên dưới. Không gộp những thao tác không có khoảng cân
ổn định ở giữa thành một ADD/REMOVE giả. Thao tác quá sát nhau có thể cần
thực hiện lại; không cam kết nhận đúng mọi động tác ở mọi tốc độ.

### Bổ sung cho thao tác chậm

Bản selected đầu tiên có thể tiêu hết sáu calls khi chỉ thấy tay. Gói
`output/v3_selected_capture_slow_fix.zip` sửa lịch như mô tả trên và chứa
đầy đủ code cập nhật, giữ nguyên model/calibration. Copy và giải nén gói
này thay cho tên ZIP bên dưới nếu đã dùng bản selected đầu tiên. Test
tái hiện tay đứng yên không tiêu thêm calls, sản phẩm xuất hiện sau năm
giây vẫn được chọn, và lượt giữ 15 giây cần nhận diện lại gần CLEAR.
Với lượt chậm trên 2s khi không có product hint, xếp ảnh ưu tiên nhóm thời gian gần đây (0.5s)
thay vì bám thời điểm nhãn tay đầu tiên; trong nhóm vẫn xét độ nét vùng vật.

## Cập nhật

### Phase capture fix sau log 11:05 ngày 13/10

Log này chưa có lỗi HX711 DMA hay reconnect camera. Nhiều calls lại xét
frame `t=-0.5..-0.65s`, trước trigger, trong khi các lượt có cân đổi
thiếu ảnh nhận dạng. Lượt #4→#5 và #6→#7 mất BEFORE sau một CLEAR/ENTER
ngắn. Không thể kết luận chỉ từ chữ rằng mọi frame rỗng đều chứa Poca.

Gói `output/v3_phase_capture_fix.zip` sửa selected mode:

- Khi có frame sau ENTER−100ms, không dùng prebuffer cũ cho các probe đầu
  thường. Khi chưa có nhãn, lấy tối đa năm frame gần mốc +120ms mỗi góc,
  rồi +300ms, rồi đoạn sau của clip; dùng foreground detail để xếp trong
  nhóm đó. Probe thứ ba mỗi góc còn kiểm tối đa hai frame trước ENTER
  100–350ms, phục hồi trường hợp camera nhìn thấy vật trước ToF; không
  ưu tiên frame cũ −650ms. Khi đã thấy nhãn, tìm frame lân cận nhãn.
- Một probe rỗng chỉ cần cách frame mới 30ms, không loại hết ±120ms quanh
  frame rỗng. Việc *xác nhận* hai ảnh cùng góc vẫn cần cách ≥120ms.
- Eviction giữ phân bố thời gian và ảnh quanh nhãn, không tính quality
  cho mọi lần tràn archive. Thumbnail đúng 640×480 dùng lấy mẫu và phép
  tính gray trên ảnh nhỏ; ảnh full infer vẫn giữ nguyên. Xếp hạng tối đa
  10 ứng viên cho probe thông thường, không quét quality mọi frame.
- Bù thay đổi sáng toàn ảnh trước khi tính vùng chuyển động; không xem
  auto-exposure trên nền là bằng chứng vật đi qua. Đây là heuristic, cần
  kiểm tra clip thật với vật nhỏ/bao bì ít tương phản và môi trường rung.
- CLEAR→ENTER trong ≤350ms có thể RESUME cùng lượt khi chưa có plateau
  mới giữa hai lần, BEFORE còn hợp lệ, không reset cân hay camera/nhãn
  lỗi. Giữ token, BEFORE, evidence và budget cũ, không kéo dài deadline
  tuyệt đối 30s. Có plateau mới hoặc gap dài hơn thì tách lượt như cũ.
  Hai thao tác cực sát không có plateau ở giữa vẫn có thể chưa phân biệt
  được; cân tổng/hai món khác nhãn vẫn bị từ chối thay vì tạo giao dịch sai.
- Thêm kiểm tra TCP loopback trước khi gọi pigpio để tránh banner IPv4
  của các package bỏ qua biến `show_errors`. Không đổi daemon.

PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_phase_capture_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi, dừng V3 trước:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_phase_capture_fix.zip .
bash v3/setup_hx711_dma.sh && bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_phase
```

Theo dõi frame `t=...`, `rank`, `V3 PASSAGE | RESUME`, `V3 EVIDENCE` và
kết quả cân. Phải có `V3 BUILD | phase_capture_20261013` để xác nhận code
đang chạy đúng gói mới. `V3 BUFFER` hiện cả nhãn tay; tay-only khác với
model không có detection. Không kết luận đã đạt độ chính xác thực tế chỉ từ các test
synthetic. Cần replay clip từ Pi trước khi điều chỉnh ngưỡng/train tiếp.

Để chạy model trực tiếp trên clip cũ, không GPIO/camera và không filter
giao dịch (dừng V3 trước, dùng cùng venv):

```bash
source ~/smartcart-litert/.venv/bin/activate
python v3/replay_clips.py v3/data/failed_capture_verify
python3 -m zipfile -c v3_failed_capture.zip v3/data/failed_capture_verify output/v3_replay_report.json
```

Replay ngưỡng 0.25 chỉ để thấy cả detection yếu và tay, không hạ ngưỡng
xác nhận. Báo cáo lưu model, frame, thời điểm và box/score. Mặc định đọc
tối đa 120 frame có trong event.json, không ảnh ngoài folder tương ứng.
Gửi ZIP này để đối chiếu ảnh thật với model đã deploy; bộ replay không
tự train hoặc tự sửa tên sản phẩm.

### Capture/verification fix sau log Pi ngày 13/10

Log đã có `clock=dma`, `high_max_us=26`, `clock_faults=0`,
`timeouts=0`, `resets=1` không tăng, `ipc_drops=0`. Cân có plateau
khoảng −1.7g và +36.6g. Đây là dấu hiệu transport ổn trong phiên này;
không đủ để cam kết không nhiễu ở mọi điều kiện. `resets=1` đến từ reset
khởi tạo chủ động. Cần theo dõi xem có tăng trong lúc AI chạy không.

Camera gate có `VIDIOC_REQBUFS errno=19 (No such device)` và reconnect.
Firmware vẫn vô hiệu hóa lượt có camera mất kết nối, tránh xác nhận từ
clip thiếu góc. Không suy ra chắc chắn nguồn/cáp/hub nào hỏng từ errno
này; cần xem kernel USB log. Rớt FPS riêng lẻ không chứng minh mất USB.

`rank 310–932ms` và lượt #9 chỉ tìm thấy Poca 0.89 ở call 6/6 là hai
vấn đề lịch xử lý. Gói `output/v3_capture_verify_fix.zip` bổ sung:

- Cache ảnh gray 160×120 và ảnh nền một lần mỗi packet, dùng lại cho
  ranking, motion và filter. Ảnh full 640×480 vẫn nguyên vẹn khi infer.
- Với lượt ngắn (latest−ENTER ≤2s), chi tiết vùng vật đứng trước recency.
  Tránh ưu tiên ảnh tay mờ gần CLEAR thay ảnh vật rõ sớm hơn. Lượt chậm
  vẫn ưu tiên vùng thời gian mới khi chưa có danh tính.
- Sau sáu calls nếu đã có detection ≥ result-confidence, cho tối đa hai
  calls xác minh, chỉ chọn ảnh chuyển động trong ±0.45s của detection,
  cùng góc cần cách ảnh đã infer ≥120ms. Thêm tối đa 1.5s vào soft recovery
  window cho việc này; không chạy thêm nếu không còn ảnh độc lập.
- `V3 REJECT` giải thích score đủ/thiếu 0.65 với năm chữ số, hoặc quan hệ
  tay/vật không đạt; không hạ ngưỡng 0.8 hay đoán nhãn từ cân. `.65` được
  làm tròn trong log cũ chưa đủ để kết luận ảnh được chấp nhận.
- Sửa im lặng fallback IPv4 khi package pigpio re-export class từ module
  khác. Không đổi daemon đang chạy.
- Clip lỗi ưu tiên lưu cả frame đã infer, tối đa sáu ảnh mỗi góc.

PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_capture_verify_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi, sau khi dừng V3:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_capture_verify_fix.zip .
bash v3/setup_hx711_dma.sh && bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_capture_verify
```

Thư mục debug mới cho phép lưu 20 lượt của thử nghiệm này khi thư mục
cũ đã đầy, không xóa ảnh cũ. Dừng hẳn và tách biệt các lần đặt/lấy, đợi
một plateau giữa hai thao tác. Kiểm tra cả BỎ VÀO/LẤY RA, nhãn khác,
tay không hàng, và một vật cũ trong giỏ. Ghi `rank`, `frame→result`,
`V3 REJECT`, counters cân và reconnect. Không cam kết 100% từ unit test;
cần ảnh clip thật để đánh giá model/heuristic chọn ảnh.

Nếu camera vẫn reconnect, lấy log chỉ đọc:

```bash
sudo dmesg -T | tail -n 100
vcgencmd get_throttled
lsusb -t
```

Các test tái hiện vật rõ ở đầu lượt/tay mờ ở cuối, cache thumbnail,
nhận nhãn mạnh ở call cuối rồi xác minh ảnh độc lập và chốt với cân,
không tăng calls cho clip rỗng, không tái dùng ảnh trùng, và package
pigpio re-export biến `show_errors`. Chưa benchmark tốc độ trên Pi thật.

### Daemon chỉ nghe IPv6 localhost

Nếu `ss -ltnp '( sport = :8888 )'` hiện `[::1]:8888` nhưng client
`pigpio.pi("127.0.0.1", 8888)` báo `connected=False`, địa chỉ client IPv4
không khớp socket IPv6 của daemon. Đây là lỗi kết nối trước khi cân lấy
mẫu, không phải bằng chứng nhiễu cân hay lỗi model.

Gói `output/v3_pigpio_localhost_fix.zip` giữ các sửa selected/slow trước
đó và bổ sung `v3/pigpio_connection.py`. Bộ đọc DMA và setup cùng thử
`127.0.0.1`, rồi `::1`, port 8888; không kết nối tới máy khác. Setup
không mở thêm daemon nếu `pigpiod` đã tồn tại; đợi readiness tối đa 5s
với timeout ngoài 12s và in một lỗi cùng process/socket nếu thất bại.
Không xóa PID, đổi quyền FIFO, sửa calibration hay mở socket từ xa.

PowerShell Windows, sau khi dừng V3:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_pigpio_localhost_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_pigpio_localhost_fix.zip .
bash v3/setup_hx711_dma.sh && bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --trace-passages --save-failed-clips
```

Phải thấy `HX711 DMA | pigpiod connected at [::1]:8888` (hoặc
`[127.0.0.1]:8888`), rồi child báo `clock=dma` và cân có mẫu mới.
Test trên máy phát triển kiểm tra IPv4, IPv6 fallback và cleanup khi cả
hai đều lỗi; cần xác nhận kết nối và timing DMA thực tế trên Pi.
Python client chính thức sử dụng `socket.create_connection`, hỗ trợ
phân giải địa chỉ theo cả hai họ IP:
[pigpio Python client](https://raw.githubusercontent.com/joan2937/pigpio/master/pigpio.py).

### Các gói trước

Dừng V3 bằng Q/Ctrl+C. PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_selected_capture_update.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên desktop Pi:

```bash
cd ~/release_tof_dual_v2
python -m zipfile -e v3_selected_capture_update.zip .
bash v3/setup_hx711_dma.sh
bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --trace-passages --save-failed-clips
```

Giữ nguyên model và calibration trên Pi. Gói chỉ chứa code, helper và
tài liệu; không chứa file calibration/model/backend. DMA setup như bản
trước; không chạy đồng thời một script đọc HX711 khác hay pigpio wave client.

Log phải có `policy=selected`, `V3 ToF CAPTURE | continuous`, `clock=dma`.
`V3 SELECT` cho biết ảnh đã chọn và thời gian xếp hạng; `V3 BUFFER` in
nhãn, submit→result và frame→result. Submit→result gồm cả đợi queue và
main lấy kết quả, không phải riêng thời gian invoke. Trace in BEFORE và
bằng chứng. Lượt lỗi được lưu tối đa 20 folder tại `v3/data/failed/`.

## Đo trên Pi và giới hạn

So sánh trên cùng ánh sáng và thao tác, ghi tỷ lệ lượt đúng, bỏ sót,
nhận nhầm và ENTER→kết quả; không dùng FPS camera để đại diện FPS AI.
Thử ít nhất: tay không, bỏ/lấy Poca hai mặt, đi sát hai mép, hàng bị tay
che, thao tác nhanh và hai thao tác sát nhau. Kiểm counters DMA không tăng
fault/reset khi AI chạy; một reset khởi động thiết lập A/128 là bình thường.

Continuous đo đồng thời có thể bị ảnh hưởng bởi bố trí/crosstalk ToF.
Cần đo trên giỏ thật. Nếu số đo chập chờn sau cập nhật, so sánh chế độ
single-shot với cùng thuật toán chọn ảnh:

```bash
bash v3/run_v3.sh --show-ai --ai-policy selected --tof-mode single --weight-clock dma --trace-passages
```

Để đối chiếu toàn bộ lịch live/ToF cũ:

```bash
bash v3/run_v3.sh --show-ai --ai-policy live --tof-mode legacy --tof-hits 2 --tof-poll .05 --weight-clock dma
```

Selected mode cần ít nhất hai calls (`--buffer-ai-calls` từ 2 đến 12).
Có thể tắt phục hồi từ cân bằng `--no-weight-wake`; `--no-weight` chỉ
chạy AI/ToF và không xác nhận hành động bằng cân. Preview mặc định 8 FPS;
camera vẫn yêu cầu 30 FPS. So sánh `--threads 2` và `3` trên Pi để tìm
cấu hình thực tế nhanh hơn; không tự chọn nhiều thread nhất.

Ảnh tốt theo motion/detail vẫn là ước lượng; camera rung hoặc ánh sáng
đổi có thể làm mask sai. Sản phẩm trùng nền, rất nhỏ hoặc đã bị che hết
cũng có thể bị loại. Model không infer nhanh hơn chỉ vì đổi lịch; chưa
đổi FP32 sang INT8/NCNN khi chưa có phép đo độ chính xác và tốc độ trên Pi.
Test Windows chỉ kiểm logic/IPC và giải mã DMA mô phỏng, không đo cảm biến,
crosstalk, recall thực tế hay độ trễ end-to-end trên phần cứng.

Nguồn API ToF: [Adafruit VL53L0X](https://raw.githubusercontent.com/adafruit/Adafruit_CircuitPython_VL53L0X/main/adafruit_vl53l0x.py).

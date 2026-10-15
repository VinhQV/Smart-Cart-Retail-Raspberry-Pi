# V3 Pi 4: sửa timing HX711, tách lượt ToF và giữ bằng chứng AI

## Nguyên nhân tìm được

Log người dùng chạy YOLO11n 320, hai camera và clock native cho thấy:

- Poca đã được AI nhận diện ở nhiều lượt, confidence khoảng 0.83–0.92.
  Có lượt buffer hỗ trợ 0.75–0.89; các lượt thành công đo khoảng ±38.2 g,
  gần khối lượng tham chiếu 39.1 g. Model không phải hoàn toàn không thấy hàng.
- `clock_high_max_us` lên 1722.3, `clock_faults` lên 10 và `resets` lên 11.
  Bộ C đo một cửa sổ bảo thủ quanh HIGH, nên số này chưa chứng minh xung
  điện thật dài đúng 1722.3 us. Nó chứng minh phép đọc đã vượt guard timing
  và bị reset; reset làm mất tính liên tục của mốc cân và chặn xác nhận.
  C userspace vẫn có thể bị scheduler/IRQ ngắt. Process/lõi riêng chưa đủ.
- Lượt #6 giữ cùng danh tính qua nhiều CLEAR→ENTER, kết quả tới 18.61 giây.
  Đây là lỗi phân chia giao dịch: bằng chứng và mốc cân có thể trộn qua
  nhiều lần bỏ/lấy trong cùng một lượt chưa hoàn tất.
- Kiểm tra code và test tái hiện thêm lỗi: hàm xếp lịch buffer có thể
  lấy một Future vừa hoàn tất nhưng caller không dùng kết quả đó. Status
  lỗi cân cũng từng chờ heartbeat 500 ms; main có thể thấy epoch cũ tạm thời.
- Có đoạn live thấy Poca nhưng buffer chỉ thấy tay/nền. Log chữ chưa đủ
  kết luận bị che, nhòe, góc xấu hay model bỏ sót. Cần giữ ảnh của lượt lỗi.

## Thay đổi

1. **DMA clock trên Pi 4**: pigpio tạo 25 xung HIGH 20 us / LOW 30 us,
   sau khoảng dẫn LOW 200 us. Giải mã 24 bit từ bank-level notification
   có timestamp ở cạnh xuống; xung thứ 25 chọn gain A/128. Kiểm tra mất
   sequence, spacing, HIGH và đủ 25 xung. Mất record/lỗi timing loại cả
   mẫu, không sửa giá trị đo bằng cách đoán bit. Timestamp mẫu lấy theo
   tick GPIO, không lấy thời gian FIFO tới Python muộn.
2. **Phân chia lượt**: CLEAR rồi ENTER tạo ID mới và đóng lượt cũ nếu
   chưa đủ bằng chứng. BEFORE của lượt mới phải sau CLEAR trước đó;
   token/ảnh cũ không được cộng sang lượt mới. Giới hạn tối đa 12 giây
   mỗi lượt, kể cả ToF chưa CLEAR. Không tự đoán các thao tác quá sát nhau
   khi không có khoảng cân ổn định ở giữa.
3. **AI buffer**: tách lấy kết quả và xếp lịch để không mất Future. Có
   ứng viên live thì phục hồi sớm tối đa hai ảnh khi ToF còn chắn; tổng
   ngân sách vẫn sáu ảnh. Xếp ảnh theo nhãn/tay, chuyển động, độ phủ và nét,
   tránh ưu tiên nền tĩnh nét hơn hàng. Điểm xếp ảnh không xác định nhãn.
4. **Cân và chẩn đoán**: gửi epoch/lỗi ngay trước thời gian retry; khóa
   reader theo cặp BCM trong thư mục calibration để hai bản cập nhật
   cùng thư mục không đọc cùng cân. Bất kỳ lỗi transport nào cũng làm
   mẫu trước đó mất liên tục. Nhãn yếu hoặc buffer chưa hoàn tất không
   được kết luận vội rằng cân không đổi.
5. **Ảnh kiểm lỗi tùy chọn**: `--save-failed-clips` lưu tối đa 20 lượt,
   tối đa sáu ảnh mỗi góc cùng timestamp, thông tin cân và lý do từ chối.
   Lưu trong `v3/data/failed/`; không gửi mạng. `--trace-passages` in mốc
   BEFORE và từng bằng chứng hỗ trợ để biết vì sao ứng viên chưa xác nhận.

Giữ một model/interpreter, hai camera, ba ToF, ngưỡng AI, hai ảnh hỗ trợ,
kiểm cả hai góc và điều kiện cân ổn định. Không cập nhật backend/giỏ, không
tự tare, không thay calibration hay model của Pi.

## Cài trên Pi

Dừng V3 bằng Q/Ctrl+C trước khi cập nhật. PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_dma_passage_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên desktop Pi:

```bash
cd ~/release_tof_dual_v2
python -m zipfile -e v3_dma_passage_fix.zip .
bash v3/setup_hx711_dma.sh
bash v3/run_v3.sh --show-ai --weight-reader process --weight-clock dma --trace-passages --save-failed-clips
```

Setup cài `pigpiod` nếu thiếu, cài Python `pigpio` vào venv hiện có và
khởi động daemon chỉ cho kết nối local bằng `pigpiod -l`. Không đổi boot
config hay cần build C. Sau reboot chạy setup lại nếu daemon chưa chạy.
Không chạy setup Windows; không chạy V3 bằng sudo. Nếu apt chưa tìm thấy
gói, chạy `sudo apt-get update` rồi setup lại; cần giữ log lỗi cụ thể.

Yêu cầu Pi 4, DT/SCK BCM 0–27 khác nhau và notification FIFO pigpio được
bật (không dùng daemon `-f`/`-m`/`-k`). Không có daemon thì báo lỗi rõ,
không tự fallback sang clock Python. Không chạy một client waveform khác
đồng thời: pigpio có wave engine chung; wave transmit có thể dừng hardware
PWM. Khóa reader chỉ bảo vệ các bản đã cập nhật dùng cùng thư mục
calibration; vẫn phải dừng script cũ hoặc chương trình ở thư mục khác.

## Kiểm chứng trên phần cứng

- Log phải có `clock=dma`. `resets=1` lúc khởi động là reset thiết lập
  A/128; sau đó `clock_faults`, `resets`, `saturated` không nên tăng khi
  giỏ đứng yên hoặc AI chạy. Nếu tăng, giữ cả lỗi cụ thể và ảnh/log; chưa
  thể coi vấn đề phần cứng đã hết chỉ vì màn hình trông ổn định.
- Để trống và chờ cân ổn định. Bỏ từng món, chờ kết quả; lấy từng món,
  chờ kết quả. Đo riêng bỏ/lấy, hai mặt bao bì và tốc độ tay khác nhau.
  Khoảng cân ổn định giữa hai thao tác là điều kiện lấy BEFORE hợp lệ.
- Mỗi CLEAR→ENTER có ID mới. Log trace chỉ rõ BEFORE thiếu, thiếu ảnh
  hỗ trợ, mâu thuẫn nhãn, delta không khớp hay reset xảy ra ở lượt nào.
- Tách kiểm cân không AI bằng
  `~/smartcart-litert/.venv/bin/python v3/scale_probe.py --weight-clock dma --seconds 20`.
  Probe không tare. Không chạy probe đồng thời với V3.

Test Windows kiểm decoder DMA, timestamp trễ, sequence/tick wrap, mất
notification, trạng thái giao dịch, Future buffer, khóa reader và IPC;
không đo xung GPIO thật hoặc benchmark Pi. Cần thử Pi để xác nhận bản sửa.

Không cam kết chính xác 100%. Camera 30 FPS nhưng log AI khoảng 0.22–0.42
giây/ảnh; một interpreter kiểm hai góc luân phiên, không infer mọi frame.
Model có thể bỏ sót ở góc/ánh sáng/tay che chưa có trong dataset. Ảnh lỗi
giúp phân biệt giới hạn model với lỗi lịch xử lý và cân trước khi train lại.

Nguồn kỹ thuật: [pigpio](https://github.com/joan2937/pigpio),
[API notification/waveform](https://raw.githubusercontent.com/joan2937/pigpio/master/pigpio.py),
[tham số daemon](https://raw.githubusercontent.com/joan2937/pigpio/master/pigpiod.1),
[driver HX711 Linux](https://github.com/torvalds/linux/blob/master/drivers/iio/adc/hx711.c).

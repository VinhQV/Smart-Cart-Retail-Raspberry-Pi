# Sửa bộ đọc HX711 cho V3 trên Raspberry Pi 4

Đây là bản sửa C trước đây. Log mới vẫn có guard timing/reset khi chạy
AI; mặc định V3 hiện chuyển sang DMA. Xem `docs/V3_DMA_PASSAGE_FIX.md`
để cài bản mới. Native giữ lại như tùy chọn so sánh, không tự fallback.

Log thực tế đã có 11 clock faults/resets, 4 mẫu saturation, dù có lúc cân
hiển thị ổn định. Bộ Python cũ gọi GPIO và timer giữa các xung; bị tạm dừng
ở những đoạn đó có thể gây lỗi timing hoặc reset bảo thủ không cần thiết.

## Thay đổi

- `hx711_native.c`: mmap `/dev/gpiomem` trên Pi 4, chỉ thao tác mask của SCK,
  đọc DOUT. GPIO modes vẫn được HX711Worker cấu hình như trước.
- 24 bit + một xung chọn A/128 trong một lần gọi C qua ctypes; HIGH/LOW có
  delay tối thiểu 2us. Đọc bit sau LOW; không gọi Python trong frame.
- Giữ guard HIGH bảo thủ 50us. Nếu bị ngắt quá lâu vẫn loại toàn bộ frame,
  reset và chờ 400ms; không nối dữ liệu qua epoch reset.
- Raw signed 24-bit, hệ số và zero_offset giữ nguyên. Saturation vẫn bị loại.
- V3 dành CPU cuối cho child cân khi có >=3 CPU khả dụng; model/ToF/camera
  được tạo sau khi main process giới hạn CPU. Không thay chính sách scheduler
  hệ thống hay yêu cầu chạy AI bằng root.
- Child cân bỏ qua SIGINT của terminal, dừng theo stop event từ parent để
  Ctrl+C không tạo traceback KeyboardInterrupt ở child trong lần dừng bình thường.
- Lượt thiếu baseline hoặc epoch cân hỏng kết thúc khi ToF clear. ENTER tiếp
  theo tạo lượt mới, không giữ nhãn/baseline của lượt hỏng mãi qua reentry.

Nguồn đối chiếu: [Linux HX711 driver](https://github.com/torvalds/linux/blob/master/drivers/iio/adc/hx711.c)
giải thích nguy cơ bị ngắt khi SCK HIGH, và
[raspi-gpio của Raspberry Pi](https://github.com/RPi-Distro/raspi-gpio/blob/master/raspi-gpio.c)
cho cách mmap gpiomem tại offset 0 và các thanh ghi BCM.
Native userspace không khóa IRQ như kernel driver; OS/wiring vẫn có thể gây
lỗi. Khi guard báo lỗi, giao dịch vẫn bị chặn. Chưa đo hardware Pi tại đây.

## Cập nhật

Dừng V3 bằng Q/Ctrl+C. Trên PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_hx711_native_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2
python -m zipfile -e v3_hx711_native_fix.zip .
bash v3/build_hx711_native.sh
bash v3/run_v3.sh --show-ai --weight-reader process --weight-clock native
```

Build cần C compiler `cc`; nếu chưa có, cài `sudo apt-get install build-essential`
rồi chạy lại build. Không cần thư viện Python mới, đổi GPIO, boot config hay reboot.
Build chạy C self-test trước khi tạo `v3/libhx711_native.so` đúng kiến trúc Pi.
ZIP chứa nguồn C, không chứa binary Cygwin/Windows hoặc hiệu chuẩn/model.
Giữ model 6 nhãn đã copy sang Pi trong bước trước.

Log đúng phải có `V3 HX711 CHILD | clock=native | cpu=3` (CPU có thể khác nếu
ứng dụng được cấp tập CPU khác), `V3 CÂN ... clock=native`, và `V3 HX711`
hiện `high_max_us`. Không tự fallback sang Python khi thiếu `.so` hoặc sai Pi.
Native reset một lần khi khởi động để đồng bộ A/128, nên `resets=1` ban đầu
là bình thường; `clock_faults=0` và resets không tăng thêm là mục tiêu khi thử.

## Thử thực tế

Giữ giỏ trống, chờ cân ổn định; thử đặt/lấy từng món. Theo dõi counters khi
AI đang chạy: clock faults/resets không nên tăng như bản cũ, saturation/IPC
drops cần kiểm tra nếu xuất hiện. Không tự tare để che lỗi đọc.
Đây là sửa code đã qua test phần mềm; cần log Pi để xác nhận hiệu quả thực tế.

Để đo riêng cân, dừng V3 và chạy:

```bash
source ~/smartcart-litert/.venv/bin/activate
python v3/scale_probe.py --seconds 20
```

Không chạy probe/tare/V2 khác đồng thời trên cùng DT/SCK. So sánh bộ Python
cũ nếu cần: `bash v3/run_v3.sh --show-ai --weight-clock python`.

## Kiểm tra đã chạy

488 Python tests và kiểm tra layout/compile đều qua trên Windows. GCC/Cygwin
đã compile production C với `-Wall -Wextra -Werror`; C self-test đã chạy và
kiểm 24-bit order, 25 xung A/128, LOW sampling, overrun data/gain và not-ready.
Các test C dùng GPIO/time giả lập; không phải đo oscilloscope hoặc test Pi.

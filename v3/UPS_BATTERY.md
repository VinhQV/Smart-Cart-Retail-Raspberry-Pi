# Đọc pin Waveshare UPS HAT 2S

Chỉ dành cho Waveshare UPS HAT hai cell nối tiếp, INA219 ở địa chỉ 7-bit 0x42.
Không dùng cho HAT C/1S hoặc UPS Module 3S. Chưa có phép đo kiểm chứng trên Pi thật.
Phần trăm ước tính theo ví dụ Waveshare: `(V - 6.0) / 2.4 * 100`, giới hạn 0–100.
Đây không phải SOC từ fuel gauge; thay đổi tải/sạc làm điện áp và % thay đổi.
Chưa suy ra trạng thái sạc, thời lượng còn lại hoặc dòng điện.

Nguồn: https://www.waveshare.com/wiki/UPS_HAT và
https://github.com/waveshare/UPS-Power-Module/blob/master/ups_display/ina219.py

## Test riêng (dừng V3 và mọi công cụ I2C khác trước)

```bash
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
python -u v3/ups_battery.py --interval 2
```

Ctrl+C để dừng. Không chạy `i2cdetect`, `pinctrl set 2,3` hoặc reader UPS khác
trong lúc V3 đang dùng phần mềm I2C trên SDA/SCL.

## Vừa chạy V3 vừa đọc pin

```bash
bash v3/setup_hx711_dma.sh
bash v3/run_v3_final.sh "https://backend.example.com" --show-ai --ups-battery
```

UPS dùng 0x42, ToF được gán 0x30/0x31/0x32 (0x29 chỉ khi khởi tạo).
V3 truyền chính đối tượng I2C của ToF sang bộ đọc UPS; mỗi giao dịch UPS lấy cùng
khóa try_lock/unlock của bus. Không tạo thêm bus phần mềm hoặc dùng smbus phần cứng
trên cùng dây. Chỉ khởi tạo thanh ghi cấu hình INA219, đọc điện áp mỗi 5 giây,
không reset bus, đổi địa chỉ hoặc đụng vào thanh ghi ToF.

Log ví dụ định dạng: `V3 PIN | UPS 0x42 | ... V | ...% (ước tính)`.
Khi mất kết nối/lỗi điện áp, log báo không đọc được thay vì giả lập pin 0%/100%.

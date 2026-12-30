# Còi xác nhận V3

Còi chủ động, kích hoạt mức HIGH. Mặc định BCM GPIO11 (chân vật lý 23),
GND chân vật lý 25 trên Raspberry Pi 4. Không nhầm BCM11 với chân vật lý 11.
GPIO là tín hiệu 3,3 V; còi cần dòng lớn hoặc nguồn 5 V phải dùng mạch transistor/driver,
không cấp tải đó trực tiếp từ GPIO. GPIO11 không được dùng đồng thời làm SPI SCLK.

Sau khi ADD hoặc REMOVE được Backend chấp nhận, Pi phát một tiếng 0,12 giây.
Áp dụng cả AI và GM65. Chưa có ACK, sai cân, bị từ chối hoặc còn chờ quét sẽ không kêu.
Gửi lại cùng sự kiện trong tiến trình không tạo thêm tiếng. Nhật ký cũ được phục hồi sau
khi khởi động không phát lại tiếng của thao tác lịch sử.

Chạy như cũ:

```bash
cd ~/release_tof_dual_v2
bash v3/setup_hx711_dma.sh
bash v3/run_v3_final.sh "https://backend.example.com" --show-ai
```

Tùy chọn: `--no-buzzer` tắt còi, `--buzzer-seconds 0.2` đổi độ dài tiếng,
`--buzzer-gpio 11` chọn chân theo BCM. Còi dùng pigpiod sẵn có từ setup HX711,
chạy ở luồng riêng và chỉ ghi mức GPIO, không dùng waveform DMA của cân.
Thoát bình thường/Ctrl+C sẽ đưa còi về LOW. Nếu lỗi còi, giao dịch tiếp tục và log báo lỗi.

Bản vá chỉ thay `v3/buzzer.py`, `v3/run.py`, `v3/offline.py`, `v3/final_online.py`
và tài liệu này. Không thay model, mapping, ngưỡng nhận diện hoặc hiệu chuẩn cân.

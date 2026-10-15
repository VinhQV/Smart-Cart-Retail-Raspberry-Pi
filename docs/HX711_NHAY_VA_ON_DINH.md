# HX711: nhận cân nhanh và phục hồi tín hiệu — 09/10/2026

Đã kiểm tra và sửa `fusion_weight.py`, phần theo dõi cân trong runner và log
tiếng Việt. Bản sửa áp dụng cho cả V2 thường và runner ADD 2/3.

## Thay đổi

- Ưu tiên cụm mẫu liên tiếp mới nhất đã ổn định. Dao động trước đó nằm trong
  cửa sổ cũ không bắt cụm mới phải chờ hết cửa sổ mới được xác nhận.
- Nếu tốc độ mẫu hiệu dụng xuống 4–6 mẫu/s, cho phép cụm sạch kéo dài tối đa
  1,25 giây để thu đủ mẫu. Mỗi khoảng cách mẫu vẫn phải không quá 0,25 giây;
  không ghép qua đoạn mất tín hiệu. Mốc BEFORE dùng cùng cách tìm cụm này.
- Cả cửa sổ ngắn và dài chỉ được bỏ tối đa một mẫu nhiễu đơn lẻ, tối thiểu
  80% mẫu thuộc cụm ổn định, ba mẫu cuối phải sạch. Cụm liên tiếp mới đã đủ
  bằng chứng được dùng ngay cả khi các mẫu cũ trước đó còn nhiễu.
- DOUT không sẵn sàng trong một giây: reset ADC rồi tự thử đọc tiếp. Sau
  reset do DOUT hoặc xung SCK lỗi, bỏ conversion chưa ổn định và vô hiệu
  lịch sử mẫu/cache plateau cũ; không tự tare.
- Thử đọc lại sau timeout với khoảng nghỉ 5 ms, thay cho 100 ms. Các lỗi
  GPIO khác vẫn nghỉ 100 ms để không lặp lỗi liên tục chiếm CPU.
- Loại mã ADC bão hòa `0x7fffff`/`0x800000`; chúng không được coi là một
  plateau hợp lệ dù lặp nhiều lần. Báo trạng thái mất/phục hồi tín hiệu
  trên terminal, kể cả khi đang chờ quét GM65.

Giữ các điều kiện mặc định: ít nhất 5 mẫu, trải trên ít nhất 0,35 giây,
dao động tối đa 5 g, mẫu mới nhất không quá 0,20 giây, hướng thay đổi từ
10 g. Không sửa hiệu chuẩn, mốc 0, trọng lượng SQL hay dung sai sản phẩm.
GM65 vẫn phải qua kiểm tra cân, ToF và backend ACK; camera mâu thuẫn vẫn khóa.

Mô phỏng chuyển từ tải dao động sang tải ổn định ở 80 mẫu/s: cụm mới được
nhận sau khoảng 0,363 s, so với 0,537 s khi chờ toàn cửa sổ — sớm khoảng
0,175 s trong ca này. Ở 10 mẫu/s, ca đó vẫn mất 0,450 s vì cần thu đủ 5 mẫu.
Đây là mô phỏng bộ lọc, chưa phải độ trễ đo trên Pi.

Thời gian ổn định sau reset giữ 400 ms để tương thích HX711 ở 10 SPS.
RATE là cấu hình phần cứng; không suy ra chế độ 80 SPS chỉ từ tốc độ thread.
Các mốc timing và mã bão hòa đối chiếu theo
[datasheet HX711](https://cdn.sparkfun.com/assets/b/f/5/a/e/hx711F_EN.pdf).

## Cập nhật Pi

Dừng firmware bằng `q`. PowerShell từ thư mục gốc dự án:

```powershell
scp .\pi\fusion_weight.py .\pi\fusion_core.py .\pi\fusion_console.py .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
scp .\tools\probe_hx711.py .\tools\runtime_paths.py vinh@192.168.1.36:~/release_tof_dual_v2/tools/
```

Không chép đè `hx711_calibration.json` nếu Pi đã có hiệu chuẩn riêng.

## Đo trực tiếp trên Pi

Dừng firmware trước khi tool sử dụng GPIO của cân:

```bash
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
python tools/probe_hx711.py --seconds 30
```

Trong 10 giây đầu, bỏ tay khỏi giỏ để đo nhiễu. Sau đó đặt/lấy một sản phẩm,
đợi ổn định giữa các lần. Tool chỉ đọc, không tare và không gọi backend.

Log gồm tốc độ mẫu hiệu dụng, tuổi mẫu mới nhất, cân đã hiệu chuẩn, trạng
thái ổn định, biên độ/độ lệch chuẩn dao động, khoảng mất mẫu lớn nhất,
`clock_faults`, `timeouts`, `resets`, `saturated` và lỗi đọc gần nhất.

- Nhiều `clock_faults`: xung SCK bị kéo dài khi Pi bận; cần xem tải CPU/GPIO.
- `timeouts` tăng: HX711 chưa trả dữ liệu; kiểm tra nguồn, DT/SCK và kết nối.
- `saturated` tăng: ADC chạm biên, cần kiểm tra tải/cầu load cell và dây.
- Có mẫu nhưng luôn chờ ổn định: xem dao động/gap; không tăng dung sai SQL
  để che vấn đề cảm biến. Không tự hạ ngưỡng xuống dưới nhiễu đo được.

Sau khi đo, chạy lại firmware để đo khi hai camera/AI cùng hoạt động:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --technical-log
```

Thay URL bằng backend hiện tại nếu địa chỉ ngrok đã đổi. `HX711 WAIT` có thêm
số timeout và số reset, giúp phân biệt cân đang rung với luồng ADC mất mẫu.
Phần mềm chỉ xác nhận khi tín hiệu đủ hợp lệ; dây đứt, ADC bão hòa hoặc rung
liên tục vẫn cần xử lý phần cứng để có cân ổn định.

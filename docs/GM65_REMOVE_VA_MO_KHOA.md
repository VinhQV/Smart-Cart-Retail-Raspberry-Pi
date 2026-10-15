# Cân, quét REMOVE sớm và phím C

Áp dụng cho cả `run_v2_3tof.sh` và `run_fast_add_2of3.sh`.

## Mâu thuẫn camera phải khóa GM65 — 09/10/2026

Khi cân xác nhận ADD nhưng CAM0 và sản phẩm mới gần tay trên CAM2 nhận diện
khác nhau, giữ giao dịch ở `pending_scan` và bật cảnh báo frontend. Một frame
CAM2 đạt ngưỡng nhận diện, có sản phẩm gần tay, đã đủ để chặn tự xác nhận ADD.
Nhánh `multiple_or_conflicting_items` có hướng cân hợp lệ cũng chuyển sang
chờ GM65; không xóa giao dịch rồi nhận lượt mới như trước.

GM65 xác định lại SKU, không buộc theo nhãn của một trong hai camera. Với ADD,
khách lấy món ra, quét rồi đặt lại; cân sau quét phải khớp trọng lượng SQL,
ToF CLEAR và backend ACK mới cập nhật giỏ/mở khóa. Vẫn loại nhãn yếu và món
cũ chỉ hiện trong khung hình khỏi bằng chứng sản phẩm mới được cầm qua cửa.

Chép bản sửa từ PowerShell tại thư mục gốc dự án:

```powershell
scp .\pi\fusion_core.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Dừng firmware bằng `q` rồi khởi động lại với lệnh đang dùng sau khi chép.

## Cân

- Sau ToF CLEAR, bắt đầu kiểm tra các mẫu mới ngay. Xác nhận khi đủ tối
  thiểu 5 mẫu, trải trên ít nhất 0,35 giây, độ dao động không quá 5 g.
- Nếu cửa sổ 0,55 giây thiếu mẫu do một xung nhiễu đơn lẻ, thử cửa sổ
  0,75 giây. Vẫn giữ số mẫu, thời gian và độ dao động trên; ba mẫu cuối
  phải sạch, tối đa một mẫu bị loại và không ghép qua khoảng mất mẫu dài.
- Mẫu cân mới nhất phải cách hiện tại không quá 0,20 giây. Sau ADC reset
  vẫn loại các conversion trong thời gian ổn định lại; không ghép hai
  phía của lần reset thành một plateau.
- Không sửa zero offset, hệ số hiệu chuẩn, trọng lượng hoặc dung sai SQL.

Log cũ `BEFORE không ổn định`, `spread 2865.3g`, `clock_faults=16` cho thấy
vấn đề ở dữ liệu HX711 và mốc trước ENTER. AI đúng không thể thay thế mốc
cân bị thiếu. Lọc mẫu đơn lẻ giúp giảm trường hợp này; mất mẫu kéo dài,
nhiễu liên tục hoặc reset ADC vẫn phải chờ cân hợp lệ.

## Quét mã khi lấy hàng ra

1. ToF tạo giao dịch; Pi giữ mốc cân trước và giỏ của phiên frontend.
2. GM65 đọc liên tục trên một thread riêng, kể cả khi AI đang invoke.
3. Mã quét được giữ cho đúng giao dịch hiện tại. Nếu chưa biết hướng cân,
   đợi cân ổn định. Chỉ xét đường nhanh khi một lượt ToF có cân giảm.
4. Barcode phải thuộc giỏ đã khóa và chênh lệch cân phải khớp SQL.
5. Dừng AI còn dư giữa các lần invoke. Không cần AI nhận tên sản phẩm nữa.
6. Kiểm lại plateau mới sau CLEAR, sản phẩm giữ ngoài giỏ, ToF CLEAR,
   camera/ToF không đổi và phiên frontend trước POST. Kiểm lại sau GET
   phiên để tránh gửi khi người dùng vừa có thao tác mới.
7. Backend xác nhận rồi mới cập nhật giỏ và tắt cảnh báo.

Đường này dùng `verification_mode=barcode_only`, cùng session và cơ chế
chống gửi trùng với ADD/REMOVE thường. Quét ADD vẫn cần nhấc ra, quét rồi
đặt lại; GM65 fallback REMOVE vẫn kiểm tra số cân ổn định sau quét.

## Phím C trong terminal Pi

Bấm `C` hoặc `c` (không cần Enter):

- Hủy giao dịch chưa gửi và yêu cầu tắt cảnh báo trên frontend.
- Xóa mã quét, buffer và bằng chứng của giao dịch bị hủy.
- Chờ inference đang invoke hoàn tất, ACK tắt cảnh báo và ToF CLEAR rồi
  nhận giao dịch mới. Giữ nguyên giỏ và phiên backend; không tare cân.
- Nếu POST đã gửi nhưng chưa nhận ACK, giữ giao dịch để chống gửi trùng
  và lệch giỏ. Phím C thông báo ngắn lý do chưa thể mở khóa.
- Khi phiên mới yêu cầu giỏ trống, C không bỏ điều kiện cân 0 g ±10 g.

Sản phẩm của giao dịch bị hủy không được tự ghi vào giỏ. C là thao tác
can thiệp thủ công, không xác nhận danh tính hoặc thanh toán món đó.

## Chép lên Pi và chạy

PowerShell, từ thư mục gốc dự án:

```powershell
scp .\pi\fusion_weight.py .\pi\fusion_core.py .\pi\gm65_scanner.py .\pi\fusion_console.py .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2/pi
source ~/smartcart-litert/.venv/bin/activate
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --technical-log
```

Nếu đã dùng bản thử ADD 2/3, giữ `run_fast_add_2of3.sh` của bản đó.
Không thêm `--technical-log` thì log trên màn hình vẫn ngắn và tiếng Việt.
Kiểm thử trên máy dùng GPIO/camera/HTTP mô phỏng; cần log Pi để đo tốc độ
cân, độ trễ thực tế và số `clock_faults` sau sửa.

# Phiên mới: kiểm tra giỏ trống và log trình bày

## Tare thủ công khi giỏ trống nhưng lệch mốc 0

Nếu giỏ thật sự trống mà cân báo ổn định khoảng +19 g, dùng công cụ
`tools/tare_hx711.py`. Dừng firmware bằng `q`, lấy hết hàng và bỏ tay khỏi
giỏ trước khi chạy. Công cụ dùng HX711 hiện có, đợi mẫu mới ổn định ít nhất
1,5 s trong cửa sổ 2 s, độ dao động tối đa 3 g; hết 15 s chưa ổn định thì
không thay đổi cấu hình. Có 2 s chờ ban đầu trước khi thu mẫu tare.

Tare ghi `zero_offset` mới vào cấu hình của Pi, giữ nguyên
`calibration_factor`, GPIO và các trường khác. Bản sao `.bak` được lưu cùng
thư mục. Công cụ không gọi backend; trọng lượng sản phẩm SQL giữ nguyên.
Phiên mới vẫn yêu cầu cân ở 0 ±10 g, không tự tare khi khởi động/reset phiên.

Chép công cụ từ PowerShell:

```powershell
cd "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2"
scp .\tools\tare_hx711.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Sau khi dừng firmware và dọn trống giỏ, chạy trên Pi:

```bash
cd ~/release_tof_dual_v2/pi
source ~/smartcart-litert/.venv/bin/activate
python -u tare_hx711.py --calibration hx711_calibration.json --empty
```

Chỉ chạy lại firmware sau khi có dòng `Đã đưa độ lệch ... về 0 g`.
313 kiểm tra mô phỏng qua; thao tác GPIO/tare thực tế cần thực hiện trên Pi.

## Điều kiện cho mua

Khi frontend đổi phiên, Pi hủy bằng chứng chưa gửi của phiên cũ và khóa nhận
giao dịch mới. Pi vẫn cập nhật phiên và cho phép `q`/Ctrl+C.

Chỉ mở khóa sau khi đủ ba điều kiện:

1. Cân ổn định theo bộ lọc hiện tại; dùng mẫu **sau lúc đổi phiên**.
2. `(raw - zero_offset) / calibration_factor` nằm trong **[-10, +10] g**;
   ToF đã thông thoáng. Dùng mốc trong `hx711_calibration.json`, không tự tare.
3. Máy chủ xác nhận đã tắt cảnh báo do Pi gửi. Trong thời gian chờ xác nhận,
   vẫn kiểm tra lại cân và ToF; đặt thêm hàng sẽ tiếp tục giữ khóa.

Các chuyển động, mã quét và buffer phát sinh trong lúc khóa không được đem
sang giao dịch sau khi mở khóa. Nếu khởi động với phiên có giỏ backend trống,
Pi cũng kiểm tra cân 0 g; khởi động tiếp phiên đang có hàng không ép dọn giỏ.
Chế độ `--vision-only` là chế độ không dùng cân; điều kiện này áp dụng khi HX711 bật.

Nếu giỏ đã trống thật nhưng vẫn ngoài ±10 g, cần kiểm tra hiệu chuẩn mốc 0.
Reset phiên **không** sửa offset, hệ số cân hay trọng lượng chuẩn sản phẩm SQL.

## Hợp đồng cảnh báo frontend

Dùng API đang có `POST /api/iot/set-weight-anomaly` trên cùng server.

```json
{
  "detected": true,
  "code": "pi_cart_not_empty",
  "reason": "Phiên mới chưa có giỏ trống được xác nhận bằng cân",
  "message": "Vui lòng lấy hết hàng và bỏ tay khỏi giỏ. Cân phải ổn định ở 0 g ±10 g mới được mua."
}
```

Frontend cần hiển thị `message` và khóa thao tác mua khi nhận mã này.
Đây là yêu cầu **dọn giỏ**, không phải yêu cầu quét GM65. GM65 vẫn dùng mã
`pi_unrecognized_item`. Mở cảnh báo dùng `{ "detected": false }` sau khi đạt
điều kiện cân/ToF. Hai loại cảnh báo dùng chung hàng đợi tuần tự, kiểm tra phiên
trước khi gửi và thử lại khi lỗi mạng; không thêm API hoặc tự tạo phiên ở luồng này.

## Log mặc định

Log firmware mặc định ngắn bằng tiếng Việt: trạng thái phiên, cân ổn định,
thành công chỉ sau máy chủ chấp nhận, thời gian và lỗi. Ẩn Counter, tensor,
buffer, mã lỗi nội bộ và lượt inference khỏi màn hình trình bày. Mỗi giao dịch
có số thứ tự; thông báo khóa lặp giống nhau được gộp.

Ví dụ:

```text
21:13:14 | PHIÊN | Đã đổi phiên; kiểm tra giỏ trống trước khi mua.
21:13:15 | PHIÊN | Cân +71.0 g; cần về 0 g ±10 g. Hãy lấy hết hàng khỏi giỏ.
21:13:16 | ỨNG DỤNG | Đã bật cảnh báo.
21:13:20 | PHIÊN | Giỏ đã trống; chờ ứng dụng xác nhận mở khóa.
21:13:21 | ỨNG DỤNG | Đã tắt cảnh báo.
21:13:21 | PHIÊN | Cân đã về 0 g ±10 g; sẵn sàng mua hàng.
21:13:25 | Giao dịch 1 | Cân ổn định: +39.1 g.
21:13:26 | XÁC NHẬN | ĐÃ THÊM: Snack Poca bắp ngọt xóc bơ gói 32g
```

Chỉ khi cần chẩn đoán, thêm `--technical-log` để xem log kỹ thuật đầy đủ.
Lớp trình bày không thay đổi thuật toán hoặc dữ liệu gửi backend. Thông báo gốc
từ thư viện camera/Qt viết trực tiếp ra stderr có thể vẫn xuất hiện riêng.

## Chép và chạy

PowerShell tại thư mục release:

```powershell
scp .\pi\gm65_tof_dual_online_v2.py .\pi\fusion_weight.py .\pi\fusion_backend.py .\pi\fusion_console.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Không chép đè file hiệu chuẩn trên Pi.

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Kiểm tra thực tế: để một món trong giỏ rồi reset frontend; Pi phải giữ khóa,
không ADD/REMOVE/GM65. Lấy hết hàng và bỏ tay ra, đợi cân ổn định; ứng dụng tắt
cảnh báo rồi Pi cho mua. Thử mất mạng lúc mở khóa; Pi phải giữ khóa đến khi có ACK.

Kiểm tra trên máy phát triển: 303 bài kiểm tra qua; 14 module runtime được import,
50 file Python biên dịch được. GPIO, camera và HTTP được giả lập trong kiểm tra;
chưa chép bản sửa này lên Pi hoặc thử popup ứng dụng trên server thật.

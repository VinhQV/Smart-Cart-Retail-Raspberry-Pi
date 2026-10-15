# Bản thử ADD: cân SQL ±5 g + một camera

Entry riêng: `pi/gm65_tof_fast_add_2of3.py`, runner `pi/run_fast_add_2of3.sh`.
V2 thường vẫn chạy bằng `run_v2_3tof.sh`; hook thử nghiệm mặc định tắt.
Bản thử dùng chung IO, session, pending, GM65, preview và REMOVE của V2.

## Điều kiện xác nhận

1. ToF đã CLEAR, HX711 có chênh lệch tăng ổn định từ 10 g, có cân BEFORE hợp lệ.
2. Nhãn AI ánh xạ duy nhất tới một sản phẩm. Chênh lệch khớp `expected_weight_g`
   trong `min(5 g, weight_tolerance_g)`; thiếu/sai SQL thì không xác nhận.
3. Một trong hai đường ảnh:
   - **CAM0:** một AFTER mới trong event, confidence ≥0,90; số lượng của SKU
     bằng số lượng backend +1 và tăng một so với BEFORE. BEFORE là một ảnh
     đã đóng băng/tái dùng, không chạy bộ đồng thuận 3 ảnh. Món cũ khác bị
     khuất không chặn việc thêm món mới; món cũ hiện lại không được cộng thêm.
   - **CAM2:** một frame confidence ≥0,80 có sản phẩm gần tay trong cùng
     frame, thuộc cửa sổ giao dịch hiện tại. Không cần chờ AFTER CAM0.

Không yêu cầu ảnh xác nhận thứ hai khi hai sản phẩm có cân gần nhau. Trong bản
thử, box được phép chạm mép ảnh; điểm confidence vẫn là điểm thật của model.
Đây là thay đổi chính sách có chủ ý để thử giảm ADD từ nhánh nhiều ảnh xuống
nhánh một ảnh. Một ảnh nhận sai nhãn vẫn có thể vượt kiểm tra nếu cân cũng
khớp, đặc biệt TH 201,5 g và Vinamilk 197,7 g. Cân không thể phân biệt chúng
một mình. Bản này không bảo đảm độ chính xác bằng chính sách nhiều bằng chứng.

Vẫn từ chối đường nhanh khi thấy nhiều món, nhãn camera mâu thuẫn, tay che
ảnh giỏ, ToF vào lại, camera reconnect, ảnh cũ, cân đổi hoặc phiên frontend đổi.
Cân chỉ xác minh nhãn AI; không ép nhãn từ cân hoặc nâng confidence.
Tái kiểm cân và dung sai ±5 g sau GET phiên và trước POST. Nếu SQL quy định
nhỏ hơn 5 g thì giữ dung sai nhỏ đó, không ghi lại catalog.

## Thời gian và fallback

CAM0 chuẩn bị AFTER trong lúc chờ cân. Cache CAM2 được xét ngay khi cân đã
ổn định; đủ một nguồn ảnh thì dừng AI còn dư và gửi quyết định.
Nếu thiếu bằng chứng, dùng buffer/GM65 hiện có. REMOVE, đặt lại sau GM65,
khóa vô thời hạn và cập nhật frontend sau ACK giữ theo V2.
Chênh lệch ±5 g áp dụng ADD tự động; GM65 dùng quy tắc SQL/đặt lại hiện có.

Log Pi người dùng ngày 09/10 cho thấy Poca: cân ổn định 0,674 s, quyết định
7,982 s, backend 8,654 s; phở: 0,792 / 7,616 / 8,954 s. Hai ca bị cắt
khung hoặc chờ ảnh thứ hai rồi chuyển sang nhiều lượt AI.
Đó là số đo của V2 trước bản thử này. Bản thử chưa đo trên Pi.
Lỗi xung HX711/thiếu plateau mới vẫn có thể gây chờ cân.

## Chép và chạy

Dừng firmware đang chạy, từ PowerShell ở thư mục gốc:

```powershell
cd E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2
scp .\pi\gm65_tof_fast_add_2of3.py .\pi\gm65_tof_dual_online_v2.py .\pi\fusion_console.py .\pi\run_fast_add_2of3.sh vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2/pi
bash run_fast_add_2of3.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --technical-log
```

Đối chiếu `EARLY ADD ... single_cam0` / `single_cam2`, `ADD LATENCY`, số
AI0/AI2 mới/cache, CLEAR→weight_stable/decision/backend và trạng thái backend
accepted. Confidence gửi nguyên giá trị thật; backend vẫn có quyền từ chối
nếu ngưỡng server cao hơn confidence của CAM2. Không sửa ngưỡng server trong
bản thử này. Frontend chỉ hiển thị thành công sau khi backend accepted.

Quay lại V2:

```bash
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --technical-log
```

`q` giữ phiên, `Ctrl+C` tạo giỏ mới và tắt cảnh báo theo quy tắc đang dùng.
Không chạy hai runner cùng lúc vì dùng chung camera/GPIO/máy quét.

## Kiểm thử máy

390 kiểm thử qua: 21 ca mới gồm cân ±5 g, một nguồn ảnh, box sát mép,
SQL trùng cân, số lượng SKU cũ, che khuất món đã khóa, mâu thuẫn, cache/prep,
chờ cân tại POST, phiên/ToF/camera đổi, kiểm tra cân mới sau GET và REMOVE.
15 module runtime liên kết được, 54 file Python biên dịch thành công.
Mô phỏng ca CAM0 chỉ cần 2 invoke (BEFORE + AFTER); ca CAM2 đã prefetch chỉ
cần 1 invoke CAM2 và 1 BEFORE CAM0, không invoke AFTER hoặc bộ đồng thuận.
Các số invoke mô phỏng không phải số đo latency thực tế trên Pi.

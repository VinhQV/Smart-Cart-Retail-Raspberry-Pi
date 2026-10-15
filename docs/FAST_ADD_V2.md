# ADD nhanh: hai camera và cân SQL

## Bổ sung hồi phục HX711 và món cũ sát mép ảnh — 08/10/2026

Log Pi cho thấy hai nguyên nhân làm giao dịch rơi khỏi đường nhanh: ảnh CAM0
có món đã nằm trong giỏ chạm mép khung, hoặc một xung HX711 bị treo quá lâu
làm ADC reset rồi tạo dao động 300--2.500 g.

Bản sửa vẫn giữ nguyên confidence, kiểm tra tay, ToF, session, SQL và ACK.
Khi BEFORE/AFTER chỉ thay đổi đúng một món mới, món cũ có số lượng không đổi
được phép sát mép ảnh; box món mới vẫn phải nguyên và ảnh có tay vẫn bị loại.
Sau lỗi xung, bộ đọc hạ SCK, bắt đầu kỷ nguyên mẫu mới, bỏ conversion trong
thời gian ADC ổn định lại và không dùng plateau cũ. Quyết định fusion đã đủ
AI được giữ tối đa 2 giây để chờ plateau mới, không gửi bằng cân cũ và không
gọi lại AI khi bằng chứng còn hạn.

Kiểm thử máy: 356 ca qua, gồm ADD/REMOVE sau reset HX711, món cũ sát mép ảnh,
mất mẫu cân, ToF mới, đổi session, camera reconnect, SQL đổi và proof hết hạn.
Hiệu năng thực tế trên Pi chưa được đo bằng bản này.

## Ưu tiên ADD và dùng lại AI khi cân hụt mẫu — 08/10/2026

Log Pi mới cho thấy:

| Giao dịch | CLEAR → quyết định | CLEAR → máy chủ xác nhận | Bằng chứng từ log |
|---|---:|---:|---|
| Vinamilk lúc 18:23 | 8,769 s | 10,246 s | Phần lớn chờ trước quyết định; log ngắn chưa có lý do đường nhanh thất bại |
| G7 lúc 18:23 | 3,830 s | 4,576 s | Đã đủ điều kiện nhanh, nhưng cân không có mặt bằng ổn định mới trước gửi; phải xác nhận lại |
| Giao dịch 3 | Không xác nhận | Không xác nhận | ToF ENTER lần nữa, sau đó không có cân ổn định mới |

Hai điểm trong lịch điều phối đã sửa:

1. EXIT đến sau khi cân đã xác nhận ADD vẫn được giữ lại, để CAM0 live chạy
   trước. Bản trước chỉ trì hoãn EXIT khi chưa rõ hướng cân; EXIT đến muộn
   có thể chạy nhiều lượt AI dành cho REMOVE trước ảnh giỏ. Fallback vẫn được
   dùng clip đó; REMOVE không bị trì hoãn bởi nhánh này.
2. Cân hụt mẫu/dao động tạm thời không còn lập tức xóa ảnh AI đã đạt. Với
   quyết định chưa POST, giữ kết quả chỉ trong hạn 2 s của AFTER gốc (cả hai
   AFTER nếu cân chồng lấn). Kiểm tra cân/ToF/camera/phiên mỗi vòng; chỉ gửi
   khi cân ổn định trở lại và vẫn đúng hướng, chênh lệch, dung sai SQL.
   Không gia hạn tuổi ảnh bằng cache và không dùng lại proof đã hết hạn.

Nếu cân chưa ổn định ngay sau inference CAM0, ảnh đó cũng được giữ trong
cache đúng event/CLEAR. Khi cân có lại, đánh giá cùng ảnh mà không gọi model
lần nữa. Mất kết nối camera, ToF mới, đổi phiên hoặc cân lệch vẫn chặn gửi.
Kiểm tra phần cứng trước GET phiên và lại sau GET; giỏ chỉ đổi sau ACK.

Log mặc định vẫn ngắn bằng tiếng Việt. Khi phải kiểm tra bổ sung, log báo lý
do như ảnh còn tay/cắt sản phẩm, số lượng chưa chứng minh +1, hoặc ảnh cũ.
`--technical-log` thêm `HX711 WAIT` (tuổi mẫu, số mẫu, độ trải thời gian,
dao động và lỗi bộ đọc), `AI0 time`, số inference/cache từng camera và
`POST weight wait`. Không giảm ngưỡng hay sửa trọng lượng SQL.

344 kiểm thử trên máy qua. Trong ca mô phỏng cân hụt mẫu sau AI hoặc sau
GET phiên rồi có lại, dùng đúng 1 BEFORE + 1 AFTER CAM0, không thêm CAM2 AI,
không chạy đồng thuận CAM0 và gửi đúng một ADD. Ca EXIT đến muộn khi đã có
cân ADD cũng không chạy AI REMOVE trước đường nhanh. Các ca ToF mới, đổi
phiên, camera kết nối lại, cân sai SQL và proof hết hạn đều chặn POST cũ.
Đây là kiểm tra phần mềm bằng phần cứng/máy chủ giả lập.

Lệnh cập nhật từ PowerShell Windows, trong thư mục gốc dự án:

```powershell
scp .\pi\gm65_tof_dual_online_v2.py .\pi\fusion_console.py .\pi\fusion_core.py .\pi\fusion_weight.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Giữ file hiệu chuẩn và model trên Pi. Dừng bằng `q` để giữ phiên rồi thử:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --technical-log
```

Chưa có phép đo Pi của bản sửa này. Cần gửi `LIVE ADD`, `ADD FALLBACK`,
`HX711 WAIT`, `FAST ADD RECHECK` và `ADD LATENCY` của cùng giao dịch. Không
có một thời gian nhanh cố định cho trường hợp thiếu hoặc mâu thuẫn bằng chứng.

## Bảo vệ nhánh ADD một camera khi trọng lượng chồng lấn — 08/10/2026

Nhánh cân + CAM0 hiện kiểm tra **tất cả SKU trong danh mục nhận diện đã tải
từ SQL** có `expected_weight_g/weight_tolerance_g` hợp lệ và khớp số cân đo:

| Bằng chứng hiện tại | Điều kiện ADD nhanh |
|---|---|
| CAM0 + tay/sản phẩm cùng món trên CAM2 + cân SQL | Một AFTER CAM0, như đường nhanh hai camera |
| CAM2 thiếu; chỉ một SKU khớp cân SQL | Một AFTER CAM0 chứng minh +1 so với BEFORE/tồn kho |
| CAM2 thiếu; nhiều SKU khớp cân SQL | Thêm một AFTER CAM0 mới, cùng nhãn và toàn bộ số lượng nhất quán |
| CAM2 nhận khác món hoặc hai ảnh CAM0 mâu thuẫn | Chặn đường nhanh; dùng kiểm tra bổ sung/GM65 |

Hai ảnh xác nhận CAM0 phải khác sequence, cách nhau ít nhất 0,12 s, cùng
event/CLEAR, còn mới trong 2 s; mỗi ảnh đều giữ ngưỡng 0,90 và kiểm tra sạch
không tay/cắt sản phẩm. Không infer lại ảnh cache để tính thành bằng chứng thứ
hai. BEFORE vẫn được giữ để tránh cộng món cũ vừa lộ ra. Chỉ lấy thêm ảnh
live, không bắt buộc quét buffer CAM0 ba ảnh trong trường hợp này.

Nếu hai ảnh khác nhãn/counts, đường nhanh không chọn lại ảnh có confidence
cao nhất để ép đồng thuận. Nếu cả hai đạt, confidence gửi server là giá trị
thấp hơn của hai ảnh. Bằng chứng xác nhận bị bỏ khi CLEAR mới/lượt mới, đổi
phiên hoặc camera lỗi; phần cứng, ToF CLEAR và cân vẫn kiểm tra lại trước POST.
Giữ ngưỡng và dung sai SQL, không ghi catalog hay tự tare.

Log ngắn khi cần ảnh thứ hai:

```text
Giao dịch 1 | Cân khớp nhiều sản phẩm; đang kiểm tra thêm một ảnh giỏ.
Giao dịch 1 | Đủ điều kiện thêm nhanh; chờ máy chủ xác nhận.
```

330 kiểm tra mô phỏng qua, gồm overlap SQL/boundary, hai ảnh khác nhau,
không tính ảnh lặp/đến quá gần/đã cũ, mâu thuẫn rồi chọn lại ảnh thuận lợi,
xóa cache khi CLEAR mới/đổi phiên và gửi đúng một ADD sau ảnh live thứ hai.
Trong ca vòng main mô phỏng: 1 BEFORE + 2 AFTER CAM0, không chạy consensus
hoặc CAM2 thêm. Ca đủ CAM2 vẫn cần 1 AFTER, không thêm lượt xác nhận.
Chưa đo tốc độ mới trên Pi.

Giới hạn: hai ảnh cùng camera vẫn có thể nhận sai cùng một nhãn, nhất là bao
bì giống nhau. Cân bị lực tì ổn định hoặc giỏ chạm khung cũng không thể luôn
phân biệt bằng phần mềm. Cần kiểm tra cơ khí và bộ thử các sản phẩm gần cân
nhau; không cam kết loại bỏ hoàn toàn nhận nhầm.

Chép bốn file từ PowerShell:

```powershell
cd "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2"
scp .\pi\gm65_tof_dual_online_v2.py .\pi\fusion_core.py .\pi\fusion_weight.py .\pi\fusion_console.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Chạy lại như hiện tại; thêm `--technical-log` nếu cần đo LIVE ADD/ADD LATENCY.
Giữ file calibration đã tare trên Pi.

## ADD ưu tiên ảnh giỏ live + cân SQL — 08/10/2026

Theo yêu cầu mới, ADD có thêm đường ưu tiên **cân + CAM0** khi CAM2 thiếu
bằng chứng. Đây là thay đổi điều kiện xác nhận, không chỉ đổi lịch chạy:
nhánh cũ bắt buộc có tay/sản phẩm CAM2; nhánh mới có thể xác nhận bằng CAM0
và cân. Nếu CAM2 đã nhận nhãn khác đủ 0,80, vẫn chặn xác nhận.

Luồng chính:

1. ToF ENTER: chốt một ảnh CAM0 BEFORE và phân tích trên worker CAM0;
   CAM2 tiếp tục phân tích ảnh vùng giao dịch theo lịch ENTER hiện tại.
2. Sau CLEAR, HX711 có số cân tăng ổn định >=10 g. SQL chỉ ưu tiên các nhãn
   có trọng lượng phù hợp, không tạo nhãn AI hoặc tăng confidence.
3. Lấy một ảnh CAM0 **live mới sau CLEAR** và chạy AI. Tái sử dụng BEFORE
   đã chốt, không chạy worker đồng thuận ba ảnh BEFORE/AFTER trong đường này.
4. CAM0 >=0,90; ảnh sạch, không tay/cắt sản phẩm; số lượng tăng đúng một SKU,
   BEFORE/AFTER cùng SKU phải khớp tồn kho backend; các món khác không đổi.
   Cân tăng khớp expected_weight_g/weight_tolerance_g của nhãn AI trong SQL.
5. Có frame CAM2 tay + cùng món >=0,80 thì dùng bằng chứng đó ngay. CAM2
   không thấy món vẫn được phép xác nhận bằng cân + CAM0. CAM2 nhận món khác,
   nhiều món, mâu thuẫn, sai cân, ảnh cũ hoặc không có BEFORE hợp lệ thì chặn.
6. Kiểm tra lại phần cứng/phiên, gửi ADD và cập nhật thành công sau backend ACK.

Nếu ảnh đầu chưa sạch/không thấy món, thử tối đa ba ảnh live khác nhau trong
ngân sách mềm 1,25 s. Mỗi ảnh có kết quả đều đánh giá ngay; không chạy lại
ảnh cùng sequence. Một invoke đang chạy có thể vượt ngân sách mềm. Thiếu
bằng chứng sau lượt live vẫn dùng đường hai camera/buffer/GM65 cũ.
REMOVE, phiên frontend, kiểm tra 0 ±10 g, chống gửi lặp và GM65 giữ nguyên.

Log kỹ thuật: `LIVE ADD | confirmed`, `EARLY ADD | ... | CAM0 + SQL` hoặc
`CAM0 + CAM2 + SQL`; mốc `cam0_live_after` và inference/cache trong ADD LATENCY.
Để so sánh với đường hai camera trước đó, thêm `--no-fast-cart-weight`.
`--no-fast-add` tắt cả hai đường ADD một frame.

322 kiểm tra qua trên máy, bao gồm vòng main khi CAM2 không có ảnh nhận diện:
chỉ 1 BEFORE + 1 AFTER CAM0, không chạy worker ba ảnh hoặc thêm CAM2 AI,
gửi đúng một ADD. Khi CAM2 đã có tay/sản phẩm từ ENTER: dùng 2 CAM0 + 1 CAM2,
không infer CAM2 thêm sau CLEAR. Kiểm tra chặn nhãn đối lập (kể cả thiếu tay),
thêm hai món, số lượng không vượt tồn kho, SQL sai/thiếu, camera/ToF/cân thay
đổi và đổi phiên trước POST. Tất cả số inference này là **mô phỏng**.

Log Pi nhận ngày 08/10 có ADD quyết định 4,771–10,643 s; REMOVE nhanh nhất
1,871 s. Log mặc định không ghi số inference nên chưa xác định chính xác
chi phí AI từng bước trong bản đó. Bản mới chưa đo trên Pi.

Nhánh cân + một camera có ít bằng chứng hơn hai camera. Một nhãn AI sai
confidence cao, trùng khoảng trọng lượng của món khác, vẫn có thể gây nhận
nhầm. Cần kiểm tra thực tế trên 10 sản phẩm, cả cùng SKU/lặp món và cân gần
nhau. Không suy danh tính chỉ bằng cân hoặc cam kết chính xác tuyệt đối.

Chép ba file chạy đã sửa từ PowerShell:

```powershell
cd "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2"
scp .\pi\gm65_tof_dual_online_v2.py .\pi\fusion_core.py .\pi\fusion_console.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Trên Pi, dừng bằng `q` để giữ phiên rồi chạy:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Thêm `--technical-log` nếu cần đo nhánh LIVE ADD và thời gian từng bước.
Công cụ tare và cấu hình cân đang dùng trên Pi không cần thay đổi.

## CAM2 thấy đúng món sau lần thử đầu — 08/10/2026

Điều kiện nhanh vẫn là: một ảnh CAM2 thấy **tay gần sản phẩm** đủ 0,80;
một ảnh CAM0 AFTER thấy cùng sản phẩm đủ 0,90; số lượng tăng đúng một so với
ảnh BEFORE đã chốt; cân ổn định tăng ít nhất 10 g và khớp dung sai SQL.
Tay và sản phẩm phải nằm trong cùng ảnh CAM2. Ảnh BEFORE vẫn cần để phân biệt
món mới với món đang có trong giỏ; thường đã được phân tích lúc ENTER.

Log Coca `ab75ca84` có cân ổn định sau CLEAR 0,836 s, nhưng quyết định mất
6,684 s. CAM2 tìm được Coca 0,96 ở lượt sau, trong khi cache thử nhanh báo
`after_frame_not_cached_or_stale`: ảnh CAM0 cũ không còn dùng được. Phần lớn
thời gian còn lại nằm ở phân tích AI; server GET/POST trong log này lần lượt
0,249/0,289 s.

Bản sửa lấy **một ảnh CAM0 mới ngay khi đã có bằng chứng CAM2 hợp lệ** nếu
ảnh AFTER cũ hết hạn, bị tay che/cắt, chưa thấy món hoặc counts chưa khớp.
Chỉ một lần bổ sung cho mỗi event/CLEAR, dùng cùng worker CAM0 để tránh invoke
đồng thời interpreter. Kiểm tra lại toàn bộ chính sách nhanh và phần cứng;
đủ điều kiện thì tạo quyết định ngay, dừng phân tích CAM2 còn dư và gửi server.
Nếu món cũ bị che làm counts đổi, ảnh mới vẫn không khớp, cân lệch hoặc có
nhãn mâu thuẫn thì giữ buffer/GM65. Cân không tự quyết định nhãn sản phẩm.

Log kỹ thuật có `FAST ADD REFRESH | confirmed | CAM0 new AI 1` và `EARLY ADD`.
Log mặc định vẫn ngắn, tiếng Việt. Thời gian bổ sung được ghi ở
`cam0_fast_refresh`; số inference mới và cache vẫn nằm trong `ADD LATENCY`.

310 kiểm tra trên máy qua, gồm vòng lặp CAM2 đến muộn khi AFTER hết hạn:
lấy đúng một ảnh CAM0 mới, gửi đúng một ADD và bỏ CLEAR AI còn lại.
Các kiểm tra cũng chặn cân sai, thiếu tay, nhãn mâu thuẫn, thêm hai món, ToF
mới, camera reconnect, cân thay đổi và thay đổi phần cứng ngay trước POST.
Đây là mô phỏng, **chưa đo độ trễ của bản sửa này trên Pi**.

File chạy thay đổi trong lần sửa này: `pi/gm65_tof_dual_online_v2.py`.
Chép từ PowerShell tại thư mục release:

```powershell
scp .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Chạy trên Pi (dùng các module V2 hiện tại, gồm `fusion_console.py`):

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Thêm `--technical-log` khi cần gửi log đo `FAST ADD`, `FAST ADD REFRESH` và
`ADD LATENCY`. Bản mới không yêu cầu đổi model, calibration hay catalog SQL.

## Cập nhật tăng cơ hội FAST ADD — 07/10/2026

Log Pi đã có G7 `FAST ADD confirmed`: CLEAR→decision 1,253 s và
CLEAR→backend 2,039 s. Một số sự kiện khác thử ảnh bị cắt/thiếu tay trước,
đến khi burst thấy sản phẩm thì đã chạy worker nhiều frame. Bản sửa này:

- Chọn lại ứng viên CAM2 sau **mỗi** inference: hint vừa thấy món bị cắt/điểm
  yếu dẫn tới ảnh lân cận chưa infer. Không cố chạy hết ba mốc chọn lúc đầu.
- Ảnh đã infer nhưng không đủ điều kiện không chiếm slot thử mới. SQL chỉ
  ưu tiên ảnh quanh nhãn phù hợp cân; giữ nhãn khác và mọi điều kiện xác nhận.
- ENTER thử tối đa 3 ảnh, ngân sách mềm 1,25 s: lần đầu sau RAW ENTER ít nhất
  0,12 s; lần tiếp cách ít nhất 0,16 s nếu có hint sản phẩm, 0,35 s nếu chưa có.
  Dừng khi thấy frame hợp lệ. Không kéo dài passage hoặc đợi dùng hết ngân sách.
- `FAST ADD RETRY` ghi lý do chặn thử cache, chỉ ghi lại khi lý do đổi. Ví dụ:
  `after:hand_or_clipped_cart_item`, `not_a_clean_single_add`,
  `after_frame_not_cached_or_stale`, `different_item_at_gate`.

Regression qua vòng lặp giả lập: ba mốc ban đầu đều không hợp lệ, ảnh đầu thấy
món bị cắt; lịch mới tìm được ảnh kế bên và gửi một ADD đúng phiên, dùng
2 inference CAM0 + 2 CAM2, không chạy worker consensus. 294 kiểm tra qua;
đây là kiểm tra trên máy, **chưa có log Pi đo bản sửa chọn ảnh mới**.

FAST ADD vẫn không áp dụng nếu CAM0 không thấy món mới, món cũ bị che gây đổi
counts, không đủ bằng chứng tay CAM2, ảnh bị cắt hoặc có mâu thuẫn/cân lệch.
Các trường hợp này vẫn dùng buffer/GM65; không suy danh tính từ cân.

## Cập nhật giảm độ trễ ADD/REMOVE — 07/10/2026

Ngưỡng CAM0 0,90, CAM2 0,80, bộ lọc HX711, dung sai SQL, session và GM65 giữ nguyên.
Các thay đổi nằm trong `pi/gm65_tof_dual_online_v2.py`:

- Sau lần FAST ADD đầu, frame tốt tìm được trong ENTER hoặc buffer bổ sung được
  đánh giá lại với ảnh CAM0 đã infer. Lượt thử từ cache không gọi interpreter.
  Vẫn yêu cầu BEFORE đúng tồn kho, AFTER tăng đúng một SKU, ảnh sạch/đúng passage,
  cân ổn định khớp SQL và không có bằng chứng mâu thuẫn. AFTER mới nhất đã infer
  được dùng, kể cả ảnh miss; không chọn AFTER theo confidence.
- Nhường CAM2 để nhận kết quả CAM0 đã xong; ưu tiên khởi động worker CAM0 trước
  khi phân tích tiếp burst ADD. Hai interpreter độc lập; CAM0 vẫn có một worker.
- REMOVE có thể bắt đầu phân tích EXIT khi cân tạm cho hướng giảm. Số cân tạm
  chỉ lên lịch AI; quyết định vẫn chờ kết quả cân ổn định. Sau mỗi frame EXIT,
  kiểm tra lại điều kiện số hit hiện tại. Khi có ứng viên, chuyển sang ba điểm
  kiểm tra cuối EXIT đang dùng; mâu thuẫn ở tail vẫn chặn xác nhận.
- Buffer bổ sung ưu tiên lân cận ứng viên phù hợp cân SQL, nhưng giữ các nhãn khác,
  giữ nguyên confidence và vẫn chấp nhận nhiều ứng viên nếu dung sai chồng lấn.
- Khi đủ điều kiện FAST ADD hoặc REMOVE theo bộ quyết định hiện tại, tạo quyết
  định và dừng AI bổ sung. Phép thử quyết định REMOVE dùng bản sao trạng thái;
  kết quả chưa đủ bằng chứng không khóa GM65 trước khi fallback hoàn tất.
- Sau GET kiểm tra phiên, mọi quyết định fusion dùng cân đều kiểm tra lại ToF,
  lượt mới, camera/reconnect, cân ổn định và dung sai sản phẩm ngay trước POST.

### Đọc log mới

- `EARLY ADD` / `EARLY REMOVE`: đủ bằng chứng hiện tại, dừng phân tích bổ sung.
- `CLEAR->weight_stable`, `CLEAR->decision`, `CLEAR->backend`: tách thời gian
  chờ cân, tạo quyết định và xác nhận server.
- `AI0` / `AI2`: số inference mới; `AI0 cached` / `AI2 cached`: số lần dùng cache,
  không phải số ảnh khác nhau. Không cộng thời gian AI hai camera để tính wall time.
- `FUSION RECHECK`: phần cứng/cân thay đổi sau AI hoặc GET; chưa gửi quyết định.

Kiểm tra tại máy phát triển dùng camera, cân, model và HTTP giả lập. Trong ca
ADD frame tốt đến muộn, vòng lặp gửi đúng một quyết định sau `EARLY ADD` và không
chạy CLEAR AI còn lại. Ca REMOVE tổng hợp cần 4 inference thay vì 7 cho đoạn EXIT
đó, vẫn xét ba điểm tail. Đây là kiểm tra lịch xử lý, chưa phải đo latency trên Pi.

### Chép file và đo trên Pi

Dừng chương trình bằng `q` để giữ phiên; Ctrl+C hiện có chức năng reset giỏ theo
yêu cầu trước đó. Trong PowerShell tại thư mục release:

```powershell
scp .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Giữ giỏ vật lý đồng bộ phiên frontend. Thử ADD/REMOVE một món, món bị che, hai món
và GM65; so sánh log latency cùng điều kiện camera/model/giỏ. Thời gian người dùng
quét và đặt lại GM65 được tính trong latency giao dịch, không phải thời gian AI.

## 1. Luồng đã sửa

Chạy V2 với hai model hiện tại; ba ToF vẫn mở một cửa sổ giao dịch.
Trong ENTER, nếu HX711 có mốc BEFORE tốt và chạy AI song song:

- Worker xử lý **một ảnh CAM0 BEFORE đã đóng băng trước tay vào** để làm nóng cache.
- CAM2 thử tối đa **ba ảnh live cách nhau trong giao dịch**, ngân sách mềm 1,25 s,
  dừng khi có một ảnh đủ bằng chứng.
  Không chạy AI nền lúc ToF chưa mở giao dịch. Kết quả này chỉ là cache,
  không dùng thay cho cân ổn định hoặc tự cập nhật giỏ.
- Kết quả được dùng lại khi CLEAR; log `CAM2 PREFETCH` ghi nhãn hoặc lý do
  `no_product_at_threshold`, `multiple_products`, `clipped_product`, `hand_not_confirmed`.

Sau CLEAR và cân AFTER ổn định, thử xác nhận bằng:

1. **Một frame CAM2 trong passage:** chỉ một sản phẩm đủ confidence 0,80,
   gần tay và không bị cắt ở biên ảnh. Ưu tiên kết quả đã có trong cache;
   nếu cache có món bị cắt, thiếu tay hoặc điểm từ 0,60, ưu tiên ảnh chưa infer
   gần nó khoảng 0,16 s trước/sau (trong khoảng 0,08-0,35 s). Hint chỉ chọn ảnh,
   không đủ xác nhận. Nếu chưa có hint, ưu tiên buffer ENTER rồi giữa passage. Thử tối đa
   3 frame trong ngân sách mềm 1,25 s, chọn lại ảnh sau mỗi kết quả mới,
   và dừng khi một frame đủ bằng chứng.
2. **Một frame CAM0 BEFORE:** từ buffer đã chốt trước RAW ENTER.
3. **Một frame CAM0 AFTER:** ảnh mới sau CLEAR, không thấy tay, sản phẩm
   đủ confidence 0,90 và không bị cắt biên.

Hai ảnh CAM0 phải thay đổi đúng `+1` của SKU CAM2 thấy. Số lượng SKU đó trước
phải bằng giỏ backend đã khóa và sau bằng số lượng đã khóa cộng một. Những loại
khác phải không đổi giữa hai ảnh và không vượt số lượng đã khóa.

Cân phải có hướng ADD từ +10 g, ổn định theo bộ lọc HX711 hiện tại, và
`abs(delta_g - expected_weight_g) <= weight_tolerance_g` từ SQL.
Thiếu thông số SQL thì không dùng đường nhanh, kể cả khi bật tùy chọn legacy.
Cân không tự chọn SKU.

CAM0 BEFORE/AFTER chạy trên một worker **song song với phần tìm CAM2**.
Đủ điều kiện: tạo `Decision(fusion)` ngay và gửi qua đường submit chung.
Khi frame CAM2 đầu đủ, cần 3 lượt AI mới; nếu phải tìm thêm thì tối đa 5 lượt
(2 CAM0 + tối đa 3 CAM2 mặc định). Giới hạn thời gian kiểm giữa các invoke,
một invoke đang chạy có thể vượt ngân sách. Có thể chỉnh `--fast-gate-frames`
và `--fast-gate-seconds`. CAM2 live có thể có thêm lượt AI trước phần này.
Không dùng một ảnh AFTER để tự coi vật cũ là một món vừa thêm.

## 2. Kiểm tra trước khi gửi

- Frame có timestamp đúng passage, AFTER mới trong 2 s, BEFORE trước RAW ENTER.
- Vì ToF ở trên CAM2, ADD nhận ảnh trong buffer từ RAW ENTER -0,35 s đến
  confirmed CLEAR +0,45 s, luôn sau ảnh CAM0 BEFORE. Không dùng cửa sổ này cho REMOVE.
- Có một passage; đưa tay vào lại thì chuyển về kiểm buffer.
- Không có bằng chứng SKU khác hoặc mơ hồ đã biết.
- Sau AI: lấy lại cân ổn định, kiểm camera và drain các ToF edge mới.
- Sau GET session frontend: kiểm lại ToF/camera/cân và dung sai SKU trước POST.
- Phiên đổi thì hủy quyết định chưa gửi; retry đã lưu pending giữ event/session cũ.
- Giỏ chỉ cập nhật khi backend trả `accepted`.

Không đủ điều kiện thì giữ event và chạy luồng nhiều frame/buffer hiện có.
Lượt thử nhanh có inference mới chạy một lần cho mỗi CLEAR. Khi có bằng chứng mới,
có thể thử lại từ cache mà không gọi model. Cache CAM0 khóa theo sequence + timestamp,
không dùng kết quả ảnh cũ sau camera restart. Cache giúp fallback tránh infer lại
cùng frame. Khi fallback, AFTER được chọn trong cửa sổ tối đa 2 s để giữ ảnh
đã infer từ nhánh nhanh, luôn kèm ảnh mới nhất và đủ ba ảnh riêng biệt cách nhau
ít nhất 0,12 s. Không chọn theo confidence và không bỏ ảnh đã miss để ép đồng thuận.
Không có cache phù hợp thì dùng cửa sổ gần nhất 0,8 s như trước. BEFORE vẫn chọn
ba ảnh theo cách cũ; cache chỉ giúp không infer lại ảnh BEFORE cuối đã xử lý.

CAM0 worker vẫn chạy song song CAM2. Khi worker xong, vòng main nhận kết quả
trước khi tiếp tục burst; burst đã chạy một phần tiếp tục từ cache, không cộng
trùng bằng chứng theo timestamp/nhãn. Nhánh CLEAR vì vậy có thể dùng kiểm tra
ba ảnh khi CAM0 đã xác nhận tăng một món, thay vì kiểm sáu ảnh do kết quả đến muộn.
Những ảnh mới vẫn phải infer, nên một lần thử nhanh thất bại vẫn có thể tăng thời
gian so với tắt đường nhanh. Chưa có đo tốc độ bản này trên Pi.

REMOVE, kiểm GM65 và yêu cầu ADD đặt lại/REMOVE giữ ngoài vẫn theo luồng hiện tại.
Mỗi quyết định nhanh là một đơn vị; hai món cùng lúc dùng nhánh kiểm nhiều bằng chứng.

## 3. Code cần đọc

- `pi/gm65_tof_dual_online_v2.py`: `attempt_fast_add()`,
  `sample_single_cart_view()`, `select_fast_gate_packets()`, `sample_fast_cart_views()`,
  `single_gate_observation()`, cache `BasketObserver.detect_packet()` và block
  `FAST ADD` trong `main()` trước `cart_executor.submit()`.
- `pi/fusion_core.py`: `FusionCoordinator.fast_add_observation()` kiểm điều kiện
  thuần logic; không đọc phần cứng hoặc gọi HTTP.
- `pi/fusion_weight.py`: `WeightTracker.after()` và `product_weight_check()`
  vẫn là bộ lọc cân và kiểm SQL đang dùng.
- `tests/test_fast_add.py`: mô phỏng điều kiện lỗi và vòng `main()` thực tế.
- `pi/fusion_backend.py`: `JsonHTTPTransport` giữ kết nối HTTP/TLS riêng từng thread.
  GET lỗi kết nối thử lại một lần; POST không tự gửi lại, để journal retry cùng event.
  Vẫn dùng urllib nếu cấu hình proxy yêu cầu nó. HTTPS vẫn kiểm chứng chỉ mặc định.

Xem [lưu đồ từng file](LUU_DO_FIRMWARE_V2.md) và [đồng bộ cân SQL](DONG_BO_CAN_SQL_V2.md).

## 4. Gửi sang Pi

Dừng chương trình trên Pi bằng Ctrl+C. Nếu Pi đã nhận đủ module V2 sau lần dọn,
chạy **PowerShell trên Windows**, từ thư mục gốc này:

```powershell
cd E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2
scp .\pi\*.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Lệnh này cập nhật cả bộ module Python, gồm phần SQL của lần trước. Không ghi đè
model, hiệu chuẩn hoặc database pending. `gate_v5_candidate.tflite` đang có trên Pi
phải được giữ lại; file đó chưa có ở Windows hiện tại.

Trên Pi:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Đầu log có `FAST ADD CONFIG | CAM0 parallel=True`, `HTTP | keepalive=on`,
`SQL WEIGHT ... strict=True`. Để giảm tải vẽ preview khi đo tốc độ, bỏ `--show-ai`.
Một lần xác nhận nhanh có `FAST ADD | confirmed`; xem tiếp `ADD LATENCY` và
`CLEAR->backend` để đo thời gian từ rút tay đến backend xác nhận.
`FAST ADD | <reason>` là chuyển về buffer, không phải tự thêm món lỗi.
`ADD PREFETCH | on` báo đã bật xử lý sớm; `cam0_before_prefetched` cho biết mốc
hoàn tất ảnh BEFORE so với CLEAR. `FAST ADD GATE` phân biệt ảnh bị cắt, thiếu tay,
không đủ ngưỡng hoặc nhiều món. Nếu vẫn bị từ chối liên tục, dùng các dòng này
để sửa góc camera/dữ liệu thay vì tự hạ điều kiện xác nhận.
`FAST ADD RECHECK | <reason>` là quyết định nhanh bị hủy trước POST vì trạng thái mới.
`backend_preflight_seconds` và `backend_post_seconds` tách thời gian chờ mạng.

Nếu có `before_does_not_match_locked_stock`: vật đang trong giỏ và số lượng backend
chưa đồng bộ. Log bạn gửi có Premier/G7 được CAM0 thấy nhưng chưa có trong giỏ
backend; đường nhanh sẽ từ chối. Cần xử lý các món chưa ghi nhận trước khi đánh giá
tốc độ với giỏ đồng bộ, không bỏ kiểm tra inventory để lấy số giây thấp hơn.

So sánh cùng model, mạng và thao tác bằng:

```bash
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --no-fast-add
```

Để chỉ tắt xử lý sớm BEFORE/CAM2 mà giữ nhánh nhanh, thêm `--no-add-prefetch`.
So sánh thời gian từ CLEAR và cả ENTER để tránh chỉ dời thời gian chờ sang giai
đoạn khách còn đang cầm món. Xử lý sớm cũng chạy khi chưa biết hướng cân;
vì vậy có thể tốn thêm một lượt CAM0 và tối đa hai lượt CAM2 ở giao dịch REMOVE.
Ảnh CAM2 được dùng lại cho clip REMOVE; luật xác nhận REMOVE giữ nguyên.

Không có số giây frontend được bảo đảm từ kiểm thử Windows. Thời gian còn phụ thuộc
invoke thực tế, cân ổn định, HTTP và cơ chế frontend nhận giỏ. Thử Poca từng món,
có Poca cũ trong giỏ, tay nhanh/chậm, che nhãn, hai món và cân lệch. Đối chiếu
vật lý với giỏ sau `accepted`, không chỉ nhìn khung detection.

## 5. Kiểm thử đã chạy

246 kiểm thử phần mềm qua. Mô phỏng `main()` kiểm rằng:
ADD hợp lệ gọi 2 lần CAM0 + 1 CAM2 và không gọi worker 3+3;
frame CAM2 đầu bị miss và frame sau đúng vẫn xác nhận nhanh bằng 2 CAM0 + 2 CAM2;
đưa tay vào lại, camera không có ảnh mới hoặc cân lệch SQL trong lúc AI/GET session thì không POST;
`--no-fast-add` chạy worker nhiều frame cũ. Chưa copy hoặc đo trên Pi trong lần sửa này.

Kiểm thêm: prefetch ENTER được dùng lại với tổng 2 CAM0 + 1 CAM2, không thêm
lượt AI vào ca nhanh hợp lệ; nhánh nhanh miss vẫn quay về đồng thuận ba ảnh;
ảnh AFTER cache bị miss vẫn gây bất đồng; cache quá cũ/camera reset bị loại;
AFTER luôn có ảnh mới nhất và không dùng một ảnh để tạo ba phiếu.
Các test chọn ảnh mới kiểm thêm: ưu tiên lân cận box bị cắt, hint 0,71 không
thành bằng chứng xác nhận, và hint của passage cũ không kéo ảnh ra ngoài window.

Transport mới đã đọc thành công backend đang triển khai từ Windows: `/health`
lần đầu 1,226 s; session GET tiếp theo 0,249 s; catalog GET 0,307 s. Không gửi
giao dịch thử lên server, không coi các số GET này là thời gian ADD lên frontend.

## 6. Log CAM2 không có detection nào đạt 0,40

Log mới có nhiều passage mà cả ENTER, CLEAR và BUFFER đều không thấy sản phẩm
hay tay. Nhánh nhanh vì vậy luôn thất bại; một ca phở chạy 19 lượt CAM2, mất
7,446 s AI2 và 9,528 s từ CLEAR đến backend. Không thể kết luận chỉ thiếu ảnh
buffer hoặc confidence quá cao khi cả ngưỡng hiển thị 0,40 cũng không có detection.
Các số cân SQL đã tải đủ 10/10 và các giao dịch accepted cho thấy kết nối backend
đang hoạt động trong log đó. Log này chưa chạy bản có `ADD PREFETCH`.

Đã thêm công cụ **chỉ chẩn đoán**, không gửi backend: `tools/diagnose_gate_model.py`.
Nó mở camera MJPG 640x480, lưu 6 ảnh, in shape/dtype/quantization của model và
điểm class thô cho output YOLO11 dạng 4 tọa độ + 11 class. Format khác sẽ được
báo để kiểm export/nhãn, không tự đoán thứ tự class. Điểm thô trước NMS không
được dùng để sửa giỏ. Bạn đã chạy công cụ trên Pi: input NCHW 1x3x416x416,
output 1x15x3549, invoke 0,156-0,191 s, nhưng sáu ảnh có điểm tay chỉ khoảng
0,0016 và có timeout camera. Chưa có ảnh đầu vào để xác định nguyên nhân ca đó.
Firmware hiện tại đã hỗ trợ NCHW và output này; không tự đổi layout hoặc hạ ngưỡng.

Dừng V2; chạy trên Windows:

```powershell
cd E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2
scp .\pi\*.py .\tools\diagnose_gate_model.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Trên Pi, giữ tay cầm sản phẩm trong góc CAM2 trong lúc lấy ảnh:

```bash
cd ~/release_tof_dual_v2/pi
source ~/smartcart-litert/.venv/bin/activate
python -u diagnose_gate_model.py --model models/gate_v5_candidate.tflite
```

Gửi lại `INPUT`, `OUTPUT`, `CLASS MAX` và một ảnh `data/gate_diagnostic/gate_01.jpg`
có sản phẩm. Nếu ảnh không có món/tay thì cần sửa góc hoặc vị trí lấy ảnh; nếu
output có điểm cao nhưng firmware không có detection thì cần đối chiếu decoder;
nếu output không đúng 15 channel thì cần đối chiếu export và danh sách nhãn.
Các kết luận này cần dữ liệu chẩn đoán, chưa được xác minh cho model trên Pi.

Khi tạo session frontend trống để thử, phải dọn giỏ vật lý trước lúc khởi động
giao dịch. Trong log có lần giỏ SQL empty nhưng cân giảm 409,2 g do lấy các món
cũ ra; đó là giỏ vật lý và session không cùng trạng thái, không phải ADD/REMOVE
một sản phẩm hợp lệ trong phiên mới.

## 7. Kết quả log firmware có ADD PREFETCH

Log tiếp theo đã thấy Poca 0,84, phở 0,92, G7 0,97 và Puri đủ điều kiện nhanh.
Vì vậy không thể coi model CAM2 luôn trả điểm thấp chỉ từ sáu ảnh chẩn đoán trước.

| Sản phẩm | CLEAR tới backend xác nhận | AI0 / AI2 |
|---|---:|---:|
| Puri, FAST ADD confirmed | 2,118 s | 2 / 1 |
| Poca, nhánh nhiều frame | 7,812 s | 6 / 14 |
| Premier, nhánh nhiều frame và adaptive | 8,749 s | 6 / 18 |
| Phở, nhánh nhiều frame | 7,840 s | 6 / 14 |
| G7, nhánh nhiều frame | 5,853 s | 6 / 12 |
| Sữa đặc, nhánh nhiều frame | 7,349 s | 6 / 13 |

Puri có CLEAR tới decision 1,432 s; backend nhận ở 2,118 s. Đây là một ca hợp lệ,
không phải cam kết mọi món hoặc thời gian render frontend. Từ ENTER tới backend
của ca đó là khoảng 4,288 s, gồm thời gian khách còn thao tác.

CAM0 BEFORE đầu log báo trống nhưng backend giữ Premier, phở, Poca và sữa đặc
từ trước. Đường nhanh giữ luật BEFORE của SKU phải bằng số lượng backend, AFTER
bằng số lượng đó cộng một; nhiều SKU cũ vì vậy không thể dùng đường nhanh trong
ca này. Nếu món cũ vẫn nằm trong giỏ nhưng camera che khuất, dùng nhánh buffer;
nếu đã dọn giỏ để thử mới, bắt đầu session mới trên FRONTEND trước khi chạy.
Không tạo phiên riêng tự động trên Pi hoặc bỏ kiểm tra stock để lấy latency thấp.

Bản chọn frame lân cận mới chưa có trong log bảng trên. Sau khi cập nhật, đối
chiếu FAST ADD reason, AI0/AI2 và CLEAR->backend trên giỏ/phiên cùng trạng thái.

## 8. Log ngày 08/10 và lịch AI mới

Log người dùng cung cấp cho thấy đường LIVE ADD đã hoạt động:

| Giao dịch | CLEAR → cân ổn định | CLEAR → quyết định | CLEAR → backend |
|---|---:|---:|---:|
| Muối `f70a5e45` | 1,062 s | 1,574 s | 2,396 s |
| Vinamilk `24ea0377` | 0,876 s | 2,448 s | 3,042 s |
| Phở `a1c78c1f` | 1,787 s | 9,704 s | 10,423 s |
| Puri `19551dbb` | 1,290 s | 10,464 s | 11,450 s |

Phở/Puri chuyển nhánh vì `clipped_cart_item`; có ca BEFORE đã có món cũ sát
mép và AFTER mất món cũ do che khuất. Đường nhanh giữ kiểm tra tăng đúng một
món và số lượng backend, nên confidence cao và cân đúng chưa đủ để bỏ qua
xung đột ảnh. Các ca GM65 còn bao gồm thời gian khách lấy hàng ra quét/đặt lại.

Bản sửa này cho CAM0 chuẩn bị AFTER khi cân bắt đầu tăng trong lúc chờ plateau.
Hướng tăng tạm thời không xác nhận giao dịch. Kết quả chỉ dùng trong cùng event,
CLEAR, camera và thời hạn 2 giây. Nếu ảnh lúc đó còn tay hoặc không thấy món,
luồng vẫn thử ảnh mới theo giới hạn hiện tại.

Cache đường nhanh được xét khi worker nhiều ảnh còn đang chạy. Đủ bằng chứng
thì gửi ngay và chặn các lượt invoke còn dư. Nếu có thay đổi ToF, camera, cân
hoặc phiên trước POST thì kiểm tra phần cứng hiện tại vẫn từ chối/đợi lại.
Mỗi interpreter vẫn chỉ chạy trên một luồng; đang invoke thì không bị cắt ngang.

Log ngắn bổ sung tên món sát mép ảnh để chỉnh góc CAM0 sao cho món mới nằm
trọn khung. Log kỹ thuật có `cam0_prepare_started`, `cam0_prepare_done`,
`CLEAR->weight_stable`, `CLEAR->decision`, `CLEAR->backend`, số invoke/cache.
Thông số SQL chỉ dùng ưu tiên/xác minh nhãn đã được AI nhận diện.

Các mốc bảng trên là log Pi của bản trước. Kiểm thử máy của bản này xác minh
điều phối và điều kiện xác nhận; chưa phải phép đo tốc độ thực tế trên Pi.

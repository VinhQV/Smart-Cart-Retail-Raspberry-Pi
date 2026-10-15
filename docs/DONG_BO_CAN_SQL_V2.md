# Đồng bộ cân chuẩn SQL với firmware V2

Cập nhật 07/10/2026. Đã sửa code local; chưa tự copy lên Pi hoặc triển khai backend server.

## 1. Điều kiện dùng

Mỗi sản phẩm active được Pi ánh xạ cần có:

- `barcode`: chuỗi mã vạch đúng như GM65 đọc và `pi/ai_10products_mapping.json`.
- `name`, `vision_class`: tên hiển thị và nhãn backend.
- `expected_weight_g`: số gram đo cả sản phẩm và bao bì, >0.
- `weight_tolerance_g`: sai số gram cho phép, >=0.

Lấy thông số qua `GET /api/v1/products`; sửa qua `PUT /api/v1/products/{barcode}`
hoặc màn hình quản trị sản phẩm của backend. Khi PUT, giữ đầy đủ trường hiện có
(sku/name/vision_class/giá/active) để tránh ghi đè thành giá trị mặc định.
500 ml hay khối lượng tịnh in trên bao bì không tự bằng khối lượng cả món đặt lên cân.

Không cần điền cân từng món vào `hx711_calibration.json`; file đó là hiệu chuẩn HX711.

## 2. Pi kiểm gì?

ADD hiện thử [đường nhanh hai camera](FAST_ADD_V2.md) trước bộ nhiều frame.
Cân SKU vẫn kiểm cùng công thức SQL dưới đây; không giảm ngưỡng confidence.

1. Chốt plateau BEFORE trước RAW ENTER; sau CLEAR lấy AFTER ổn định.
2. Delta từ +10 g là hướng ADD, từ -10 g là REMOVE.
3. Giữ các điều kiện AI, buffer, gần tay, inventory và không mơ hồ hiện tại.
4. Khi có đúng một SKU, kiểm `abs(abs(delta_g) - expected_weight_g) <= weight_tolerance_g`.
5. Nếu khớp, gửi backend xác minh lại. Giỏ chỉ đổi sau `accepted`.
6. Nếu lệch/thiếu/sai cấu hình, giữ khóa GM65. Cân không chọn SKU khác thay AI.
7. Sau quét: ADD nhấc ra-quét-đặt lại; REMOVE giữ ngoài; cân mới phải về mốc khóa ±10 g,
   đủ hướng, ToF CLEAR, và khối lượng khớp SKU đã quét. Sai thì vẫn giữ khóa, cho quét lại.
8. Kiểm phiên frontend trước POST; pending giữ nguyên event/session để retry.

Ví dụ minh họa một SKU cấu hình 100 g ±10 g: ADD +95 g và REMOVE -105 g hợp lệ;
+65 g hoặc +200 g không được cập nhật một đơn vị SKU đó. Không tự tách +200 g thành hai món.
Mặc định mỗi Decision vẫn một đơn vị; cần thao tác từng món khi fallback.

`--allow-missing-product-weight` là lựa chọn tương thích catalog cũ: chỉ cho qua khi
CẢ HAI trường cân chưa khai báo. Một trường thiếu, số âm/NaN/Infinity hoặc cân đã
khai báo nhưng lệch vẫn bị chặn. Chế độ mặc định của runner không bật tùy chọn này.

## 3. Catalog thay đổi khi đang chạy

Pi GET catalog lúc khởi động, đổi session và tải lại nền mỗi 30 s.
Chỉ áp dụng catalog mới khi rảnh hoặc đang chờ GM65/đặt lại; không đổi giữa lúc AI
đang thu bằng chứng và không thay payload đã lưu pending. Có thể chỉnh khoảng bằng
`--catalog-refresh-seconds 10` (tối thiểu 1 s). SQL sửa xong, chờ `CATALOG UPDATED`,
rồi quét lại mã nếu giao dịch đang khóa vì cân chuẩn thiếu/sai.

Đổi mapping barcode ↔ model class trên Pi vẫn cần cập nhật JSON và khởi động lại.
Nếu GET catalog lỗi, giữ bản gần nhất, ghi `CATALOG UNAVAILABLE`; backend vẫn dùng SQL
hiện hành lúc POST nên có thể từ chối nếu Pi đang giữ thông số cũ.

## 4. Payload bàn giao backend

Ví dụ minh họa giao dịch AI (session/event lấy từ lần chạy thật, số cân không là chuẩn của Puri):

```json
{
  "client_event_id": "physical-event-uuid",
  "session_id": "frontend-active-session-uuid",
  "action": "add",
  "barcode": "8936040077271",
  "verification_mode": "fusion",
  "ai_class": "giay uot",
  "ai_confidence": 0.95,
  "delta_weight_g": 95.0,
  "weight_source": "hx711",
  "created_at_ms": 1791206959269
}
```

`ai_class` thực tế lấy `vision_class` của backend, không ép tên nhãn model nếu hai bên khác nhau.
Với GM65, mode là `barcode_only`, gửi delta/weight_source và bỏ ai_class/ai_confidence;
không tạo confidence AI giả để vượt kiểm tra.

Backend cần:

- `fusion`: kiểm nhãn/confidence, hướng delta và dung sai SQL.
- `barcode_only` + HX711 delta: kiểm barcode/inventory/session, hướng và dung sai SQL;
  không bỏ qua cân chỉ vì barcode đúng. Đã sửa quy tắc này trong `backend/database.py` local.
- Giữ idempotency `client_event_id` và trả `client_event_id`, `decision`, `reasons`, `cart`.
- Giữ đúng session frontend; không tạo phiên mới khi polling/reload.

Backend của bên frontend cần áp dụng quy tắc tương đương trước khi chạy bản Pi mới.
Không cần đổi database SQL thành SQLite. Firmware không tự sửa cân chuẩn SQL.

API `/api/iot/set-weight-anomaly` đã được tích hợp theo hợp đồng backend cung cấp;
frontend đọc `/api/cart/status`. Xem [GM65 và reset Ctrl+C](GM65_FRONTEND_ANOMALY.md).
`/product` chưa cần cho luồng catalog V2 này.
Chưa thêm endpoint cân live; nó không cần cho xác minh giao dịch hiện tại.

### Khi cân chuẩn SQL tự thay đổi

- Firmware V2 chỉ GET catalog. Cart decision chỉ gửi `delta_weight_g`, không gửi
  `expected_weight_g` / `weight_tolerance_g` để cập nhật sản phẩm.
- BackendClient đã chặn request ghi `/api/v1/products` và chặn cân chuẩn trong
  body cart decision. Chặn này không kiểm soát được code/triggers phía server,
  hay script admin khác ngoài firmware.
- Khi đọc được cân chuẩn khác cache, Pi log `SQL CATALOG CHANGE` với barcode,
  cân/dung sai cũ → mới, `server_updated_at_ms`, `read_at_ms`, `source=GET products`.
  Log chứng minh thông số đến từ response server, không xác định ai ghi SQL.
- Xác minh cùng barcode; catalog đang có sản phẩm trùng tên với barcode khác.
  Ví dụ mapping phở V2 là `8935311110464`, không phải `8934561010022`.
- Backend cần audit các lần UPDATE hai cột cân: barcode, giá trị trước/sau,
  thời điểm, caller/endpoint/job. GET products, cart decisions, đổi session và
  anomaly không được tự học cân chuẩn từ delta hay seed lại giá trị mặc định.
- Script `E:/SmartRetailCart_RaspberryPi/tools/seed_online_catalog.ps1` ngoài release
  có PUT catalog từ snapshot GET trước đó. Chưa có bằng chứng script này chạy
  cùng Pi; nếu admin sửa trong lúc seed đang giữ snapshot, PUT có thể ghi lại số cũ.
- Backend local đã kiểm thử giữ nguyên cân chuẩn qua ADD/REMOVE/GM65 accepted
  và rejected. Server live có thể chạy code khác hoặc có frontend/job cùng ghi DB.
  Cần mã backend đang triển khai hoặc audit server để xác định đường ghi thực tế.

## 5. File đã sửa và triển khai

- `pi/fusion_backend.py`: giữ hai trường cân SQL, fetch catalog nền, payload fusion đủ AI.
- `pi/fusion_weight.py`: `product_weight_check()` kiểm dữ liệu, dấu và biên dung sai.
- `pi/fusion_core.py`: kiểm cân SKU trước Decision AI và sau đặt lại GM65; mismatch giữ khóa.
- `pi/gm65_tof_dual_online_v2.py`: mặc định strict, refresh nền, log và kiểm lại trước POST.
- `backend/database.py`: xác minh cân GM65 có HX711 tại server local.

Nếu Pi đã nhận toàn bộ module sau lần dọn V2, từ PowerShell ở gốc workspace có thể copy:

```powershell
scp .\pi\fusion_backend.py .\pi\fusion_weight.py .\pi\fusion_core.py .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

IP trên là IP bạn đã cung cấp; thay nếu Pi đã đổi IP. Dừng firmware trước khi copy.
Không ghi đè hiệu chuẩn/model/database pending. Cập nhật backend local trên máy/server
đang phục vụ API hoặc chuyển patch `backend/database.py` cho bên backend triển khai.

Chạy lại trên Pi như hiện tại:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Đầu log phải có `SQL WEIGHT | N/N products configured | strict=True`.
Nếu có `SQL WEIGHT CONFIG REQUIRED`, sửa sản phẩm đó trên backend trước khi test.
`SQL WEIGHT REJECT` ghi barcode, delta, expected, tolerance và lý do bị giữ.

## 6. Kiểm tra

207 test phần mềm qua. Các ca mới: ADD/REMOVE tại biên dung sai, cân lệch/2 món,
SQL thiếu/sai/NaN/Infinity, barcode sai khối lượng vẫn khóa, sửa catalog trong main,
payload fusion đủ AI, server kiểm lại AI và GM65. Mô phỏng không chứng minh timing
GPIO hoặc chất lượng model trên Pi. Thử từng SKU nhanh/chậm, hai món, tì tay,
quét sai và đổi session; đối chiếu số lượng vật lý với giỏ backend sau mỗi ca.

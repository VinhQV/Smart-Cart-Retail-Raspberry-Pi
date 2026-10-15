# Cân chuẩn 10 sản phẩm V2

Cập nhật theo ảnh người dùng cung cấp ngày 07/10/2026. Đơn vị **gram**, một đơn vị
sản phẩm nguyên bao bì. Đã cập nhật server và GET đọc lại xác nhận 10/10 đúng.
8 SKU được đổi cân chuẩn; khăn khô và phở đã đúng nên không PUT lại.

| Sản phẩm | Barcode V2 | expected_weight_g |
|---|---|---:|
| Khăn ướt Puri | 8936040077271 | 97.7 |
| Khăn giấy khô Premier | 8938558334556 | 72.6 |
| Sữa TH Socola | 8935217400454 | 201.5 |
| Sữa đặc Ông Thọ | 8934673200325 | 176.8 |
| Bim bim Poca | 8936079120382 | 39.1 |
| Phở gói Vifon | 8935311110464 | 79.8 |
| Sữa Vinamilk | 8934673573344 | 197.7 |
| Muối iốt Sosal | 8936120311028 | 523.1 |
| Coca-Cola | 8935049501503 | 349.0 |
| Cà phê G7 | 8935024120187 | 62.5 |

Giữ nguyên `weight_tolerance_g` hiện có trên server. Giá, tên, SKU, nhãn AI,
active, stock, hình ảnh và category đã được đối chiếu giữ nguyên sau cập nhật.
Tên vision_class có 30g/32g/180ml là nhãn AI; không được dùng để suy ra cân chuẩn.

## Pi dùng số mới

Firmware lấy cân chuẩn từ SQL lúc khởi động và refresh nền mặc định mỗi 30 giây
khi rảnh/chờ GM65. Chờ `CATALOG UPDATED` / `SQL CATALOG CHANGE`; nếu đang khóa
do cân chuẩn cũ, quét lại đúng mã và xác nhận đặt lại ADD/giữ ngoài REMOVE.
Không cần thay model hoặc hiệu chuẩn HX711 để đổi cân chuẩn SKU.

Không tự ghi lại các số này vào server mỗi khi firmware khởi động. File
`tools/measured_product_weights.json` là hồ sơ đo để quản trị, không phải cấu hình
runtime và không được dùng để che một thay đổi SQL ngoài ý muốn.

## Công cụ quản trị

Chạy từ gốc release trên Windows hoặc máy có cả thư mục tools/ và pi/:

```bash
python -B tools/apply_measured_product_weights.py \
  --backend-url "https://reflex-swipe-placidly.ngrok-free.dev"
```

Mặc định chỉ xem kế hoạch. Khi chủ động muốn áp dụng lại hồ sơ đo, thêm `--apply`.
Công cụ xác minh barcode theo mapping V2, sao lưu catalog trước ghi, giữ dung sai
và thông tin bắt buộc của PUT, bỏ qua số đã đúng, rồi GET đối chiếu mọi SKU.
POST cart/session không được gọi. Không retry PUT ngầm khi mất ACK; nếu lỗi,
GET kiểm tra dữ liệu thực tế trước khi tiếp tục. Các PUT không phải một giao dịch
SQL toàn bộ 10 món nên nếu giữa chừng lỗi có thể đã cập nhật một phần.

Bản sao lưu trước lần cập nhật này:

`backups/product_weights_before_20261006T194807185418Z.json`.

Tên file dùng UTC; thời điểm tương ứng ngày 07/10/2026 tại Việt Nam.

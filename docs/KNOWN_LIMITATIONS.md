# Giới hạn V2

- Mỗi Decision cập nhật một đơn vị; +2/cùng lúc nhiều SKU chưa được tự tách thành nhiều giao dịch.
- Cân xác định hướng tổng tải, không xác định SKU. Rung, tì tay, clock GPIO hoặc đổi tải liên tục có thể làm thiếu plateau.
- Cân chuẩn SQL phải là khối lượng cả bao bì đo thực tế. Hai SKU cùng khối lượng vẫn cần AI/GM65 phân biệt; dung sai quá rộng giảm tác dụng kiểm tra. Sai/thiếu thông số cân giữ giao dịch, cần sửa catalog rồi quét lại.
- Server đang deploy cần kiểm cả `fusion` và `barcode_only` có HX711. Bản sửa backend local chưa tự triển khai lên server.
- Che khuất, nhòe, lóa, bao bì/góc camera khác dataset có thể làm AI nhầm.
- Một ToF nhìn vật cố định dưới 500 mm có thể giữ gate mãi; 8190/8191 không là khoảng cách hợp lệ.
- GM65 giữ khóa vô thời hạn đến khi mã, cân/vị trí, ToF CLEAR và kết quả backend đều đủ điều kiện.
- Pending được retry đúng event/session; chưa hỗ trợ tiếp tục mua offline khi backend chưa rõ kết quả.
- GET session rồi POST chưa nguyên tử; cần quy tắc phiên nhất quán trên backend/frontend thực tế.
- Frontend không trong workspace; CLEAR→backend chưa tính độ trễ render. Các đề xuất SSE/status cần triển khai API tương ứng.
- Python/Linux không bảo đảm timing GPIO cứng. Ngưỡng 10 g không có nghĩa mọi thao tác đều không thể miss.

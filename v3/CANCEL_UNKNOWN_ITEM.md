# C: nhân viên hủy lượt sản phẩm không có mã

1. Lấy món chưa được xác nhận ra khỏi giỏ, giữ nguyên các món đã ghi nhận.
2. Bỏ tay khỏi vùng ToF, chờ CLEAR và cân ổn định.
3. Nhấn C. Pi kiểm tra tải trở về mốc giỏ đã xác nhận (dung sai hiện tại 10 g).
4. Hủy bằng chứng/scan cũ; không tare, không POST thêm/xóa, không phát còi thành công.
5. Chờ Backend xác nhận mở cảnh báo và kiểm tra phiên trước khi nhận lượt tiếp theo.

C không nhận sản phẩm ngoài danh mục vào giỏ. Khi còn hàng chưa xác nhận,
ToF chưa CLEAR, cân chưa ổn định hoặc cảm biến lỗi, log nêu lý do chưa hủy.
Không hủy giao dịch đã gửi mà chưa có ACK; tiếp tục giải quyết cùng mã giao dịch.
Việc khớp cân có dung sai, không chứng minh danh tính hàng hóa hoặc phát hiện mọi
tráo đổi cùng khối lượng. Nhân viên vẫn phải đối soát thực tế.

Thay đổi được kiểm tra bằng mô phỏng cảm biến và SQLite; chưa thử phần cứng Pi.

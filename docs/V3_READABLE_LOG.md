# Log dễ đọc cho bản V3 Final gốc 3 ToF

`tools/v3_readable_log.py` chạy nguyên `v3/run_v3_final.sh`, thu stdout/stderr
để hiển thị dễ đọc và lưu bản đầy đủ tại `pi/data/v3_logs/`. Không sửa model,
GPIO, ngưỡng, cân, GM65, backend, quyết định giao dịch hoặc file hiệu chuẩn.
Đây là lớp hiển thị tùy chọn. Chạy script V3 trực tiếp vẫn in log kỹ thuật.

## Chạy trên Pi

Dừng tiến trình V3 cũ trước khi chạy:

```bash
cd ~/release_tof_dual_v2
bash v3/setup_hx711_dma.sh && \
python3 tools/v3_readable_log.py "https://URL-BACKEND-HIEN-TAI" --show-ai
```

Q/C/S được V3 gốc đọc từ terminal. Ctrl+C vẫn giữ hành vi reset phiên của
V3 gốc; bộ hiển thị đợi và ghi lại kết quả reset. Tên file log đầy đủ xuất
hiện ngay khi bắt đầu. Cần kiểm tra thực tế trên terminal Pi sau khi chép file.

## Đọc kết quả

- `LƯỢT #... | đang xét ADD/REMOVE`: cân xác định hướng, chưa ghi backend.
- `ADD OK` / `REMOVE OK`: chỉ xuất hiện từ dòng `V3 FINAL ACK` gốc.
- `GM65 | CHỜ GM65`: V3 yêu cầu quét barcode và xác nhận vị trí/cân.
- `KHÓA GIAO DỊCH`: giữ nguyên lý do gốc, cần đối chiếu giỏ rồi nhấn C.
- `FRONTEND | đã nhận cảnh báo khóa`: ACK của popup cảnh báo, không phải
  đã quét GM65 hay đã cộng/trừ sản phẩm.
- `TỔNG BACKEND ĐÃ XÁC NHẬN`: đếm ACK, không dùng số local candidates.
- `RESET OK`: kết thúc phiên cũ và tạo phiên mới rỗng.

Lỗi driver, traceback và dòng chưa biết vẫn được hiện; log kỹ thuật đều
được lưu. Bộ hiển thị không sửa lỗi manual/preflight của bản gốc và không
đoán chính xác nguyên nhân từ thông báo gộp cân/camera.

Khi chạy online, đối chiếu dòng `V3 BUILD` với tệp `VERSION` của bản đang dùng.

Đọc gọn một log có sẵn, không khởi chạy phần cứng:

```bash
python3 tools/v3_readable_log.py --read-log pi/data/v3_logs/TEN_FILE.log
```

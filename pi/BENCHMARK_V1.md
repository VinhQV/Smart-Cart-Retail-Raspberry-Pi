# Benchmark định lượng SmartCart Version 1

File `benchmark_v1.py` dùng đúng `ProductDetector`, `USBCamera`, LiteRT và model
`best_4.tflite` của Version 1, nhưng **không ghi vào giỏ hàng và không gọi backend**.
Vì vậy có thể đo lặp lại mà không làm bẩn session mua hàng.

## 1. Nguyên tắc

- Không điền số liệu từ trí nhớ.
- Mọi lượt thử đều được ghi, kể cả nhận sai, timeout và giỏ chưa thật sự trống.
- Dùng ít nhất 30 lượt cho mỗi sản phẩm/điều kiện. Báo cáo cả p50 và p95,
  không chỉ báo giá trị trung bình.
- Giữ nguyên cấu hình Version 1: 640x480, MJPG 20 FPS, 4 thread, ngưỡng ADD 0,85.
- Chạy thêm trial `__EMPTY__` để đo false positive.
- Đây là benchmark nhận diện Edge AI. Kiểm thử giao dịch end-to-end ADD/REMOVE,
  session, backend và frontend được ghi ở biểu mẫu riêng trong báo cáo.

## 2. Ví dụ thu 30 lượt cho sữa đặc

```bash
cd ~/smartcart-litert/smartcart_usb_online_full/pi
source ~/smartcart-litert/.venv/bin/activate
python -u benchmark_v1.py collect \
  --expected-label "sua dac" \
  --barcode 8934673200325 \
  --condition normal_front_60cm \
  --trials 30 \
  --camera "/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0" \
  --model models/best_4.tflite \
  --add-conf 0.85 \
  --output benchmark_results/sua_dac_normal.jsonl
```

Làm theo lời nhắc trên terminal. Trước mỗi lượt, lấy hết sản phẩm ra để chương
trình xác nhận giỏ trống. Khi được yêu cầu, nhấn Enter rồi đưa ngay một sản phẩm
vào vùng nhìn. Tool ghi cả độ trễ tính từ thao tác người vận hành và độ trễ khóa
nhãn tính từ detection đầu tiên.

## 3. Đo false positive

```bash
python -u benchmark_v1.py collect \
  --expected-label __EMPTY__ \
  --condition normal_empty \
  --trials 30 \
  --camera "/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0" \
  --model models/best_4.tflite \
  --output benchmark_results/empty_normal.jsonl
```

## 4. Tổng hợp

```bash
python benchmark_v1.py summarize \
  --input "benchmark_results/*.jsonl" \
  --output benchmark_results/v1_summary.csv
```

Kết quả gồm:

- `v1_summary.csv`: số lượt, đúng, nhầm class, timeout, false positive,
  accuracy theo tập trial, latency p50/p95, confidence trung bình, inference
  p50/p95 và FPS ước lượng từ thời gian inference.
- `v1_summary_confusion.csv`: ma trận nhầm lẫn.

## 5. Đo end-to-end với backend thật

Lệnh sau đo từ lúc nhấn Enter rồi thao tác đến khi giỏ chính thức đổi trên
backend. Chỉ số này gồm thời gian người dùng đưa vật vào, AI, HTTP/ngrok,
FastAPI và PostgreSQL. Sai số lấy mẫu mặc định tối đa khoảng 200 ms.

```bash
python -u benchmark_v1.py e2e \
  --backend-url "https://YOUR_CURRENT_BACKEND.example" \
  --action add \
  --barcode 8934673200325 \
  --condition normal_front_60cm \
  --trials 30 \
  --output benchmark_results/sua_dac_add_e2e.jsonl
```

Với REMOVE, đổi `--action remove`; trước mỗi lượt phải bảo đảm barcode đó đang
có trong giỏ. Tổng hợp:

```bash
python benchmark_v1.py summarize-e2e \
  --input "benchmark_results/*e2e.jsonl" \
  --output benchmark_results/v1_e2e_summary.csv
```

## 6. Thiết kế so sánh cấu hình

Để kết luận khoa học về lựa chọn cấu hình, chạy lại cùng danh sách sản phẩm và
điều kiện, mỗi biến thể có `run-id` riêng:

1. 1 thread so với 4 thread.
2. 640x480 so với 1280x720 (model vẫn letterbox về 416x416).
3. Ngưỡng 0,80; 0,85; 0,90.
4. Ánh sáng thường so với ánh sáng yếu.
5. Mặt trước so với xoay nghiêng/che khuất một phần.

Chỉ thay một biến tại một thời điểm. Không chọn lại ngưỡng trên chính tập test;
dùng một tập hiệu chỉnh riêng rồi khóa cấu hình trước khi đo tập test cuối.

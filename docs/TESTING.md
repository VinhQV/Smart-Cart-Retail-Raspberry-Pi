# Kiểm thử V2

Từ thư mục gốc, Python đã cài dependency V2:

```bash
python -B -m unittest discover -s tests -p 'test_*.py'
python -B tools/verify_runtime_layout.py
python tools/verify_release.py --gate-model pi/models/gate_v5_candidate.tflite
```

Tests nằm trong tests/, dùng runtime_paths.py thêm pi/ vào import path. Test không đọc thiết bị thật.
207 bài test qua sau phần đồng bộ cân SQL; `test_product_weight_contract.py` kiểm
biên dung sai, số liệu không hợp lệ, mismatch/2 món, GM65 và payload fusion.
`test_gm65_runner.py` kiểm catalog nền và khóa cân trong vòng main thật với thiết bị giả lập.
Model candidate phải có thật trên bản triển khai; Windows hiện chỉ có best_4 và best_taycamvat.

Thử trên Pi từng SKU với ADD/REMOVE nhanh/chậm; vật bị che; xếp lại; đưa vào rồi rút ra; hai món;
barcode sai; quét chưa đặt lại; camera lỗi; mất mạng; đổi phiên frontend. Ghi cùng event_id:
BEFORE/AFTER, spread/clock_faults, bằng chứng AI, accepted/rejected, CLEAR→backend và thời gian frontend render.
Đối chiếu giỏ vật lý và backend sau mỗi lần. Dừng firmware trước khi chạy tool GPIO/camera.
Thử cả SQL thiếu cân, sửa cân trong khi đang khóa, mã đúng nhưng cân sai, và
response backend `weight_out_of_tolerance`. Kiểm giỏ không đổi ở các ca bị từ chối.

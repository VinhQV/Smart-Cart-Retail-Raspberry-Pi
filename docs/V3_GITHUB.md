# V3 Final trên GitHub

Nhánh: `v3-final`. Build: `final_realtime_20261030`.
Thay `https://backend.example.com` trong các ví dụ bằng URL máy chủ của bạn.
Gồm firmware V3, các module V2 dùng chung, model mới và model đối chiếu,
backend nguồn, kiểm thử, tài liệu và kết quả kiểm chứng model.

```bash
git clone --branch v3-final https://github.com/VinhQV/Smart-Cart-Retail-Raspberry-Pi.git
cd Smart-Cart-Retail-Raspberry-Pi
python3 tools/verify_v3_final.py
```

Git chuẩn hóa các tệp văn bản sang LF để manifest SHA256 kiểm được trên
Windows và Linux. Model giữ nguyên dữ liệu nhị phân và SHA256.

## Chạy trên Pi

Cài dependency theo `pi/requirements.txt` trong virtualenv Pi hiện có,
đúng Python/runtime đã dùng để chạy V3. Giữ hoặc cung cấp file hiệu chuẩn
cân riêng của xe tại `pi/hx711_calibration.json`; Git không chứa file này.
Các đường camera/scanner mặc định cần khớp thiết bị thực tế.

Sau khi dừng firmware cũ và giải quyết các POST đang chờ ACK:

```bash
bash v3/setup_hx711_dma.sh
bash v3/run_v3_final.sh "https://URL-BACKEND-HIEN-TAI" --show-ai
```

Không chạy hai bản firmware cùng lúc. Giữ database và journal đang dùng
trên xe; khi đổi thư mục chạy, bảo đảm `--state-file` trỏ đúng journal cũ.
Không tạo một journal trống để bỏ qua giao dịch đang chờ ACK.
Git không chứa `.env`, hiệu chuẩn, database, pending journal, virtualenv,
dataset hoặc các ZIP dựng sẵn. Frontend nằm ngoài repository.

## Kiểm thử và tạo ZIP

Các kiểm thử phần mềm dùng thiết bị giả lập. Một số bài kiểm tra luồng CLI
vẫn cần đường dẫn calibration tồn tại. Trong một bản clone riêng chỉ dành
cho kiểm thử, tạo file giả lập từ fixture rồi chạy tests; không dùng fixture
này để vận hành cân thật:

```bash
python3 -c "import shutil; shutil.copyfile('tests/fixtures/hx711_calibration.fixture.json', 'pi/hx711_calibration.json')"
python3 -B -m unittest discover -s tests -p 'test_*.py'
python3 -c "from pathlib import Path; Path('pi/hx711_calibration.json').unlink()"
```

Bản nguồn đã qua 726 kiểm thử. Kết quả tóm tắt lưu tại
`output/v3_realtime_verified_tests.txt`; đây không phải số đo độ chính xác
hay tốc độ trên Pi/frontend thật. Chi tiết firmware: [V3 Final](V3_FINAL.md).

Tạo lại ZIP từ snapshot hiện tại:

```bash
python3 tools/build_v3_final.py --output output/v3_final_realtime_20261030.zip --validation output/v3_realtime_verified_tests.txt --build-name final_realtime_20261030
python3 tools/verify_v3_final.py output/v3_final_realtime_20261030.zip
```

Backend trong repo là mã nguồn tích hợp; push GitHub không tự triển khai
backend/frontend đang vận hành.

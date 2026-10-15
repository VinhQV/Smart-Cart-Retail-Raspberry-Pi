# Công cụ V2 chạy riêng

Từ thư mục gốc dự án, dùng Python/virtualenv của firmware. Dừng firmware trước tool GPIO/camera.

```bash
python tools/tof_i2c_three.py --xshut 17 27 22 --raw-only
python tools/probe_dual_camera_fps.py --cam0 /dev/video0 --cam2 /dev/video2
python tools/capture_dual_dataset.py
python tools/probe_hx711.py --seconds 30
python tools/benchmark_add_inference.py --gate-model pi/models/gate_v5_candidate.tflite
python tools/verify_release.py --gate-model pi/models/gate_v5_candidate.tflite
python tools/verify_runtime_layout.py
```

runtime_paths.py tự thêm pi/ vào import path; giữ tools/ và pi/ cạnh nhau khi copy sang Pi.

`probe_hx711.py` chỉ đo cân, không tare: tốc độ mẫu, độ rung, tuổi mẫu,
plateau ổn định, timeout, reset ADC và mã bão hòa. Dừng firmware trước khi
chạy; xem [cập nhật và cách đọc log](../docs/HX711_NHAY_VA_ON_DINH.md).

`capture_dual_dataset.py` mở CAM0 (Brio, camera giỏ) và CAM2 (Jieli,
camera cửa giỏ) theo đường dẫn USB của `pi/run_v2_3tof.sh`. Chạy trong
terminal trên desktop của Pi, dùng virtualenv của firmware và dừng firmware
trước để nhả camera. Mỗi camera yêu cầu **640×480, MJPG, 30 FPS**; cửa sổ
hiển thị hai góc cạnh nhau, FPS thực tế. Nếu driver trả sai kích thước hoặc
mất khung hình mới, công cụ không lưu ảnh đó.

```bash
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
python tools/capture_dual_dataset.py --output dataset_capture
# Tự chụp mỗi 2 giây; Ctrl+C hoặc Q để dừng:
python tools/capture_dual_dataset.py --output dataset_capture --interval 2
# Đổi thiết bị nếu đường dẫn USB khác:
python tools/capture_dual_dataset.py --cam0 /dev/video0 --cam2 /dev/video2
```

- **Space / S**: lưu một cặp ảnh từ hai camera.
- **G**: bật/tắt lưới để chỉnh góc chụp.
- **Q / Esc**: thoát; bấm phím khi cửa sổ camera đang được chọn.

Mỗi lần chạy tạo thư mục phiên riêng, chứa `cam0/`, `cam2/` và `pairs.csv`.
Ảnh JPEG chất lượng 95 giữ nguyên 640×480, không có chữ hoặc lưới, không
crop/resize và không chạy AI. CSV ghi tên ảnh, số khung hình, thời gian
monotonic và chênh lệch thời điểm đọc hai camera; đây là hai luồng USB độc
lập, không phải chụp đồng bộ phần cứng. Công cụ chưa tạo nhãn YOLO.

Chụp nhiều góc xoay, khoảng cách, ánh sáng và thao tác tay cầm/che một phần
sản phẩm; bổ sung ảnh giỏ trống và tay không cầm hàng. Khi chia train/val/test,
chia theo phiên chụp để tránh khung hình gần như giống nhau ở cả train và test.

## Khi hai camera chưa đạt 30 FPS

Nếu CAM0 đạt 30 FPS với 4 buffer nhưng CAM2 báo reconnect/stale, thử chọn
buffer riêng cho từng camera. Trong lần đo trên Pi, CAM2 từng chạy khoảng
25,7 FPS với 1 buffer; một lần lỗi với 4 buffer chưa đủ kết luận nguyên nhân.

```bash
python tools/probe_dual_camera_fps.py --cam0-buffers 4 --cam2-buffers 1 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
python tools/capture_dual_dataset.py --cam0-buffers 4 --cam2-buffers 1 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
```

`--cam0-buffers`/`--cam2-buffers` ghi đè `--camera-buffers` cho camera tương
ứng trong cả chụp dataset, đo OpenCV và raw USB. Log lỗi đo OpenCV hiện tách
số lần reconnect, tuổi frame cuối và số frame nhận được để chẩn đoán.

`--fps 30` yêu cầu driver chọn 30 FPS, không đảm bảo tốc độ ảnh thực tế.
Công cụ đọc mỗi camera ở luồng riêng, yêu cầu MJPG; buffer thu V4L2 mặc
định 4, có thể thay đổi bằng `--camera-buffers`. Buffer thu của driver khác
với ring giữ frame mới nhất trong Python. Firmware vẫn dùng mặc định 1
nếu không truyền tham số `buffer_frames` vào `CameraWorker`.
FPS màu xanh đo số khung hình đọc được; đây không phải FPS suy luận AI và
không chứng minh sensor luôn tạo ảnh mới (camera có thể lặp ảnh).

Cửa sổ dataset mặc định cập nhật 15 lần/giây để giảm tải vẽ; luồng thu ảnh
vẫn yêu cầu 30 FPS. Có thể dùng `--preview-fps 30` nếu muốn xem mượt hơn.
OpenCV mặc định dùng 1 luồng nội bộ trong hai công cụ; so sánh với
`--opencv-threads 2` nếu nghi nghẽn giải mã JPEG. Đây là lựa chọn để đo,
không đảm bảo mọi Pi đều nhanh hơn.

Trên Pi, dừng các chương trình đang dùng camera rồi chạy:

```bash
sudo apt install v4l-utils
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
# Đo nền: CAM0 riêng, CAM2 riêng, rồi cả hai, mỗi lượt 8 giây:
python tools/probe_dual_camera_fps.py --camera-report
# Tắt khả năng tự giảm FPS khi auto exposure (nếu driver hỗ trợ):
python tools/probe_dual_camera_fps.py --lock-fps
# So sánh khi giới hạn phơi sáng còn 10 ms:
python tools/probe_dual_camera_fps.py --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
# Chụp dataset với cùng cấu hình:
python tools/capture_dual_dataset.py --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
```

`--camera-report` in các format/resolution/FPS driver hỗ trợ, control phơi
sáng và cây USB. Phải có MJPG 640×480 tại 30 FPS trong danh sách cho từng
camera; việc yêu cầu 60/120 FPS không tạo ra chế độ mà camera không hỗ trợ.
Công cụ nhận cả tên control cũ/mới, chỉ chọn chế độ manual được driver
công bố; camera thiếu manual exposure sẽ báo rõ thay vì giả vờ đã áp dụng.
`--lock-fps` chỉ tắt dynamic frame rate, không tự đổi sang manual exposure.
Các control phơi sáng có thể còn giữ sau khi thoát công cụ hoặc được ứng
dụng khác dùng tiếp; bỏ cờ manual không tự khôi phục auto exposure. Muốn
khôi phục, dùng tên control và giá trị auto trong `--camera-report` để đặt
lại bằng `v4l2-ctl`, hoặc rút/cắm lại camera rồi kiểm tra control.

- Riêng CAM0 vẫn khoảng 15 FPS, nhưng tăng khi khóa FPS/giảm phơi sáng:
  phơi sáng là nguyên nhân chính; bổ sung ánh sáng để ảnh không tối/nhiễu.
- Cả hai chạy riêng gần 30 FPS, chạy chung giảm: kiểm tra CPU/giải mã,
  cây USB, hub/cáp/nguồn. Thử cắm trực tiếp hai cổng Pi, dùng cáp tốt.
- Đo không GUI gần 30 FPS, có cửa sổ thì giảm: thử `--preview-fps 10`,
  đóng ứng dụng nặng và so sánh `--opencv-threads 1`/`2`.
- Driver chỉ có 15/25 FPS ở format đang dùng: cần đổi sang chế độ được
  hỗ trợ hoặc camera khác để đạt 30; phải đo lại sau mỗi thay đổi.

Nếu manual 10 ms đã được driver nhận mà vẫn khoảng 15/25 FPS, đo MJPG
trực tiếp, bỏ bước giải mã OpenCV:

```bash
python tools/probe_dual_camera_fps.py --raw-usb --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
```

Chế độ này dùng `v4l2-ctl`, đo CAM0 riêng, CAM2 riêng rồi hai tiến trình
đồng thời. Mỗi lượt mặc định thu 240 frame; camera 15 FPS cần khoảng
16 giây/lượt. Không lưu video, không chạy GUI/AI hay giải mã JPEG. Log
`RAW cam0`/`RAW cam2` chứa kích thước/format/FPS driver chọn, control tại
thời điểm mở stream, và FPS streaming do `v4l2-ctl` đo. Đọc các giá trị
`fps` trong phần streaming, tránh nhầm với `Frames per second: 30.000`
trong cấu hình. Nếu format thực tế không phải MJPG 640×480, kết quả chưa
so sánh được với phép đo OpenCV. `--opencv-threads` không tác động chế độ raw.

- Raw gần 30 FPS nhưng OpenCV thấp: tập trung đo giải mã/backend OpenCV;
  chưa kết luận camera thiếu khả năng 30 FPS.
- Raw cũng khoảng 15/25 FPS: giới hạn nằm trước bước giải mã OpenCV;
  kiểm tra FPS của chế độ camera, driver/control, đường USB và firmware camera.
  Đây chưa phải bằng chứng camera hỏng.

Nếu cần xác nhận manual không bị đổi khi OpenCV mở camera, chạy phép đo
OpenCV ở một terminal, rồi trong terminal khác đọc `v4l2-ctl -d <device>
--list-ctrls` khi stream đang hoạt động. So sánh auto exposure, exposure
absolute và dynamic frame rate với log trước lúc mở camera.

Log trên Pi ngày 11/10: CAM0 raw MJPG với 4 buffer tăng dần từ khoảng
17 FPS lên 28,3 FPS, mỗi dòng sau khởi động khoảng 29–30 frame; OpenCV
với 1 buffer khoảng 15,2 FPS. CAM2 raw và OpenCV đều khoảng 25,7 FPS.
Chạy đồng thời gần như không giảm so với chạy riêng. Khác biệt 1/4 buffer
là giả thuyết cần đo tiếp, chưa chứng minh riêng chi phí giải mã JPEG là
nguyên nhân. Bản công cụ mới dùng 4 buffer và in cả requested/driver/accepted:

```bash
python tools/probe_dual_camera_fps.py --camera-buffers 4 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
# So sánh nếu cần:
python tools/probe_dual_camera_fps.py --camera-buffers 1 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
python tools/probe_dual_camera_fps.py --raw-usb --camera-buffers 1 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
python tools/capture_dual_dataset.py --camera-buffers 4 --lock-fps --cam0-exposure-ms 10 --cam2-exposure-ms 10
```

Nếu CAM0 tăng gần 30 khi dùng 4 buffer, việc chỉ giữ một buffer thu là
yếu tố làm giảm throughput trong pipeline đó. Buffer nhiều hơn có thể
tăng độ trễ nếu ứng dụng không đọc kịp; chỉ áp dụng sang firmware sau khi
đo cả FPS và tuổi frame trong lúc chạy AI. CAM2 chưa đạt 30 trong phép đo
raw nên không thể hứa tăng buffer sẽ đưa CAM2 lên 30. `--camera-report`
trong phép đo OpenCV giờ in thêm control sau warmup khi stream đang hoạt
động, để kiểm tra manual exposure có còn giữ đúng khi mở camera không.

Ở 30 FPS, một frame chỉ có khoảng 33,3 ms. Exposure 10 ms là giá trị thử,
cần kiểm tra độ sáng, nhiễu và nhòe chuyển động trước khi chụp dataset.
Không nên tăng gain quá cao chỉ để bù ánh sáng. Các bước trên chưa thay đổi
cấu hình camera của firmware; áp dụng riêng cho công cụ chụp/đo.

Tham khảo: [Linux V4L2 camera controls](https://www.kernel.org/doc/html/latest/userspace-api/media/v4l/ext-ctrls-camera.html)
(phơi sáng và dynamic frame rate),
[OpenCV camera properties](https://docs.opencv.org/4.x/d4/d15/group__videoio__flags__base.html)
(giá trị phụ thuộc backend, driver và thiết bị).

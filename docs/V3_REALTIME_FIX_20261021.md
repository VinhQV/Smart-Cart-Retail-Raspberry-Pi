# V3 Final: sửa điều phối AI và chẩn đoán GM65, 21/10/2026

Build mới: `final_realtime_fix_20261021`. Đây là bản sửa phần mềm dựa trên Final 3 ToF đang dùng; chưa có phép đo tốc độ/độ chính xác trên Pi sau sửa.

## Log hiện tại chứng minh điều gì?

Tệp console được cung cấp có 33 dòng backend ACK: 18 ADD, 15 REMOVE. Trong đó 17 ACK không có thông báo GM65 từ ACK trước, trung vị 4,125 giây, p95 5,420 giây; 16 ACK có thông báo GM65, trung vị 16,277 giây. Đây là phân nhóm theo console, không phải các trial đã gắn ground truth. Một số số lượt không xuất hiện, nên không dùng số lượt lớn nhất làm số lần thử. Chi tiết nằm trong `output/v3_realtime_fix_20261021/provided_log_summary.json` trên máy phát triển.

Log này không đủ để tính accuracy, precision, recall hay kết luận cảm biến cân hỏng. Dòng “cân không khớp sản phẩm” có thể do nhãn AI sai, ảnh không đúng thời điểm, thông số SQL sai hoặc phép đo cân; cần ghi đồng thời nhãn, độ tin cậy, delta và giới hạn SQL. Việc quét mã thành công sau đó không chứng minh nhãn AI trước đó đúng.

Đã đọc trực tiếp catalog backend trong lúc chẩn đoán (không thay dữ liệu): Poca 39,1 ±15 g; G7 63 ±15 g; khăn ướt 97,7 ±20 g; Vina 197,7 ±20 g; sữa đặc 176,8 ±10 g. Số cân của các ACK tương ứng trong log nằm trong các khoảng này. Cần lấy số cân và nhãn ở **thời điểm bị từ chối**, không dùng số cân ACK sau quét để suy ngược. Các khoảng dung sai có phần chồng nhau; khối lượng không thể thay thế nhận dạng sản phẩm.

Backend online hiện trả `/health` không có `cart_decision_contract`, phù hợp cảnh báo API V2 trong log. Code backend trong dự án đã có contract/kiểm phiên V3, nhưng endpoint đang dùng chưa công bố contract đó. Giữ các bước kiểm phiên của Pi; cần triển khai đúng backend V3 rồi kiểm tra `/health` khi biết máy đang chạy backend. Không bỏ kiểm phiên để tiết kiệm request.

## Các thay đổi đã thực hiện

| Vấn đề trong code | Bản sửa | Giới hạn kiểm chứng |
|---|---|---|
| `stop_live()` chỉ xóa thời hạn; ToF còn bị che tự bật AI lại | Chốt trạng thái dừng đến khi được `begin_live`/`extend_live`; realtime chỉ chạy sau ENTER được chấp nhận | Kiểm thử ToF còn PRESENT sau khi dừng và trước ENTER |
| Kết quả live đang suy luận hoặc đã nằm trong queue không gắn mã lượt | Gắn token từ lúc chọn ảnh; loại kết quả lượt cũ khi hoàn thành và khi drain | Kiểm thử đổi lượt khi invoke đang bị chặn và khi kết quả đã xếp hàng |
| Mỗi lần chọn live có thể chấm 16 ảnh; ảnh cũ hơi sắc hơn luôn thắng | Tối đa 6 ảnh, gồm ảnh mới và điểm lấy mẫu lịch sử; ưu tiên mới trong nhóm có điểm chi tiết đạt ít nhất 80% ảnh tốt nhất | 80% là tỷ lệ điểm chất lượng ảnh, không phải confidence AI; ảnh mới mờ rõ rệt không thay ảnh cũ rõ |
| Phục hồi đã kết thúc nhưng vẫn chờ mốc cố định 8 giây | Cho chuyển fallback khi CLEAR ít nhất 1 giây, cân mới ổn định có ADD/REMOVE, toàn bộ phục hồi và AI live đã xong | Không xác nhận sản phẩm khi thiếu AI; không cắt chờ vật chưa đặt xuống cân |
| Lý do LocalResult tiếng Việt bị bộ dịch V2 thay bằng câu chung chung | Giữ lý do cụ thể, thêm một dòng `CHI TIẾT GM65`: nhãn/confidence/delta/SQL/số lượng trước lượt | Dòng này là chẩn đoán; chỉ backend ACK mới là ADD/REMOVE thành công |
| Ảnh lỗi chỉ được lưu khi AI chưa xác nhận, bỏ sót nhãn mạnh nhưng SQL từ chối | Với `--save-failed-clips`, lưu cả lượt vào GM65 do cân hoặc giỏ không khớp | Tối đa 20 thư mục lỗi mỗi phiên; bật khi chẩn đoán |
| Replay mặc định dùng model cũ, hai threads cố định | Replay mặc định Final hiện tại; chọn 1/2/3 threads, ghi p50/p95 suy luận | Replay không đo thời gian cân, capture hoặc mạng |

Model chính giữ nguyên: `pi/models/gate_v3_final_320.tflite`, SHA256:

```text
23ac8cfbf80a9e20388ed590849a8969a066d3dd868ea8e06cf2339d780f7fa8
```

Nhãn: BIMBIMPOCA, CAFEG7, giay uot, sua Vina, sua dac, tay. Final vẫn cho phép **một ảnh mạnh từ một camera** đủ nhận diện; cân mới ổn định và đối chiếu SQL vẫn bắt buộc. Camera còn lại vẫn phải hoạt động bình thường để giữ bằng chứng hệ thống. Ngưỡng confidence 0,80 và các điều kiện chống cộng/trừ lặp, phiên backend, ADC, giỏ và dung sai cân không bị hạ.

Kiểm thử trên Windows: 287 bài V3 được phát hiện, 284 pass và 3 HTTP API thiếu thư viện ở môi trường mặc định; đã chạy riêng 3 bài HTTP API với `.test-deps` và cả 3 pass. Bao gồm kiểm thử SQLite thật, chống giao dịch lặp, đổi phiên, sai cân, GM65, điều phối một interpreter và các hồi quy mới. Đây là kiểm thử phần mềm mô phỏng phần cứng, không phải 287 lượt nhận diện vật phẩm thực tế.

## Cài bản vá ngày 21/10 từ ZIP cũ

Phần này chỉ áp dụng cho gói vá độc lập ngày 21/10. Nhánh `v3-final` đã tích hợp thay đổi này. Khi cài từ GitHub, dùng [hướng dẫn hiện hành](V3_GITHUB.md) và chạy `python3 tools/verify_v3_final.py`. Bỏ qua bước cài và hoàn tác bản vá bên dưới.

Tại cửa sổ V3 bấm **Q** để dừng và giữ phiên. Đảm bảo giỏ vật lý khớp giỏ backend. Không chạy hai chương trình V3 cùng lúc.

Trên PowerShell máy Windows:

```powershell
scp .\output\v3_realtime_fix_20261021.zip pi@raspberrypi.local:~/
```

Lệnh SCP có thể yêu cầu mật khẩu tài khoản Pi; nhập tại terminal. Nếu IP đổi, thay bằng IP hiện tại.

Trên Pi:

```bash
unzip -o ~/v3_realtime_fix_20261021.zip -d /tmp/v3_realtime_fix_20261021
python3 /tmp/v3_realtime_fix_20261021/install_v3_realtime_fix.py \
  --root ~/release_tof_dual_v2
```

Installer kiểm tra mã nguồn phụ thuộc và model trước khi sửa, tự sao lưu các tệp bị thay vào `backups/before_realtime_fix_*.zip`, giữ nguyên hiệu chuẩn, model và dữ liệu giỏ. Nếu kiểm tra sau cài thất bại, installer khôi phục tệp cũ. Nếu báo `Base release differs`, dừng ở đó và đối chiếu tệp được nêu; không ép ghi đè một bản khác.

Chạy chẩn đoán một phiên ngắn:

```bash
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
python3 tools/verify_v3_realtime_fix.py
bash v3/setup_hx711_dma.sh &&
python3 tools/v3_readable_log.py \
  "https://backend.example.com" \
  --show-ai --trace-passages --save-failed-clips
```

Đầu log phải có `V3 BUILD | final_realtime_fix_20261021`. URL backend phải còn hoạt động. Giữ tệp ở đường dẫn `LOG ĐẦY ĐỦ` đầu console và thư mục ảnh lỗi `v3/data/failed/session_*`. Sau phiên chẩn đoán, chạy lại không có hai tùy chọn trace/save để tránh tác động ghi ảnh lên phép đo hiệu năng thường ngày.

Manifest GitHub `V3_FINAL_MANIFEST.json` được giữ nguyên để đối chiếu bản gốc. Bản mới dùng `V3_REALTIME_FIX_MANIFEST.json` và `tools/verify_v3_realtime_fix.py`; verifier cũ sẽ báo các tệp đã thay, không phải model bị đổi.

Muốn quay lại, dừng bằng Q rồi giải nén **đúng backup installer vừa in ra** trên thư mục dự án:

```bash
cd ~/release_tof_dual_v2
unzip -o backups/before_realtime_fix_THOI_DIEM_CUA_BAN.zip -d .
```

Tệp helper/manifest mới còn lại không được runner cũ gọi. `ROLLBACK_INFO.json` trong backup liệt kê các tệp chỉ có ở bản mới. Không đổi hiệu chuẩn hoặc tare khi đổi bản.

## Kiểm chứng tiếp trên phần cứng

1. Mỗi sản phẩm thử ít nhất 10 ADD và 10 REMOVE để chẩn đoán; ghi đúng sản phẩm thực tế, chiều thao tác, có GM65 hay không, ACK và thời gian. Sau khi ổn định mới chạy nghiên cứu 50+50 lần/sản phẩm.
2. So sánh cùng điều kiện với bản gốc: tỷ lệ tự động đúng, tỷ lệ GM65, cộng/trừ sai, thiếu ACK, độ trễ trung vị/p95. Camera 30 FPS không đồng nghĩa AI xử lý 30 ảnh/giây.
3. Với `CHI TIẾT GM65`, kiểm tra AI có đọc sai nhãn không; nếu đúng nhãn thì so số cân đầu tiên và SQL. Cân bao bì thực tế và kiểm tra độ lặp lại trước khi chỉnh dung sai; không mở rộng dung sai để che lỗi nhận diện.
4. Xem ảnh lỗi để tách ảnh không thấy nhãn/che khuất/nhòe khỏi lỗi model. Chỉ dùng các mẫu có ground truth để đánh giá hoặc bổ sung tập train; tách buổi quay/đối tượng giữa train và test để tránh rò dữ liệu.
5. Có thể replay cùng thư mục lỗi khi V3 đã dừng để so threads:

```bash
python3 v3/replay_clips.py v3/data/failed/SESSION_CAN_XEM \
  --threads 3 --max-images 120 --output output/replay_threads3.json
```

Thử threads 1 và 2 trên **cùng ảnh** với đường dẫn output khác, rồi chọn bằng số đo trên Pi. Không lấy benchmark Windows làm hiệu năng Pi.

Nếu model vẫn chiếm phần lớn độ trễ, bước tiếp theo là benchmark backend NCNN hoặc xuất INT8 từ đúng checkpoint và ảnh đại diện thực tế, so cả tốc độ lẫn sai số trước khi thay. [Ultralytics có hướng dẫn triển khai Raspberry Pi và benchmark các định dạng](https://docs.ultralytics.com/guides/raspberry-pi/); kết quả YOLO26/Pi 5 trong hướng dẫn không đại diện cho YOLO11n/Pi của hệ thống này. [LiteRT yêu cầu representative dataset để hiệu chỉnh lượng tử hóa](https://ai.google.dev/edge/api/tflite/python/tf/lite/RepresentativeDataset). Bản sửa hiện tại chưa đổi runtime hay lượng tử hóa model.

Sau thay phần mềm, tạo nghiên cứu mới, ví dụ `--study pi/data/research/report_realtime_fix_01`; không gộp với `report_final_01`. Bộ nghiên cứu hiện có kiểm tra fingerprint và sẽ từ chối tiếp tục bộ cũ khi mã nguồn thay đổi.

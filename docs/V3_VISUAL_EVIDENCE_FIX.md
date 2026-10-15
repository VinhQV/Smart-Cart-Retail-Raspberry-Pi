# V3: sửa từ ảnh lỗi thực tế

Build: `visual_evidence_20261013`. Pi 4, offline, hai camera và một model.

## Kết quả phân tích

- Log `realtime_precision_20261013` kết thúc với 22 lượt ToF, xác nhận 8 ADD
  và 8 REMOVE. Đây là số lần xác nhận, không phải phép đo độ chính xác.
  HX711 DMA có `clock_faults=0`, `timeouts=0`, `saturated=0`, số reset giữ ở 1.
  Cân trống khoảng -4g, có Poca khoảng +34g; chênh lệch khoảng 38g phù hợp
  với ADD/REMOVE. Không thay zero_offset hay hệ số calib trong bản này.
- Ảnh được người dùng chép vào `output/session_1791895554392022157` thuộc
  **lần chạy object_realtime trước đó**, không phải phiên precision mới.
  Đã chạy model TFLite thực trên 103 JPEG, confidence=0.4, NMS=0.5 giống
  production. Nhãn được đọc từ metadata. Không sửa thứ tự nhãn hoặc model.
- CAM0 thường chỉ thấy phần nhỏ Poca ở góc phải dưới, trong khi CAM2 thấy
  phần bao bì lớn hơn. `cart_2632.jpg` bị nhận thành sua Vina khoảng 0.84;
  cùng thao tác, `gate_2118.jpg` nhận Poca khoảng 0.907.
- Các ảnh giỏ gần trống có vài pixel nhiễu/glare rất sắc nét. Bộ xếp hạng
  trước tính độ nét trung bình trên các pixel đổi nên ưu tiên chúng quá cao.
  Ngoài ra shortlist chỉ ba ảnh gần thời điểm dự đoán làm mất ảnh sản phẩm
  đã đi qua trước đó. Đây là nguyên nhân nhiều lần AI chạy ảnh chỉ còn tay.

## Thay đổi

1. Realtime chọn ảnh **ngay tại mỗi lần interpreter sẵn sàng**, trong ring
   của camera đang xét, ngay khi ToF kích hoạt. Hai góc vẫn luân phiên; không
   chạy model thứ hai. Tối đa 16 ảnh được chấm điểm mỗi lần, tuổi ảnh tối đa
   800ms, ưu tiên chi tiết vùng vật đang di chuyển. Model nhận ảnh gốc,
   không nhận thumbnail dùng để chấm điểm. Log có `ring frame=... | pick ...ms`.
2. Recovery xét toàn bộ cửa sổ cân hữu hạn, thay vì chỉ ba ảnh sát một mốc.
   Điểm chi tiết được nhân với căn bậc hai diện tích foreground; thay đổi
   dưới 0.4% khung không được coi là vật đủ rõ chỉ do vài pixel sắc nét.
3. Mảnh detection nhỏ hơn 10% diện tích ảnh và bị cắt bởi ít nhất hai mép
   ảnh không được dùng chốt danh tính. Tiếp tục tìm góc/khung rõ hơn.
   Vật lớn hoặc chỉ chạm một mép ảnh vẫn được xét. Không ưu tiên riêng Poca.
4. Hai ảnh cùng camera phải cách ít nhất 100ms thay vì 120ms. Đây là khoảng
   cách thời gian, không phải chứng minh độc lập thống kê. Ảnh trùng hoặc
   cách 33ms vẫn không đủ xác nhận. Ngưỡng hỗ trợ 0.65 và ngưỡng mạnh 0.8
   được giữ. Hai nhãn mạnh khác nhau hoặc nhiều vật mạnh vẫn chặn kết quả.
5. Reference BEFORE được giữ ngay tại ENTER để không mất khi vòng ring bị
   ghi đè trong lúc AI đang bận. Mỗi ToF turn mới reset timestamp. RESUME cùng
   lượt không reset; kết quả cũ, reset ADC, mất camera và quá hạn vẫn bị chặn.
6. Khi bật lưu lỗi, giữ tối đa 32 ảnh/góc/lượt, tối đa 20 lượt/phiên, JPEG
   quality 95 và ghi cả detection gốc/lọc vào JSON. Ảnh JPEG có thể làm score
   replay khác nhẹ so với frame RAM; JSON giữ score thực đã dùng trong lượt.

AI không cần thấy tay. Cân ổn định tăng là ADD, giảm là REMOVE; có thể trả
kết quả khi ToF còn TRIGGER. Cân vẫn cần baseline và ít nhất năm mẫu thật
ổn định, không bỏ kiểm tra reset/độ mới. Không thêm backend hoặc tự đoán nhãn
từ gram. Model và file calibration của Pi được giữ.

## Kiểm chứng với ảnh đã lưu

`output/v3_actual_replay_report.json` ghi SHA256 model, boxes, nhãn và scores.
`output/v3_visual_selection_comparison.json` so sánh cùng tập ảnh đã lưu:

| Lượt cũ | Trước | Sau |
|---|---|---|
| 2 REMOVE | Mảnh CAM0 được nhận nhầm sữa, mâu thuẫn Poca | Lấy hai ảnh gate Poca 0.758/0.886; loại mảnh cắt góc |
| 4 REMOVE | Nhiều ảnh trống trước khi thấy Poca; thiếu ảnh thứ hai | Lấy gate_2467/gate_2470: 0.907/0.881, cách 115ms |
| 11 REMOVE | Bỏ qua ảnh gate rõ, ảnh xác nhận yếu | Lấy gate_3722/gate_3724: 0.855/0.658, cách 105ms |
| 10 ADD | Chọn tay trước ảnh Poca | Ưu tiên gate_3516 Poca 0.921 ngay; tập JPEG chỉ có một ảnh đủ hỗ trợ |
| 5 ADD | Ảnh tay/mảnh vật; chưa có Poca đủ rõ | Vẫn không đủ bằng chứng; không ép nhận nhãn |

Lượt 6/7 cũ có split/thiếu baseline hoặc cửa sổ ngược, không dùng để so
sánh danh tính trên cùng cửa sổ. Sửa ordered window và RESUME từ bản trước
được giữ. So sánh ảnh lưu không tái hiện đầy đủ ring, thời gian thực, tốc độ
Pi hoặc độ chính xác năm sản phẩm. Chưa có ảnh phiên precision mới tại máy này.

## Cập nhật và chạy

Dừng V3 trên Pi rồi chép gói từ Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_visual_evidence_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_visual_evidence_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_visual
```

Kiểm tra `V3 BUILD | visual_evidence_20261013`. Thử riêng từng sản phẩm:
ADD/REMOVE nhanh, chậm, mặt trước/sau và sát hai mép. Ghi thao tác thực để so
với kết quả; xác nhận đúng cả nhãn, dấu cân và mỗi thao tác chỉ một kết quả.
Log `pick` đo thời gian chọn ảnh trên chính Pi, `capture->result` bao gồm tuổi
ảnh; FPS camera không phải FPS AI. File chạy lại ảnh dùng đúng ngưỡng runtime:

```bash
python3 v3/replay_clips.py v3/data/failed_visual --max-images 500 --output output/replay_visual.json
```

## Giới hạn còn lại

Không có ảnh đủ thấy vật thì firmware không thể phục hồi tên chính xác.
CAM0 cần vùng nhìn chứa toàn bộ sản phẩm lúc đi qua, ảnh bớt nhòe và ánh sáng
đồng đều hơn. Model còn nhầm bao bì bị cắt/che với sữa; cần bổ sung những góc
này, ảnh tay/giỏ trống và dữ liệu cân bằng cho cả năm sản phẩm khi train tiếp.
Hai góc bị che đồng thời, hai vật trong một thao tác, và tay tì cân ổn định
vẫn có thể gây thất bại. Chưa tuyên bố sửa xong các giới hạn này hay đạt 100%.

Kiểm thử desktop kiểm tra lịch invoke, ranh giới lượt, ảnh cũ/ảnh trùng,
lọc mảnh cắt góc, xếp hạng giỏ trống, kết quả trước CLEAR và giữ một model
owner. Cần kiểm lại tốc độ và ADD/REMOVE thực trên Pi sau khi cập nhật.

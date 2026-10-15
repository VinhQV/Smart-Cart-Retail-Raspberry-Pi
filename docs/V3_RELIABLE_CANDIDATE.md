# V3: giữ ứng viên, phục hồi ảnh khó và baseline giữa hai lượt

Build `reliable_candidate_20261013`. Offline Pi 4, ba ToF, hai camera, một
model `gate_v3_5products_320.tflite`. Không đổi model hoặc calibration.

## Thay đổi theo lỗi thực tế

### Giữ ảnh ADD trong đúng lượt

Trước đây ADD chỉ nhận bằng chứng trong khoảng một giây trước khi cân tăng.
Nếu người dùng đưa sản phẩm qua camera rồi giữ tay vài giây trước khi đặt
xuống, ảnh đã nhận đúng bị loại. Realtime giờ giữ bằng chứng từ ENTER đến
cuối cửa sổ ADD của **cùng** lượt, kể cả khi cân chỉ ổn định sau CLEAR.
Deadline tuyệt đối của lượt (mặc định 30s) vẫn có hiệu lực. Ảnh trước ENTER,
ảnh lượt khác, camera mất kết nối, reset ADC, nhiều vật và nhãn mạnh mâu
thuẫn vẫn bị chặn. REMOVE giữ cửa sổ quanh lúc nhấc vật để không dùng nhãn
của vật đang đi vào/tay trước khi nhấc. Chế độ legacy không đổi mặc định.

### Thử lại trên chính ảnh khó

Live vẫn luân phiên hai camera bằng một interpreter và ưu tiên ảnh rõ trong
ring. Ảnh đã có nhãn mạnh >=0.80 trong vùng vật di chuyển không cần thử lại.
Khi recovery xử lý ảnh chưa rõ, có thể chạy một crop trên **chính ảnh gốc**:

- ROI lấy từ chi tiết bên trong vùng thay đổi so với ảnh BEFORE, không dựa
  vào nhãn tay. ROI có viền ngữ cảnh, diện tích 5–75% ảnh; ảnh tĩnh hoặc không
  đủ texture không kích hoạt thêm inference.
- Dùng cùng model/interpreter. Kết quả crop cần >=max(0.85,result_confidence),
  còn chạm vùng chuyển động và đủ texture; box được đổi về tọa độ ảnh gốc.
- Mảnh nhỏ bị cắt hai mép vẫn bị lọc. Dự đoán cùng nhãn chồng nhau được gộp;
  nhãn/vật mạnh khác nhau được giữ để điều kiện mâu thuẫn chặn kết quả.
- Crop không tính thành ảnh thứ hai: sequence và timestamp không đổi.
- Mặc định tối đa hai lần crop thêm mỗi lượt, một crop mỗi ảnh. Cache tách
  theo ảnh/góc/lượt, không chạy lại crop đã làm và không tiêu budget lượt mới
  cho request của lượt cũ. Budget/reset ADC không ảnh hưởng interpreter count.
- Crop chỉ ở recovery, để không kéo dài lần live đầu tiên và bỏ lỡ góc kia.
  `--roi-retries 0` tắt; cho phép 0–4. Realtime có crop mặc định recovery soft
  budget 4s (trước 3s), chỉ dùng khi chưa chốt. Có thể đặt `--buffer-ai-seconds`.
  Các giới hạn lượt, timeout, số ảnh và số request hữu hạn vẫn được giữ.

Log: `V3 ROI | #... | cart/gate | same image | roi=... | ...ms | nhãn`.
Crop có thêm chi phí inference ở lượt khó; không khẳng định chạy nhanh hơn
trên mọi ảnh. Một ảnh đủ mạnh + cân ổn định vẫn chốt ngay, trước CLEAR.

### Baseline cho hai thao tác sát nhau

Một kết quả đã xác nhận có AFTER ổn định thật. Nếu lượt kế ngay sau CLEAR
chưa tích lũy đủ 350ms baseline mới, chỉ cho dùng lại AFTER đã xác nhận khi:

- Cùng epoch ADC, mẫu còn mới và AFTER không quá 1.25s.
- Có ít nhất hai mẫu thật mới sau CLEAR và sau mẫu AFTER đã ghi.
- Từ AFTER tới vùng mẫu trước ENTER không mất nhịp >250ms và mọi mẫu đều
  khớp AFTER trong dung sai độ ổn định 5g; mẫu trước ENTER mới nhất <=500ms.

Một mẫu, spike, dropout, reset, hoặc tải đã đổi đều chặn dùng lại. Không đoán
zero hoặc tái sử dụng nhãn cũ. Baseline đầy đủ bình thường vẫn được ưu tiên.
Không có kết quả trước được xác nhận thì không dùng đường phục hồi này.

## Kiểm chứng

- 635 kiểm thử desktop đạt. Có ADD đặt chậm ba giây, chốt sau CLEAR, loại ảnh
  trước ENTER, loại nhãn trước lúc REMOVE, dùng lại baseline nhanh có bằng
  chứng mới và chặn spike/gap/reset/thiếu mẫu. Các kiểm thử ROI kiểm tọa độ,
  ảnh tĩnh, ngưỡng 0.85, nhiều vật, cache, budget, token và một thread invoke.
- Trên 85 ảnh sau ENTER trong tập 103 ảnh lỗi cũ, ROI thực chạy trên 19 ảnh.
  Có một ảnh thêm nhãn mạnh Poca; không thêm nhãn sản phẩm mạnh khác trong
  tập thử chỉ Poca này. Không dùng kết quả này suy ra accuracy năm sản phẩm.
- `cart_4501.jpg`: full-frame Poca 0.592 -> crop Poca 0.921. Dùng owner thật
  với TFLite hiện tại, tọa độ gốc, bộ lọc chuyển động và lịch sử HX711 đã lưu:
  trước chưa xác nhận; sau chốt một ảnh **REMOVE Poca -38.2g**.
- Báo cáo: `output/v3_roi_retry_experiment.json` và
  `output/v3_reliable_candidate_replay.json`. Thời gian quyết định trong
  replay được mô phỏng; không phải latency đo trên Pi. Cần thử lại phần cứng.

Model vẫn nhầm một số góc bao bì bị cắt. Lượt 5 cũ chưa được phục hồi bằng
ROI. Tập thử chỉ Poca, ảnh JPEG cũ không đầy đủ ring; không hứa đạt 90% từ
kiểm thử/replay này. Khi ảnh ngoài khung, quá che, model nhầm confidence cao
hoặc tay tì cân ổn định thì phần mềm vẫn có thể không chốt/chốt sai.

## Cập nhật

Dừng V3. PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_reliable_candidate_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Terminal Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_reliable_candidate_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy realtime --identity-frames 1 --roi-retries 2 --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_candidate
```

Đầu log: `V3 BUILD | reliable_candidate_20261013`. `V3 CONFIRM` ghi một ảnh;
`V3 RECOVERY` ghi budget ROI. Baseline dùng lại được ghi `V3 BASELINE`.

Thử 10 ADD và 10 REMOVE riêng từng sản phẩm: đúng tên, đúng hành động và đúng
một kết quả mới tính thành công. Không kết quả cũng tính thất bại. Mục tiêu
ban đầu ít nhất 9/10 mỗi chiều; ghi cả lượt đúng/lỗi và lưu ảnh để tính tỷ lệ.
Model/firmware benchmark cần tách khỏi số FPS camera và số test desktop.

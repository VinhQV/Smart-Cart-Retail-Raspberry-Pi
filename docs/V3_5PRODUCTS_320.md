# V3 offline: model YOLO11n 5 sản phẩm + tay, input 320

**Cập nhật 14/10/2026:** model này đã được nối vào V3 Final online,
giữ đúng ID trong metadata. Cấu hình mới xác nhận từ một ảnh mạnh + cân
SQL, không bắt buộc thấy tay hoặc đủ hai góc. Xem [V3 Final](V3_FINAL.md).
Các tùy chọn hai ảnh và ZIP bên dưới thuộc bản thử trước tích hợp.

Model nhận từ `v3_yolo11n_320_bundle.zip` của người dùng, Roboflow
`taycamvat_poca_v3` version 1. File mặc định:
`pi/models/gate_v3_5products_320.tflite`.

Metadata: YOLO detect raw output, không end2end/NMS. CPU LiteRT đã allocate
và invoke thành công trên Windows; tensor input float32 `[1,3,320,320]`,
output float32 `[1,10,2100]` (4 tọa độ + 6 class). NCHW RGB và letterbox
được xử lý bởi ProductDetector hiện tại. Đây chưa phải benchmark trên Pi
hay kiểm chứng độ chính xác của hai camera thật.

| ID | Nhãn | Khối lượng tham chiếu g |
|---|---|---:|
| 0 | BIMBIMPOCA | 39.1 |
| 1 | CAFEG7 | 62.5 |
| 2 | giay uot | 97.7 |
| 3 | sua Vina | 197.7 |
| 4 | sua dac | 176.8 |
| 5 | tay | Không phải sản phẩm |

Model có thể đọc theo thứ tự khác nếu metadata hợp lệ; không tự đoán ID
từ vị trí trong bảng cân hay tên file. Tên phải thuộc mapping sản phẩm
hiện có. Bộ cân 10 sản phẩm vẫn được giữ để chọn model cũ khi cần; V3
chỉ lấy trọng lượng của 5 nhãn có trong model này.

Camera 640×480, buffer driver 4; ba ToF kích hoạt cả hai camera. AI chỉ
invoke theo trigger/tail/phục hồi buffer và vẫn có một interpreter.
Giữ ngưỡng xác nhận 0.80, hai ảnh hỗ trợ, hai góc đã kiểm và cân ổn định.
Mâu thuẫn hoặc ADC reset vẫn chặn xác nhận; không thay calibration của Pi.
Model 6 nhãn chạy offline và V3 Final online. Runner V2 cũ vẫn cần
model/mapping 11 nhãn; không dùng model 6 nhãn trực tiếp với runner V2.

## Triển khai ZIP

Dừng V3 đang chạy bằng Q/Ctrl+C. Trên PowerShell Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_5products_320_update.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên desktop Pi:

```bash
cd ~/release_tof_dual_v2
python -m zipfile -e v3_5products_320_update.zip .
bash v3/run_v3.sh --show-ai --weight-reader process
```

Bản ZIP model ở trên là bản triển khai trước đây. Để cập nhật code cân và
phân chia lượt mới nhất, giải nén thêm `output/v3_dma_passage_fix.zip`,
chạy `bash v3/setup_hx711_dma.sh`, rồi dùng `--weight-clock dma`.
Xem `docs/V3_DMA_PASSAGE_FIX.md`; gói sửa không thay model/hiệu chuẩn.

Log khởi động phải có `5 sản phẩm + tay (ID 5)` và `input 320`.
Để giỏ trống, chờ cân ổn định rồi thử mỗi lượt một món. Chờ ToF CLEAR và
kết quả trước lượt tiếp theo. Nếu gặp HX711 reset, không dùng model mới
để kết luận cân đã hết nhiễu; xem counters `V3 HX711` và xử lý riêng.

Đo AI bằng `V3 LIVE` trên Pi; FPS camera và FPS AI là hai số khác nhau.
Model 320 không bảo đảm 30 lượt AI/giây. Kiểm tra Poca cả hai mặt, tay che,
tay không và 4 sản phẩm khác; so sánh bỏ sót/nhận nhầm và thời gian kết quả.

Chỉ kiểm AI/ToF khi cần tách lỗi cân:

```bash
bash v3/run_v3.sh --show-ai --no-weight
```

Chế độ này không xuất kết quả xác nhận bằng cân. Quay lại lệnh bình thường
để xác nhận bỏ vào/lấy ra. Model cũ trên Pi vẫn có thể chọn rõ ràng:

```bash
bash v3/run_v3.sh --show-ai --model /home/vinh/release_tof_dual_v2/pi/models/gate_v5_candidate.tflite
```

Runner đổi thư mục làm việc sang `pi`; khi chọn model thủ công hãy dùng
đường dẫn tuyệt đối như ví dụ trên.

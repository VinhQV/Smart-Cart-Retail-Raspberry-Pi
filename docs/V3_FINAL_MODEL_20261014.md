# Cập nhật model V3 Final, 14/10/2026

Nguồn: `v3_final_yolo11n_320_bundle.zip` người dùng gửi, checkpoint
`weights/best.pt` từ `/content/cart_runs/v3_final_yolo11n_320`.
Gói gồm checkpoint, args.yaml, results.csv và các biểu đồ; không chứa
toàn bộ ảnh train/valid/test hoặc model TFLite sẵn có.

## Model và bằng chứng kiểm tra

- YOLO11n, train 100 epoch, input 320, batch 16, patience 20, seed 42.
  Checkpoint/export Ultralytics 8.4.177; optimizer trong args là `auto`.
- Xuất LiteRT trên Linux WSL, PyTorch CPU 2.11.0, litert-torch 0.9.0,
  FP32, batch 1, raw YOLO output; NMS được thực hiện ở firmware.
- Mặc định mới: `pi/models/gate_v3_final_320.tflite`.
  SHA256: `23ac8cfbf80a9e20388ed590849a8969a066d3dd868ea8e06cf2339d780f7fa8`.
- Input float32 `[1,3,320,320]`, output float32 `[1,10,2100]`.
  ID 0–5: `BIMBIMPOCA`, `CAFEG7`, `giay uot`, `sua Vina`, `sua dac`, `tay`.
- Allocate và invoke thành công ở Linux WSL và Windows. Trên 8 ảnh ghi
  trước đây, đầu ra raw của TFLite khớp checkpoint; sai lệch tuyệt đối
  lớn nhất khoảng 0,00000638, confidence khoảng 0,00000453.
- Ảnh Poca `cart_4501.jpg` của lượt #11: model mới thấy Poca khoảng 0,93
  ngay từ ảnh gốc và xác định REMOVE −38,2 g theo cân đã ghi.
  Model Poca cũ cần một invoke ROI mới có đủ confidence ở ảnh này.
  Thời gian 2,25 giây trong replay là thời gian ảo, không phải latency Pi.

Log validation cuối người dùng cung cấp, trên 881 ảnh:

| Lớp | Precision | Recall | mAP50 | mAP50–95 |
|---|---:|---:|---:|---:|
| Tổng hợp | 0,967 | 0,913 | 0,958 | 0,849 |
| BIMBIMPOCA | 0,930 | 0,862 | 0,943 | 0,840 |
| CAFEG7 | 0,992 | 0,972 | 0,994 | 0,933 |
| giay uot | 0,977 | 0,911 | 0,958 | 0,840 |
| sua Vina | 0,995 | 0,926 | 0,960 | 0,863 |
| sua dac | 0,978 | 0,929 | 0,945 | 0,777 |
| tay | 0,932 | 0,879 | 0,946 | 0,841 |

Đây là validation, chưa phải đánh giá trên test set độc lập hoặc tỷ lệ
ADD/REMOVE ngoài giỏ. Poca vẫn có mức bỏ sót cần kiểm tra; tăng số ảnh
không tự chứng minh độ chính xác giao dịch đạt 90%. Không đối chiếu trực
tiếp mAP với lần train cũ khi hai lần dùng tập validation khác nhau.

## Firmware dùng model mới

`v3/run.py` chọn file mới cho cả offline và online. Một interpreter phục
vụ hai camera; ToF kích hoạt nhận diện, một ảnh mạnh có thể đủ và cân
ổn định chốt ADD/REMOVE. Cân DMA, SQL SKU/khối lượng, GM65, session và
journal chờ ACK dùng cùng luồng V3 Final đã tích hợp.

Log khởi động có `gate_v3_final_320.tflite`, `input 320`, 5 sản phẩm + tay
ID 5 và `MODEL ID | SHA256 23ac8cf... | Ultralytics export 8.4.177`.
Model không chứa khối lượng chuẩn SQL; không cần thay số gram khi đổi model.

## Cập nhật Pi

Gói mới `output/v3_final_model_20261014.zip` gồm firmware V3 Final,
model mới, model Poca cũ để quay lại, backend nguồn, manifest và tài liệu.
Không có calibration, database, journal, `.env`, dataset hoặc venv.
Dừng V2/V3 và giải quyết giao dịch chờ ACK trước khi cập nhật.

PowerShell Windows, thay IP nếu Pi đã đổi địa chỉ:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_final_model_20261014.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Terminal Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_final_model_20261014.zip .
python3 tools/verify_v3_final.py
bash v3/setup_hx711_dma.sh
bash v3/run_v3.sh --show-ai --trace-passages --save-failed-clips
```

Lệnh trên thử offline, hiện tên sản phẩm và ADD/REMOVE với cân. Chạy cùng
backend/frontend đang dùng bằng URL thật:

```bash
bash v3/run_v3_final.sh "https://URL-BACKEND-HIEN-TAI" --show-ai --trace-passages --save-failed-clips
```

Điều kiện chạy online/ACK/popup như [V3 Final](V3_FINAL.md). Backend nguồn
trong gói chưa tự triển khai lên server/ngrok hoặc frontend ngoài workspace.

Chọn model Poca cũ để so sánh, dùng đường tuyệt đối vì runner đổi cwd sang pi:

```bash
bash v3/run_v3.sh --show-ai --model /home/vinh/release_tof_dual_v2/pi/models/gate_v3_5products_320.tflite
```

Khi chạy online thêm cùng `--model` vào runner `run_v3_final.sh`.
Không chạy đồng thời hai bản vì cùng dùng camera/GPIO và nhật ký giao dịch.

## Nghiệm thu

Phần mềm đã kiểm chuyển đổi/model và hồi quy V2/V3. Kết quả cụ thể nằm
trong `output/v3_final_model_verified_tests.txt`, `v3_final_model_conversion.json`,
`v3_final_model_equivalence.json` và `v3_final_model_replay.json`.
Chưa kiểm model mới trên hai camera của Pi hoặc đo độ chính xác đủ năm SKU.

Thử riêng từng SKU ít nhất 20 ADD + 20 REMOVE, gồm nhanh/chậm, hai mặt
bao bì và tay che; tính cả lượt không ra kết quả, sai nhãn/hướng và cần
GM65. Ghi độ trễ ENTER→kết quả/ACK trên Pi. 2,8 ms trong Colab là GPU T4,
không dùng làm số liệu thời gian xử lý của Pi 4 trong báo cáo.

Bản sao trước cập nhật model tại Windows:
`backups/v3_before_model_update_20261014.zip`. Model Poca cũ trong workspace
và trong gói giữ nguyên hash `f2c99550...`; gói V3 Final trước cũng được giữ.

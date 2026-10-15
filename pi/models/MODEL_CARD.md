# Model V2

## Model V3 Final hiện tại, 2026-10-14

- Mặc định V3: `gate_v3_final_320.tflite`, từ `best.pt` người dùng gửi
  trong `v3_final_yolo11n_320_bundle.zip`; YOLO11n, Ultralytics 8.4.177.
- Checkpoint SHA256: `1be12cd83266122a2106ef2b94936736a55fbe96597fc9a9c0629f93f5089bc4`.
- Model SHA256: `23ac8cfbf80a9e20388ed590849a8969a066d3dd868ea8e06cf2339d780f7fa8`.
- LiteRT FP32 input `[1,3,320,320]`, output `[1,10,2100]`, một interpreter
  dùng chung hai camera. Nhãn và ID giữ đúng như model Poca cũ bên dưới.
- Đã allocate/invoke ở Linux WSL và Windows; so đầu ra với checkpoint
  trên 8 ảnh ghi thật, sai lệch confidence tối đa khoảng 0,00000453.
- Lượt Poca #11 ghi trước đây nhận đúng từ ảnh gốc với score khoảng 0,93,
  không cần thêm invoke ROI. Đây không phải benchmark Pi hay tỷ lệ giao dịch đúng.
- Validation người dùng gửi: P 0,967; R 0,913; mAP50 0,958;
  mAP50–95 0,849 trên 881 ảnh. Không có toàn bộ test dataset trong gói này.
- Hướng dẫn: `docs/V3_FINAL_MODEL_20261014.md`. Model cũ giữ riêng để đối chiếu.

## Model thử V3 offline, 2026-10-12

- `gate_v3_5products_320.tflite`: người dùng gửi từ Roboflow
  `taycamvat_poca_v3`, version 1, YOLO11n export Ultralytics 8.4.175.
- SHA256: `f2c99550cfd3a97f755028fcfd9011da1c7996341eb54b546758c2c6cf519ecf`.
- Input float32 NCHW `[1,3,320,320]`; output float32 `[1,10,2100]`.
- Nhãn theo metadata: `BIMBIMPOCA, CAFEG7, giay uot, sua Vina, sua dac, tay`.
- Allocate/invoke CPU LiteRT Windows thành công. Chưa đo tốc độ hoặc
  xác minh nhận diện trên hai camera thật của Pi. Ngưỡng cân/AI giữ nguyên.
- V3 đọc tập con nhãn; file này không dùng cho engine V2 cố định 11 nhãn.
- Chi tiết triển khai: `docs/V3_5PRODUCTS_320.md` ở thư mục gốc dự án.

## Hai model V2 giữ để đối chiếu

- CAM0: best_4.tflite.
- CAM2 dang chon: gate_v5_candidate.tflite (co tren Pi, chua co trong workspace Windows).
- best_taycamvat.tflite: model CAM2 giu lai de doi chieu theo yeu cau truoc.
- best_dual_side.tflite cua ban thu nghiem da bo; khong doi model/ngưỡng V2 khi don.

Model raw YOLO detect, class order theo ../product_labels.py (10 SKU + tay).
Mapping barcode o ../ai_10products_mapping.json. CAM0 xac nhan 0.90, CAM2 0.80,
nhung confidence khong phai dieu kien duy nhat: core can can, thoi gian, tay,
nhat quan qua frame va doi chieu backend. Xem ../../docs/LUU_DO_FIRMWARE_V2.md.

SHA256SUMS ghim hash cua hai model co san. Export/model moi can doi chieu
metadata va ghi hash tin cay; tool verify_release khong tu coi hash moi la duoc phe duyet.
Khong co so lieu dataset/evaluation du de khang dinh chinh xac 100%.

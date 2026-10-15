# V3: một ảnh rõ + cân ổn định

Build `single_image_20261013`. Chế độ `realtime` mặc định cần **một ảnh**
nhận diện sản phẩm với confidence >=0.80. Không chờ góc còn lại hoặc ToF CLEAR.
Hai camera vẫn chụp liên tục; khi ToF kích hoạt, một interpreter lấy ảnh rõ
trong ring để nhận diện. Chọn ảnh và lọc mảnh vật cắt góc từ bản visual được giữ.

## Điều kiện chốt

- Một nhãn sản phẩm đủ mạnh trong cửa sổ thao tác đúng, ảnh không tĩnh hoặc
  chỉ là mảnh nhỏ bị cắt bởi hai mép ảnh. Không cần tay hoặc ảnh thứ hai.
- Có baseline cân thật trước ENTER; cân sau mới, ổn định ít nhất năm mẫu
  thật trải 350ms, spread <=5g và không đứt mẫu/reset ADC.
- Chênh lệch >=+10g là ADD, <=-10g là REMOVE. Chênh lệch nhỏ hơn chưa chốt.
  Trong realtime, "cân đúng" ở đây là baseline/độ ổn định/dấu chênh lệch;
  chưa kiểm tra gram theo danh mục từng SKU. Gram không xác định tên sản phẩm.
- Nếu đã thấy hai nhãn mạnh khác nhau hoặc nhiều vật trước lúc chốt, vẫn
  chưa xác nhận. Mỗi chu kỳ ToF chỉ một kết quả; phải CLEAR để mở lượt tiếp theo.

## Đổi lại việc chốt sớm

Không bắt buộc ảnh thứ hai đồng nghĩa không thể kiểm chứng một dự đoán sai
nhưng confidence cao. Nhãn mâu thuẫn xuất hiện **sau khi đã chốt** không được
dùng đảo kết quả. Đây là khác biệt rõ so với chế độ hai ảnh; không tuyên bố
độ chính xác tăng chỉ vì điều kiện xác nhận được giảm.

Có thể quay lại hai ảnh bằng `--identity-frames 2`. Các chế độ `selected` và
`live` cũ mặc định vẫn hai ảnh. Model, calibration, ngưỡng confidence và phần
DMA không đổi; backend chưa bật.

## Cập nhật

Dừng V3. Trên Windows:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_single_image_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

Trên Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_single_image_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy realtime --identity-frames 1 --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_single
```

Đầu log cần có `V3 BUILD | single_image_20261013` và
`V3 CONFIRM | cần 1 ảnh | confidence>=0.80 | không chờ góc còn lại`.
Kết quả ghi `bằng chứng 1 ảnh` khi một ảnh đủ để chốt.

## Đo mục tiêu 9/10

Thử Poca trước, chỉ một sản phẩm mỗi thao tác. Sau đó kiểm từng sản phẩm khác.
Giữ tên model và cấu hình không đổi trong cả bài thử. Chờ cân ổn định trước
lượt đầu và giữa hai thao tác; thực hiện tốc độ dùng thực tế.

1. Làm 10 ADD và 10 REMOVE, ghi nhãn/hành động thực cùng số lượt `#` trong log.
2. Đúng chỉ khi **đúng tên, đúng ADD/REMOVE và đúng một kết quả**.
3. Không có kết quả, sai tên, sai dấu, hoặc kết quả lặp đều tính thất bại;
   không bỏ các lượt lỗi khỏi mẫu số.
4. Báo riêng ADD đúng/10, REMOVE đúng/10 và thời gian ENTER→kết quả. Mục tiêu
   ban đầu >=9/10 ở cả hai chiều. Một bài 10 lượt là kiểm tra ban đầu, chưa
   khẳng định độ chính xác dài hạn; nếu đạt thì lặp lại với góc/mặt/tốc độ khác.

Ảnh cũ `gate_3516.jpg` có Poca 0.921 nhưng thiếu ảnh thứ hai. Yêu cầu một ảnh
loại bỏ nguyên nhân thiếu xác nhận này nếu baseline/cửa sổ/cân đúng. Trường
hợp không có ảnh rõ như lượt 5 cũ vẫn cần sửa góc ảnh/dữ liệu model; không ép
nhận Poca hoặc hạ confidence để tăng số lần chốt.

## Kiểm chứng

620 kiểm thử desktop đạt, gồm một ảnh từ mỗi góc cho ADD/REMOVE trước CLEAR,
chặn ảnh yếu/cân dao động/không đổi/reset, chặn nhãn mâu thuẫn đã thấy trước
chốt, chống chốt lặp, tùy chọn hai ảnh và cấu hình mặc định. Kiểm thử loop
realtime cũng dùng model owner/rank thread thật với detector mô phỏng.
Chưa có phép đo 9/10 trên phần cứng cho bản này.

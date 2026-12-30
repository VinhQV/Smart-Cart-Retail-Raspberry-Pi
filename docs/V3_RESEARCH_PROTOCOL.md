# Thử nghiệm SmartCart V3 Final

## Mục đích và giới hạn

Đánh giá giao dịch vật lý của 5 lớp: `BIMBIMPOCA`, `CAFEG7`, `giay uot`, `sua Vina`, `sua dac`.
Mỗi lớp 50 ADD và 50 REMOVE: **500 lượt hợp lệ**, kể cả lượt hệ thống thất bại.
Đơn vị phân tích là **một thao tác vật lý**, không phải một ảnh YOLO hoặc một ACK.

Các file `v3/run_v3_final.sh`, model, nhận diện, cân, GM65 và backend không bị sửa.
Bộ ghi khởi chạy đúng runner cũ dưới một tiến trình quan sát, lưu stdout/stderr và nhãn thực tế.
Giao dịch vẫn gửi thật lên backend đang chọn. Dùng phiên thử nghiệm riêng và đối chiếu giỏ trước mỗi lượt.
Bộ ghi có chi phí ghi log; nên chạy warm-up không tính điểm và ghi rõ có instrumentation trong phương pháp.

## Cài trên Pi

Trên PowerShell máy tính, tại thư mục dự án:

```powershell
scp ".\tools\v3_research.py" pi@raspberrypi.local:/home/pi/release_tof_dual_v2/tools/
```

Không cần cài thư viện Excel hay matplotlib trên Pi. Bộ thu chỉ dùng Python standard library.

Trên Pi, đóng mọi phiên V3 cũ trước. Sau đó chạy:

```bash
cd ~/release_tof_dual_v2
source ~/smartcart-litert/.venv/bin/activate
bash v3/setup_hx711_dma.sh &&
python -u tools/v3_research.py \
  "https://backend.example.com" \
  --study pi/data/research/report_final_01 --show-ai
```

Mở trình duyệt **trên Pi** tại **http://127.0.0.1:8765**.
Nếu muốn dùng trình duyệt Windows, mở một PowerShell thứ hai:

```powershell
ssh -N -L 8765:127.0.0.1:8765 pi@raspberrypi.local
```

Giữ cửa sổ SSH này mở, mở http://127.0.0.1:8765 trên Windows.
Dashboard chỉ lắng nghe localhost, không mở giao diện điều khiển ra LAN.

## Trình tự một lượt

1. Chạy warm-up camera, model và cân trước khi bắt đầu kế hoạch. Thao tác warm-up không được tính thành trial.
2. Dashboard chỉ định **sản phẩm, ADD/REMOVE, lần lặp**. Đây là ground truth, được định trước kết quả hệ thống.
3. Chuẩn bị giỏ vật lý khớp với backend. Chờ V3 READY, ToF CLEAR, cân ổn định; không có giao dịch cũ đang chờ.
4. Ghi điều kiện: mã mẫu vật, người thử, phiên, hướng nhãn, vị trí/lắp đặt, ánh sáng, mạng. Dùng cùng cách ghi cho cả nghiên cứu. Không điền lux khi chưa đo bằng dụng cụ.
5. Bấm **BẮT ĐẦU LƯỢT**, rồi thao tác ngay, chỉ một món. Không bấm sau khi đã biết kết quả.
6. Chờ ACK và hệ thống trở lại READY; nếu thất bại thì chờ trạng thái lỗi rõ ràng hoặc hết cửa sổ ghi nhận.
7. Xác nhận đã thao tác đúng nhãn; đánh dấu hỗ trợ GM65/can thiệp nếu có. Frontend chọn đúng, sai hoặc chưa kiểm chứng.
8. Bấm **LƯU KẾT QUẢ LƯỢT**. Ghi chú lỗi nếu có. Lượt tiếp theo tự hiện, nhưng không tự bắt đầu.
9. Sau lỗi, phục hồi/đối chiếu giỏ ngoài trial trước khi tiếp tục. Ví dụ ADD thất bại thì không được giả vờ đã có món cho REMOVE; cần chuẩn bị đúng giỏ backend và vật lý trước lượt REMOVE.

Thứ tự là 250 cặp ADD→REMOVE; các cặp được xáo trộn bằng seed 20261020 và lưu cố định trong manifest.
Việc thay đổi sản phẩm giữa các cặp giúp giảm việc một sản phẩm chỉ được thử ở một thời điểm duy nhất.
Có thể dừng nhiều phiên; giữ nguyên điều kiện hoặc ghi rõ sự thay đổi. Không thay firmware/model giữa một study.

## Cửa sổ ghi nhận và xử lý thất bại

- Mặc định **15 giây từ nút bắt đầu** đến ACK. Thời gian này bao gồm độ trễ thao tác của người thử, nên thao tác ngay sau khi bấm.
- Đây là ngưỡng vận hành được định trước, không phải hằng số vật lý. Muốn đổi, dùng `--deadline 30` khi **tạo study mới**; manifest giữ nguyên ngưỡng khi tiếp tục study.
- Log thăm dò hiện có chứa ACK >15 giây. Trong study deadline=15, những lượt như vậy được tính `LATE_ACK`, không thành công đúng hạn.
- Không có ACK là thất bại, không xóa khỏi mẫu số. ACK sai sản phẩm/chiều hoặc nhiều event IDs cho cùng một lượt là thất bại.
- Lượt có GM65 được tách thành có hỗ trợ; không cộng vào thành công tự động AI.
- Chỉ chọn **sai quy trình** khi có lỗi bên ngoài hệ thống: chọn nhầm sản phẩm, chưa thao tác, người khác can thiệp vật lý, v.v. Phải ghi lý do. Không loại mẫu vì hệ thống nhận sai/chậm.
- Attempt hợp lệ đầu tiên của một slot là kết quả chính. Không thay lượt thất bại bằng một lần làm lại thành công.
- Nếu bộ ghi bị dừng/mất điện, lượt mở được giữ `INCOMPLETE`. Khi chạy tiếp, dashboard yêu cầu đối chiếu và kết thúc lượt đó; không âm thầm coi là thành công hoặc loại bỏ.
- ACK ngoài trial và ACK không gắn được với event sinh ra trong trial được giữ để kiểm toán, không tự gán sang lượt mới.

## Dừng và tiếp tục

**Q** ở cửa sổ preview V3 để dừng và giữ phiên giỏ, giống firmware gốc.
Sau khi V3 dừng, dashboard còn mở để kết thúc lượt cuối; nhấn Enter tại terminal bộ ghi để đóng hoàn toàn.
**Ctrl+C vẫn giữ hành vi gốc: kết thúc phiên và tạo giỏ trống.** Tránh dùng giữa trial; nếu xảy ra, reset được ghi và trial không tính thành công.

Tiếp tục bằng chính lệnh cũ và cùng `--study pi/data/research/report_final_01`.
Bộ ghi kiểm tra fingerprint model/firmware/mapping/hiệu chuẩn; thay đổi các file này cần study mới.
Giữ cả `manifest.json`, `journal.jsonl`, `firmware.log`; không chỉnh sửa journal để sửa kết quả.

## Tải số liệu về Windows

Chỉ tải sau khi đã kết thúc trial và dừng bộ ghi để tránh bản sao journal bị dở dòng.

```powershell
New-Item -ItemType Directory -Force ".\research_data" | Out-Null
scp -r pi@raspberrypi.local:/home/pi/release_tof_dual_v2/pi/data/research/report_final_01 ".\research_data\"
```

Tại thư mục dự án trên Windows, tạo toàn bộ báo cáo:

```powershell
& "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -X utf8 tools/v3_research_report.py research_data/report_final_01 --out output/report_final_01 --excel --figures
```

Lệnh dùng runtime Python/Node kèm Codex trên máy Windows hiện tại. Nếu đổi máy, cần runtime này hoặc đặt `CODEX_RESEARCH_DEPS` tới thư mục dependencies hợp lệ.
Phần CSV/JSON chạy độc lập chỉ bằng Python: bỏ `--excel --figures`.

## File đầu ra

- `SmartCart_V3_Research.xlsx`: tổng hệ thống, 5 sheet sản phẩm, dữ liệu từng trial, kế hoạch 500 lượt, phương pháp.
- `tables/system_summary.csv`: ADD/REMOVE/tổng, riêng sản phẩm và toàn hệ thống.
- `tables/*_summary.csv`, `tables/*_trials.csv`: bảng riêng từng sản phẩm.
- `tables/trials.csv`: một dòng/attempt, giữ lỗi, lý do, event/session IDs, nguồn seq và điều kiện thử.
- `tables/transaction_confusion.csv`: nhãn thực tế so với sản phẩm/chiều được backend ACK; giữ cột sai chiều, nhiều giao dịch, không ACK/muộn.
- `figures/system.*` và 5 bộ hình sản phẩm: PNG 300 dpi, SVG vector và PDF để chèn báo cáo.
- `report.json`: bản phân tích máy đọc được, fingerprint journal, ngưỡng và công thức thống kê.
- `_qa`: kiểm tra và preview tự động; `_build`: hỗ trợ xuất Excel. Không dùng hai thư mục này làm kết quả nghiên cứu.

Mẫu Excel và hình có sẵn trước thu thập chỉ là **kế hoạch chưa có số liệu**, không phải kết quả thử nghiệm.

## Chỉ tiêu và cách diễn giải

| Chỉ tiêu | Định nghĩa |
|---|---|
| Backend đúng | Đúng một ACK đúng sản phẩm và chiều thao tác trong cửa sổ, event gắn đúng trial, không reset phiên |
| Tự động đúng | Backend đúng, `mode=fusion`, không GM65, không can thiệp, không manual hold |
| Tỷ lệ | Số lượt đúng / số lượt hợp lệ đầu tiên đã hoàn tất; không chia cho số ACK |
| Tiến độ | Số slot có attempt hợp lệ / 500; slot chưa thử không tự coi là thất bại |
| Frontend | Chỉ quan sát thủ công đúng/sai/chưa kiểm chứng; không suy thời gian frontend từ ACK |
| Latency chính | `enter_to_now` do firmware ghi: bắt đầu passage ToF → backend ACK; không phải thời gian một lần YOLO |
| Latency thành phần | `evidence`, `preflight`, `post`; không cưỡng bức tổng bằng latency chính vì còn lịch xử lý |
| Mean/SD | Trung bình và độ lệch chuẩn mẫu (n−1), chỉ giao dịch đúng có timestamp |
| Median/P95 | Phân vị nội suy tuyến tính, vị trí (n−1)q; báo rõ latency_n vì lượt thất bại không có latency thành công |
| Wilson 95% | Khoảng tin cậy tỷ lệ theo Wilson; không dùng CI Wald làm tỷ lệ 100% có sai số bằng 0 |
| Tổng hệ thống | Micro-average: tổng đúng / tổng hợp lệ; không lấy trung bình tỷ lệ không trọng số khi số lượt chưa cân bằng |

Chỉ số giao dịch không thay thế mAP/precision/recall của detector. Muốn báo các chỉ số ảnh cần tập ảnh có ground truth bounding boxes riêng.
50 lần trên cùng một gói hàng không phải 50 sản phẩm vật lý độc lập. CI Wilson ở đây là CI danh nghĩa; cần ghi hạn chế tương quan do cùng vật, người thử và điều kiện.
Không tự suy CPU/RAM/điện năng/mạng/lux từ các log hiện có.

Nguồn phương pháp Wilson: NIST/SEMATECH, §7.2.4.1, https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm.

## Log đã gửi trước nghiên cứu

Log Poca có 9 ACK ADD và 9 ACK REMOVE. Bộ nhập `--exploratory` chỉ xuất ACK và latency, không suy accuracy hoặc coi đủ 50 lần.
Giữ dữ liệu này riêng khỏi study có ground truth. Ví dụ:

```powershell
python -X utf8 tools/v3_research_report.py old_firmware.log --exploratory --out output/pilot_log
```

## Đoạn mô tả dùng cho báo cáo sau khi hoàn tất

“Hệ thống được đánh giá trên năm lớp sản phẩm với kế hoạch 50 thao tác thêm và 50 thao tác lấy ra cho mỗi lớp. Nhãn thực tế được người thử xác lập trước từng thao tác. Mỗi trial chỉ chứa một vật phẩm; cặp ADD–REMOVE được xáo trộn với seed cố định. Kết quả giao dịch được xác nhận bằng event ID và ACK backend, đồng thời phân biệt chế độ tự động và hỗ trợ mã vạch. Tỷ lệ thành công được tính trên toàn bộ trial hợp lệ, kể cả thất bại, kèm khoảng tin cậy Wilson 95%. Độ trễ được đo từ mốc ToF của firmware tới ACK và báo cáo mean, SD, median, P95 trên các giao dịch đúng có mốc thời gian. Các trial sai quy trình, gián đoạn và ACK ngoài lượt được giữ trong nhật ký kiểm toán.”

Chỉ viết “đã thực hiện 500 lượt” khi bảng tiến độ thật sự đủ 500; thay bằng cỡ mẫu thực tế nếu chưa hoàn tất.

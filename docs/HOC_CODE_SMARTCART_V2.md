# Học lại mã SmartCart V2 từ đầu

**Sau khi dọn V2 (06/10/2026):** tên module và vị trí test đã đổi; mở [lưu đồ hiện tại](LUU_DO_FIRMWARE_V2.md) để tới đúng hàm/dòng. GM65 chờ quét và xác nhận cân sau quét; không có timeout 15 s.

**Lưu đồ theo code hiện tại:** [Toàn hệ thống và từng file](LUU_DO_FIRMWARE_V2.md),
kèm link tới từng hàm, cách đọc Python nếu đã biết C, nhánh GM65 kiểm đặt lại
và đồng bộ phiên frontend.

Nếu bạn muốn **đọc từng hàm để tự tìm và sửa bug**, bắt đầu với [hướng dẫn đọc code theo event](DOC_CODE_DE_DEBUG_V2.md). Tài liệu bên dưới tập trung vào bức tranh hoạt động của hệ thống.

Tài liệu này mô tả **luồng đang chạy** bằng `pi/gm65_tof_dual_online_v2.py` với
HX711, hai camera, ToF, GM65 và backend. Hãy đọc mã nguồn khi cần xác nhận một
điều kiện cụ thể. Các runner thử nghiệm cũ đã bỏ. Hướng REMOVE trong chương trình hiện tại lấy từ HX711; không dùng phím `r`. `--vision-only` là chế độ so sánh cũ, không phải cấu hình
đang dùng với HX711.

## 1. Ý tưởng cốt lõi

Một lần đưa tay qua mép giỏ tạo một **event**. ToF báo *khi nào* có chuyển động,
HX711 báo tổng tải *tăng/giảm/không đổi*, và AI giúp xác định *món nào*. Phát hiện
trên một ảnh chỉ là bằng chứng; nó chưa tự sửa giỏ. `FusionCoordinator` kết hợp
các bằng chứng thành tối đa **một** đề xuất ADD hoặc REMOVE. Backend kiểm tra đề
xuất và giữ giỏ hàng có hiệu lực.

```mermaid
flowchart LR
    T[ToF: ENTER/CLEAR] --> E[Event]
    W[HX711: hướng thay đổi] --> E
    C0[CAM0: số lượng trong giỏ] --> E
    C2[CAM2: vật tại mép giỏ và tay] --> E
    E --> F[FusionCoordinator]
    F -->|đủ bằng chứng| B[Backend: quyết định và ghi giỏ]
    F -->|chưa rõ danh tính| G[Chờ GM65]
    B --> UI[Frontend đọc giỏ backend]
```

| Bộ phận | Vai trò hiện tại | Không nên suy diễn |
|---|---|---|
| ToF | Mở/đóng cửa sổ của một thao tác | Không biết ADD hay REMOVE |
| HX711 | Đo hướng tải thay đổi sau khi ổn định | Không dùng số gram để đoán SKU |
| CAM0 | Nhìn toàn giỏ, so sánh số lượng trước/sau | Món không thấy không có nghĩa đã bị lấy |
| CAM2 | Nhìn mép giỏ, tìm vật gần tay và khung hình rút ra | Một box AI chưa phải giao dịch |
| GM65 | Xác nhận mã khi event đang chờ quét | Quét riêng lẻ không tạo thao tác vật lý |
| Backend | Giữ session, danh mục, số lượng chính thức | Không trực tiếp xem camera |

## 2. Nên đọc file theo thứ tự nào?

1. `pi/gm65_tof_dual_online_v2.py`: điểm chạy chính. Bắt đầu ở `arguments()` để
   hiểu tham số, rồi `main()` để xem khởi tạo và vòng lặp sự kiện. Tìm các chuỗi
   `ToF ENTER`, `HX711 AFTER`, `CAM0 sau`, `CAM2 EXIT`, `ĐỀ XUẤT` trong file.
2. `pi/fusion_hardware.py`: `CameraWorker` liên tục thu ảnh vào bộ đệm;
   `ToFWorker` phát ENTER/CLEAR; `BurstCollector` đóng băng những frame quanh
   các cạnh ToF. FPS thu hình khác FPS chạy AI.
3. `pi/fusion_weight.py`: `HX711Worker` đọc GPIO liên tục;
   `WeightTracker.before_info()` tìm mốc ổn định trước ToF ENTER và `after()`
   tìm mốc sau ToF CLEAR. Mặc định thay đổi từ 10 g trở lên mới chọn
   ADD/REMOVE; độ dao động trong cửa sổ ổn định tối đa 5 g.
4. `pi/gate_detector.py` và `pi/cart_detector.py`: nạp hai model
   TFLite và chuyển tensor thành box/lớp/độ tin cậy. `pi/ai_10products_mapping.json`
   nối lớp AI với barcode trong danh mục.
5. `pi/fusion_core.py`: `Policy` chứa ngưỡng, `CartEvent` chứa bằng chứng của
   một thao tác, `FusionCoordinator.tick()` ra quyết định. Đây là file quan
   trọng nhất để hiểu vì sao giỏ có hoặc không thay đổi.
6. `pi/fusion_backend.py`: `BackendClient.submit()` gửi `Decision`, lưu yêu cầu
   đang chờ trong SQLite và nhận lại giỏ từ backend.
7. `backend/main.py` và `backend/database.py`: endpoint
   `POST /api/v1/cart/decisions`, kiểm tra session, barcode, hướng cân, số
   lượng hiện có và ghi giao dịch.

Các file `gm65_ai_*`, `ai_only_*`, `ai_first_engine.py` là các luồng/thử nghiệm
cũ. Hãy học chúng sau khi đã hiểu chương trình V2 chính.

## 3. Một event đi qua chương trình như thế nào?

1. Hai camera và cân đọc liên tục. Lúc chờ không có event ToF, AI không cần
   liên tục nhận diện sản phẩm.
2. **ToF ENTER:** tạo `CartEvent` và `event_id`, đóng băng frame CAM0 trước lúc
   tay vào, đọc mốc cân trước và khóa bản sao số lượng từ backend
   (`cart_before`). Đây là mốc để tránh một món cũ bị che rồi biến mất khỏi giỏ.
3. Trong thao tác, CAM2 lưu ảnh quanh mép giỏ và có thể chạy AI trên một phần
   frame. CAM0 chưa kết luận giỏ khi tay còn che hàng.
4. **ToF CLEAR:** đóng băng clip CAM2 ngay trước lúc tay rời mép giỏ. Sau khi
   cân ổn định, dấu thay đổi chọn nhánh ADD, REMOVE hoặc xếp lại đồ.
5. Nhánh ADD phân tích ba frame CAM0 trước và ba frame sau, cùng các burst CAM2
   quanh ENTER/CLEAR. Nhánh REMOVE ưu tiên clip CAM2 đi ra và giỏ backend đã
   khóa; CAM0 không phải điều kiện xóa.
6. `FusionCoordinator.tick()` kiểm tra mọi điều kiện. Đủ bằng chứng thì tạo
   `Decision`; thiếu danh tính thì chuyển `pending_scan`; không đổi cân thì
   kết thúc mà không sửa giỏ.
7. `BackendClient.submit()` gửi quyết định. Chỉ dòng log `XÁC NHẬN | ĐÃ THÊM`
   hoặc `XÁC NHẬN | ĐÃ XÓA` sau phản hồi `accepted` mới là giao dịch hoàn tất.

### Cân khi thao tác nhanh

HX711 vẫn lấy mẫu liên tục khi AI bận. Ở ToF ENTER, `before_info()` tìm **khoảng
cân đứng yên gần nhất trước khi tay làm giỏ rung**, thay vì đòi các mẫu sát
ENTER phải yên. Mốc được chọn phải đủ 5 mẫu trải ít nhất 0,35 giây, dao động
không quá 5 g, và kết thúc trong vòng 1,25 giây trước ENTER. Nếu vừa có một
ToF CLEAR trước đó, nó không được lấy mốc cân từ trước CLEAR ấy. Cách này giúp
khi người dùng nhấc/đặt nhanh làm cân dao động ngay trước khi ToF xác nhận tay.

Sau CLEAR, `after()` vẫn chờ một khoảng cân mới ổn định rồi so hiệu với mốc
trước. Hiệu dương từ 10 g là ADD, âm từ -10 g là REMOVE; trị số gram không
dùng để đoán sản phẩm. Nếu không tìm được **bất kỳ** mốc trước ổn định nào,
chương trình ghi `weight_unavailable` và không tự sửa giỏ. Tăng tốc AI hay thấy
box CAM2 không thể thay thế mốc cân còn thiếu.

Khi cần tìm nguyên nhân, chạy thêm `--weight-trace-on-failure` để in
`HX711 TRACE` của các mẫu quanh ENTER. Đọc thời điểm cân bắt đầu thay đổi so
với `0.00s` (ToF ENTER). Nếu cân nhảy mạnh khi giỏ không bị chạm, kiểm tra phần
cơ khí, dây và nguồn của HX711 trước khi nới ngưỡng ổn định.

## 4. Luồng ADD

Điều kiện chính: cân tăng ổn định; CAM0 có một lớp tăng đúng một đơn vị trên
ba frame ổn định với ngưỡng mặc định 0,90; số lượng trước phải phù hợp với
backend. CAM2 cung cấp bằng chứng ở mép giỏ và giúp phát hiện một món mới khác
được cầm cùng lúc. Nếu CAM0 không nhận được danh tính nhưng CAM2 thấy rõ đúng
một món gần tay, chương trình có nhánh ADD chỉ bằng CAM2 với điều kiện riêng;
nếu vẫn chưa đủ thì chờ GM65.

**Ví dụ che khuất:** backend đang có khăn ướt x1. Sau khi thêm phở, CAM0 thấy
phở +1 nhưng không còn thấy khăn ướt. Cân tăng; CAM2 thấy phở tại mép giỏ;
khăn ướt đã được khóa trong giỏ backend. Chương trình đề xuất **ADD phở x1** và
giữ khăn ướt x1. Chỉ khi có bằng chứng đủ mạnh về *một món mới khác* được cầm
qua mép giỏ thì nhánh `multiple_or_conflicting_items` mới chặn ADD.

Đọc các hàm `FusionCoordinator._unexpected_gate_items()`, `_occluded_add()` và
nhánh `added/hidden` trong `tick()` để hiểu ví dụ này.

## 5. Luồng REMOVE và xếp lại đồ

REMOVE cần cân **giảm ổn định** và CAM2 thấy một sản phẩm **gần tay** trên clip
đi ra, trong cửa sổ thời gian gần ToF CLEAR. Sản phẩm đó phải đang tồn tại
trong `cart_before`; nếu nhiều ứng viên hoặc AI không đủ chắc, chương trình
chờ quét GM65. Với HX711, một frame CAM2 đạt ngưỡng có thể đủ về *số hit*,
nhưng vẫn phải qua kiểm tra tay, độ tin cậy, thời điểm và mơ hồ. CAM0 không cần
nhìn thấy món bị lấy: nó có thể đã bị sữa/phở che từ trước.

**Ví dụ lấy khăn ướt bị che:** giỏ backend có sữa x1 và khăn ướt x1; CAM0 chỉ
nhìn thấy sữa. Tay lấy khăn ra, cân giảm và CAM2 thấy khăn gần tay lúc đi ra.
Chương trình có thể đề xuất REMOVE khăn, dù CAM0 trước/sau không đổi.

**Xếp lại đồ:** tay làm một vật biến mất khỏi góc CAM0 nhưng cân không đổi.
`tick()` kết thúc event với `rearrangement_no_weight_change`; giỏ backend giữ
nguyên. Đây là lý do không dùng riêng hiệu số CAM0 để quyết định REMOVE.

Đọc `analyze_remove_exit()` trong file chạy chính, rồi nhánh REMOVE ở đầu
`FusionCoordinator.tick()`.

## 6. Tại sao backend còn phải xác nhận?

Pi gửi `event_id` dưới tên `client_event_id`, action, barcode, mode xác minh
và dấu của `delta_weight_g`. Backend kiểm tra session còn hoạt động, barcode
hợp lệ, AI class/độ tin cậy khi cần, cân tăng cho ADD hoặc giảm cho REMOVE,
và chỉ REMOVE món đang có trong giỏ. `client_event_id` giúp gửi lại cùng một
yêu cầu mà không cộng/trừ hai lần. Khi chưa biết backend đã nhận chưa, payload
được giữ trong `pi/data/fusion_pending.sqlite3` và chương trình tạm dừng giao
dịch mới cho tới khi đối soát được. Frontend đọc giỏ chính thức từ backend.

## 7. Đọc log để tự chẩn đoán

| Dòng log | Câu hỏi cần trả lời |
|---|---|
| `ToF ENTER/CLEAR` | Event bắt đầu và tay đã rời mép giỏ chưa? |
| `HX711 BEFORE/AFTER` | Mốc trước cách ENTER bao lâu? Mốc sau xác nhận hướng `add/remove/unchanged` nào? |
| `HX711 DIAGNOSTIC/TRACE` | Nếu mất mốc trước: thiếu mẫu, mẫu cũ hay cân rung; cân bắt đầu đổi trước hay sau ENTER? |
| `GIỎ BACKEND ĐÃ KHÓA` | Trước thao tác backend có những món nào? |
| `CAM0 trước/sau` | AI toàn giỏ thấy lớp nào tăng; lớp nào chỉ bị che? |
| `CAM2 EXIT`, `CAM2 ENTER/CLEAR` | Món nào gần tay, bao nhiêu frame, có mơ hồ không? |
| `ĐỀ XUẤT ...` | Pi đã đủ bằng chứng nhưng còn chờ backend. |
| `XÁC NHẬN ...` | Backend đã ghi giỏ. |
| `ADD/REMOVE LATENCY` | Thời gian nằm ở cân, AI CAM2, CAM0 hay backend? |

Các dòng `DETECTED` trên cửa sổ AI chỉ nói model thấy vật trong **ảnh đã chụp**;
chúng không thay thế `XÁC NHẬN`. FPS camera là tốc độ thu hình, không phải tốc
độ suy luận model.

## 8. Bài học thực hành đầu tiên

1. Mở `pi/fusion_core.py`, đọc `Policy`, `CartEvent`, rồi `tick()`. Tự trả lời:
   cân giảm nhưng CAM2 thấy hai món gần tay thì tại sao không tự xóa?
2. Mở `pi/gm65_tof_dual_online_v2.py`, tìm nơi in `HX711 AFTER`, theo biến
   `weight_direction` tới `tick()`. Đây là cách luyện theo dòng dữ liệu.
   Sau đó tìm `before_info(stamp, last_weight_clear)` để hiểu vì sao một mốc
   từ thao tác trước không được dùng lại.
3. Đọc `tests/test_weight_fusion.py`, `tests/test_fusion_core.py` và
   `tests/test_auto_remove.py`; chạy từ thư mục gốc:

   ```bash
   python -m unittest discover -s tests -p 'test_*.py' -q
   ```

4. Dùng một event log thật, ghi ra giấy bốn dòng: `cart_before`, hướng cân,
   CAM0 trước/sau, CAM2 đi ra. Tự đoán quyết định rồi mới xem dòng xác nhận.

Sau phần này, đọc `pi/fusion_backend.py` và `backend/database.py` để hiểu vì
sao Pi đề xuất rồi mà frontend đôi khi chưa đổi ngay.

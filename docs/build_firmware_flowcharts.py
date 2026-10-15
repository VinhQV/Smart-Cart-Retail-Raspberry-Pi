"""Build learning diagrams from current function locations, without importing Pi code."""
import ast
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent
VIZ = Path('C:/Users/vinhv/.codex/visualizations/2026/09/26/01a0dddd-a2ab-7e70-b67f-a85ef6413b11')
DIAGRAMS = []


def diagram(key, title, file, purpose, nodes, edges=None, refs=(), notes=()):
    # Each node is (id, visible label, shape). Explicit edges represent branches.
    converted = []
    for index, node in enumerate(nodes):
        if isinstance(node, str):
            converted.append({'id': f'n{index}', 'label': node, 'shape': 'process'})
        else:
            converted.append({'id': node[0], 'label': node[1],
                              'shape': node[2] if len(node) > 2 else 'process'})
    if edges is None:
        edges = [(converted[i]['id'], converted[i + 1]['id'], '')
                 for i in range(len(converted) - 1)]
    DIAGRAMS.append(dict(key=key, title=title, file=file, purpose=purpose,
                         nodes=converted, edges=[list(e) for e in edges],
                         refs=list(refs), notes=list(notes)))


diagram('overall', 'Toàn hệ thống V2 hiện tại', 'pi/gm65_tof_dual_online_v2.py',
        'ToF mở cửa sổ giao dịch; cân xác định hướng; AI xác định món; backend xác nhận giỏ.', [
    ('idle', 'IDLE: đọc cảm biến và giữ buffer', 'terminal'),
    ('enter', '3 ToF: bất kỳ cảm biến < 500 mm, đủ 2 mẫu? ', 'decision'),
    ('freeze', 'RAW ENTER: chốt cân BEFORE, ảnh CAM0 và giỏ backend'),
    ('observe', 'CAM2: tay + sản phẩm trong passage; lưu bằng chứng'),
    ('clear', 'Cả 3 ngoài vùng, đủ 5 mẫu: CLEAR'),
    ('weight', 'Cân AFTER ổn định: hướng tăng / giảm / không đổi'),
    ('evidence', 'FusionCoordinator: AI đủ, đúng hướng và khớp cân SQL?', 'decision'),
    ('gm65', 'Thiếu/lệch: khóa GM65 → quét → kiểm vị trí và cân SQL'),
    ('session', 'Kiểm tra session frontend trước POST'),
    ('post', 'SQLite pending → POST quyết định → backend trả giỏ'),
    ('ui', 'Accepted: cập nhật giỏ; frontend đọc giỏ cùng session', 'terminal'),
], [('idle','enter',''),('enter','idle','Không'),('enter','freeze','Có'),
    ('freeze','observe',''),('observe','clear',''),('clear','weight',''),
    ('weight','evidence','±10 g'),('weight','idle','Không đổi / lỗi'),
    ('evidence','session','Đủ'),('evidence','gm65','Thiếu'),('gm65','session','Đã kiểm tra'),
    ('session','post','Đúng phiên'),('post','ui','Accepted'),('ui','idle','ToF clear')],
    refs=('main','FusionCoordinator.tick'), notes=(
        'Lưu đồ này thể hiện đường giao dịch chính; các nhánh lỗi, mâu thuẫn và retry được tách ở lưu đồ từng phần.',
        'Cân không nhận dạng SKU. Tăng từ 10 g là hướng ADD, giảm từ 10 g là hướng REMOVE; AI/GM65 xác định danh tính, cân chuẩn SQL kiểm lại một món.',
        'Camera thấy vật không đồng nghĩa giỏ đã thay đổi. Backend là nơi xác nhận số lượng.',
        'Frontend không nằm trong mã nguồn này. Sơ đồ frontend đọc API là ranh giới tích hợp, không khẳng định đã có SSE/WebSocket.'))

diagram('states', 'Máy trạng thái giao dịch', 'pi/fusion_core.py',
        'CartEvent là struct lưu toàn bộ bằng chứng và trạng thái của một lần thao tác.', [
    ('idle','Không có event: IDLE','terminal'),
    ('observe','observing: thu ToF, cân, CAM0, CAM2'),
    ('scan','pending_scan: khóa, chờ mã hợp lệ vô thời hạn'),
    ('place','await_scan_placement: chờ cân và ToF xác nhận sau quét'),
    ('back','await_backend: có Decision, chờ kết quả backend'),
    ('end','Kết thúc event; GM65 hold chỉ mở khi ToF CLEAR','terminal')
], [('idle','observe','ENTER'),('observe','back','AI + cân SQL đủ'),('observe','scan','Cần GM65'),
    ('scan','place','Mã hợp lệ'),('place','back','Vị trí + cân SQL đúng'),('place','scan','Cân SQL sai/thiếu'),('back','place','Cần kiểm lại'),
    ('back','end','Accepted / rejected'),('observe','end','Không đổi / mâu thuẫn'),
    ('scan','end','Phiên đổi'),('place','end','Phiên đổi'),('end','idle','Sẵn sàng')],
    refs=('CartEvent','ScanHold','FusionCoordinator.scan_locked','FusionCoordinator.scan',
          'FusionCoordinator.scan_placement_confirmed','FusionCoordinator.reset_for_session'), notes=(
        'pending_scan không tự hết hạn sau 15 giây. Policy.scan_seconds=15 chỉ giới hạn tuổi barcode quét sớm.',
        'Khóa logic: không tạo giao dịch AI mới; camera, cân, ToF và theo dõi phiên vẫn hoạt động.',
        'Đổi session hủy event CHƯA gửi. Payload đã nằm trong pending store phải xử lý đúng phiên gốc.'))

diagram('startup', 'File chính: khởi tạo', 'pi/gm65_tof_dual_online_v2.py',
        'main() lắp các module thành hệ thống chạy thực tế.', [
    'arguments(): đọc CLI, tạo Policy',
    'BackendClient.connect(): session, catalog, cart, pending cũ',
    'HX711Worker: bắt đầu đọc cân nền',
    'ProductDetector CAM0 + LiteRTDetector CAM2: kiểm metadata',
    'CameraWorker × 2: bắt đầu đọc ảnh nền',
    'Chờ 1,1 s để đủ pre-buffer; kiểm camera và cân',
    'ToFWorker: 3 XSHUT, đổi địa chỉ I2C, RangeGate',
    'BurstCollector: chốt RAW ENTER, giữ clip và hàng đợi',
    'Scanner + PreviewState + các executor',
    'Vào vòng lặp main; ExitStack đóng tài nguyên khi thoát'
], refs=('arguments','main'), notes=(
        'Mỗi model có một interpreter riêng. CAM0 có thể chạy trong worker trong lúc CAM2 chạy ở main.',
        'Không gọi đồng thời invoke() trên cùng một interpreter.',
        'Ctrl+C sau kết nối: complete phiên active → tạo/kiểm giỏ mới trống → tắt GM65; q giữ phiên.',
        'Đọc phần main sau khi đã hiểu fusion_core.py và fusion_weight.py; đây là file điều phối dài nhất.'))

diagram('loop', 'File chính: vòng lặp điều phối', 'pi/gm65_tof_dual_online_v2.py',
        'Main đọc kết quả từ worker, đưa bằng chứng vào core và gửi Decision ở một chỗ chung.', [
    ('poll','Retry pending + xử lý kết quả poll session'),
    ('input','Đọc phím, GM65; kiểm ScanPlacementGuard'),
    ('ready','Đã có ready_decision?', 'decision'),
    ('send','Kiểm session → kiểm lại cân GM65 / ADD nhanh → submit'),
    ('hold','Đang GM65 hold / backend pending?', 'decision'),
    ('pause','Hiển thị trạng thái; bỏ burst lúc khóa; tiếp tục đọc cảm biến'),
    ('frames','Kiểm camera và warmup; xử lý burst ENTER / CLEAR'),
    ('prepare','CAM2 live/clip; HX711 AFTER ổn định'),
    ('fast','ADD nhanh: 1 BEFORE + 1 AFTER + 1 CAM2 + SQL đủ?', 'decision'),
    ('ai','Fallback: CAM0 nhiều frame + CAM2 burst'),
    ('recover','Yếu bằng chứng: phục hồi từ buffer trong ngân sách'),
    ('tick','coordinator.tick(): Decision hoặc notice'),
    ('preview','Log latency; PreviewState.show(); lặp lại')
], [('poll','input',''),('input','ready',''),('ready','send','Có'),('ready','hold','Không'),
    ('send','hold',''),('hold','pause','Có'),('pause','poll','Lặp'),('hold','frames','Không'),
    ('frames','prepare','Camera tốt'),('frames','poll','Lỗi / warmup'),('prepare','fast',''),
    ('fast','ready','Đủ: ready_decision'),('fast','ai','Không đủ / REMOVE'),('ai','recover',''),
    ('recover','tick',''),('tick','preview',''),('preview','poll','Lặp')], refs=('main','attempt_fast_add','adaptive_gate_reason','apply_gate_buffer'), notes=(
        'Lưu đồ gom các block theo chức năng; main còn kiểm trạng thái/future ở nhiều vị trí để tránh dùng kết quả cũ.',
        'Thread capture vẫn đọc khi AI hoặc HTTP bận. HTTP preflight và POST vẫn có thể làm main chờ mạng.',
        'Kết quả CAM0 gắn event_id và CLEAR tương ứng; không lấy future của event cũ cho event mới.'))

diagram('fast-add', 'ADD nhanh: hai camera và cân SQL', 'pi/gm65_tof_dual_online_v2.py',
        'Thử trước worker 3+3 frame; vẫn gửi Decision qua bước kiểm phiên chung.', [
    ('start','Một passage, CLEAR, cân ADD ổn định và chưa thử nhanh'),
    ('gate','Tìm tối đa 3 ứng viên CAM2; dừng khi một frame đủ'),
    ('cart','Song song: một CAM0 BEFORE + một AFTER; chờ cả hai model xong'),
    ('fresh','Sau AI: ToF/camera/cân còn hợp lệ?', 'decision'),
    ('match','Đúng một +1 SKU, inventory khóa khớp, cân SQL khớp?', 'decision'),
    ('ready','Decision fusion: await_backend'),
    ('preflight','GET session frontend; kiểm lại ToF/camera/cân SQL'),
    ('send','POST chung → accepted mới đổi giỏ', 'terminal'),
    ('fallback','Dùng buffer nhiều frame hiện tại', 'terminal')
], [('start','gate',''),('gate','cart','Đủ'),('gate','fallback','Yếu'),
    ('cart','fresh',''),('fresh','match','Có'),('fresh','fallback','Không'),
    ('match','ready','Đủ'),('match','fallback','Thiếu / xung đột'),
    ('ready','preflight',''),('preflight','send','Đúng phiên + phần cứng hợp lệ'),
    ('preflight','fallback','Trạng thái vật lý đổi')],
    refs=('attempt_fast_add','sample_fast_cart_views','sample_single_cart_view','select_fast_gate_packets',
          'single_gate_observation','FusionCoordinator.fast_add_observation'), notes=(
        'Mặc định hai CAM0 và tối đa ba CAM2, tìm gate trong 1,25 s mềm; CAM0 và CAM2 chạy song song. Một CAM2 đủ thì dừng tìm.',
        'ADD lấy edge buffer -0,35 s trước raw ENTER đến +0,45 s sau confirmed CLEAR, sau ảnh BEFORE; REMOVE vẫn theo raw CLEAR riêng.',
        'BEFORE không được coi là empty nếu chưa có ảnh; SKU cũ có trong backend phải thấy đủ số lượng trước và sau tăng đúng một.',
        'Đổi phiên hủy Decision chưa gửi, không chuyển sang giỏ phiên mới. Kết quả yếu dùng fallback, tái dùng detections cùng frame.',
        'Không giảm ngưỡng 0,90/0,80. --no-fast-add dùng để đối chiếu tốc độ trên Pi.'))

diagram('core', 'fusion_core.py: quyết định ADD / REMOVE', 'pi/fusion_core.py',
        'Core thuần logic: không đọc GPIO, không infer, không gọi HTTP.', [
    ('tick','tick(now): kiểm event và state'),
    ('weight','Đã có hướng cân hợp lệ?', 'decision'),
    ('wait','Chờ cân; quá hạn: weight_unavailable, kết thúc'),
    ('direction','Hướng ADD hay REMOVE?', 'decision'),
    ('remove','REMOVE: CAM2 outward gần RAW CLEAR + tay + SKU trong giỏ khóa'),
    ('add','ADD: CAM0 tăng đúng 1 món; đối chiếu backend / che khuất'),
    ('fallback','CAM0 yếu: cân ADD + bằng chứng CAM2; hoặc CAM2 + CAM0 POST'),
    ('resolve','_resolve(): một barcode, đủ AI và khớp cân SQL?', 'decision'),
    ('decision','Decision → await_backend','terminal'),
    ('scan','Thiếu danh tính / cân SQL lệch: pending_scan → GM65','terminal'),
    ('warn','Mâu thuẫn / nhiều món: notice; giỏ không đổi','terminal')
], [('tick','weight','observing'),('weight','wait','Chưa'),('weight','direction','Có'),
    ('direction','remove','Giảm'),('direction','add','Tăng'),('direction','warn','Không đổi'),
    ('remove','resolve','Danh tính đủ'),('remove','scan','Không rõ'),('add','resolve','Một +1'),
    ('add','fallback','CAM0 yếu'),('add','warn','Mâu thuẫn'),('fallback','resolve','Đủ'),
    ('fallback','scan','Thiếu'),('resolve','decision','Có'),('resolve','scan','Không')],
    refs=('FusionCoordinator.tick','FusionCoordinator._resolve','basket_changes',
          'FusionCoordinator._occluded_add','FusionCoordinator.add_without_baseline_label'), notes=(
        'Đường chuẩn ADD: BEFORE/AFTER đồng thuận, +1 một loại, confidence CAM0 ≥0,90, hướng cân ADD và số lượng phù hợp giỏ backend.',
        'REMOVE không bắt buộc CAM0 thấy số lượng giảm: vật bị che có thể không thấy ở cả hai ảnh. Cần bằng chứng cầm vật đi ra và barcode có trong giỏ khóa.',
        'CAM2-only ADD có điều kiện riêng: confidence ≥0,80, đủ hit, tay đi cùng qua ≥2 frame hoặc một frame với confidence ≥0,95; không mơ hồ.',
        'BEFORE mất ổn định: nhánh CAM2+POST cần cùng một label qua ít nhất 2 frame khác nhau có tay, POST ≥0,90 và số lượng label bằng backend+1.',
        'Vật cũ bị che không tự biến thành REMOVE. _occluded_add kiểm SKU cũ đã khóa và bằng chứng CAM2 hoặc vùng che qua nhiều frame.',
        'Một Decision hiện tại thay đổi một đơn vị. Cùng lúc +2 hoặc nhiều SKU có thể vào multiple_or_conflicting_items; cân không suy ra số lượng từng SKU.',
        'Các nhánh cảnh báo mâu thuẫn có thể kết thúc event và giữ giỏ cũ; không phải mọi lỗi đều chuyển sang GM65.'))

diagram('gm65', 'GM65: khóa → quét → cân → backend', 'pi/fusion_weight.py',
        'Barcode xác minh danh tính; ScanPlacementGuard xác minh thao tác vật lý sau quét.', [
    ('lock','pending_scan: lưu AFTER; khóa giao dịch; gửi anomaly true ở worker'),
    ('scan','Scanner đọc được barcode hợp lệ?', 'decision'),
    ('place','await_scan_placement: giữ barcode, chưa POST'),
    ('action','Giao dịch ADD hay REMOVE?', 'decision'),
    ('lift','ADD: đã thấy nhấc ra ≥10 g, 2 mẫu cách ≥50 ms?', 'decision'),
    ('keep','REMOVE: món giữ ngoài; cân ở mốc đã giảm'),
    ('stable','Sau quét: cân ổn định, ToF CLEAR, trong ±10 g mốc khóa?', 'decision'),
    ('net','Hướng so BEFORE đúng ≥10 g và khớp cân SKU SQL?', 'decision'),
    ('session','Kiểm session; sau GET kiểm lại vị trí/cân'),
    ('post','submit(): lưu pending, POST; chờ accepted / rejected'),
    ('unlock','Backend accepted + ToF CLEAR: mở lại; gửi anomaly false','terminal')
], [('lock','scan',''),('scan','scan','Sai / chưa có'),('scan','place','Có'),
    ('place','action',''),('action','lift','ADD'),('action','keep','REMOVE'),
    ('lift','lift','Chưa'),('lift','stable','Có, đặt lại'),('keep','stable',''),
    ('stable','stable','Chưa'),('stable','net','Đúng'),('net','stable','Sai'),
    ('net','session','Đúng'),('session','stable','Cân đã đổi'),('session','post','Vẫn đúng'),
    ('post','unlock','accepted'),('post','scan','rejected: vẫn khóa')], refs=('ScanPlacementGuard.check',), notes=(
        'ADD phải có bằng chứng lấy ra để quét rồi đặt lại; chỉ quét một barcode khi món vẫn trong giỏ chưa đủ để mở khóa.',
        'Mốc ưu tiên là AFTER ổn định của giao dịch ban đầu. Nếu khách đã lấy món ra trước khi kiểm guard, không dùng cân đang thấp làm mốc mới.',
        'Mẫu xác nhận phải sau scan_at, mới ≤0,20 s, ≥5 mẫu trải ≥0,35 s và spread ≤5 g. Biên ±10 g được chấp nhận.',
        'Không có timeout chờ khách. Barcode sai/không thuộc catalog, REMOVE món không trong giỏ: vẫn khóa.',
        'API anomaly đồng bộ popup ở worker riêng; backend từ chối GM65 vẫn giữ khóa. Quét mã đơn thuần không tắt popup.',
        'Mất mạng: giữ khóa và retry. Đổi phiên frontend trước POST: hủy giao dịch chưa gửi, không chuyển món sang phiên khác.',
        'GM65 không tự đồng bộ toàn bộ vật đang có trong giỏ. Chỉ xử lý event đang được yêu cầu quét.'))

diagram('session', 'Đồng bộ phiên frontend', 'pi/fusion_backend.py',
        'Pi theo active session của backend/ frontend; Pi không tự tạo phiên mới.', [
    ('get','GET /sessions/active: poll nền mỗi 1 s'),
    ('pending','Đang có payload SQLite chưa rõ kết quả?', 'decision'),
    ('old','Retry payload với client_event_id và session gốc'),
    ('change','Active session có đổi?', 'decision'),
    ('reset','connect(): lấy catalog + cart; hủy event chưa gửi, reset buffer'),
    ('clear','Chờ ToF clear; bỏ dữ liệu trước mốc resume'),
    ('ready','Decision mới: require_frontend_session() ngay trước POST'),
    ('same','Còn đúng session của Decision?', 'decision'),
    ('post','POST đúng phiên; phản hồi thay giỏ local','terminal')
], [('get','pending',''),('pending','old','Có'),('old','get','Xử lý xong'),
    ('pending','change','Không'),('change','reset','Có'),('reset','clear',''),
    ('clear','ready','Sẵn sàng'),('change','ready','Không'),('ready','same',''),
    ('same','reset','Đổi'),('same','post','Đúng')],
    refs=('BackendClient.connect','BackendClient.require_frontend_session','BackendClient.poll_session'), notes=(
        'Cấu hình mặc định của run_v2_3tof.sh theo active session. --session-id là chế độ cố định riêng, không phải mặc định.',
        'Payload đã gửi nhưng chưa rõ kết quả được retry nguyên phiên và event_id; không đổi session_id cho nó.',
        'Sau preflight mới, bỏ kết quả poll cũ để nó không kéo Pi ngược về phiên trước.',
        'GET session rồi POST chưa phải thao tác nguyên tử. Backend triển khai thực tế vẫn cần quy tắc phiên phù hợp; mã frontend/ngrok đang chạy không được kiểm thử trong tài liệu này.'))

diagram('runner', 'run_v2_3tof.sh: điểm bắt đầu', 'pi/run_v2_3tof.sh',
        'Script đặt cấu hình thiết bị rồi chạy đúng main V2.', [
    'Nhận BACKEND_URL; thiếu đối số thì thoát',
    'cd vào thư mục pi; source virtualenv smartcart-litert',
    'Chọn Brio CAM0 + Jieli CAM2 + cổng USBKey GM65',
    'CAM0 best_4.tflite; CAM2 gate_v5_candidate.tflite',
    '3 ToF: BCM17 / 27 / 22; <500 mm; 2 ENTER / 5 CLEAR',
    'HX711 calibration; CAM0 conf 0,90; CAM2 conf 0,80',
    'exec python -u gm65_tof_dual_online_v2.py; nối option bổ sung'
], notes=('640×480@30 là cấu hình yêu cầu; FPS thật phụ thuộc driver/camera. Capture FPS không phải inference FPS.',
          'Runner dual-side là bản thử nghiệm khác, không chạy trong lưu đồ V2 này.'))

diagram('camera', 'fusion_hardware.py: CameraWorker', 'pi/fusion_hardware.py',
        'Đọc camera liên tục vào ring buffer có timestamp/sequence; không chạy AI.', [
    ('open','_open_usb(): VideoCapture, MJPG, độ phân giải và FPS'),
    ('read','_run(): camera.read()', 'decision'),
    ('packet','FramePacket(sequence, stamp, frame)'),
    ('ring','Cập nhật latest + FPS + deque ring có khóa ngắn'),
    ('consumer','snapshot() / window(): cung cấp ảnh cho main và collector'),
    ('retry','Lỗi USB: xóa ring, tăng restart counter, mở lại sau 1 s')
], [('open','read',''),('read','packet','Ảnh tốt'),('packet','ring',''),
    ('ring','consumer',''),('consumer','read','Tiếp tục'),('read','retry','Lỗi'),('retry','open','Thử lại')],
    refs=('FramePacket','CameraWorker._open_usb','CameraWorker._run','CameraWorker.window'), notes=(
        'Mỗi camera một worker. main không chờ AI xong mới lấy ảnh tiếp.',
        'Event observing có thể bị hủy khi camera lỗi; GM65 đang khóa được giữ để khách vẫn quét/kiểm cân.'))

diagram('tof', 'fusion_hardware.py: 3 ToF và BurstCollector', 'pi/fusion_hardware.py',
        'Đọc 3 khoảng cách, chống rung tín hiệu, chốt mốc sớm và tạo các clip cho AI.', [
    ('init','XSHUT tất cả LOW → bật lần lượt → địa chỉ 0x30 / 0x31 / 0x32'),
    ('read','ToFWorker._run(): đọc 3 sensor, lưu snapshot'),
    ('inside','Bất kỳ 0 < distance < 500 mm?', 'decision'),
    ('enter','Đếm present liên tiếp; đủ 2: ENTER, giữ RAW ENTER'),
    ('clear','Đếm absent liên tiếp; đủ 5: CLEAR, giữ RAW CLEAR'),
    ('queue','ToF edge → BurstCollector._run()'),
    ('freeze','RAW ENTER: cân BEFORE + ảnh CAM0 pre-event'),
    ('clip','Clip ENTER / CLEAR, outward .8 s; passage buffer riêng'),
    ('main','main drain(): đưa đúng event vào core / AI','terminal')
], [('init','read',''),('read','inside',''),('inside','enter','Có'),('inside','clear','Không'),
    ('enter','queue','Khi có edge'),('clear','queue','Khi có edge'),
    ('queue','freeze','ENTER'),('queue','clip','CLEAR'),('freeze','clip',''),('clip','main','')],
    refs=('RangeGate.update','ToFWorker.__init__','ToFWorker._run','BurstCollector._run'), notes=(
        'Trong chế độ hiện tại: 8190/8191 không có khoảng cách dùng được, được xem là ngoài vùng để CLEAR; không dùng làm baseline khoảng cách.',
        '500 mm chính xác cũng ngoài vùng vì phép so sánh là <500, không phải ≤500.',
        'RAW ENTER/RAW CLEAR là mốc mẫu bắt đầu chuỗi debounce; edge xác nhận đến sau. Chốt cân theo mốc RAW tránh lấy mốc khi tay đã làm cân rung.',
        'BurstCollector không infer. Nó chạy độc lập để AI chậm không làm mất cửa sổ ảnh/cân.',
        'MultiRangeGate/calibrate_tof_baselines phục vụ nhánh khoảng cách hiệu chuẩn; V2 runner đang dùng RangeGate tuyệt đối, không cần baseline 690 mm.',
        'tof-poll 0,05 s là thời gian yêu cầu; tổng vòng còn gồm thời gian đọc I2C. Lỗi I2C thực sự cần xử lý, không đồng nghĩa ngoài vùng hợp lệ.'))

diagram('weight', 'fusion_weight.py: đọc cân và tìm hướng', 'pi/fusion_weight.py',
        'Tách đọc bit HX711 khỏi việc chọn plateau BEFORE / AFTER và kiểm đặt lại sau GM65.', [
    ('ready','HX711Worker: chờ DOUT sẵn sàng, đọc 24 bit + gain pulse'),
    ('clock','Clock HIGH quá 50 µs?', 'decision'),
    ('fault','Bỏ mẫu lỗi, reset HX711; tăng clock_faults'),
    ('samples','Đổi số signed 24 bit → WeightTracker.append(raw, stamp)'),
    ('before','RAW ENTER: before_info() lấy plateau trước tay vào'),
    ('after','CLEAR: after() tìm plateau mới ổn định'),
    ('delta','delta_g = (after_raw - before_raw) / factor'),
    ('dir','delta ≥+10: ADD; ≤-10: REMOVE; còn lại unchanged'),
    ('core','WeightResult → coordinator.weight_observation()','terminal')
], [('ready','clock',''),('clock','fault','Có'),('fault','ready','Đọc lại'),
    ('clock','samples','Không'),('samples','before','Theo event'),('before','after',''),
    ('after','delta','Đủ ổn định'),('delta','dir',''),('dir','core','')],
    refs=('HX711Worker._read_one','HX711Worker._clock','WeightTracker.append',
          'WeightTracker.before_info','WeightTracker.after','WeightTracker.current','ScanPlacementGuard','product_weight_check'), notes=(
        'DT = BCM23, chân vật lý 16; SCK = BCM24, chân vật lý 18.',
        'Factor hiện tại -208,674 raw/g. Ví dụ BEFORE=-403562, AFTER=-411456: delta≈+37,8 g. Dấu âm của factor không phải lỗi.',
        'Plateau ổn định: ≥5 mẫu trải ≥0,35 s trong cửa sổ gần nhất 0,55 s, spread ≤5 g. Số mẫu nhiều nhưng chỉ dài 50 ms vẫn chưa đủ.',
        'BEFORE tìm plateau gần RAW ENTER; chỉ dùng plateau event trước khi có mẫu mới chứng minh cân chưa đổi, không lấy mốc cũ tùy tiện.',
        'AFTER bỏ phần rung ngay sau CLEAR và chờ thời điểm hợp lệ; không đủ plateau trả None, main tiếp tục đợi.',
        'Cân đọc liên tục; cân chưa ổn định khác với thread không đọc. Xem DIAGNOSTIC, latest sample age và clock_faults để phân biệt.',
        'zero_offset dùng cho cân tuyệt đối trong công cụ hiệu chuẩn; hiệu khối lượng AFTER-BEFORE tự triệt tiêu offset.'))

diagram('buffer', 'gate_buffer.py: không cần đoán thao tác nhanh/chậm', 'pi/gate_buffer.py',
        'Giữ toàn passage theo thời gian, giới hạn RAM, phục hồi AI chỉ khi cần.', [
    ('enter','ENTER: bắt đầu clip từ RAW ENTER -0,4 s'),
    ('collect','Thu ảnh liên tục bằng timestamp / sequence'),
    ('full','Vượt 96 frame hoặc 96 MiB / clip?', 'decision'),
    ('compact','Giảm mật độ ảnh cũ, giữ đầu/cuối; nhường ảnh mới'),
    ('clear','CLEAR: thu đuôi ≥0,45 s; đến cân ổn định hoặc tối đa 2 s'),
    ('finish','Lưu clip đã xong gần nhất; không trộn passage sau'),
    ('choose','temporal_packets(): phủ các khoảng thời gian chưa có AI'),
    ('budget','GateRecoveryBudget: tối đa 6 invoke bổ sung / 2,5 s mềm'),
    ('out','main chọn anchor tay + vật và kiểm nhất quán','terminal')
], [('enter','collect',''),('collect','full',''),('full','compact','Có'),
    ('compact','collect','Tiếp tục'),('full','clear','Khi CLEAR'),('clear','finish',''),
    ('finish','choose','Bằng chứng yếu'),('choose','budget',''),('budget','out','')],
    refs=('PassageFrames.append','GatePassageCapture.edge','GatePassageCapture.advance',
          'temporal_packets','GateRecoveryBudget.remaining'), notes=(
        'Nếu full=False và chưa CLEAR, vẫn tiếp tục thu. Lưu đồ rút gọn nhánh lặp này để dễ đọc.',
        'Đây là giới hạn cho từng clip, không phải trần tổng RAM toàn chương trình; còn ring của hai camera, cache và clip active/completed.',
        'Không infer cả 96 frame. Chọn một số frame phân bố theo thời gian, tái dùng cache, rồi mới mở rộng quanh anchor sản phẩm/tay.',
        'Ngân sách tính cho event, không reset sau mỗi CLEAR trong cùng event. Invoke đang chạy có thể vượt mốc 2,5 s mềm.',
        'Khóa GM65/reset phiên xóa clip và các burst chờ; không phát lại thao tác khách đã làm trong thời gian khóa.'))

diagram('vision', 'File chính: CAM0 / CAM2 tạo bằng chứng', 'pi/gm65_tof_dual_online_v2.py',
        'Model trả detections; các helper lọc theo thời gian, tay, vị trí và số lượng.', [
    ('source','Lấy FramePacket thuộc đúng event'),
    ('cam','CAM0 hay CAM2?', 'decision'),
    ('cart','BasketObserver: fallback 3 frame cách nhau ≥0,12 s; tái dùng cache'),
    ('counts','Lọc ≥0,90; đếm class, score, bbox; kiểm đồng thuận'),
    ('gate','CAM2: infer/cache; gate_candidate kiểm tay gần sản phẩm'),
    ('exit','select_remove_clip: vật được cầm, gần RAW CLEAR'),
    ('weak','Yếu: analyze_gate_buffer phủ thời gian, tìm anchor/neighbor'),
    ('record','record_gate_evidence / basket_observation / exit_observation'),
    ('core','Core nhận bằng chứng; không cập nhật giỏ từ một bbox','terminal')
], [('source','cam',''),('cam','cart','CAM0'),('cart','counts',''),('counts','record','Ổn định'),
    ('cam','gate','CAM2'),('gate','exit','REMOVE'),('gate','weak','Chưa rõ'),
    ('gate','record','Đủ'),('exit','record',''),('weak','record',''),('record','core','')],
    refs=('BasketObserver.sample_packets','gate_candidate','select_remove_clip','analyze_gate_buffer',
          'record_gate_evidence','clean_add_label'), notes=(
        'Confidence hiển thị ≥0,40 chỉ là ứng viên. Xác nhận CAM2 vẫn dùng ngưỡng 0,80 và các điều kiện tay/thời gian.',
        'CAM0 BEFORE cần số lượng đồng thuận. POST có thể dung sai chập chờn của SKU cũ đã khóa, nhưng món mới phải nhất quán trong ba ảnh.',
        'Nhánh phục hồi ưu tiên frame có vật gần tay và frame lân cận; không chọn món chỉ vì nó nét nhất hay confidence cao nhất.',
        'Snapshot AI có thể cũ vì không infer liên tục lúc idle. LIVE FPS là camera, không phải model.'))

diagram('client', 'fusion_backend.py: gửi chắc chắn và retry', 'pi/fusion_backend.py',
        'Chuyển Decision thành JSON, lưu pending trước POST và thay cart bằng phản hồi backend.', [
    ('connect','connect(): GET phiên + catalog + giỏ'),
    ('preflight','main gọi require_frontend_session() cho Decision'),
    ('payload','submit(): barcode, action, event_id, session_id, mode, cân; AI nếu dùng'),
    ('store','PendingStore.put(): commit payload SQLite trước gửi'),
    ('post','deliver_pending(): POST /cart/decisions'),
    ('response','event_id khớp, decision accepted/rejected và có cart?', 'decision'),
    ('done','Thay cart local; clear pending; core nhận kết quả'),
    ('retry','Lỗi mạng / phản hồi thiếu: giữ pending, khóa, retry đúng payload')
], [('connect','preflight',''),('preflight','payload','Đúng phiên'),('payload','store',''),
    ('store','post',''),('post','response',''),('response','done','Có'),
    ('response','retry','Không / lỗi'),('retry','post','Mỗi ~2 s')],
    refs=('BackendClient.connect','BackendClient.submit','BackendClient.deliver_pending',
          'PendingStore.put','request_json','BackendClient._firmware_request'), notes=(
        'SQLite pending chỉ có một quyết định đang chờ. V2 khóa thao tác mới khi kết quả giao hàng không chắc chắn.',
        'AI + HX711 gửi fusion kèm class/confidence/delta; vision-only gửi ai_only. barcode_only gửi delta HX711 nhưng không giả lập AI.',
        'request_json timeout 5 s. Vì HTTP còn chạy ở main tại một số bước, đường mạng chậm vẫn tăng latency.',
        'GET preflight lỗi trước khi lưu pending: ready_decision giữ trong RAM để retry. Nó khác payload đã bền vững trong SQLite.',
        'Firmware chặn ghi catalog sản phẩm; chỉ đọc cân SQL. GET có cân thay đổi sẽ log SQL CATALOG CHANGE; delta không trở thành cân chuẩn.',
        'Rejected cũng là kết quả rõ: cart trả về vẫn là nguồn thật, pending được xóa; không tự coi món là đã thêm.'))

diagram('anomaly', 'fusion_backend.py: popup khóa GM65', 'pi/fusion_backend.py',
        'AnomalyReporter dùng cùng backend URL; chỉ gửi trạng thái, không đổi giỏ.', [
    ('hold','Core yêu cầu GM65 → lock(): detected true'),
    ('poll','poll(): đọc future; dedupe; submit worker riêng'),
    ('session','GET active: đúng phiên và job còn hiện hành?', 'decision'),
    ('post','POST /api/iot/set-weight-anomaly'),
    ('ack','HTTP/JSON hợp lệ: ghi acknowledged'),
    ('retry','Lỗi: chờ 2 s; giữ trạng thái mong muốn'),
    ('resolve','Barcode + vị trí/cân + cart accepted + ToF CLEAR'),
    ('clear','unlock(): detected false → poll worker'),
    ('drop','Job cũ: bỏ POST; đổi phiên queue false nếu Pi sở hữu alert','terminal')
], [('hold','poll',''),('poll','session','Cần gửi'),('session','post','Có'),
    ('session','drop','Không'),('post','ack','Thành công'),('post','retry','Lỗi'),
    ('retry','poll',''),('ack','resolve','Giao dịch GM65'),('resolve','clear','Đủ'),
    ('clear','poll','')], refs=('AnomalyReporter.lock','AnomalyReporter.poll',
        'AnomalyReporter._send','AnomalyReporter.unlock','AnomalyReporter.reset_session'), notes=(
        'Chỉ gửi detected/code/reason/message theo hợp đồng; session/event dùng nội bộ để loại job cũ.',
        'Khởi động/q không tự xóa alert. Ctrl+C reset toàn phiên và gửi false sau xác nhận giỏ mới trống. Retry alert nằm trong RAM.',
        'API global chưa kiểm phiên nguyên tử: đổi phiên trong lúc POST trên mạng vẫn cần backend xử lý theo xe/phiên.'))

diagram('ctrl-c', 'Ctrl+C: reset giỏ server và GM65', 'pi/fusion_backend.py',
        'Người vận hành yêu cầu reset toàn phiên khi Ctrl+C; không áp dụng cho q.', [
    ('stop','KeyboardInterrupt → dừng sender anomaly'),
    ('active','GET phiên active → POST complete'),
    ('done','Đúng id và status completed?', 'decision'),
    ('journal','Hủy pending journal của phiên vừa completed'),
    ('create','POST sessions → GET giỏ mới'),
    ('empty','Phiên mới active và items rỗng?', 'decision'),
    ('clear','POST anomaly detected false; kiểm response'),
    ('ok','CTRL+C RESET OK: thoát; lần chạy sau lấy active mới','terminal'),
    ('fail','RESET FAILED: exit 1; chưa xác nhận reset đầy đủ','terminal')
], [('stop','active',''),('active','done','ACK'),('active','fail','Lỗi/mất ACK'),
    ('done','journal','Có'),('done','fail','Không'),('journal','create',''),
    ('create','empty','ACK'),('create','fail','Lỗi/mất ACK'),
    ('empty','clear','Có'),('empty','fail','Không'),('clear','ok','ACK'),
    ('clear','fail','Lỗi')], refs=('BackendClient.reset_active_cart','reset_cart_on_ctrl_c'), notes=(
        'Không retry ngầm POST tạo phiên khi mất ACK; không chuyển pending cũ sang session mới.',
        'Phiên cũ giữ lịch sử completed. Reset server không lấy hàng vật lý ra và không tare cân.'))

diagram('cart-model', 'cart_detector.py: model CAM0', 'pi/cart_detector.py',
        'ProductDetector.detect() nhận một ảnh BGR và trả bbox/class/confidence.', [
    'Khởi tạo interpreter; check_metadata() với class_names được truyền',
    'detect(frame): letterbox về kích thước input model',
    'BGR → RGB; float /255; sắp NHWC hoặc NCHW',
    'encode_input(): đổi dtype/quantization theo tensor',
    'set_tensor → invoke → get_tensor',
    'decode_output + prediction_rows: raw YOLO theo class',
    'Lọc confidence, đổi xywh → xyxy, bỏ padding và scale',
    'class_aware_nms(): loại bbox trùng cùng class',
    'Trả detections cho BasketObserver; chưa có ADD/REMOVE'
], refs=('ProductDetector.__init__','ProductDetector.detect'), notes=(
        'cart_detector.py chỉ chứa ProductDetector dùng cho CAM0; runner camera cũ đã được bỏ.',
        'V2 truyền CLASS_NAMES_11 cho CAM0; bảng nhãn ở product_labels.py, helper ảnh không quyết định số class.'))

diagram('gate-model', 'gate_detector.py: model CAM2', 'pi/gate_detector.py',
        'gate_detector.py chỉ chứa LiteRTDetector và helper tensor cho CAM2.', [
    'LiteRTDetector.__init__: đọc nhãn và kiểm metadata',
    'Tạo interpreter riêng, cấp tensor, lấy kích thước input',
    'detect(frame): letterbox, BGR → RGB, chuẩn hóa',
    'Chuẩn bị layout và dtype tensor',
    'invoke(): infer một ảnh CAM2',
    'Decode raw YOLO, lọc score, đổi tọa độ về ảnh gốc',
    'NMS từng class; detections gồm SKU và tay',
    'Main dùng detections tạo bằng chứng cầm món qua mép giỏ'
], refs=('LiteRTDetector.__init__','LiteRTDetector.detect'), notes=(
        'Model mặc định runner là gate_v5_candidate.tflite. Cần nhãn/thứ tự khớp CLASS_NAMES_11.',
        'Model chỉ nhận diện ảnh. Hướng ADD/REMOVE của cấu hình hiện tại do HX711, không do model đoán.',
        'Hai model không đồng nghĩa infer 30 FPS. Main giới hạn số ảnh phân tích theo event và ngân sách.'))

diagram('contract', 'model_contract.py: kiểm model và tensor', 'pi/model_contract.py',
        'Chặn class order/format sai trước khi biến output thành tên sản phẩm.', [
    ('meta','check_metadata(): có metadata.json hợp lệ?', 'decision'),
    ('labels','names đúng thứ tự; task=detect; raw output, không end2end'),
    ('encode','encode_input(): float trực tiếp hoặc quantize INT8/UINT8'),
    ('decode','decode_output(): dequantize, kiểm số hữu hạn'),
    ('rows','prediction_rows(): batch=1, số cột=4 + số class'),
    ('good','Trả tensor/rows hợp lệ','terminal'),
    ('bad','Sai hợp đồng model: raise ValueError; cần model/mapping đúng','terminal')
], [('meta','labels','Có'),('meta','bad','Không'),('labels','encode','Đúng'),
    ('labels','bad','Sai'),('encode','decode',''),('decode','rows',''),
    ('rows','good','Đúng shape'),('rows','bad','Sai shape')],
    refs=('check_metadata','encode_input','decode_output','prediction_rows','quantization'), notes=(
        'Thay model không chỉ đổi filename; phải kiểm output shape, class order và preprocessing tương thích.',
        'Per-axis quantization input/output chưa được hỗ trợ trong helper này. Model không hợp lệ bị từ chối thay vì đoán nhãn.'))

diagram('image-helpers', 'image_utils.py: helper ảnh', 'pi/image_utils.py',
        'Helper ảnh đã tách riêng; không chứa CLI hay model interpreter.', [
    'Ảnh gốc width × height → letterbox(image, size)',
    'Resize giữ tỉ lệ + padding; trả scale, pad_x, pad_y',
    'Output xywh → xywh_to_xyxy()',
    'Theo class_id → class_aware_nms()',
    'Chọn chỉ số bbox giữ lại cho detector CAM0'
], refs=('letterbox','xywh_to_xyxy','class_aware_nms'), notes=(
        'CLASS_NAMES_10 là mặc định trong product_labels.py; V2 truyền CLASS_NAMES_11 cho detector CAM0.',
        'Đọc letterbox trước nếu bạn khó hiểu tại sao box model phải trừ padding rồi chia scale.'))

diagram('scanner', 'gm65_scanner.py: Scanner', 'pi/gm65_scanner.py',
        'Module GM65 riêng: đọc barcode, dedupe và reconnect; không có engine giao dịch cũ.', [
    ('port','Scanner.read(): nếu chưa có serial, tìm port và mở'),
    ('line','readline(): lấy dòng từ USBKey GM65'),
    ('valid','Chuỗi số, độ dài 8–14, không trùng vừa quét?', 'decision'),
    ('code','Trả barcode cho coordinator.scan()', 'terminal'),
    ('ignore','Không có dữ liệu / sai / trùng: trả None; lần sau đọc lại')
], [('port','line',''),('line','valid','Có dữ liệu'),('line','ignore','Không'),
    ('valid','code','Có'),('valid','ignore','Không'),('ignore','port','Lặp')],
    refs=('Scanner.read','Scanner.begin_transaction','Scanner.close'), notes=(
        'Scanner chỉ đọc/kiểm định dạng/dedupe. Catalog, action và vật có trong giỏ được kiểm ở fusion_core.scan().',
        'Serial lỗi được đóng và thử nối lại. KeyboardInterrupt khi Ctrl+C là người dùng dừng chương trình.',
        'begin_transaction() xóa dedupe và input serial khi reset phiên; không tự tạo giao dịch mua hàng.'))

diagram('port', 'gm65_scanner.py: tìm cổng scanner', 'pi/gm65_scanner.py',
        'find_gm65_port() thuộc gm65_scanner.py; cùng module với Scanner.', [
    ('preferred','Có preferred port đang tồn tại?', 'decision'),
    ('byid','Tìm USBKey trong /dev/serial/by-id'),
    ('fallback','Nếu thiếu: thử /dev/ttyACM*, rồi /dev/ttyUSB*'),
    ('return','Trả đường dẫn serial cho Scanner','terminal'),
    ('error','Không tìm thấy: báo lỗi; Scanner thử kết nối sau','terminal')
], [('preferred','return','Có'),('preferred','byid','Không'),('byid','return','Có USBKey'),
    ('byid','fallback','Không'),('fallback','return','Có'),('fallback','error','Không')],
    refs=('find_gm65_port',), notes=('Ưu tiên by-id để reboot không đổi nhầm scanner sang thiết bị tty khác.',))

diagram('labels', 'product_labels.py: bảng nhãn V2', 'pi/product_labels.py',
        'Bảng nhãn độc lập, không import engine hoặc camera của bản cũ.', [
    'CLASS_NAMES_11: 10 sản phẩm + tay theo thứ tự index',
    'Main truyền danh sách cho ProductDetector CAM0',
    'So sánh thứ tự nhãn model CAM2 với danh sách',
    'class_id → label; tay là bằng chứng, không là SKU',
    'Mapping barcode + catalog → tên món / backend_class'
], notes=('Không sửa thứ tự labels để chữa nhận diện nhầm khi chưa kiểm metadata của model.',
          'Module nhãn chỉ chứa dữ liệu; không kéo dependency của các runner cũ.'))

diagram('preview', 'fusion_preview.py: màn hình debug', 'pi/fusion_preview.py',
        'Hiển thị LIVE và snapshot AI đã tính; không chạy thêm inference.', [
    'begin_event(): gắn snapshot với event_id hiện tại',
    'cart_sample() / gate_sample(): lưu ảnh và detections đã infer',
    'confirmed(): ghi giao dịch gần nhất backend accepted',
    'render(): ghép LIVE, bbox snapshot, tuổi ảnh, trạng thái',
    'show(): cv2.imshow; reset_session() xóa bằng chứng phiên cũ'
], refs=('PreviewState.begin_event','PreviewState.cart_sample','PreviewState.gate_sample',
          'PreviewState.confirmed','PreviewState.render','PreviewState.show'), notes=(
        'LAST CONFIRMED là giao dịch trước, không phải sản phẩm đang nằm trong DETECTED hiện tại.',
        'AI SNAPSHOT 20 s ago không có nghĩa camera đứng: đó là tuổi lần infer/snapshot gần nhất.',
        'GLib/QStandardPaths là cảnh báo UI; nguyên nhân không ADD phải tìm trong EVENT/notice/cân/bằng chứng.'))

diagram('files-config', 'Các file dữ liệu firmware', 'pi/ai_10products_mapping.json',
        'Ba nhóm dữ liệu phải nhất quán: model class, barcode catalog và hiệu chuẩn HX711.', [
    'models/*.tflite: trọng số, input/output, metadata nhãn',
    'ai_10products_mapping.json: barcode → model_class',
    'Backend catalog: barcode → tên, giá, backend_class',
    'BackendClient.connect(): nối catalog với class model',
    'hx711_calibration.json: DT23, SCK24, factor -208,674',
    'data/fusion_pending.sqlite3: payload chưa có kết quả rõ'
], notes=(
        'Tên món hiển thị lấy từ catalog backend, không phải ghi trực tiếp vào model.',
        'Một class ánh xạ nhiều barcode tạo ambiguous_sku: AI chưa đủ để chọn SKU, cần GM65.',
        'Không xóa file pending để bỏ qua lỗi mạng nếu chưa biết backend đã áp dụng event hay chưa.'))

diagram('api', 'backend/main.py: HTTP API', 'backend/main.py',
        'Phần server nhận request từ Pi/frontend và gọi domain logic của Database.', [
    'lifespan(): initialize database, start ThingsBoardWorker',
    'Frontend tạo/chọn phiên qua API; Pi GET /sessions/active',
    'GET /products và /cart: catalog và snapshot',
    'POST /cart/decisions: CartDecisionIn kiểm dữ liệu',
    'database.process_cart_decision(): kiểm/ghi giao dịch',
    'Trả accepted/rejected + reasons + cart + client_event_id',
    'Frontend lấy cart cùng session; shutdown dừng telemetry worker'
], refs=('lifespan','CartDecisionIn'), notes=(
        'Đây là server, không chạy trong process firmware Pi.',
        'API realtime/status trong BAN_GIAO_FRONTEND_REALTIME.md là đề xuất tích hợp nếu chưa có route tương ứng; không dùng như bằng chứng đang có SSE.'))

diagram('database', 'backend/database.py: quyết định giỏ thật', 'backend/database.py',
        'Xử lý một quyết định trong transaction DB; dùng event_id chống áp dụng lặp.', [
    ('begin','process_cart_decision(): bắt đầu transaction'),
    ('dup','client_event_id đã xử lý?', 'decision'),
    ('cached','Trả response lưu trước đó, duplicate=True','terminal'),
    ('verify','Kiểm session active, SKU, mode, AI, hướng cân, REMOVE có món'),
    ('accept','Không có reasons?', 'decision'),
    ('mutate','ADD +1 / REMOVE -1; xóa dòng khi số lượng về 0'),
    ('reject','Rejected: quantity_delta=0; giữ cart'),
    ('record','Ghi cart_event + snapshot + telemetry outbox'),
    ('commit','Lưu response theo client_event_id; commit; trả cart','terminal')
], [('begin','dup',''),('dup','cached','Có'),('dup','verify','Không'),('verify','accept',''),
    ('accept','mutate','Có'),('accept','reject','Không'),('mutate','record',''),
    ('reject','record',''),('record','commit','')], refs=('Database.process_cart_decision',
    'Database.latest_active_session','Database.cart_snapshot','Database._queue_telemetry'), notes=(
        'AI confidence server mặc định 0,80 nhưng có thể đổi qua env; Pi vẫn có ngưỡng CAM0/CAM2 riêng.',
        'Pi có HX711 gửi fusion cho AI và barcode_only cho GM65. Server kiểm dung sai SQL cho fusion và barcode_only có HX711 delta; client vision-only cũ không có delta giữ hành vi cũ.',
        'latest_active_session lấy phiên active mới nhất. Việc Pi theo phiên không tự dọn tất cả phiên active cũ.'))

diagram('server-config', 'backend/config.py: cấu hình server', 'backend/config.py',
        'Đọc .env và environment; cung cấp Settings cho API, DB và ThingsBoard.', [
    'load_env_file(): đọc .env nếu tồn tại; không ghi đè env đã có',
    'get_settings(): chọn DATABASE_URL / PostgreSQL / SQLite',
    'Đọc SMARTCART_AI_THRESHOLD, mặc định 0,80',
    'Đọc ThingsBoard URL/token/enabled/chu kỳ',
    'Trả Settings cho main.py và ThingsBoardWorker'
], refs=('load_env_file','get_settings','Settings'), notes=(
        'Không nhúng mật khẩu/token vào firmware hoặc tài liệu. Server có cấu hình riêng với CLI trên Pi.',))

diagram('telemetry', 'backend/thingsboard.py: telemetry nền', 'backend/thingsboard.py',
        'Outbox server gửi ThingsBoard độc lập với đường xác nhận giỏ.', [
    ('start','ThingsBoardWorker.start(): thread nền'),
    ('enabled','configured: enabled và có token?', 'decision'),
    ('wait','Đợi sync interval'),
    ('rows','sync_once(): lấy các outbox đến hạn'),
    ('send','send_telemetry_json(): HTTP POST ThingsBoard'),
    ('ok','Gửi thành công?', 'decision'),
    ('sent','mark_outbox_sent()'),
    ('retry','mark_outbox_retry(): attempts/error; giữ bản ghi')
], [('start','enabled',''),('enabled','wait','Không'),('enabled','rows','Có'),
    ('rows','send',''),('send','ok',''),('ok','sent','Có'),('ok','retry','Không'),
    ('sent','wait',''),('retry','wait',''),('wait','enabled','Lặp')],
    refs=('ThingsBoardWorker._run','ThingsBoardWorker.sync_once','ThingsBoardClient.send_telemetry_json'), notes=(
        'Không cần chờ ThingsBoard gửi xong mới accepted giỏ. DB đã ghi telemetry outbox cùng giao dịch.',
        'Outbox server và pending SQLite trên Pi là hai hàng đợi khác nhau, ở hai máy/process khác nhau.'))


def symbols(path):
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    found = {}
    def walk(body, prefix=''):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                found[name] = node.lineno
                walk(node.body, name + '.')
    walk(tree.body)
    return found


SYMBOLS = {str(path.relative_to(ROOT)).replace('\\', '/'): symbols(path)
           for folder in ('pi', 'backend') for path in (ROOT / folder).glob('*.py')}


def ref_link(file, symbol):
    if symbol in SYMBOLS.get(file, {}):
        return f'[{symbol}]({(ROOT / file).as_posix()}:{SYMBOLS[file][symbol]})'
    candidates = [other for other, rows in SYMBOLS.items() if symbol in rows]
    if len(candidates) != 1:
        raise ValueError(f'Unresolved function {file}: {symbol}, {candidates}')
    other = candidates[0]
    return f'[{symbol}]({(ROOT / other).as_posix()}:{SYMBOLS[other][symbol]})'


def mermaid(item):
    lines = ['```mermaid', 'flowchart TD']
    for node in item['nodes']:
        label = node['label'].replace('"', '&quot;')
        left, right = ('{', '}') if node['shape'] == 'decision' else ('([', '])') if node['shape'] == 'terminal' else ('[', ']')
        lines.append(f'    s_{node["id"]}{left}"{label}"{right}')
    for start, end, label in item['edges']:
        edge = f' -->|"{label}"| ' if label else ' --> '
        lines.append(f'    s_{start}{edge}s_{end}')
    return '\n'.join(lines + ['```'])


def build(docs_only=False):
    for item in DIAGRAMS:
        ids = [node['id'] for node in item['nodes']]
        assert len(ids) == len(set(ids)), item['key']
        for source, target, label in item['edges']:
            assert source in ids and target in ids, (item['key'], source, target)
        item['source_refs'] = [ref_link(item['file'], ref) for ref in item['refs']]
    assert len({d['key'] for d in DIAGRAMS}) == len(DIAGRAMS)
    (OUT / 'firmware_flowcharts.json').write_text(
        json.dumps(DIAGRAMS, ensure_ascii=False, indent=2), encoding='utf-8')
    intro = (OUT / 'firmware_guide_intro.md').read_text(encoding='utf-8')
    inventory = (OUT / 'firmware_guide_inventory.md').read_text(encoding='utf-8')
    sections = []
    for index, item in enumerate(DIAGRAMS, 1):
        refs = '\n\n**Mở code tại:** ' + ' · '.join(item['source_refs']) if item['refs'] else ''
        notes = '\n\n**Cách đọc / điều kiện cần nhớ:**\n\n' + '\n'.join('- ' + n for n in item['notes']) if item['notes'] else ''
        sections.append(f'## {index}. {item["title"]}\n\n'
                        f'**File:** [{item["file"]}]({(ROOT / item["file"]).as_posix()})\n\n'
                        f'{item["purpose"]}{refs}\n\n{mermaid(item)}{notes}\n')
    toc = '\n'.join(f'{i}. {d["title"]}' for i, d in enumerate(DIAGRAMS, 1))
    guide = intro + '\n\n## Danh sách lưu đồ\n\n' + toc + '\n\n' + '\n'.join(sections) + '\n' + inventory
    checked = 0
    for link in re.findall(r'\]\(([^)]+)\)', guide):
        if not link.startswith(ROOT.as_posix()):
            continue
        match = re.fullmatch(r'(.*?)(?::([0-9]+))?', link)
        source = Path(match.group(1))
        assert source.is_file(), link
        if match.group(2):
            assert int(match.group(2)) <= len(source.read_text(encoding='utf-8-sig').splitlines()), link
        checked += 1
    (OUT / 'LUU_DO_FIRMWARE_V2.md').write_text(guide, encoding='utf-8')
    if not docs_only:
        template = (OUT / 'firmware-flowcharts.template.html').read_text(encoding='utf-8')
        assert template.count('__FLOWCHART_DATA__') == 1
        # Literal HTML is maintained in a template file, not an inline shell string.
        rendered = template.replace('__FLOWCHART_DATA__', json.dumps(DIAGRAMS, ensure_ascii=False))
        VIZ.mkdir(parents=True, exist_ok=True)
        (VIZ / 'firmware-flowcharts.html').write_text(rendered, encoding='utf-8')
    print(f'Built {len(DIAGRAMS)} diagrams; all edge endpoints, {sum(len(d["refs"]) for d in DIAGRAMS)} function references, and {checked} code links verified.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Build V2 learning flowcharts')
    parser.add_argument('--docs-only', action='store_true', help='Update Markdown/JSON without changing conversation preview')
    build(parser.parse_args().docs_only)

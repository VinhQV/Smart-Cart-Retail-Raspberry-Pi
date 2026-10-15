"""Log trinh bay ngan bang tieng Viet; log ky thuat chi bat khi chan doan."""
import re
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path


REASONS = {
    "multiple_or_conflicting_items": "Hai camera nhận diện mâu thuẫn hoặc có nhiều sản phẩm; giỏ chưa cập nhật.",
    "basket_baseline_unavailable": "Chưa xác nhận được ảnh giỏ trước thao tác.",
    "cam0_before_unavailable_add": "Chưa xác nhận được ảnh giỏ trước thao tác.",
    "cam2_add_identity_unconfirmed": "Camera ngang chưa xác nhận được sản phẩm.",
    "cam2_outward_unconfirmed": "Chưa xác nhận được sản phẩm lấy ra.",
    "weight_unavailable": "Chưa có số cân ổn định; giỏ chưa cập nhật.",
    "weight_out_of_tolerance": "Cân đo không khớp trọng lượng chuẩn của sản phẩm.",
    "product_weight_missing": "Sản phẩm chưa có trọng lượng chuẩn trên máy chủ.",
    "product_weight_invalid": "Thông số trọng lượng sản phẩm không hợp lệ.",
    "weight_direction_mismatch": "Hướng thay đổi cân không khớp thao tác.",
    "weight_invalid": "Số cân đo không hợp lệ.",
    "not_a_clean_single_add": "Ảnh giỏ chưa xác nhận đúng một sản phẩm mới.",
    "hand_or_clipped_cart_item": "Ảnh giỏ còn tay hoặc sản phẩm bị cắt khỏi khung hình.",
    "cart_hand_present": "Ảnh giỏ còn tay; chờ ảnh không bị che.",
    "clipped_cart_item": "Sản phẩm cần xác nhận bị cắt khỏi khung hình.",
    "weak_or_different_identity": "Ảnh chưa xác nhận cùng sản phẩm ở ngưỡng yêu cầu.",
    "stale_or_wrong_passage_frame": "Ảnh không còn mới hoặc không thuộc đúng lượt thao tác.",
    "fast_evidence_unavailable": "Chưa có đủ ảnh hợp lệ cho đường thêm nhanh.",
    "live_not_ready": "Đường thêm nhanh chưa đủ bằng chứng hợp lệ.",
    "before_does_not_match_locked_stock": "Số lượng thấy trong giỏ chưa khớp phiên mua hàng.",
    "different_item_at_gate": "Hai camera nhận diện khác sản phẩm; cần kiểm tra lại.",
    "weight_delta_changed_during_ai": "Cân thay đổi trong lúc xử lý; cần kiểm tra lại.",
    "weight_unstable_or_stale_during_ai": "Cân chưa có số đo ổn định mới; cần kiểm tra lại.",
    "camera_restarted_during_ai": "Camera vừa kết nối lại; cần kiểm tra ảnh mới.",
    "cart_confirmation_disagree": "Hai ảnh giỏ nhận diện không nhất quán; cần kiểm tra bổ sung.",
    "remove_not_in_cart": "Sản phẩm lấy ra không thuộc giỏ của phiên hiện tại.",
    "remove_outward_unknown": "Chưa xác nhận được sản phẩm lấy ra.",
    "remove_camera_conflict": "Bằng chứng lấy hàng từ hai camera không khớp.",
    "hidden_item_not_locked": "Giỏ vật lý không khớp giỏ trên máy chủ.",
    "cart_camera_disagreement": "Số lượng trên camera không khớp giỏ máy chủ.",
    "cart_already_matches_basket": "Sản phẩm đã được ghi nhận; không cộng hoặc trừ lặp.",
    "backend_rejected": "Máy chủ từ chối giao dịch; giỏ chưa cập nhật.",
    "product_at_rim_but_basket_unconfirmed": "Thấy sản phẩm ở mép giỏ nhưng chưa xác nhận được thay đổi trong giỏ.",
    "scan_class_mismatch": "Mã vừa quét không khớp sản phẩm cần xác nhận.",
    "scan_unknown_barcode": "Mã vừa quét chưa có trong danh mục sản phẩm.",
    "scan_not_in_cart": "Mã vừa quét không thuộc giỏ của phiên hiện tại.",
    "scan_product_unavailable": "Mã vừa quét chưa có trong danh mục sản phẩm.",
    "scan_valid_waiting_weight": "Đã nhận mã; chờ xác nhận cân và vị trí sản phẩm.",
    "scan_weight_rejected": "Cân sau quét không khớp sản phẩm; vẫn giữ khóa.",
    "waiting GM65": "Hệ thống đang khóa; vui lòng quét mã sản phẩm.",
    "return scanned product to cart": "Hãy đặt lại sản phẩm đã quét vào giỏ.",
    "lift product, scan, return it": "Hãy lấy sản phẩm ra quét rồi đặt lại vào giỏ.",
    "keep scanned product outside cart": "Hãy giữ sản phẩm đã lấy ra ở ngoài giỏ.",
    "waiting stable scale": "Chờ cân ổn định; vẫn giữ khóa.",
    "waiting weight reference": "Chưa có mốc cân để xác nhận sản phẩm.",
    "waiting ToF CLEAR": "Hãy bỏ tay khỏi vùng cảm biến.",
    "waiting backend": "Chờ máy chủ xác nhận giao dịch.",
    "tof_changed_during_ai": "Có thao tác mới trong lúc xử lý; cần kiểm tra lại.",
    "camera_unavailable_during_ai": "Camera chưa có ảnh mới; cần kiểm tra lại.",
    "Timeout": "Kết nối máy chủ quá thời gian chờ; hệ thống sẽ thử lại.",
    "timeout": "Kết nối hoặc cảm biến quá thời gian chờ.",
    "Connection": "Chưa kết nối được máy chủ; hệ thống sẽ thử lại.",
    "HX711": "Không đọc được cân; kiểm tra kết nối và hiệu chuẩn.",
    "ToF": "Không đọc được cảm biến khoảng cách; kiểm tra kết nối.",
    "camera": "Camera chưa hoạt động; kiểm tra kết nối.",
    "No such file": "Không tìm thấy tệp cần thiết; kiểm tra đường dẫn cấu hình hoặc model.",
    "class order": "Thứ tự nhãn của hai model không khớp.",
}


def vietnamese_reason(text):
    if "VL53" in text or "I2C" in text:
        return "Không đọc được cảm biến khoảng cách; kiểm tra kết nối."
    for code, message in REASONS.items():
        if code in text:
            return message
    return "Chưa đủ điều kiện xác nhận; giỏ chưa cập nhật."


@contextmanager
def diagnostic_stage(description):
    """Giu nguyen exception va ghi buoc that bai de chan doan khoi dong."""
    try:
        yield
    except Exception as exc:
        exc.add_note("Bước khởi động: " + description)
        raise


def fatal_error_reason(exc):
    """Loi dung chuong trinh khong phai la thieu bang chung giao dich."""
    if isinstance(exc, FileNotFoundError):
        name = Path(exc.filename).name if exc.filename else "cần thiết"
        return f"Không tìm thấy tệp {name}; kiểm tra đường dẫn."
    if isinstance(exc, ImportError):
        name = getattr(exc, "name", None)
        return (f"Thiếu thư viện {name}; kiểm tra môi trường Python."
                if name else "Không nạp được thư viện; kiểm tra môi trường Python.")
    if isinstance(exc, PermissionError):
        return "Không có quyền truy cập tệp hoặc thiết bị."
    text = str(exc)
    model_errors = {
        "thieu metadata": "Model thiếu thông tin nhãn; chưa thể xác minh model.",
        "metadata.json": "Model thiếu tệp thông tin nhãn; chưa thể xác minh model.",
        "Metadata qua lon": "Thông tin nhãn model vượt giới hạn cho phép.",
        "Thu tu/so nhan": "Thứ tự hoặc số nhãn model không khớp danh mục sản phẩm.",
        "class order": "Thứ tự nhãn của hai model không khớp.",
        "Kich thuoc input": "Kích thước đầu vào model không khớp thông tin đi kèm.",
        "Metadata imgsz": "Kích thước đầu vào model không khớp thông tin đi kèm.",
        "Can YOLO detect raw output": "Định dạng model không phù hợp bộ giải mã YOLO hiện tại.",
        "Can model 1 input": "Model phải có một đầu vào và một đầu ra YOLO thô.",
        "Can 1 input": "Model phải có một đầu vào và một đầu ra YOLO thô.",
        "Input phai": "Model phải nhận ảnh với kích thước lô bằng một.",
        "Input shape": "Kích thước đầu vào model chưa được hỗ trợ.",
        "Can model RGB": "Model phải nhận ảnh màu RGB vuông.",
        "Can ai-edge-litert": "Thiếu thư viện LiteRT; kiểm tra môi trường Python.",
    }
    for code, message in model_errors.items():
        if code in text:
            return message
    reason = vietnamese_reason(text)
    if reason != "Chưa đủ điều kiện xác nhận; giỏ chưa cập nhật.":
        return reason
    return "Có lỗi phần mềm chưa được phân loại; cần xem chi tiết chẩn đoán."


def report_fatal_error(exc, diagnostic_path, stream=None):
    """Hai dong ngan tren man hinh; traceback day du luu vao tep cuc bo."""
    stream = stream if stream is not None else sys.stdout
    diagnostic_path = Path(diagnostic_path)
    frames = traceback.extract_tb(exc.__traceback__)
    location = (f" tại {Path(frames[-1].filename).name}:{frames[-1].lineno}"
                if frames else "")
    stage = next((note.removeprefix("Bước khởi động: ")
                  for note in reversed(getattr(exc, "__notes__", ()))
                  if note.startswith("Bước khởi động: ")), None)
    detail = "Chạy lại với --technical-log để xem nguyên nhân đầy đủ."
    try:
        diagnostic_path.parent.mkdir(parents=True, exist_ok=True)
        diagnostic_path.write_text("".join(traceback.format_exception(exc)), encoding="utf-8")
        detail = f"Chi tiết: {diagnostic_path}."
    except OSError:
        # Loi luu log khong duoc che mat loi goc.
        detail = "Không lưu được tệp lỗi. " + detail
    print("LỖI | " + (f"{stage}. " if stage else "Hệ thống dừng. ") +
          fatal_error_reason(exc), file=stream, flush=True)
    print(f"CHẨN ĐOÁN | {type(exc).__name__}{location}. {detail}",
          file=stream, flush=True)


class VietnameseConsole:
    """Loc log firmware cu thanh dong ngan; khong tac dong logic giao dich."""

    def __init__(self, stream):
        self.stream = stream
        self.buffers = {}
        self.guard = threading.Lock()
        self.last = None
        self.events = {}
        self.counter = 0

    @property
    def encoding(self):
        return getattr(self.stream, "encoding", "utf-8")

    def flush(self):
        self.stream.flush()

    def write(self, text):
        with self.guard:
            thread = threading.get_ident()
            pending = self.buffers.get(thread, "") + text
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                rendered = self.render(line.strip())
                if rendered and rendered != self.last:
                    self.stream.write(time.strftime("%H:%M:%S") + " | " + rendered + "\n")
                    self.last = rendered
            self.buffers[thread] = pending
        return len(text)

    def render(self, line):
        match = re.match(r"EVENT (\S+) \| (.*)", line)
        prefix = ""
        if match:
            key, line = match.groups()
            if key not in self.events:
                self.counter += 1
                self.events[key] = self.counter
                if len(self.events) > 64:
                    del self.events[next(iter(self.events))]
            prefix = f"Giao dịch {self.events[key]} | "
        message = None
        if line.startswith(("PHIÊN | ", "ĐIỀU KHIỂN | ")):
            message = line
        elif " | GM65 | " in line:
            message = ("Máy quét mã đã sẵn sàng." if "San sang" in line else
                       "LỖI | Máy quét mã chưa kết nối; đang thử lại.")
        elif " | TU CHOI | " in line:
            message = "LỖI | Cần quét mã vạch sản phẩm; không dùng liên kết hoặc mã QR."
        elif " | BO QUA | " in line:
            message = "Đã bỏ qua lần quét mã lặp quá nhanh."
        elif line.startswith("ONLINE V2"):
            message = "HỆ THỐNG | SmartCart V2 đã kết nối máy chủ."
        elif line.startswith("SESSION CHANGED"):
            message = "PHIÊN | Đã đổi phiên; kiểm tra giỏ trống trước khi mua."
        elif line.startswith("s=cart"):
            message = "ĐIỀU KHIỂN | s: xem giỏ; C: hủy giao dịch lỗi, mở khóa; q: dừng; Ctrl+C: tạo giỏ mới."
        elif line.startswith("CART | "):
            message = "GIỎ | " + line[7:].replace("empty", "trống")
        elif line.startswith("ToF ENTER"):
            message = "Đang kiểm tra thao tác bỏ hoặc lấy hàng."
        elif line.startswith("HX711 AFTER"):
            delta = re.search(r"delta ([+-][\d.]+) g", line)
            if delta:
                message = f"Cân ổn định: {delta[1]} g."
        elif line.startswith("HX711 LOST"):
            message = "CÂN | Chưa có tín hiệu cân mới; đang thử phục hồi."
        elif line.startswith("HX711 RESTORED"):
            message = "CÂN | Đã có tín hiệu trở lại; chờ cân ổn định."
        elif line.startswith("XÁC NHẬN | "):
            message = line.split(" | giỏ:")[0]
        elif " LATENCY | " in line:
            values = dict(re.findall(r"CLEAR->(decision|backend) ([\d.]+)s", line))
            if "backend" in values:
                message = f"THỜI GIAN | Từ lúc tay rời vùng cảm biến: quyết định {values.get('decision', '?')} giây; xác nhận {values['backend']} giây."
        elif line.startswith(("FAST ADD | confirmed", "EARLY ADD")):
            message = "Đủ điều kiện thêm nhanh; chờ máy chủ xác nhận."
        elif line.startswith("LIVE ADD | waiting_cart_confirmation"):
            message = "Cân khớp nhiều sản phẩm; đang kiểm tra thêm một ảnh giỏ."
        elif line.startswith("ADD 2/3 | "):
            message = line
        elif line.startswith(("FAST ADD WAIT WEIGHT", "FUSION WAIT WEIGHT")):
            message = "Chờ số cân ổn định mới; chưa gửi giao dịch."
        elif line.startswith("ADD FALLBACK"):
            message = "Kiểm tra bổ sung | " + vietnamese_reason(line)
        elif line.startswith("CAM0 GEOMETRY | "):
            message = "ẢNH | " + line.removeprefix("CAM0 GEOMETRY | ")
        elif line.startswith("GM65 ĐÚNG MÃ"):
            message = "Đã nhận đúng mã; chờ xác nhận vị trí sản phẩm."
        elif line.startswith("GM65 REMOVE SỚM"):
            message = "Mã thuộc giỏ, cân giảm khớp; xác nhận xóa bằng GM65, không chờ AI."
        elif line == "scan_buffered_for_current_event":
            message = "Đã nhận mã; chờ cân ổn định để xác định thao tác."
        elif line.startswith("GM65 LOCK"):
            message = vietnamese_reason(line)
        elif line.startswith("GM65 UNLOCK"):
            message = "Đã mở khóa; sẵn sàng cho giao dịch mới."
        elif line.startswith(("FAST ADD RECHECK", "FUSION RECHECK")):
            message = "CẢNH BÁO | " + vietnamese_reason(line)
        elif "SQL WEIGHT REJECT" in line:
            delta = re.search(r"delta ([+-]?[\d.]+)g", line)
            expected = re.search(r"expected ([\d.]+)g", line)
            message = (f"LỖI | Cân đo {float(delta[1]):.1f} g; chuẩn {float(expected[1]):.1f} g; chưa xác nhận."
                       if delta and expected else "LỖI | Cân đo không khớp trọng lượng chuẩn.")
        elif line.startswith(("CHƯA XÁC NHẬN", "CẢNH BÁO", "KHÔNG GỬI")):
            message = "CẢNH BÁO | " + vietnamese_reason(line)
            if "Hãy quét GM65" in line:
                message += " Vui lòng quét GM65."
        elif line.startswith(("BACKEND PENDING", "SUBMIT", "SESSION UNAVAILABLE")):
            message = "LỖI | Chưa có xác nhận máy chủ; tạm dừng giao dịch và thử lại."
        elif line.startswith("FRONTEND GM65 PENDING"):
            message = "LỖI | Chưa đồng bộ cảnh báo lên ứng dụng; đang thử lại."
        elif line.startswith("FRONTEND GM65 | detected="):
            message = "ỨNG DỤNG | " + ("Đã bật cảnh báo." if "detected=True" in line else "Đã tắt cảnh báo.")
        elif line.startswith("CAMERA PAUSED"):
            message = "LỖI | Camera mất kết nối; giao dịch tạm dừng."
        elif line.startswith("CAMERA RESTORED"):
            message = "Camera đã kết nối lại; chờ ảnh mới."
        elif line.startswith("CATALOG UNAVAILABLE"):
            message = "LỖI | Chưa tải được danh mục mới; đang giữ dữ liệu gần nhất."
        elif line.startswith("SQL WEIGHT CONFIG REQUIRED"):
            message = "LỖI | Danh mục còn sản phẩm thiếu thông số trọng lượng hợp lệ."
        elif line.startswith("SQL CATALOG CHANGE"):
            message = "Danh mục trọng lượng vừa thay đổi trên máy chủ."
        elif line.startswith("CTRL+C RESET FAILED"):
            message = "LỖI | Chưa xác nhận được việc tạo giỏ mới trên máy chủ."
        elif line.startswith("CTRL+C RESET OK"):
            message = "Đã tạo giỏ mới và tắt cảnh báo. Phiên sau sẽ kiểm tra cân 0 g ±10 g."
        elif line.startswith("CTRL+C |"):
            message = "Đang dừng hệ thống và tạo giỏ mới."
        elif "ToF STUCK" in line:
            message = "LỖI | Vùng ToF bị chắn liên tục; hãy bỏ tay hoặc vật cản ra."
        elif line.startswith("KẾT THÚC"):
            message = "Không có thay đổi sản phẩm được xác nhận."
        elif match and re.fullmatch(r"[a-z_]+", line):
            message = "CẢNH BÁO | " + vietnamese_reason(line)
        return prefix + message if message else None

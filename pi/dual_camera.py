"""USB + CSI capture and conservative single-item fusion. No cart writes."""
from dataclasses import dataclass
import glob
import math
import threading
import time


def fuse_views(usb, csi):
    """Two views are evidence of ONE presented item, not two cart items."""
    if any(not label or not math.isfinite(score) or not 0 <= score <= 1
           for label, score in list(usb)+list(csi)):
        raise ValueError('Ket qua AI khong hop le')
    if len(usb) > 1 or len(csi) > 1:
        raise ValueError('Nhieu mon trong vung xac minh cua mot camera')
    if usb and csi:
        if usb[0][0] != csi[0][0]:
            raise ValueError('USB/CSI nhan khac mon; khong tu chon camera tu tin hon')
        return [(usb[0][0], min(usb[0][1], csi[0][1]))]
    return list(usb or csi)


@dataclass(frozen=True)
class Packet:
    sequence: int
    stamp: float
    frame: object


def valid_pair(a, b, now, last=(0, 0), max_age=1., max_skew=.35):
    if a is None or b is None:
        return False
    return (a.sequence > last[0] and b.sequence > last[1]
            and 0 <= now-a.stamp <= max_age and 0 <= now-b.stamp <= max_age
            and abs(a.stamp-b.stamp) <= max_skew)


class USB:
    def __init__(self, source, width, height, pixel_format='MJPG', fps=20):
        import cv2
        if source == 'auto':
            candidates = sorted(glob.glob('/dev/v4l/by-id/usb-*-video-index0'))
            if len(candidates) != 1:
                raise RuntimeError('USB auto can dung 1 camera USB; chi ro --camera /dev/v4l/by-id/usb-...-video-index0')
            source = candidates[0]
        # Never fall back to another /dev/video node (could be CSI/codec).
        self.device = cv2.VideoCapture(int(source) if source.isdigit() else source, cv2.CAP_V4L2)
        if not self.device.isOpened():
            self.device.release()
            raise RuntimeError('Khong mo USB '+source)
        if pixel_format not in ('MJPG', 'YUYV'):
            self.device.release()
            raise ValueError('USB pixel format phai la MJPG hoac YUYV')
        self.device.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*pixel_format))
        self.device.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.device.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.device.set(cv2.CAP_PROP_FPS, fps)
        self.device.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        actual_fourcc = int(self.device.get(cv2.CAP_PROP_FOURCC))
        actual_format = ''.join(chr((actual_fourcc >> (8 * index)) & 255)
                                for index in range(4))
        print(
            f'CAMERA MODE | request={pixel_format} {width}x{height}@{fps:g} '
            f'| actual={actual_format} '
            f'{int(self.device.get(cv2.CAP_PROP_FRAME_WIDTH))}x'
            f'{int(self.device.get(cv2.CAP_PROP_FRAME_HEIGHT))}@'
            f'{self.device.get(cv2.CAP_PROP_FPS):g}',
            flush=True,
        )

    def read(self):
        ok, frame = self.device.read()
        if not ok or frame is None or not frame.size:
            raise RuntimeError('USB khong tra anh')
        return frame

    def close(self):
        self.device.release()


class CSI:
    def __init__(self, index, width, height):
        try:
            from picamera2 import Picamera2
        except ImportError as exc:
            raise RuntimeError('Thieu Picamera2/libcamera; xem DUAL_CAMERA.md') from exc
        info = Picamera2.global_camera_info()
        if index < 0 or index >= len(info) or 'usb' in str(info[index].get('Id', '')).lower():
            raise RuntimeError('CSI index khong hop le; xem --list-cameras')
        self.device = Picamera2(index)
        try:
            # Picamera2 RGB888 yields BGR bytes for OpenCV (official manual).
            self.device.configure(self.device.create_video_configuration(
                main={'size': (width, height), 'format': 'RGB888'},
                controls={'FrameRate': 20}, buffer_count=4, queue=False))
            self.device.start()
        except Exception:
            self.device.close()
            raise

    def read(self):
        return self.device.capture_array('main')

    def close(self):
        try:
            self.device.stop()
        finally:
            self.device.close()


class CaptureWorker:
    """Capture continuously; inference never accumulates a FIFO of old frames.

    Timestamp is software arrival time, NOT hardware stereo synchronization.
    Blocking driver calls stay in a daemon worker so terminal remains usable.
    """
    def __init__(self, device, name):
        # Ownership transfers here only after both devices opened successfully.
        self.device, self.name = device, name
        self.lock, self.stop_event = threading.Lock(), threading.Event()
        self.packet, self.error, self.sequence = None, 'Dang mo '+name, 0
        self.thread = threading.Thread(target=self.run, name=name, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while not self.stop_event.is_set():
                frame = self.device.read()
                if frame is None or not frame.size:
                    raise RuntimeError('Anh rong')
                with self.lock:
                    self.sequence += 1
                    self.packet = Packet(self.sequence, time.monotonic(), frame)
                    self.error = None
                if self.sequence == 1:
                    print('CAMERA READY | '+self.name+' | Da nhan frame dau tien',flush=True)
        except Exception as exc:
            with self.lock:
                self.packet, self.error = None, self.name+': '+str(exc)+'; q va khoi dong lai'
        finally:
            # No automatic reopen from worker threads: libcamera acquisition and
            # global manager initialization belong to serialized startup.
            try:
                self.device.close()
            except Exception:
                pass

    def snapshot(self):
        with self.lock:
            return self.packet, self.error

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=.5)


class DualCamera:
    def __init__(self, args):
        self.usb = self.csi = None
        csi_device = usb_device = None
        try:
            # Initialize libcamera on the main thread, BEFORE OpenCV owns USB.
            print('CAMERA OPEN | CSI truoc, tren main thread',flush=True)
            csi_device = CSI(args.csi_index, args.width, args.height)
            print('CAMERA OPEN | CSI OK; dang mo USB',flush=True)
            usb_device = USB(args.camera, args.width, args.height)
            print('CAMERA OPEN | USB OK; bat dau 2 luong doc anh',flush=True)
            self.csi = CaptureWorker(csi_device, 'CSI')
            csi_device = None
            self.usb = CaptureWorker(usb_device, 'USB')
            usb_device = None
        except Exception as exc:
            for worker in (self.usb,self.csi):
                if worker is not None:
                    worker.close()
            for device in (usb_device,csi_device):
                if device is not None:
                    try:
                        device.close()
                    except Exception:
                        pass
            raise RuntimeError('Khoi tao dual that bai (khong tu lap mo camera): '+str(exc)) from exc
        self.last = (0, 0)
        self.max_skew = args.max_camera_skew

    def health_error(self, now):
        for reader in (self.usb, self.csi):
            packet, error = reader.snapshot()
            if error:
                return error
            if packet is None or now-packet.stamp > 1.:
                return reader.name+': khong co anh moi trong 1 giay'
        return None

    def read_pair(self):
        a, ea = self.usb.snapshot()
        b, eb = self.csi.snapshot()
        if ea or eb or not valid_pair(a, b, time.monotonic(), self.last, max_skew=self.max_skew):
            return None
        self.last = (a.sequence, b.sequence)
        return a, b

    def close(self):
        self.usb.close()
        self.csi.close()


def list_cameras():
    print('USB:', glob.glob('/dev/v4l/by-id/usb-*-video-index0'))
    try:
        from picamera2 import Picamera2
        for index, info in enumerate(Picamera2.global_camera_info()):
            print('CSI/libcamera index', index, info)
    except ImportError:
        print('Picamera2 chua co trong Python hien tai; xem DUAL_CAMERA.md')

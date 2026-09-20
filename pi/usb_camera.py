"""Single USB capture. Never initializes CSI, Picamera2 or libcamera."""
import glob
import time
from dual_camera import USB, CaptureWorker


class USBCamera:
    MAX_FRAME_AGE = 3.0

    def __init__(self, args):
        device = USB(
            args.camera,
            args.width,
            args.height,
            getattr(args, 'pixel_format', 'MJPG'),
            getattr(args, 'fps', 20),
        )
        try:
            self.worker = CaptureWorker(device, 'USB')
        except Exception:
            device.close()
            raise
        self.last = 0

    def health_error(self, now):
        packet, error = self.worker.snapshot()
        # A temporarily slow camera is not a transaction failure.  Duplicate
        # and stale frames are already ignored by read_packet(), so stay quiet
        # and let the next fresh frame continue detection immediately.
        return error

    def read_packet(self):
        packet, error = self.worker.snapshot()
        if error or packet is None or packet.sequence <= self.last:
            return None
        if not 0 <= time.monotonic()-packet.stamp <= self.MAX_FRAME_AGE:
            return None
        self.last = packet.sequence
        return packet

    def close(self):
        self.worker.close()


def list_cameras():
    print('USB:', sorted(glob.glob('/dev/v4l/by-id/usb-*-video-index0')))

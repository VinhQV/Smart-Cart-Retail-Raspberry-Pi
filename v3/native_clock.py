"""ctypes bridge for the Pi 4 native 25-pulse HX711 transfer."""
import ctypes
import os
from pathlib import Path


class NativeFrameClock:
    def __init__(self, dt_pin, sck_pin, library=None):
        model_file = Path("/proc/device-tree/model")
        if not model_file.is_file() or "Raspberry Pi 4" not in model_file.read_text().rstrip("\0"):
            raise RuntimeError("Native HX711 clock currently supports Raspberry Pi 4 only")
        library = Path(library or Path(__file__).with_name("libhx711_native.so"))
        if not library.is_file():
            raise RuntimeError("Missing native HX711 library. Stop V3 then run: "
                               "bash v3/build_hx711_native.sh")
        self.lib = ctypes.CDLL(str(library), use_errno=True)
        self.lib.hx_open.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self.lib.hx_open.restype = ctypes.c_void_p
        self.lib.hx_close.argtypes = [ctypes.c_void_p]
        self.lib.hx_close.restype = None
        self.lib.hx_read_frame.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
                                         ctypes.POINTER(ctypes.c_uint64)]
        self.lib.hx_read_frame.restype = ctypes.c_int
        self.handle = self.lib.hx_open(dt_pin, sck_pin)
        if not self.handle:
            error = ctypes.get_errno()
            raise OSError(error, "Cannot map /dev/gpiomem: " + os.strerror(error))
        self.max_high_us = 0.

    def read_frame(self):
        if not self.handle:
            raise RuntimeError("Native HX711 clock is closed")
        value, duration = ctypes.c_uint32(), ctypes.c_uint64()
        result = self.lib.hx_read_frame(self.handle, ctypes.byref(value), ctypes.byref(duration))
        self.max_high_us = max(self.max_high_us, duration.value / 1000.)
        if result == 1:
            raise TimeoutError(f"Native HX711 clock overrun {duration.value/1000.:.0f}us")
        if result == 2:
            return None
        if result != 0:
            raise RuntimeError(f"Native HX711 transfer failed: {result}")
        return value.value

    def close(self):
        if self.handle:
            self.lib.hx_close(self.handle)
            self.handle = None

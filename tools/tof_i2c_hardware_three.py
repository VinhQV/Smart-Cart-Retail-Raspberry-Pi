#!/usr/bin/env python3
"""Standalone RAW test: three VL53L0X sensors over Pi 4 hardware I2C.

Stop V3, other raw tests and the XSHUT-hold script first. This tool configures
BCM2/3 as SDA1/SCL1 and uses pinctrl for XSHUT, matching the manual diagnostic.
It never imports or modifies the V3 transaction engine, model or calibration.
"""
import argparse
import math
import os
from pathlib import Path
import shutil
import subprocess
import time


class PinControl:
    def __init__(self):
        executable = shutil.which('pinctrl')
        if not executable:
            raise RuntimeError('Không tìm thấy pinctrl; chưa thay đổi GPIO')
        self.command = ([] if os.geteuid() == 0 else ['sudo']) + [executable]

    def configure_i2c(self):
        subprocess.run(self.command + ['set', '2,3', 'a0'], check=True)

    def set_level(self, gpio, high):
        subprocess.run(self.command + ['set', str(gpio), 'op', 'dh' if high else 'dl'], check=True)

    def show(self, gpios):
        subprocess.run(self.command + ['get', ','.join(map(str, gpios))], check=True)


def scan_addresses(i2c):
    for _ in range(20):
        if i2c.try_lock():
            try:
                return set(i2c.scan())
            finally:
                i2c.unlock()
        time.sleep(.01)
    raise RuntimeError('Không khóa được bus I2C để quét')


def initialize_sensors(i2c, gpios, set_level, sensor_factory, delay=time.sleep):
    for gpio in gpios:
        set_level(gpio, False)
    delay(.2)
    found = scan_addresses(i2c)
    print('I2C PHẦN CỨNG | cả 3 XSHUT LOW | '+
          (', '.join(f'0x{a:02X}' for a in sorted(found)) or 'không có thiết bị'), flush=True)
    if 0x29 in found:
        raise RuntimeError('0x29 vẫn trả lời qua I2C phần cứng khi cả 3 XSHUT LOW; '
                           'chưa thể cấp địa chỉ riêng. Cần xác định thiết bị đang trả lời 0x29.')
    sensors = []
    for number, gpio in enumerate(gpios, 1):
        set_level(gpio, True)
        delay(.2)
        if 0x29 not in scan_addresses(i2c):
            raise RuntimeError(f'ToF{number} BCM{gpio}: bật XSHUT nhưng không thấy 0x29')
        sensor = sensor_factory(i2c, io_timeout_s=2.)
        address = 0x2F + number
        sensor.set_address(address)
        found = scan_addresses(i2c)
        if address not in found or 0x29 in found:
            raise RuntimeError(f'ToF{number} BCM{gpio}: chưa xác nhận địa chỉ 0x{address:02X}; '
                               'có thể có nhiều thiết bị cùng địa chỉ')
        sensors.append(sensor)
        print(f'ToF{number} | XSHUT BCM{gpio} | I2C 0x{address:02X} OK', flush=True)
    return sensors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xshut', type=int, nargs=3, default=(17, 27, 22))
    parser.add_argument('--interval', type=float, default=.2)
    args = parser.parse_args(argv)
    if (len(set(args.xshut)) != 3 or any(p < 0 or p > 27 or p in (2, 3) for p in args.xshut)
            or not math.isfinite(args.interval) or args.interval < .05):
        parser.error('Cần 3 BCM riêng biệt, không dùng BCM2/3; interval >= 0.05 giây')
    model = Path('/proc/device-tree/model')
    if not model.is_file() or 'Raspberry Pi 4' not in model.read_text().rstrip('\0'):
        parser.error('Tool này dùng pinctrl ALT0 trên Raspberry Pi 4')
    controls = i2c = None
    status = 0
    try:
        import board
        import busio
        import adafruit_vl53l0x
        print('RAW 3 ToF | I2C PHẦN CỨNG /dev/i2c-1 | Ctrl+C để dừng', flush=True)
        controls = PinControl()
        for gpio in args.xshut:
            controls.set_level(gpio, False)
        controls.configure_i2c()
        i2c = busio.I2C(board.SCL, board.SDA)
        sensors = initialize_sensors(i2c, args.xshut, controls.set_level,
                                     adafruit_vl53l0x.VL53L0X)
        print('Đọc khoảng cách mm; 8190/8191 là chưa có khoảng cách hợp lệ.', flush=True)
        while True:
            values = []
            for number, sensor in enumerate(sensors, 1):
                try:
                    values.append(f'ToF{number}={sensor.range} mm')
                except (OSError, RuntimeError, TimeoutError) as exc:
                    values.append(f'ToF{number}=ERROR({exc})')
            print(' | '.join(values), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print('LỖI RAW PHẦN CỨNG | '+str(exc), flush=True)
        if controls:
            try:
                controls.show(args.xshut)
            except (OSError, subprocess.CalledProcessError):
                pass
        status = 1
    finally:
        if controls:
            for gpio in args.xshut:
                try:
                    controls.set_level(gpio, False)
                except (OSError, subprocess.CalledProcessError) as exc:
                    print(f'Không giữ được BCM{gpio} LOW khi thoát: {exc}', flush=True)
                    status = 1
        if i2c:
            i2c.deinit()
    return status


if __name__ == '__main__':
    raise SystemExit(main())

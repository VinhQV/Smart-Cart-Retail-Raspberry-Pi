"""Hardware-I2C diagnostic sequencing without touching GPIO."""
import contextlib
import importlib.util
import io
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1]/'tools/tof_i2c_hardware_three.py'
spec = importlib.util.spec_from_file_location('tof_i2c_hardware_three_test', path)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class Bus:
    def __init__(self, stray=False, missing=None):
        self.active = {17: False, 27: False, 22: False}
        self.addresses = {p: 0x29 for p in self.active}
        self.stray, self.missing, self.locked = stray, missing, False
        self.created = []

    def level(self, gpio, high):
        self.active[gpio] = high
        if not high:
            self.addresses[gpio] = 0x29

    def try_lock(self):
        if self.locked:
            return False
        self.locked = True
        return True

    def unlock(self):
        self.locked = False

    def scan(self):
        return {0x42} | ({0x29} if self.stray else set()) | {
            self.addresses[p] for p in self.active if self.active[p] and p != self.missing}

    def sensor(self, i2c, **kwargs):
        self.assert_one = [p for p in self.active if self.active[p] and self.addresses[p] == 0x29]
        assert len(self.assert_one) == 1
        gpio = self.assert_one[0]
        self.created.append(gpio)
        class Sensor:
            def set_address(_, address):
                self.addresses[gpio] = address
        return Sensor()


class InitializationTest(unittest.TestCase):
    def test_exactly_three_sensors_get_unique_addresses_with_other_i2c_device_present(self):
        bus = Bus()
        with contextlib.redirect_stdout(io.StringIO()):
            sensors = tool.initialize_sensors(bus, (17,27,22), bus.level, bus.sensor, lambda _: None)
        self.assertEqual(len(sensors), 3)
        self.assertEqual(bus.created, [17,27,22])
        self.assertEqual(bus.scan(), {0x30,0x31,0x32,0x42})
        self.assertFalse(bus.locked)

    def test_responder_while_all_low_blocks_assignment_instead_of_hiding_error(self):
        bus = Bus(stray=True)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, '0x29 vẫn trả lời'):
            tool.initialize_sensors(bus, (17,27,22), bus.level, bus.sensor, lambda _: None)
        self.assertFalse(any(bus.active.values()))
        self.assertFalse(bus.created)
        self.assertFalse(bus.locked)

    def test_missing_sensor_names_exact_gpio(self):
        bus = Bus(missing=27)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, 'ToF2 BCM27'):
            tool.initialize_sensors(bus, (17,27,22), bus.level, bus.sensor, lambda _: None)
        self.assertEqual(bus.created, [17])

    def test_failed_scan_releases_lock(self):
        bus = Bus()
        def fail():
            raise OSError('I2C transfer failed')
        bus.scan = fail
        with self.assertRaises(OSError):
            tool.scan_addresses(bus)
        self.assertFalse(bus.locked)


if __name__ == '__main__':
    unittest.main()

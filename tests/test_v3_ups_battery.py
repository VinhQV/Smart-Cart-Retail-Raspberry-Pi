from runtime_paths import PI_DIR
import sys
import unittest
sys.path.insert(0,str(PI_DIR.parent/'v3'))
from ups_battery import UPSBattery, percentage


class Bus:
    def __init__(self):
        self.locked=False;self.calls=[];self.raw=(1950 << 3)|2
    def try_lock(self):
        if self.locked:return False
        self.locked=True;return True
    def unlock(self):self.locked=False
    def writeto(self,address,data):
        assert self.locked
        self.calls.append((address,bytes(data)))
    def writeto_then_readfrom(self,address,register,data):
        assert self.locked
        self.calls.append((address,bytes(register)))
        raw=self.raw if register==b'\x02' else 0x399f
        data[:]=raw.to_bytes(2,'big')


class BatteryTest(unittest.TestCase):
    def test_voltage_formula_and_bounds(self):
        for voltage,expected in [(6.,0.),(7.2,50.),(8.4,100.),(5.9,0.),(8.5,100.)]:
            self.assertEqual(percentage(voltage),expected)
        for voltage in [0.,3.7,12.,float('nan'),float('inf')]:
            with self.assertRaises(ValueError):percentage(voltage)

    def test_shared_bus_only_42_and_fresh_conversion(self):
        bus=Bus();reader=UPSBattery(bus)
        self.assertIsNone(reader.read())
        self.assertFalse(bus.locked)
        sample=reader.read()
        self.assertEqual(sample['voltage_v'],7.8)
        self.assertEqual(sample['percent'],75.)
        self.assertTrue(sample['estimated'])
        self.assertTrue(all(address==0x42 for address,_ in bus.calls))
        self.assertFalse(bus.locked)
        bus.raw=0
        with self.assertRaises(ValueError):reader.read()
        self.assertFalse(bus.locked)

    def test_io_failure_releases_shared_lock(self):
        bus=Bus();reader=UPSBattery(bus)
        def fail(*args):raise OSError('no ACK')
        bus.writeto_then_readfrom=fail
        with self.assertRaises(OSError):reader.read()
        self.assertFalse(bus.locked)


if __name__=='__main__':unittest.main()

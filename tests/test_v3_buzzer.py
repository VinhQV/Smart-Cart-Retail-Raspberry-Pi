"""GPIO is faked; pulse timing, deduplication and fail-open behavior are tested."""
from runtime_paths import PI_DIR
import sys
import threading
import time
import unittest
sys.path.insert(0,str(PI_DIR.parent/'v3'))
from buzzer import TransactionBuzzer


class Pin:
    def __init__(self):
        self.writes=[];self.high=threading.Event();self.stopped=False
    def write(self,gpio,level):
        self.writes.append((gpio,level))
        if level:self.high.set()
        return 0
    def stop(self):self.stopped=True


class BuzzerTest(unittest.TestCase):
    def test_one_pulse_per_event_without_blocking_notify(self):
        pin=Pin();b=TransactionBuzzer(seconds=.1,connect=lambda:(pin,'local'),log=lambda x:None)
        self.addCleanup(b.close)
        self.assertTrue(b.notify('session','add'))
        self.assertFalse(b.notify('session','add'))
        self.assertTrue(pin.high.wait(1))
        self.assertTrue(b.notify('session','remove'))
        deadline=time.monotonic()+2
        while sum(level for _,level in pin.writes)<2 and time.monotonic()<deadline:
            time.sleep(.005)
        b.close()
        self.assertEqual(sum(level for _,level in pin.writes),2)
        self.assertTrue(all(gpio==11 for gpio,_ in pin.writes))
        self.assertEqual(pin.writes[-1],(11,0))
        self.assertTrue(pin.stopped)
        self.assertFalse(b.notify('session','closed'))

    def test_close_interrupts_an_active_pulse_and_turns_pin_off(self):
        pin=Pin();b=TransactionBuzzer(seconds=1,connect=lambda:(pin,'local'),log=lambda x:None)
        b.notify('s','e');self.assertTrue(pin.high.wait(1))
        start=time.monotonic();b.close()
        self.assertLess(time.monotonic()-start,.5)
        self.assertEqual(pin.writes[-1],(11,0))

    def test_gpio_failure_disables_only_the_buzzer(self):
        pin=Pin();pin.write=lambda gpio,level:-1
        logs=[];b=TransactionBuzzer(connect=lambda:(pin,'local'),log=logs.append)
        b.thread.join(1);b.close()
        self.assertTrue(pin.stopped)
        self.assertTrue(any('giao dịch vẫn hoạt động' in x for x in logs))


if __name__=='__main__':unittest.main()

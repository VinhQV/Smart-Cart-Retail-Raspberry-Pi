from runtime_paths import PI_DIR
import sys
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from dma_clock import FrameDecoder, DMAFrameClock

DT, SCK = 23, 24


def records(raw, start=1000, seq=0, high_us=20):
    reports = []
    for index in range(25):
        bit = (raw >> (23-index)) & 1 if index < 24 else 1
        level = bit << DT
        tick = (start+200+index*50) & 0xffffffff
        reports.append(((seq+2*index) & 0xffff, 0, tick, level | (1 << SCK)))
        reports.append(((seq+2*index+1) & 0xffff, 0, (tick+high_us) & 0xffffffff, level))
    return reports


def packed(reports):
    return b''.join(struct.pack('<HHII', *record) for record in reports)


class DMATest(unittest.TestCase):
    def test_exact_bank_samples_decode_all_bits_and_gain_pulse(self):
        for raw in (0, 0xffffff, 0xf9e580, 0x123456):
            decoder = FrameDecoder(DT, SCK, 1000)
            self.assertEqual(decoder.feed(packed(records(raw))), raw)
            self.assertEqual(decoder.falls, 25)
            self.assertEqual(decoder.max_high_us, 20)

    def test_delayed_delivery_partial_reads_and_tick_sequence_wrap_do_not_change_bits(self):
        decoder = FrameDecoder(DT, SCK, 0xffffff80)
        payload = packed(records(0xf9e580, start=0xffffff80, seq=65520))
        result = None
        for offset in range(0, len(payload), 7):
            result = decoder.feed(payload[offset:offset+7])
        self.assertEqual(result, 0xf9e580)

    def test_missing_notification_is_rejected(self):
        reports = records(0x123456)
        del reports[5]
        with self.assertRaisesRegex(TimeoutError, "notification gap"):
            FrameDecoder(DT, SCK, 1000).feed(packed(reports))

    def test_measured_high_overrun_is_rejected(self):
        decoder = FrameDecoder(DT, SCK, 1000)
        with self.assertRaisesRegex(TimeoutError, "HIGH 100us"):
            decoder.feed(packed(records(0, high_us=100)))

    def test_extra_clock_glitch_is_rejected_by_wave_spacing(self):
        reports = records(0x123456)
        reports[2] = (2,0,1225,1 << SCK)
        reports[3] = (3,0,1235,0)
        with self.assertRaisesRegex(TimeoutError, "spacing"):
            FrameDecoder(DT,SCK,1000).feed(packed(reports))

    def test_previous_frame_is_ignored_by_hardware_timestamp(self):
        old = records(0xffffff, start=1000)
        decoder = FrameDecoder(DT, SCK, 3000)
        self.assertEqual(decoder.feed(packed(old+records(0x123456, start=3000))), 0x123456)

    def test_24_clocks_are_not_a_complete_gain_128_frame(self):
        decoder = FrameDecoder(DT, SCK, 1000)
        self.assertIsNone(decoder.feed(packed(records(0x123456)[:-2])))

    def clock(self):
        pi = MagicMock()
        pi.connected = True
        pi.notify_open.return_value = 4
        pi.wave_create.return_value = 77
        pi.wave_tx_busy.return_value = False
        pi.wave_tx_at.return_value = 9999
        pi.read.return_value = 0
        pi.get_current_tick.return_value = 1000
        module = SimpleNamespace(pi=lambda *args: pi, INPUT=0, OUTPUT=1,
                                 pulse=lambda on,off,delay: (on,off,delay))
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "read_text", return_value="Raspberry Pi 4 Model B\0"), \
             patch("dma_clock.os.O_NONBLOCK", 2048, create=True), \
             patch("dma_clock.os.open", return_value=42):
            clock = DMAFrameClock(DT, SCK, module)
        return clock, pi

    def test_wave_is_25_bounded_hardware_pulses_and_does_not_clear_foreign_waves(self):
        clock, pi = self.clock()
        pulses = pi.wave_add_generic.call_args.args[0]
        self.assertEqual(len(pulses), 51)
        self.assertEqual(sum(on != 0 for on,off,delay in pulses), 25)
        self.assertEqual(max(delay for on,off,delay in pulses if on), 20)
        pi.wave_clear.assert_not_called()
        with patch("dma_clock.os.close"):
            clock.close(); clock.close()
        pi.notify_close.assert_called_once_with(4)
        pi.wave_delete.assert_called_once_with(77)
        pi.stop.assert_called_once()

    def test_read_uses_dma_records_instead_of_delayed_live_gpio_reads(self):
        clock, pi = self.clock()
        with patch("dma_clock.os.read", side_effect=[BlockingIOError(), packed(records(0xf9e580))]), \
             patch("dma_clock.select.select", return_value=([42],[],[])):
            self.assertEqual(clock.read_frame(), 0xf9e580)
        pi.read.assert_called_once_with(DT)  # only the ready check, never 24 live bits
        pi.wave_send_once.assert_called_once_with(77)
        self.assertEqual(clock.max_high_us, 20.)
        with patch("dma_clock.os.close"):
            clock.close()

    def test_capture_timestamp_does_not_move_to_delayed_notification_arrival(self):
        clock, pi = self.clock()
        with patch("dma_clock.os.read", side_effect=[BlockingIOError(),packed(records(0xf9e580))]), \
             patch("dma_clock.select.select", return_value=([42],[],[])), \
             patch("dma_clock.time.monotonic", side_effect=[10.,10.002,10.003,10.004,10.15]):
            clock.read_frame()
        self.assertAlmostEqual(clock.last_sample_stamp,10.0012)
        with patch("dma_clock.os.close"):
            clock.close()

    def test_other_active_wave_is_not_stopped_or_replaced(self):
        clock, pi = self.clock()
        pi.wave_tx_busy.return_value = True
        with self.assertRaisesRegex(RuntimeError, "engine busy"):
            clock.read_frame()
        pi.wave_send_once.assert_not_called()
        pi.wave_tx_stop.assert_not_called()
        with patch("dma_clock.os.close"):
            clock.close()

    def test_daemon_loss_during_shutdown_still_closes_local_fifo(self):
        clock, pi = self.clock()
        clock.sent = True
        pi.wave_tx_at.side_effect = ConnectionError("daemon disconnected")
        pi.notify_close.side_effect = ConnectionError("daemon disconnected")
        with patch("dma_clock.os.close") as close:
            clock.close()
        close.assert_called_once_with(42)
        pi.stop.assert_called_once()


if __name__ == '__main__':
    unittest.main()

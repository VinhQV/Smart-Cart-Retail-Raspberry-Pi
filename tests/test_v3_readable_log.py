"""Presentation must not mistake AI candidates or anomaly ACKs for cart commits."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from v3_readable_log import ReadableLog


class ReadableLogTest(unittest.TestCase):
    def test_scanner_diagnostic_preserves_ai_and_actual_sql_weight(self):
        line = 'V3 FINAL DIAG | #3 | reason=weight_out_of_tolerance | AI=CAFEG7 conf=0.93 | delta=+39.0 g | SQL=CAFEG7:62.5 +/- 5.0 g'
        output = ReadableLog().format(line)[0]
        self.assertIn('CHI TIẾT GM65', output)
        self.assertIn('delta=+39.0 g', output)
        self.assertIn('SQL=CAFEG7:62.5 +/- 5.0 g', output)
        self.assertNotIn('ADD OK', output)

    def test_candidate_and_anomaly_ack_never_become_cart_success(self):
        view = ReadableLog()
        lines = [
            'V3 WEIGHT PHASE | #25 | REMOVE | change t=+0.960s',
            'V3 BUFFER | lượt 25 | cart frame=2439 | BIMBIMPOCA 0.99',
            'V3 COUNTERS | opened=25 | local candidates ADD=1 REMOVE=1',
            'V3 FINAL STATUS | Đang nhận diện | server ACK ADD=1 REMOVE=0',
            'FRONTEND GM65 | detected=True acknowledged | session test | event test',
        ]
        output='\n'.join(message for line in lines for message in view.format(line))
        self.assertIn('đang xét REMOVE',output)
        self.assertIn('ADD=1 REMOVE=0',output)
        self.assertNotIn('REMOVE OK',output)
        self.assertNotIn('ADD OK',output)
        self.assertNotIn('GM65 đã nhận mã',output)

    def test_cart_ack_is_distinct_from_post_latency_and_has_correct_duration(self):
        view=ReadableLog()
        self.assertEqual(view.format('V3 FINAL LATENCY | event=abc | post=0.758s | enter_to_now=4.944s | result=accepted'),[])
        ack='V3 FINAL ACK | ĐÃ THÊM: BIMBIMPOCA | +38.2 g | session test | event abc'
        self.assertEqual(view.format(ack),[
            'ADD OK | BIMBIMPOCA | +38.2 g | backend đã xác nhận | 4.944 giây'])
        self.assertEqual(view.format(ack),[])
        # A second actual event of the same SKU/mass must still be displayed.
        self.assertTrue(view.format(ack.replace('event abc','event def')))

    def test_original_manual_reason_remains_visible_without_claiming_a_cause(self):
        view=ReadableLog()
        reason='Bằng chứng cân hoặc camera không còn hợp lệ sau khi kiểm phiên'
        line='V3 FINAL | CHƯA XÁC NHẬN | '+reason+' | khôi phục giỏ rồi bấm C'
        self.assertEqual(view.format(line),['KHÓA GIAO DỊCH | '+reason+' | khôi phục giỏ rồi bấm C'])
        self.assertEqual(view.format('V3 FINAL | không mở lượt khi manual; chờ giao dịch hiện tại'),[])
        self.assertEqual(view.format('V3 FINAL STATUS | CHƯA XÁC NHẬN | '+reason+
                                     ' | khôi phục giỏ rồi bấm C | server ACK ADD=1 REMOVE=0'),
                         ['TỔNG BACKEND ĐÃ XÁC NHẬN | ADD=1 REMOVE=0'])

    def test_sensor_fault_and_unknown_driver_error_are_not_hidden(self):
        view=ReadableLog()
        self.assertTrue(view.format('V3 HX711 | clock_faults=1 | timeouts=0 | error=none'))
        error='[ WARN:0@9.015] VIDIOC_REQBUFS: errno=19 (No such device)'
        self.assertEqual(view.format(error),[error])
        self.assertTrue(view.format('Traceback (most recent call last):'))
        self.assertTrue(view.format('V3 failed: HX711 process startup: fatal'))

    def test_child_inherits_stdin_raw_stderr_is_saved_and_exit_code_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            raw=Path(folder)/'raw.log'
            root=Path(__file__).resolve().parents[1]
            child=("import sys; print('KEY='+sys.stdin.read(1),flush=True); "
                   "print('V3 COUNTERS | local candidates ADD=99 REMOVE=99',flush=True); "
                   "print('driver failure',file=sys.stderr,flush=True); sys.exit(7)")
            wrapper=("from v3_readable_log import run_child; from pathlib import Path; import sys; "
                     f"sys.exit(run_child([sys.executable,'-c',{child!r}],Path({str(raw)!r})))")
            result=subprocess.run([sys.executable,'-c',wrapper],cwd=root/'tools',
                input='q',capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(result.returncode,7,result.stderr)
            self.assertIn('KEY=q',result.stdout)
            self.assertIn('driver failure',result.stdout)
            self.assertNotIn('local candidates',result.stdout)
            saved=raw.read_text(encoding='utf-8')
            self.assertIn('KEY=q',saved)
            self.assertIn('driver failure',saved)
            self.assertIn('local candidates ADD=99 REMOVE=99',saved)


if __name__=='__main__':
    unittest.main()

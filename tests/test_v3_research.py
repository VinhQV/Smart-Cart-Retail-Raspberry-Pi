import json
from pathlib import Path
import tempfile
import sys
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from v3_research import make_plan, parse_line, Study, PRODUCTS, serve, read_journal
from v3_research_report import derive, summarize, wilson, report, exploratory


def fixture(outcome='ok', mode='fusion', late=False, product='BIMBIMPOCA', action='ADD', extra_ack=False):
    m=dict(deadline_s=15, repetitions=50, products=PRODUCTS, plan=make_plan())
    start=dict(seq=1,type='start',utc='2026-10-20T00:00:00+00:00',monotonic=100.,trial='t',
               slot='1-01-ADD',product='BIMBIMPOCA',action='ADD',repetition=1,run='r')
    rows=[start]
    def event(data, stamp=102., trial='t'):
        rows.append(dict(seq=len(rows)+1,type='event',utc=start['utc'],monotonic=stamp,trial=trial,run='r',data=data))
    event(dict(kind='tof',edge='ENTER',stamp=100.1,ranges='(200,8191,8191)'),100.1)
    if outcome!='none':
        event(dict(kind='latency',event='e',evidence=1.5,mode=mode))
        event(dict(kind='latency',event='e',enter_to_now=3.,post=.3),103.)
        event(dict(kind='ack',event='e',product=product,action=action,weight_g=38.,session='s'),116. if late else 103.)
        if extra_ack:
            event(dict(kind='latency',event='extra',mode='fusion'))
            event(dict(kind='ack',event='extra',product=product,action=action,weight_g=38.,session='s'),104.)
    rows.append(dict(seq=len(rows)+1,type='finish',utc=start['utc'],monotonic=120.,trial='t',
                     invalid=False,performed=True,assisted=False,frontend=None,reason=''))
    return m,rows


class ResearchTest(unittest.TestCase):
    def test_plan_has_exact_500_ground_truth_slots_and_balanced_pairs(self):
        plan=make_plan()
        self.assertEqual(len(plan),500)
        self.assertEqual(len({s['slot'] for s in plan}),500)
        self.assertEqual(plan,make_plan())
        for p in PRODUCTS:
            for a in ('ADD','REMOVE'):
                self.assertEqual(sum(s['product']==p and s['action']==a for s in plan),50)
        for a,b in zip(plan[::2],plan[1::2]):
            self.assertEqual((a['product'],a['repetition']),(b['product'],b['repetition']))
            self.assertEqual((a['action'],b['action']),('ADD','REMOVE'))

    def test_candidate_popup_and_live_are_never_ack(self):
        lines=['V3 BUFFER | lượt 1 | cart frame=3 | BIMBIMPOCA 0.99 | 1/6+2 calls | submit->result 350ms | frame->result 1100ms',
               'FRONTEND GM65 | detected=True acknowledged | event abc',
               'V3 COUNTERS | local candidates ADD=1 REMOVE=1']
        self.assertFalse(any(e['kind']=='ack' for line in lines for e in parse_line(line)))
        self.assertEqual(parse_line(lines[0])[0]['kind'],'buffer')

    def test_concatenated_log_lines_are_parsed_without_inventing_transactions(self):
        line='V3 FINAL LATENCY | event=e | post=0.401s | enter_to_now=3.5s | result=acceptedV3 FINAL ACK | ĐÃ THÊM: BIMBIMPOCA | +38.1 g | session s | event e'
        parsed=parse_line(line)
        self.assertEqual([e['kind'] for e in parsed],['latency','ack'])
        self.assertEqual(parsed[0]['enter_to_now'],3.5)

    def test_correct_fusion_and_latency(self):
        m,rows=fixture()
        t,_=derive(m,rows)
        self.assertEqual((t[0]['automatic_correct'],t[0]['backend_correct']),(1,1))
        s=summarize(t,'ALL','ALL',500)
        self.assertEqual((s['n'],s['mean_s'],s['remaining']),(1,3.,499))
        self.assertIsNone(s['sd_s'])
        self.assertIsNone(t[0]['frontend_correct'])

    def test_no_ack_is_a_failure_not_an_omitted_sample(self):
        m,rows=fixture('none')
        t,_=derive(m,rows)
        self.assertEqual(t[0]['outcome'],'NO_ACK')
        s=summarize(t,'ALL','ALL',500)
        self.assertEqual((s['n'],s['failures'],s['auto_rate']),(1,1,0.))
        self.assertIsNone(s['mean_s'])

    def test_barcode_success_is_not_autonomous(self):
        m,rows=fixture(mode='barcode')
        t,_=derive(m,rows)
        self.assertEqual((t[0]['automatic_correct'],t[0]['backend_correct']),(0,1))

    def test_manual_after_ack_does_not_hide_backend_but_is_not_autonomous(self):
        m,rows=fixture()
        rows.insert(-1,dict(seq=50,type='event',utc='x',monotonic=104.,trial='t',run='r',data=dict(kind='manual')))
        t,_=derive(m,rows)
        self.assertEqual((t[0]['automatic_correct'],t[0]['backend_correct']),(0,1))

    def test_late_wrong_and_extra_transactions_fail(self):
        for kwargs in (dict(late=True),dict(product='sua dac'),dict(action='REMOVE'),dict(extra_ack=True)):
            m,rows=fixture(**kwargs)
            t,_=derive(m,rows)
            self.assertEqual(t[0]['backend_correct'],0,kwargs)

    def test_repeated_same_event_ack_is_deduplicated(self):
        m,rows=fixture()
        rows.insert(-1,dict(rows[-2],seq=99))
        t,_=derive(m,rows)
        self.assertEqual(t[0]['ack_count'],1)
        self.assertEqual(t[0]['backend_correct'],1)

    def test_foreign_pending_event_cannot_become_current_success(self):
        m,rows=fixture()
        next(r for r in rows if r.get('data',{}).get('kind')=='latency')['trial']=None
        t,_=derive(m,rows)
        self.assertEqual(t[0]['outcome'],'AMBIGUOUS_EVENT')
        self.assertEqual(t[0]['backend_correct'],0)

    def test_ack_without_a_new_tof_enter_cannot_become_trial_success(self):
        m,rows=fixture()
        rows=[r for r in rows if r.get('data',{}).get('kind')!='tof']
        t,_=derive(m,rows)
        self.assertEqual(t[0]['outcome'],'AMBIGUOUS_EVENT')
        self.assertEqual(t[0]['backend_correct'],0)

    def test_invalid_is_audited_and_does_not_inflate_primary_denominator(self):
        m,rows=fixture()
        rows[-1].update(invalid=True,reason='Wrong object by operator')
        t,_=derive(m,rows)
        self.assertEqual((t[0]['valid'],t[0]['primary']),(0,0))
        self.assertEqual(summarize(t,'ALL','ALL',500)['invalid'],1)

    def test_first_valid_failed_attempt_is_not_replaced_by_later_success(self):
        m,a=fixture('none')
        _,b=fixture()
        for r in b:
            r['trial']='t2'
            r['seq']+=100
        t,_=derive(m,a+b)
        self.assertEqual([x['primary'] for x in t],[1,0])
        self.assertEqual(summarize(t,'ALL','ALL',500)['auto_rate'],0.)

    def test_incomplete_is_never_counted_as_observed_failure(self):
        m,rows=fixture()
        t,_=derive(m,rows[:-1])
        self.assertEqual(t[0]['outcome'],'INCOMPLETE')
        self.assertEqual(summarize(t,'ALL','ALL',500)['n'],0)

    def test_wilson_zero_and_all_success_not_zero_width(self):
        self.assertEqual(wilson(0,0),(None,None))
        lo,hi=wilson(50,50)
        self.assertAlmostEqual(lo,.9286524,places=6)
        self.assertAlmostEqual(hi,1.)
        lo,hi=wilson(0,50)
        self.assertAlmostEqual(hi,.0713476,places=6)

    def test_resume_marks_open_trial_unresolved_and_rejects_overlap(self):
        with tempfile.TemporaryDirectory() as d:
            s=Study(d,'https://example.org',repetitions=1)
            s.alive=True
            s.control(dict(command='start',conditions='Indoor'))
            with self.assertRaises(ValueError):
                s.control(dict(command='start'))
            tid=s.active
            s.file.close();s.raw.close()
            s=Study(d,'https://example.org')
            self.assertEqual(s.state()['pending'][0]['trial'],tid)
            s.control(dict(command='finish',trial=tid,performed=True))
            self.assertEqual(s.state()['completed'],1)
            s.file.close();s.raw.close()

    def test_report_and_exploratory_never_fabricate_observations(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)/'study'
            s=Study(folder,'https://example.org',repetitions=50)
            s.file.close();s.raw.close()
            packet=report(folder,Path(d)/'report')
            self.assertEqual(len(packet['plan']),500)
            self.assertEqual(packet['trials'],[])
            self.assertIsNone(packet['summaries'][0]['auto_rate'])
            log=Path(d)/'old.log'
            log.write_text('V3 FINAL ACK | ĐÃ THÊM: BIMBIMPOCA | +38.1 g | session s | event e\n',encoding='utf-8')
            pilot=exploratory(log,Path(d)/'pilot')
            self.assertIsNone(pilot['summaries'][0]['accuracy'])
            self.assertEqual(pilot['summaries'][0]['ack_count'],1)

    def test_dashboard_roundtrip_persists_ground_truth_and_event(self):
        import socket
        with tempfile.TemporaryDirectory() as d:
            s=Study(d,'https://example.org',repetitions=1)
            s.alive=True
            with socket.socket() as probe:
                probe.bind(('127.0.0.1',0))
                port=probe.getsockname()[1]
            server=serve(s,port)
            try:
                url=f'http://127.0.0.1:{port}'
                self.assertIn('BẮT ĐẦU LƯỢT',urlopen(url).read().decode())
                initial=json.load(urlopen(url+'/state'))
                payload=dict(command='start',token=initial['token'],conditions='LED; physical unit A')
                active=json.load(urlopen(Request(url+'/control',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})))
                p=active['active']
                s.feed('V3 ToF | ENTER | (200, 8191, 8191) | stamp=100.1')
                s.feed('V3 FINAL LATENCY | event=e | evidence=1.0s | mode=fusion')
                s.feed('V3 FINAL LATENCY | event=e | post=0.3s | enter_to_now=2.0s | result=accepted')
                s.feed(f"V3 FINAL ACK | ĐÃ THÊM: {p['product']} | +38.0 g | session s | event e")
                payload=dict(command='finish',token=initial['token'],performed=True,frontend=True)
                done=json.load(urlopen(Request(url+'/control',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})))
                self.assertEqual(done['completed'],1)
                self.assertEqual(done['next']['action'],'REMOVE')
                actual,_=derive(s.manifest,read_journal(Path(d)/'journal.jsonl'))
                self.assertEqual(actual[0]['automatic_correct'],1)
                self.assertEqual(actual[0]['frontend_correct'],1)
                with self.assertRaises(HTTPError):
                    urlopen(Request(url+'/control',data=b'{"command":"start","token":"wrong"}'))
            finally:
                server.shutdown();server.server_close();s.file.close();s.raw.close()


if __name__=='__main__':
    unittest.main()

#!/usr/bin/env python3
"""Auditable research tables/figures from v3_research.py, or exploratory old logs.

Use on the Windows computer for --excel. No fabricated observations.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys

from v3_research import PRODUCTS, VERSION, parse_line, read_journal


def percentile(values, q):
    if not values:
        return None
    a = sorted(values)
    x = (len(a)-1)*q
    lo, hi = math.floor(x), math.ceil(x)
    return a[lo]+(a[hi]-a[lo])*(x-lo)


def wilson(success, n):
    if not n:
        return None, None
    z = 1.959963984540054
    p, den = success/n, 1+z*z/n
    center = (p+z*z/(2*n))/den
    half = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return max(0., center-half), min(1., center+half)


def stats(values):
    return dict(latency_n=len(values), mean_s=statistics.mean(values) if values else None,
                sd_s=statistics.stdev(values) if len(values)>1 else None,
                median_s=percentile(values,.5), p95_s=percentile(values,.95),
                min_s=min(values) if values else None, max_s=max(values) if values else None)


def derive(manifest, rows):
    starts = {r['trial']:r for r in rows if r['type']=='start'}
    finishes = {r['trial']:r for r in rows if r['type']=='finish'}
    latency, first_owner, ack_events, unassigned = {}, {}, {}, []
    for r in rows:
        if r['type'] != 'event':
            continue
        d = r['data']
        if d['kind']=='latency':
            key = (r['run'], d['event'])
            first_owner.setdefault(key, r.get('trial'))
            latency.setdefault(key, {}).update(d)
        if d['kind']=='ack':
            key = (r['run'], d['event'])
            if key in ack_events:
                continue
            ack_events[key] = r
            if not r.get('trial'):
                unassigned.append(r)
    trials = []
    primary_slots = set()
    for tid, start in starts.items():
        finish = finishes.get(tid)
        events = [r for r in rows if r['type']=='event' and r.get('trial')==tid]
        acks = [r for r in ack_events.values() if r.get('trial')==tid]
        deadline = manifest['deadline_s']
        attributed = [r for r in acks if first_owner.get((r['run'],r['data']['event']))==tid
                      and r['run']==start['run']]
        tof = [r for r in events if r['data']['kind']=='tof' and r['data']['edge']=='ENTER']
        # An old pending ACK must not become a new physical trial's success.
        ambiguous = len(attributed)!=len(acks) or bool(acks and not tof)
        ontime = [r for r in attributed if 0 <= r['monotonic']-start['monotonic'] <= deadline]
        correct = [r for r in ontime if r['data']['product']==start['product'] and r['data']['action']==start['action']]
        exact = len(ontime)==1 and len(correct)==1 and len(acks)==1 and not ambiguous
        lat = latency.get((correct[0]['run'],correct[0]['data']['event']), {}) if exact else {}
        kinds = {r['data']['kind'] for r in events}
        reset = 'reset' in kinds
        manual = 'manual' in kinds
        assisted = bool(finish and finish['assisted']) or 'barcode' in kinds or lat.get('mode') not in (None, 'fusion')
        valid = bool(finish and not finish['invalid'] and finish['performed'])
        primary = valid and start['slot'] not in primary_slots
        if primary:
            primary_slots.add(start['slot'])
        if finish is None:
            outcome = 'INCOMPLETE'
        elif finish['invalid']:
            outcome = 'INVALID_PROTOCOL'
        elif reset:
            outcome = 'SESSION_RESET'
        elif ambiguous:
            outcome = 'AMBIGUOUS_EVENT'
        elif len(acks)>1:
            outcome = 'MULTIPLE_TRANSACTIONS'
        elif exact:
            outcome = 'CORRECT_ASSISTED' if assisted else ('CORRECT_AUTO' if lat.get('mode')=='fusion' and not manual else 'CORRECT_UNVERIFIED_AUTO')
        elif ontime:
            outcome = 'WRONG_PRODUCT_OR_ACTION'
        elif acks:
            outcome = 'LATE_ACK'
        elif 'rejected' in kinds:
            outcome = 'BACKEND_REJECTED'
        elif manual:
            outcome = 'MANUAL_HOLD'
        elif 'fault' in kinds:
            outcome = 'SYSTEM_FAULT'
        else:
            outcome = 'NO_ACK'
        backend_ok = bool(valid and exact and not reset)
        auto_ok = bool(backend_ok and not assisted and not manual and lat.get('mode')=='fusion')
        buffers = [r['data'] for r in events if r['data']['kind']=='buffer']
        observed = '; '.join(f"{r['data']['action']}:{r['data']['product']}" for r in acks)
        # Native firmware timing is the primary latency; observer arm time is separate.
        total = lat.get('enter_to_now') if backend_ok else None
        if not isinstance(total, (int,float)):
            total = None
        row = dict(trial_id=tid, slot=start['slot'], repetition=start['repetition'],
                   expected_product=start['product'], expected_action=start['action'],
                   started_utc=start['utc'], finished_utc=finish['utc'] if finish else None,
                   run=start['run'], conditions=start.get('conditions',''),
                   completed=int(finish is not None), valid=int(valid), primary=int(primary),
                   backend_correct=int(backend_ok), automatic_correct=int(auto_ok),
                   assisted=int(assisted), manual_hold=int(manual), outcome=outcome,
                   observed_ack=observed, ack_count=len(acks), tof_enter_count=len(tof),
                   event_ids='; '.join(r['data']['event'] for r in acks),
                   session_ids='; '.join(sorted({r['data']['session'] for r in acks})),
                   verification_mode=lat.get('mode'), backend_latency_s=total,
                   evidence_s=lat.get('evidence') if backend_ok else None,
                   preflight_s=lat.get('preflight') if backend_ok else None,
                   post_s=lat.get('post') if backend_ok else None,
                   arm_to_ack_s=(correct[0]['monotonic']-start['monotonic']) if backend_ok else None,
                   weight_delta_g=correct[0]['data']['weight_g'] if backend_ok else None,
                   frontend_verified=finish.get('frontend') if finish else None,
                   frontend_correct=int(finish.get('frontend') is True and backend_ok) if finish and finish.get('frontend') is not None else None,
                   reason=finish['reason'] if finish else 'Interrupted/unclosed; requires adjudication',
                   source_start_seq=start['seq'], source_finish_seq=finish['seq'] if finish else None,
                   evidence_frames=len(buffers), frame_latency_mean_ms=statistics.mean(b['frame_ms'] for b in buffers) if buffers else None)
        trials.append(row)
    return trials, unassigned


def summarize(trials, product, action, target):
    group = [t for t in trials if t['primary'] and (product=='ALL' or t['expected_product']==product)
             and (action=='ALL' or t['expected_action']==action)]
    n = len(group)
    correct = sum(t['backend_correct'] for t in group)
    automatic = sum(t['automatic_correct'] for t in group)
    low, high = wilson(automatic, n)
    backend_low, backend_high = wilson(correct, n)
    observed_frontend = [t for t in group if t['frontend_verified'] is not None]
    return dict(product=product, action=action, target=target, n=n, remaining=max(0,target-n),
                backend_correct=correct, automatic_correct=automatic, failures=n-correct,
                assisted_trials=sum(t['assisted'] for t in group),
                invalid=sum(t['outcome']=='INVALID_PROTOCOL' for t in trials
                            if (product=='ALL' or t['expected_product']==product) and (action=='ALL' or t['expected_action']==action)),
                auto_rate=automatic/n if n else None, backend_rate=correct/n if n else None,
                auto_ci_low=low, auto_ci_high=high, backend_ci_low=backend_low, backend_ci_high=backend_high,
                frontend_n=len(observed_frontend), frontend_correct=sum(t['frontend_correct'] for t in observed_frontend),
                **stats([t['backend_latency_s'] for t in group if t['backend_correct'] and t['backend_latency_s'] is not None]))


def csv_write(path, rows, fields=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields or list(rows[0]), extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            # Protect Excel CSV consumers against formula injection in notes/logs.
            writer.writerow({k: ("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v)
                             for k,v in row.items()})


def report(study, output):
    study, output = Path(study), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((study/'manifest.json').read_text(encoding='utf-8'))
    journal_path = study/'journal.jsonl'
    rows = read_journal(journal_path)
    trials, orphans = derive(manifest, rows)
    summaries = [summarize(trials,p,a,manifest['repetitions']*(len(PRODUCTS) if p=='ALL' else 1)*(2 if a=='ALL' else 1))
                 for p in ['ALL',*PRODUCTS] for a in ('ADD','REMOVE','ALL')]
    plan = []
    for slot in manifest['plan']:
        t = next((t for t in trials if t['slot']==slot['slot'] and t['primary']), None)
        plan.append({**slot, 'trial_id':t['trial_id'] if t else None, 'outcome':t['outcome'] if t else 'NOT_TESTED'})
    packet = dict(report_schema=VERSION, mode='CONTROLLED_STUDY', generated_utc=datetime.now(timezone.utc).isoformat(),
                  manifest=manifest, journal_sha256=hashlib.sha256(journal_path.read_bytes()).hexdigest(),
                  summaries=summaries, trials=trials, plan=plan,
                  unassigned_ack=[dict(seq=r['seq'],utc=r['utc'],**r['data']) for r in orphans],
                  incomplete=sum(not t['completed'] for t in trials),
                  interpretation='Backend ACK is not frontend display confirmation. Success denominators use explicit ground truth, first valid attempt per planned slot. Missing trials are not failures. Invalid and incomplete observations remain in audit data. Latency is reported only for correct, acknowledged trials with native timing; not a distribution of all attempted outcomes. CI assumes Bernoulli independence; repeated trials of one physical item are not independent population samples.')
    (output/'report.json').write_text(json.dumps(packet,ensure_ascii=False,indent=2),encoding='utf-8')
    csv_write(output/'tables/system_summary.csv',summaries)
    csv_write(output/'tables/table_accuracy.csv',summaries,
              ['product','action','target','n','automatic_correct','backend_correct','failures','auto_rate',
               'auto_ci_low','auto_ci_high','backend_rate','backend_ci_low','backend_ci_high'])
    csv_write(output/'tables/table_latency.csv',summaries,
              ['product','action','latency_n','mean_s','sd_s','median_s','p95_s','min_s','max_s'])
    trial_fields = ['trial_id','slot','repetition','expected_product','expected_action','started_utc','finished_utc',
                    'run','conditions','completed','valid','primary','backend_correct','automatic_correct','assisted',
                    'manual_hold','outcome','observed_ack','ack_count','tof_enter_count','event_ids','session_ids',
                    'verification_mode','backend_latency_s','evidence_s','preflight_s','post_s','arm_to_ack_s',
                    'weight_delta_g','frontend_verified','frontend_correct','reason','source_start_seq','source_finish_seq',
                    'evidence_frames','frame_latency_mean_ms']
    csv_write(output/'tables/trials.csv',trials,trial_fields)
    csv_write(output/'tables/test_plan.csv',plan)
    for p in PRODUCTS:
        slug = p.replace(' ','_')
        csv_write(output/f'tables/{slug}_summary.csv',[s for s in summaries if s['product']==p])
        csv_write(output/f'tables/{slug}_trials.csv',[t for t in trials if t['expected_product']==p],trial_fields)
    # Confusion table is backend transaction identity, not per-frame object detector mAP.
    predictions = [*PRODUCTS,'WRONG_ACTION','MULTIPLE','OTHER','NO_ACK_OR_LATE']
    confusion = []
    for action in ('ADD','REMOVE'):
        for expected in PRODUCTS:
            counts = {p:0 for p in predictions}
            for t in trials:
                if not t['primary'] or t['expected_action']!=action or t['expected_product']!=expected:
                    continue
                ack = t['observed_ack'].split('; ')
                if t['ack_count']>1:
                    pred='MULTIPLE'
                elif t['ack_count']==1 and t['outcome'] not in ('LATE_ACK','AMBIGUOUS_EVENT','SESSION_RESET'):
                    direction, label = ack[0].split(':',1)
                    pred='WRONG_ACTION' if direction!=action else label if label in PRODUCTS else 'OTHER'
                else:
                    pred='NO_ACK_OR_LATE'
                counts[pred]+=1
            confusion.append(dict(action=action,expected=expected,**counts))
    packet['confusion']=confusion
    csv_write(output/'tables/transaction_confusion.csv',confusion)
    outcome_names=sorted({t['outcome'] for t in trials if t['primary']})
    failure_modes=[dict(product=p,action=a,outcome=o,count=sum(t['primary'] and t['outcome']==o
                         and (p=='ALL' or t['expected_product']==p) and (a=='ALL' or t['expected_action']==a)
                         for t in trials))
                   for p in ['ALL',*PRODUCTS] for a in ('ADD','REMOVE','ALL') for o in outcome_names]
    packet['outcome_counts']=failure_modes
    csv_write(output/'tables/outcome_counts.csv',failure_modes,['product','action','outcome','count'])
    (output/'report.json').write_text(json.dumps(packet,ensure_ascii=False,indent=2),encoding='utf-8')
    return packet


def exploratory(log, output):
    """Old log has no operator ground truth; never invent 50 trials or accuracy."""
    output.mkdir(parents=True,exist_ok=True)
    latency, ack, seen = {}, [], set()
    for n,line in enumerate(log.read_text(encoding='utf-8-sig').splitlines(),1):
        for event in parse_line(line):
            if event['kind']=='latency':
                latency.setdefault(event['event'],{}).update(event)
            elif event['kind']=='ack' and event['event'] not in seen:
                seen.add(event['event'])
                ack.append(dict(source_line=n,**event))
    events=[]
    for a in ack:
        timing=latency.get(a['event'],{})
        events.append(dict(event=a['event'],session=a['session'],product=a['product'],action=a['action'],
                           weight_g=a['weight_g'],mode=timing.get('mode'),
                           backend_latency_s=timing.get('enter_to_now'),post_s=timing.get('post'),source_line=a['source_line']))
    csv_write(output/'acknowledged_events.csv',events,
              ['event','session','product','action','weight_g','mode','backend_latency_s','post_s','source_line'])
    summaries=[]
    for p in ['ALL',*PRODUCTS]:
        for a in ('ADD','REMOVE','ALL'):
            group=[e for e in events if (p=='ALL' or e['product']==p) and (a=='ALL' or e['action']==a)]
            summaries.append(dict(product=p,action=a,ack_count=len(group),accuracy=None,
                                  **stats([e['backend_latency_s'] for e in group if isinstance(e['backend_latency_s'],(int,float))])))
    packet=dict(mode='EXPLORATORY_LOG_ONLY',source=str(log.name),source_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
                events=events,summaries=summaries,
                limitation='No ground truth, complete attempt denominator, or frontend timestamp. ACK counts and observed latency only; no accuracy, recall, mAP or claim of 50 repetitions.')
    csv_write(output/'summary.csv',summaries)
    (output/'exploratory.json').write_text(json.dumps(packet,ensure_ascii=False,indent=2),encoding='utf-8')
    return packet


def figures(packet, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,
                         'axes.spines.right':False,'svg.fonttype':'none','savefig.dpi':300})
    output=Path(output)/'figures'
    output.mkdir(parents=True,exist_ok=True)
    for p in ['ALL',*PRODUCTS]:
        fig, axes=plt.subplots(1,2,figsize=(11.5,4.1),layout='constrained')
        fig.suptitle(f'SmartCart V3 • {p if p!="ALL" else "Toàn hệ thống"}',fontsize=14,fontweight='bold')
        selected=[s for s in packet['summaries'] if s['product']==p and s['action']!='ALL']
        a=axes[0]
        for i,s in enumerate(selected):
            if s['n']:
                rate=s['auto_rate']*100
                a.bar(i,rate,color=['#245BA6','#D27A32'][i],width=.55)
                a.errorbar(i,rate,yerr=[[max(0,rate-s['auto_ci_low']*100)],
                                      [max(0,s['auto_ci_high']*100-rate)]],fmt='none',ecolor='#182D44',capsize=5)
                a.text(i, min(108,rate+6),f"{s['automatic_correct']}/{s['n']}",ha='center')
            else:
                a.text(i,45,'Chưa có dữ liệu',ha='center',rotation=90)
        a.set(xticks=[0,1],xticklabels=['ADD','REMOVE'],ylim=(0,115),yticks=[0,25,50,75,100],
              xlim=(-.6,1.6),ylabel='Thành công tự động (%)',title='Tỷ lệ và khoảng tin cậy Wilson 95%')
        b=axes[1]
        values=[]
        for action in ('ADD','REMOVE'):
            values.append([t['backend_latency_s'] for t in packet['trials'] if t['primary'] and t['backend_correct']
                           and t['backend_latency_s'] is not None and t['expected_action']==action
                           and (p=='ALL' or t['expected_product']==p)])
        populated=[(i+1,v) for i,v in enumerate(values) if v]
        if populated:
            b.boxplot([v for _,v in populated],positions=[i for i,_ in populated],widths=.45)
            for i,v in populated:
                jitter=[i+((j%7)-3)*.025 for j in range(len(v))]
                b.scatter(jitter,v,s=12,alpha=.45,color='#245BA6')
        else:
            b.text(.5,.5,'Chưa có độ trễ được xác nhận',transform=b.transAxes,ha='center')
        b.set(xticks=[1,2],xticklabels=['ADD','REMOVE'],xlim=(.4,2.6),ylabel='ToF ENTER → backend ACK (s)',
              title='Độ trễ các lượt đúng có ACK')
        fig.text(.5,-.03,'n: lượt hợp lệ đã hoàn tất, gồm cả thất bại. Latency: lượt đúng có mốc thời gian.',fontsize=8,ha='center')
        stem=output/('system' if p=='ALL' else p.replace(' ','_'))
        for suffix in ('.png','.svg','.pdf'):
            fig.savefig(stem.with_suffix(suffix),bbox_inches='tight')
        plt.close(fig)
    # Per-class identity/action audit, preserving missing ACKs in the denominator.
    import numpy as np
    for action in ('ADD','REMOVE'):
        records=[r for r in packet['confusion'] if r['action']==action]
        columns=[k for k in records[0] if k not in ('action','expected')]
        matrix=np.array([[r[c] for c in columns] for r in records])
        fig,ax=plt.subplots(figsize=(12,4),layout='constrained')
        ax.imshow(matrix,cmap='Blues',vmin=0,vmax=max(1,int(matrix.max())))
        for i in range(len(records)):
            for j in range(len(columns)):
                if matrix.sum():
                    ax.text(j,i,str(matrix[i,j]),ha='center',va='center',fontsize=9,
                            color='white' if matrix[i,j]>matrix.max()*.55 else '#17324F')
        ax.set(xticks=range(len(columns)),xticklabels=columns,yticks=range(len(records)),
               yticklabels=[r['expected'] for r in records],ylabel='Nhãn thực tế',xlabel='Kết quả giao dịch backend')
        plt.setp(ax.get_xticklabels(),rotation=25,ha='right')
        ax.set_title(f'Ma trận giao dịch {action}'+(' · chưa có dữ liệu' if not matrix.sum() else ''))
        for suffix in ('.png','.svg','.pdf'):
            fig.savefig(output/f'transaction_confusion_{action}{suffix}',bbox_inches='tight')
        plt.close(fig)


def export_excel(report_json, output):
    deps=Path(os.environ.get('CODEX_RESEARCH_DEPS',Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies'))
    node=deps/'node/bin/node.exe' if os.name=='nt' else deps/'node/bin/node'
    packages=deps/'node/node_modules'
    if not node.is_file() or not (packages/'@oai/artifact-tool').exists():
        raise RuntimeError('Artifact runtime not found. Run Excel export on this Windows computer in Codex, or set CODEX_RESEARCH_DEPS.')
    build=output/'_build'
    build.mkdir(exist_ok=True)
    shutil.copy2(Path(__file__).with_name('v3_research_workbook.mjs'),build/'build.mjs')
    link=build/'node_modules'
    if not link.exists():
        if os.name=='nt':
            subprocess.run(['cmd','/c','mklink','/J',str(link.resolve()),str(packages)],check=True,capture_output=True)
        else:
            link.symlink_to(packages,target_is_directory=True)
    subprocess.run([str(node),str(build/'build.mjs'),str(report_json.resolve()),str(output.resolve())],check=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--exploratory',action='store_true')
    p.add_argument('--excel',action='store_true')
    p.add_argument('--figures',action='store_true')
    args=p.parse_args()
    if args.exploratory:
        packet=exploratory(args.source,args.out)
        if args.excel or args.figures:
            p.error('Exploratory import produces CSV/JSON only; use a controlled study for research report')
    else:
        packet=report(args.source,args.out)
        if args.figures:
            figures(packet,args.out)
        if args.excel:
            export_excel(args.out/'report.json',args.out)
    print(json.dumps(dict(output=str(args.out.resolve()),mode=packet['mode']),ensure_ascii=False))


if __name__=='__main__':
    main()

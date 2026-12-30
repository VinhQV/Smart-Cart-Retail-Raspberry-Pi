"""Package final firmware and optional backend source without device state/secrets."""
import hashlib
import json
from pathlib import Path
import re
import zipfile
from verify_v3_final import verify

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'output/v3_final_realtime_20261030.zip'


def build(*, output=OUTPUT, validation=None, build_name='final_realtime_20261030'):
    output=Path(output).resolve()
    sources=[p for p in (ROOT/'v3').iterdir() if p.is_file() and p.suffix in {'.py','.sh','.c','.json'}]
    sources += list((ROOT/'pi').glob('*.py'))
    sources += list((ROOT/'backend').glob('*.py'))
    sources += [ROOT/name for name in ('pi/ai_10products_mapping.json','pi/requirements.txt',
        'pi/run_v2_3tof.sh','pi/models/gate_v3_final_320.tflite','pi/models/gate_v3_5products_320.tflite',
        'pi/models/MODEL_CARD.md','pi/models/SHA256SUMS','backend/requirements.txt',
        'scripts/start_backend.ps1','tools/verify_v3_final.py','tools/build_v3_final.py',
        'tests/hx711_native_test.c','README.md')]
    sources += list((ROOT/'docs').glob('V3*.md'))
    sources += list((ROOT/'v3').glob('*.md'))
    sources += [ROOT/'VERSION', ROOT/'tools/v3_readable_log.py', ROOT/'tools/v3_research.py',
                ROOT/'tools/v3_research_report.py', ROOT/'tools/v3_research_workbook.mjs']
    sources += [ROOT/'docs/DONG_BO_CAN_SQL_V2.md',ROOT/'docs/GM65_FRONTEND_ANOMALY.md']
    validation=(Path(validation).resolve() if validation is not None
                else ROOT/'output/v3_realtime_verified_tests.txt')
    if not validation.is_file() or '\nOK\n' not in validation.read_text(encoding='utf-8'):
        raise ValueError('Full test log must end successfully before release packaging')
    sources.append(validation)
    sources += [ROOT/'output/v3_final_model_replay.json',ROOT/'output/v3_final_model_conversion.json',
        ROOT/'output/v3_final_model_equivalence.json',ROOT/'output/v3_final_model_export_requirements.txt',
        ROOT/'tools/check_v3_model_candidate.py',ROOT/'tools/check_v3_reliable_replay.py',
        ROOT/'tools/convert_v3_checkpoint.py',ROOT/'tools/runtime_paths.py']
    conversion=json.loads((ROOT/'output/v3_final_model_conversion.json').read_text(encoding='utf-8'))
    equivalence=json.loads((ROOT/'output/v3_final_model_equivalence.json').read_text(encoding='utf-8'))
    if (not equivalence.get('raw_equivalence_passed') or
            conversion['model_sha256']!=equivalence['model_sha256'] or
            conversion['checkpoint_sha256']!=equivalence['checkpoint_sha256']):
        raise ValueError('Candidate checkpoint/export fidelity proof missing')
    entries={}
    for source in sources:
        name=source.relative_to(ROOT).as_posix()
        if ('calibration' in name or name.endswith(('.db','.sqlite3','.env','.key'))
                or '/data/' in name):raise ValueError('Device state must not be packaged: '+name)
        content=source.read_bytes()
        if source.suffix in ('.sh','.c'):content=content.replace(b'\r\n',b'\n')
        entries[name]=content
    report=verify(entries)
    match=re.search(r'Ran (\d+) tests in ([\d.]+)s',validation.read_text(encoding='utf-8'))
    if not match:raise ValueError('No test summary in validation log')
    report['software_tests']={'passed':int(match[1]),'seconds':float(match[2])}
    manifest=dict(build=build_name,verification=report,
        sha256={name:hashlib.sha256(content).hexdigest() for name,content in sorted(entries.items())},
        excluded=['calibration','pending journal','database','secrets','venv','datasets'],
        limitation='Software validation; real Pi, deployed frontend and PostgreSQL acceptance pending.')
    content=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8')
    (ROOT/'V3_FINAL_MANIFEST.json').write_bytes(content)
    entries['V3_FINAL_MANIFEST.json']=content
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,content in sorted(entries.items()):
            info=zipfile.ZipInfo(name)
            info.create_system=3
            info.external_attr=(0o100755 if name.endswith('.sh') else 0o100644)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            archive.writestr(info,content)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:raise ValueError('ZIP CRC failed')
        for name,content in entries.items():
            if archive.read(name)!=content:raise ValueError('ZIP byte mismatch: '+name)
    report.update(archive=str(output),archive_bytes=output.stat().st_size,
                  archive_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    report_path=(ROOT/'output/v3_final_package_validation.json' if output==OUTPUT
                 else output.with_suffix('.validation.json'))
    report_path.write_text(
        json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--validation',type=Path)
    parser.add_argument('--build-name',default='final_realtime_20261030')
    args=parser.parse_args()
    build(output=args.output,validation=args.validation,build_name=args.build_name)

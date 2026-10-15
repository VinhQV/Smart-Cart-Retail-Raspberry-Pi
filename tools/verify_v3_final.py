"""Verify final release hashes, Python syntax and model labels, without GPIO."""
import ast
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODEL = 'pi/models/gate_v3_final_320.tflite'
MODEL_SHA = '23ac8cfbf80a9e20388ed590849a8969a066d3dd868ea8e06cf2339d780f7fa8'
PREVIOUS_MODEL = 'pi/models/gate_v3_5products_320.tflite'
PREVIOUS_SHA = 'f2c99550cfd3a97f755028fcfd9011da1c7996341eb54b546758c2c6cf519ecf'
NAMES = ['BIMBIMPOCA','CAFEG7','giay uot','sua Vina','sua dac','tay']


def verify(entries):
    required = {MODEL,PREVIOUS_MODEL,'v3/run.py','v3/run_v3.sh','v3/run_v3_final.sh',
        'v3/final_online.py','v3/offline.py','v3/local_result.py','v3/single_model.py',
        'v3/passage_buffer.py','v3/dma_clock.py','v3/setup_hx711_dma.sh',
        'pi/fusion_core.py','pi/fusion_backend.py','pi/gm65_scanner.py',
        'pi/ai_10products_mapping.json','backend/main.py','backend/database.py'}
    missing=required-set(entries)
    if missing:raise ValueError(f'Release missing files: {sorted(missing)}')
    for name,content in entries.items():
        if name.endswith('.py'):
            compile(content,name,'exec')
        if name.endswith('.sh') and b'\r' in content:
            raise ValueError(f'Bash script has CRLF: {name}')
    if hashlib.sha256(entries[MODEL]).hexdigest()!=MODEL_SHA:
        raise ValueError('Final model SHA256 mismatch')
    if hashlib.sha256(entries[PREVIOUS_MODEL]).hexdigest()!=PREVIOUS_SHA:
        raise ValueError('Previous Poca rollback model SHA256 mismatch')
    import io
    with zipfile.ZipFile(io.BytesIO(entries[MODEL])) as model:
        meta=json.loads(model.read('metadata.json'))
    labels=meta['names']
    if isinstance(labels,dict):labels=[labels[str(i)] for i in range(len(labels))]
    if labels!=NAMES or meta.get('task')!='detect' or meta.get('end2end',False):
        raise ValueError('Final model labels/task mismatch')
    mapping=json.loads(entries['pi/ai_10products_mapping.json'])['barcode_to_model_class']
    if not set(NAMES[:-1])<=set(mapping.values()):raise ValueError('Barcode mapping incomplete')
    # Check the imported local module closure, including helpers of the legacy
    # TerminalKeys module. Do not initialize cameras, GPIO or a database here.
    local={Path(name).stem for name in entries if name.endswith('.py')}
    external={'cv2','numpy','serial','ai_edge_litert','tflite_runtime','tensorflow',
              'RPi','board','busio','digitalio','adafruit_vl53l0x','adafruit_bitbangio','smbus','smbus2','pigpio',
              'fastapi','pydantic','psycopg','gpiod','lgpio','picamera2'}
    allowed=local|external|set(sys.stdlib_module_names)
    for name,content in entries.items():
        if not name.startswith(('pi/','v3/','backend/')) or not name.endswith('.py'):continue
        for node in ast.walk(ast.parse(content,filename=name)):
            imports = ([alias.name for alias in node.names] if isinstance(node,ast.Import)
                       else [node.module] if isinstance(node,ast.ImportFrom) and not node.level else [])
            for module in imports:
                if module and module.split('.')[0] not in allowed:
                    raise ValueError(f'Unpackaged local dependency: {name} -> {module}')
    return {'files':len(entries),'model_sha256':MODEL_SHA,'previous_model_sha256':PREVIOUS_SHA,'model_labels':labels,
            'checks':['hashes','Python syntax','Bash LF','model metadata','barcode mapping','local imports']}


def load_entries(root=ROOT):
    manifest=json.loads((root/'V3_FINAL_MANIFEST.json').read_text(encoding='utf-8'))
    entries={}
    for name,sha in manifest['sha256'].items():
        path=root.joinpath(name).resolve()
        if not path.is_relative_to(root.resolve()):raise ValueError('Unsafe manifest path')
        content=path.read_bytes()
        if hashlib.sha256(content).hexdigest()!=sha:raise ValueError('File hash mismatch: '+name)
        entries[name]=content
    return entries


if __name__=='__main__':
    if len(sys.argv)>1:
        with zipfile.ZipFile(sys.argv[1]) as archive:
            if archive.testzip() is not None:raise ValueError('ZIP CRC failed')
            manifest=json.loads(archive.read('V3_FINAL_MANIFEST.json'))
            entries={name:archive.read(name) for name in manifest['sha256']}
            for name,sha in manifest['sha256'].items():
                if hashlib.sha256(entries[name]).hexdigest()!=sha:raise ValueError('ZIP hash mismatch: '+name)
    else:
        entries=load_entries()
    print(json.dumps(verify(entries),ensure_ascii=False,indent=2))

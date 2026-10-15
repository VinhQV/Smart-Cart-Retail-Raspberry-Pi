"""Isolated Linux conversion environment; reuse workspace download cache."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import venv
import zipfile

ROOT=Path(__file__).resolve().parents[1]


if __name__=='__main__':
    runtime=Path(tempfile.mkdtemp(prefix='smartcart-v3-export-20261014-',dir='/var/tmp'))
    venv.EnvBuilder(with_pip=False).create(runtime)
    zipfile.ZipFile(ROOT/'.model-export/pip-bootstrap.whl').extractall(runtime/'lib/python3.12/site-packages')
    python=str(runtime/'bin/python')
    (ROOT/'.model-export/linux_runtime.json').write_text(json.dumps({'runtime':str(runtime),'python':python}))
    print('Isolated Linux runtime:',runtime,flush=True)
    dependencies=['torch==2.11.0+cpu','torchvision==0.26.0+cpu','ultralytics==8.4.177',
                  'litert-torch==0.9.0','ai-edge-litert==2.1.4','torchao==0.17.0']
    subprocess.run([python,'-m','pip','install','--no-compile','--disable-pip-version-check',
        '--timeout','90','--cache-dir',str(ROOT/'.model-export/cache'),
        '--extra-index-url','https://download.pytorch.org/whl/cpu',*dependencies],check=True)
    (ROOT/'.model-export/yolo-config').mkdir(exist_ok=True)
    environment=dict(os.environ,YOLO_CONFIG_DIR=str(ROOT/'.model-export/yolo-config'),
                     OMP_NUM_THREADS='3',OPENBLAS_NUM_THREADS='3',JAX_PLATFORMS='cpu',
                     XLA_PYTHON_CLIENT_PREALLOCATE='false',PYTHONUNBUFFERED='1')
    subprocess.run([python,'-u',str(ROOT/'tools/convert_v3_checkpoint.py'),
        str(ROOT/'output/training/v3_final_yolo11n_320_20261014/weights/best.pt'),
        '--output',str(ROOT/'pi/models/gate_v3_final_320.tflite'),
        '--report',str(ROOT/'output/v3_final_model_conversion.json')],env=environment,check=True)
    with (ROOT/'output/v3_final_model_export_requirements.txt').open('w') as stream:
        subprocess.run([python,'-m','pip','freeze'],stdout=stream,check=True)

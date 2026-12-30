"""Verify the optimized V3 release separately from the unchanged GitHub manifest."""
import hashlib
import json
from pathlib import Path

from verify_v3_final import verify

ROOT = Path(__file__).resolve().parents[1]


def main():
    manifest = json.loads((ROOT/'V3_REALTIME_FIX_MANIFEST.json').read_text(encoding='utf-8'))
    entries = {}
    for name, expected in manifest['sha256'].items():
        path = (ROOT/name).resolve()
        if not path.is_relative_to(ROOT.resolve()):
            raise ValueError('Unsafe manifest path: '+name)
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError('File hash mismatch: '+name)
        entries[name] = content
    result = verify(entries)
    result['build'] = manifest['build']
    result['hardware_tested'] = False
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

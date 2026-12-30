"""Install the extracted patch with preflight hashes, a rollback ZIP and verification."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile


def safe_path(root, name):
    path = (root/name).resolve()
    if not path.is_relative_to(root.resolve()) or path == root.resolve():
        raise ValueError('Unsafe patch path: '+name)
    return path


def running_v3():
    proc = Path('/proc')
    if sys.platform != 'linux':
        return []
    active = []
    for item in proc.iterdir():
        if not item.name.isdigit() or int(item.name) == os.getpid():
            continue
        try:
            command = (item/'cmdline').read_bytes().decode(errors='replace').split('\0')
        except (OSError, ProcessLookupError):
            continue
        if any(arg.replace('\\','/').endswith(('v3/run.py','tools/v3_research.py',
                                               'tools/v3_readable_log.py')) for arg in command):
            active.append(item.name)
    return active


def install(package, target):
    target = target.resolve()
    manifest = json.loads((package/'PATCH_MANIFEST.json').read_text(encoding='utf-8'))
    release = json.loads((package/'payload/V3_REALTIME_FIX_MANIFEST.json').read_text(encoding='utf-8'))
    active = running_v3()
    if active:
        raise ValueError('Stop V3 with Q before installing; running PID(s): '+', '.join(active))
    contents = {}
    for name, expected in manifest['sha256'].items():
        data = safe_path(package/'payload', name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Damaged patch: '+name)
        safe_path(target, name)
        if name.endswith('.py'):
            compile(data, name, 'exec')
        contents[name] = data
    # Check dependencies/model without overwriting device configuration. An
    # unrelated release must not silently receive a partial incompatible patch.
    for name, expected in release['sha256'].items():
        if name in contents:
            continue
        path = safe_path(target, name)
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Base release differs or file missing: '+name)
    backup = target/'backups'/('before_realtime_fix_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.zip')
    backup.parent.mkdir(parents=True, exist_ok=True)
    originals = {}
    with zipfile.ZipFile(backup, 'x', zipfile.ZIP_DEFLATED) as archive:
        for name in contents:
            path = safe_path(target, name)
            originals[name] = path.read_bytes() if path.is_file() else None
            if originals[name] is not None:
                archive.writestr(name, originals[name])
        archive.writestr('ROLLBACK_INFO.json', json.dumps({'new_files': [n for n,d in originals.items() if d is None]}, indent=2))
    print('BACKUP | '+str(backup), flush=True)
    try:
        for name, data in contents.items():
            path = safe_path(target, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        subprocess.run([sys.executable, str(target/'tools/verify_v3_realtime_fix.py')],
                       cwd=target, check=True)
    except BaseException:
        for name, data in originals.items():
            path = safe_path(target, name)
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        print('INSTALL FAILED | Original files restored.', file=sys.stderr)
        raise
    print('INSTALLED | '+release['build'], flush=True)
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.home()/'release_tof_dual_v2')
    parser.add_argument('--package', type=Path, default=Path(__file__).resolve().parent,
                        help='Extracted patch folder containing PATCH_MANIFEST.json and payload/')
    args = parser.parse_args()
    install(args.package, args.root)


if __name__ == '__main__':
    main()

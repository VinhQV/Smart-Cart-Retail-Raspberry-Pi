"""Kiem dependency local cua V2; khong mo GPIO, camera hay network."""
from runtime_paths import PI_DIR
import ast
from pathlib import Path

ROOT = PI_DIR.parent
EXPECTED = {
    'gm65_tof_dual_online_v2', 'fusion_backend', 'fusion_core', 'fusion_hardware',
    'fusion_preview', 'fusion_weight', 'fusion_console', 'gate_buffer', 'cart_detector',
    'gate_detector', 'model_contract', 'gm65_scanner', 'product_labels', 'image_utils',
    'gm65_tof_fast_add_2of3',
}
LEGACY = {
    'gm65_ai_backend_offline_v2', 'gm65_ai_hand_flow', 'gm65_backend',
    'product_detector_offline', 'model_backend', 'detect_10products_image',
    'ai_first_engine', 'ai_only_dual_engine', 'ai_only_presence_engine',
    'dual_camera', 'dual_side_core', 'dual_side_vision', 'online_presence',
}


def main():
    sources = {p.stem:p for p in PI_DIR.glob('*.py')}
    if set(sources) != EXPECTED:
        raise RuntimeError(f'Runtime layout differs: missing={EXPECTED-set(sources)}, extra={set(sources)-EXPECTED}')
    visited = set()

    def visit(name):
        if name in visited:
            return
        visited.add(name)
        tree = ast.parse(sources[name].read_text(encoding='utf-8-sig'),filename=str(sources[name]))
        for node in ast.walk(tree):
            if isinstance(node,ast.ImportFrom):
                imports = [node.module.split('.')[0]] if node.module else []
            elif isinstance(node,ast.Import):
                imports = [alias.name.split('.')[0] for alias in node.names]
            else:
                continue
            for imported in imports:
                if imported in LEGACY:
                    raise RuntimeError(f'{name} still imports removed module {imported}')
                if imported in sources:
                    visit(imported)
    visit('gm65_tof_dual_online_v2')
    visit('gm65_tof_fast_add_2of3')
    if visited != EXPECTED:
        raise RuntimeError(f'Unused runtime source: {EXPECTED-visited}')
    checked = 0
    for folder in ('pi','backend','tests','tools','docs','v3'):
        for source in (ROOT/folder).glob('*.py'):
            compile(source.read_text(encoding='utf-8-sig'),str(source),'exec')
            checked += 1
    for asset in ('run_v2_3tof.sh','run_fast_add_2of3.sh','ai_10products_mapping.json','hx711_calibration.json','requirements.txt'):
        if not (PI_DIR/asset).is_file():
            raise RuntimeError('Missing V2 asset: '+asset)
    print(f'OK: {len(visited)} runtime modules reachable; {checked} Python files compile; no legacy imports.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

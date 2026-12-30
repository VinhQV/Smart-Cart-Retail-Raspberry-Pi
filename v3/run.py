#!/usr/bin/env python3
"""V3 offline by default: two cameras, three ToF triggers and one shared model."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))

def V3Runtime(*args, **kwargs):
    # multiprocessing spawn imports this entry module in the GPIO child.
    # Keep OpenCV/NumPy/LiteRT out of that startup path.
    from single_model import V3Runtime as Runtime
    return Runtime(*args, **kwargs)


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                    epilog="No backend URL: local recognition only. --show-ai opens the preview.")
    parser.add_argument("--backend-url", default=None, help="Optional: enable online cart transactions")
    parser.add_argument("--model", type=Path, default=None,
                        help="Shared model for both offline and final online recognition")
    parser.add_argument('--mapping',type=Path,default=ROOT/'pi/ai_10products_mapping.json')
    parser.add_argument('--state-file',type=Path,default=ROOT/'pi/data/fusion_pending.sqlite3',
                        help='Same durable pending journal as V2; stop V2 before running V3')
    parser.add_argument('--session-id',default='')
    parser.add_argument('--port',default='/dev/serial/by-id/usb-USBKey_Chip_USBKey_Module_202730041341-if00')
    parser.add_argument('--baud',type=int,default=9600)
    parser.add_argument('--dedupe-seconds',type=float,default=2.)
    parser.add_argument('--catalog-refresh-seconds',type=float,default=30.)
    parser.add_argument('--technical-log',action='store_true')
    parser.add_argument('--no-buzzer', action='store_true', help='Disable transaction confirmation beep')
    parser.add_argument('--buzzer-gpio', type=int, default=11, help='Active-high buzzer BCM pin (default 11, physical 23)')
    parser.add_argument('--buzzer-seconds', type=float, default=.12, help='One confirmation pulse duration')
    parser.add_argument("--cam0-buffers", type=int, default=4)
    parser.add_argument("--cam2-buffers", type=int, default=4)
    parser.add_argument("--live-tail-seconds", type=float, default=.45)
    parser.add_argument("--opencv-threads", type=int, default=1)
    args, remaining = parser.parse_known_args(argv)
    if args.model is None:
        args.model = ROOT / "pi/models/gate_v3_final_320.tflite"
    if not 1 <= args.cam0_buffers <= 32 or not 1 <= args.cam2_buffers <= 32:
        parser.error("Camera buffers must be from 1 to 32")
    if not 0 <= args.live_tail_seconds <= 2 or args.opencv_threads < 1:
        parser.error("Invalid tail duration or OpenCV threads")
    forbidden = {"--cart-model", "--gate-model", "--cart-camera-buffers", "--gate-camera-buffers"}
    if any(option.split('=')[0] in forbidden for option in remaining):
        parser.error("V3 uses --model and --cam0-buffers/--cam2-buffers")
    from offline import arguments as offline_arguments
    engine = offline_arguments(remaining,args)
    if not args.no_buzzer and (not 0 <= args.buzzer_gpio <= 27
            or args.buzzer_gpio in (2, 3, *engine.tof_xshut_gpios)
            or not .02 <= args.buzzer_seconds <= 1):
        parser.error('Invalid buzzer settings or GPIO conflicts with I2C/ToF')
    if args.backend_url:
        from urllib.parse import urlsplit
        from model_labels import load_model_labels
        from final_online import validate_mapping
        parsed = urlsplit(args.backend_url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
            parser.error('Backend URL must be http(s), without embedded credentials')
        if (args.baud < 1 or not 0 <= args.dedupe_seconds <= 30
                or not 1 <= args.catalog_refresh_seconds <= 3600):
            parser.error('Invalid scanner/catalog configuration')
        if engine.no_weight or engine.ai_policy != 'realtime':
            parser.error('V3 final requires HX711 and --ai-policy realtime')
        validate_mapping(args.mapping,load_model_labels(args.model,online=True))
        engine.online_config = args
        engine.backend_url = args.backend_url
    return args, engine


def main():
    import cv2
    args, engine_args = arguments()
    cv2.setNumThreads(args.opencv_threads)
    from offline import main as offline_main
    offline_main(engine_args,V3Runtime(args.live_tail_seconds))


if __name__ == "__main__":
    import cv2
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, ValueError, OSError, cv2.error) as exc:
        raise SystemExit(f"V3 failed: {exc}") from None

"""Shared V3 capture/recognition loop, optionally bridged to final transactions."""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path
import statistics
import time

import cv2
import numpy as np

from fusion_hardware import CameraWorker, ToFWorker
from fusion_preview import put_fitted
from gm65_tof_dual_online_v2 import TerminalKeys
from product_labels import CLASS_NAMES_11
from fusion_weight import HX711Worker
from local_result import LocalResult, load_weights
from scale_process import ProcessScale, scale_diagnostics, reserve_scale_cpu
from passage_buffer import PassageBuffer
from fast_tof import FastToFWorker
from weight_wake import WeightWake
from single_model import gate_rows


CAM0 = "/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0"
CAM2 = "/dev/v4l/by-id/usb-Jieli_Technology_USB_Composite_Device-video-index0"
WINDOW = "V3 OFFLINE | 2 cameras / 3 ToF / 1 model | Q: quit"


def arguments(argv, common):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cart-camera", default=CAM0)
    parser.add_argument("--gate-camera", default=CAM2)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--tof-xshut-gpios", type=int, nargs=3, default=(17, 27, 22))
    parser.add_argument("--tof-max-mm", type=int, default=500)
    parser.add_argument("--tof-hits", type=int, default=2)
    parser.add_argument("--tof-clear", type=int, default=5)
    parser.add_argument("--tof-poll", type=float, default=.05)
    parser.add_argument("--show-ai", action="store_true")
    parser.add_argument('--ups-battery', action='store_true',
                        help='Read Waveshare 2S UPS HAT at 0x42 on shared ToF I2C')
    parser.add_argument("--trace-passages", action="store_true", help="Log baseline and accepted identity evidence")
    parser.add_argument("--save-failed-clips", action="store_true", help="Save up to 20 failed passages for diagnosis")
    parser.add_argument("--debug-dir", type=Path,
                        default=Path(__file__).resolve().parent / "data/failed")
    parser.add_argument("--preview-fps", type=int, default=8)
    parser.add_argument("--ai-policy", choices=("realtime", "selected", "live"), default="realtime")
    parser.add_argument("--warmup-calls", type=int, default=3)
    parser.add_argument("--camera-ring-frames", type=int, default=32)
    parser.add_argument("--buffer-pre-seconds", type=float, default=.65)
    parser.add_argument("--tof-mode", choices=("continuous", "single", "legacy"), default="continuous")
    parser.add_argument("--capture-poll", type=float, default=.01)
    parser.add_argument("--tof-budget-us", type=int, default=20000)
    parser.add_argument("--no-weight-wake", action="store_true")
    parser.add_argument("--passage-max-seconds", type=float, default=30.)
    parser.add_argument("--confidence", type=float, default=.5)
    parser.add_argument("--no-weight", action="store_true", help="Camera/ToF recognition only")
    parser.add_argument("--weight-reader", choices=("process", "thread"), default="process",
                        help="Isolate GPIO clocking in a process (default), or compare the previous thread reader")
    parser.add_argument("--weight-clock", choices=("dma", "native", "python"), default=None,
                        help="Pi 4 DMA clock (process default), previous native C, or legacy Python")
    parser.add_argument("--weight-calibration", type=Path,
                        default=Path(__file__).resolve().parents[1] / "pi/hx711_calibration.json")
    parser.add_argument("--product-weights", type=Path, default=Path(__file__).with_name("product_weights.json"))
    parser.add_argument("--result-confidence", type=float, default=.8)
    parser.add_argument('--identity-frames',type=int,choices=(1,2),default=None,
                        help='Strong product images needed: realtime default 1; legacy default 2')
    parser.add_argument('--roi-retries',type=int,default=2,
                        help='Realtime same-image crop retries per ToF passage (0 disables; max 4)')
    parser.add_argument("--weight-tolerance-g", type=float, default=10.)
    parser.add_argument("--buffer-frames", type=int, default=32, help="Saved passage frames per camera")
    parser.add_argument("--buffer-ai-calls", type=int, default=6, help="Maximum extra model calls per passage")
    parser.add_argument("--buffer-ai-seconds", type=float, default=None,
                        help="Soft recovery budget: realtime with ROI 4s; otherwise 3s")
    args = parser.parse_args(argv)
    args.identity_frames = args.identity_frames or (1 if args.ai_policy == 'realtime' else 2)
    if args.buffer_ai_seconds is None:
        args.buffer_ai_seconds = 4. if args.ai_policy == 'realtime' and args.roi_retries else 3.
    args.weight_clock = args.weight_clock or ("dma" if args.weight_reader == "process" else "python")
    if args.weight_clock in ("native", "dma") and args.weight_reader != "process":
        parser.error("Native/DMA HX711 clock requires --weight-reader process")
    if (min(args.width, args.height, args.fps, args.threads, args.tof_max_mm,
            args.tof_hits, args.tof_clear, args.preview_fps) < 1
            or not math.isfinite(args.tof_poll) or args.tof_poll <= 0
            or not 0 < args.confidence <= 1 or not .4 <= args.result_confidence <= 1
            or not 0 <= args.roi_retries <= 4
            or not math.isfinite(args.weight_tolerance_g) or args.weight_tolerance_g < 0
            or not 8 <= args.buffer_frames <= 96 or not 0 <= args.buffer_ai_calls <= 12
            or not 0 < args.buffer_ai_seconds <= 8
            or args.ai_policy in ('selected','realtime') and args.buffer_ai_calls < 2
            or not 1 <= args.warmup_calls <= 10 or not 16 <= args.camera_ring_frames <= 64
            or not .35 <= args.buffer_pre_seconds <= 1.
            or not math.isfinite(args.capture_poll) or not .005 <= args.capture_poll <= .1
            or not 20000 <= args.tof_budget_us <= 100000
            or not 5 <= args.passage_max_seconds <= 120
            or len(set(args.tof_xshut_gpios)) != 3):
        parser.error("Invalid camera, AI or ToF settings")
    if args.cart_camera == args.gate_camera:
        parser.error("Select two different camera devices")
    if not common.model.is_file():
        parser.error(f"Missing model: {common.model}; copy your model export to pi/models/ "
                     "or select its actual path with --model. No automatic model fallback.")
    args.cart_model = common.model
    if not args.debug_dir.is_absolute():
        args.debug_dir = Path(__file__).resolve().parents[1] / args.debug_dir
    args.live_tail_seconds = common.live_tail_seconds
    args.cam0_buffers, args.cam2_buffers = common.cam0_buffers, common.cam2_buffers
    if not args.no_weight:
        if not args.weight_calibration.is_file():
            parser.error(f"Missing scale calibration: {args.weight_calibration}")
        if args.ai_policy != 'realtime' and not args.product_weights.is_file():
            parser.error(f"Missing local product weights: {args.product_weights}")
    return args


def render(source, snapshot, sample, state, now, confidence, result_text="", weight_text="",
           class_names=CLASS_NAMES_11):
    packet, fps, error = snapshot
    recent = sample is not None and 0 <= now - sample[0].stamp <= .75
    # Boxes belong to the inferred snapshot, never a different live frame.
    image = sample[0].frame if recent else packet.frame if packet is not None else None
    frame = np.zeros((480, 640, 3), np.uint8) if image is None else cv2.resize(image, (640, 480))
    if recent:
        sx, sy = 640 / image.shape[1], 480 / image.shape[0]
        for row in sample[1]:
            if source == "cart":
                (x, y, width, height), class_id, score = row
                label, box = class_names[class_id], (x, y, x + width, y + height)
            else:
                label, score, box = row
            if score < confidence:
                continue
            x1, y1, x2, y2 = box
            left, top, right, bottom = round(x1*sx), round(y1*sy), round(x2*sx), round(y2*sy)
            cv2.rectangle(frame, (left, top), (right, bottom), (0, 255, 0), 2)
            put_fitted(frame, f"{label} {score:.2f}", (max(0, left), max(50, top-5)), 600,
                       color=(0, 255, 0))
    cv2.rectangle(frame, (0, 0), (639, 36), (0, 0, 0), -1)
    put_fitted(frame, f"{'CAM0' if source == 'cart' else 'CAM2'} {fps:.1f} FPS | "
               f"{state} | {'AI snapshot' if recent else 'LIVE'}", (10, 25), 620)
    if error or packet is None or now - packet.stamp > 1:
        put_fitted(frame, error or "Waiting for fresh camera frames", (10, 250), 620,
                   color=(0, 0, 255))
    if weight_text or result_text:
        cv2.rectangle(frame, (0, 421), (639, 479), (0, 0, 0), -1)
        put_fitted(frame, weight_text, (10, 444), 620, color=(0, 255, 255))
        put_fitted(frame, result_text, (10, 469), 620, scale=.48)
    return frame


def main(args, runtime):
    online_config = getattr(args,'online_config',None)
    print('V3 BUILD | '+('final_realtime_20261030' if online_config else 'reliable_candidate_20261013'),flush=True)
    realtime = args.ai_policy == 'realtime'
    buffered = args.ai_policy in ('selected','realtime')
    print(("V3 FINAL | 2 camera + 3 ToF + 1 model | AI realtime + HX711 + SQL + GM65 + backend"
           if online_config else "V3 OFFLINE | 2 camera + 3 ToF + 1 model | chỉ nhận diện cục bộ; không gọi backend")
          + " | Q: thoát giữ phiên",flush=True)
    with ExitStack() as stack:
        scale_cpu = None
        if not args.no_weight and args.weight_reader == "process" and args.weight_clock in ("native", "dma"):
            scale_cpu, restore_cpu = reserve_scale_cpu()
            stack.callback(restore_cpu)
        runtime.start(args)
        stack.callback(runtime.close)
        names = list(runtime.owner.names)
        name_to_id = {name: index for index, name in enumerate(names)}
        scale, result, offset = None, None, 0.
        if not args.no_weight:
            calibration = json.loads(args.weight_calibration.read_text(encoding="utf-8"))
            offset = float(calibration["zero_offset"])
            if not math.isfinite(offset):
                raise ValueError("Invalid scale zero_offset")
            weights = ({name:None for name in names if name != 'tay'} if realtime else
                       load_weights(args.product_weights,names))
            result = LocalResult(weights, args.result_confidence,
                                 args.weight_tolerance_g, class_names=names, trace=args.trace_passages,
                                 pre_seconds=args.buffer_pre_seconds if buffered else 0.,
                                 max_duration=args.passage_max_seconds,
                                 identity_max_clear_age=1.5 if buffered else None,
                                 transient_clear_seconds=.35 if buffered else 0.,
                                 weight_guided=buffered,
                                 product_only=realtime,confirm_while_trigger=realtime,
                                 verify_product_weight=not realtime,
                                 min_identity_frames=args.identity_frames,
                                 require_both_views=not (realtime and args.identity_frames == 1),
                                 retain_add_candidates=realtime,reuse_confirmed_baseline=realtime,
                                 recovery_grace=1. if realtime else None)
            scale = (ProcessScale(args.weight_calibration, clock_backend=args.weight_clock, cpu=scale_cpu)
                     if args.weight_reader == "process"
                     else HX711Worker(args.weight_calibration))
            stack.callback(scale.close)
            print(f"V3 CÂN | reader={args.weight_reader} | clock={args.weight_clock} | HX711 đang đọc liên tục; "
                  "chờ cân ổn định trước khi bỏ món đầu tiên", flush=True)
        cameras = []
        for source, device, buffers in (("cart", args.cart_camera, args.cam0_buffers),
                                         ("gate", args.gate_camera, args.cam2_buffers)):
            camera = CameraWorker(source, device, args.width, args.height, args.fps,
                                  buffer_frames=buffers,
                                  ring_frames=args.camera_ring_frames if buffered else 1)
            stack.callback(camera.close)
            cameras.append(camera)
        tof = (ToFWorker(args.tof_max_mm, args.tof_hits, args.tof_clear, args.tof_poll,
                        xshut_gpios=args.tof_xshut_gpios, use_absolute_gate=True)
               if args.tof_mode == 'legacy' else
               FastToFWorker(args.tof_max_mm,args.tof_clear,args.capture_poll,
                             args.tof_xshut_gpios,args.tof_mode,args.tof_budget_us,hits=args.tof_hits))
        stack.callback(tof.close)
        if args.ups_battery:
            from ups_battery import BatteryMonitor
            battery = BatteryMonitor(tof.i2c)
            stack.callback(battery.close)
        runtime.bind(*cameras, tof)
        stack.callback(runtime.close)
        online = None
        if online_config:
            from final_online import FinalOnline
            buzzer = None
            if not getattr(online_config, 'no_buzzer', False):
                from buzzer import TransactionBuzzer
                pin = getattr(online_config, 'buzzer_gpio', 11)
                if pin in (int(calibration['dt_pin']), int(calibration['sck_pin'])):
                    raise ValueError('Buzzer GPIO conflicts with HX711 calibration pins')
                buzzer = TransactionBuzzer(pin, getattr(online_config, 'buzzer_seconds', .12))
                stack.callback(buzzer.close)
            online = FinalOnline(online_config,names,offset,buzzer=buzzer)
            stack.callback(online.close)
            stack.enter_context(online.ctrl_c_reset())
            print('V3 FINAL | C: hủy lượt chưa gửi sau khi khôi phục giỏ | S: xem giỏ | Ctrl+C: reset phiên',flush=True)
        passage = (PassageBuffer(cameras, args.buffer_frames, args.buffer_ai_calls, args.buffer_ai_seconds,
                                class_names=names, selected_mode=True,
                                pre_seconds=args.buffer_pre_seconds,
                                verification_calls=2,
                                verification_confidence=args.result_confidence,
                                weight_guided=scale is not None,
                                async_rank=True) if buffered else None)
        weight_wake = WeightWake() if passage and scale and not realtime and not args.no_weight_wake else None
        if passage and args.save_failed_clips:
            args.debug_dir = args.debug_dir / f"session_{time.time_ns()}"
            print(f"V3 DEBUG | Thư mục ảnh lỗi phiên này: {args.debug_dir}",flush=True)
        if passage:
            print(f"V3 POLICY | {args.ai_policy} | prebuffer={args.buffer_pre_seconds:.2f}s | "
                  f"ring={args.camera_ring_frames}/camera | weight-wake={bool(weight_wake)} | "
                  "rank=async | "
                  f"passage-max={args.passage_max_seconds:.0f}s", flush=True)
            stack.callback(passage.close)
            if realtime:
                print('V3 FLOW | ToF -> AI ngay trên ảnh rõ trong ring | chỉ vật, không cần tay | '
                      'cân ổn định tăng=ADD giảm=REMOVE | chốt được trước CLEAR',flush=True)
                print(f'V3 CONFIRM | cần {args.identity_frames} ảnh | confidence>={args.result_confidence:.2f} | '
                      f"{'không chờ góc còn lại' if args.identity_frames == 1 else 'kiểm cả hai góc'} | "
                      'cân mới và ổn định bắt buộc',flush=True)
                print(f'V3 RECOVERY | ROI max={args.roi_retries}/lượt | cùng ảnh, một interpreter | '
                      f'budget={args.buffer_ai_seconds:.1f}s | giữ ảnh ADD khi chờ cân',flush=True)
        else:
            print(f"V3 POLICY | live | ToF -> latest CAM0/CAM2 -> AI | buffer OFF | "
                  f"weight-wake=False | tail={args.live_tail_seconds:.2f}s",flush=True)
        keys = stack.enter_context(TerminalKeys())
        window = ('V3 FINAL | 2 cameras / 3 ToF / 1 model | Q: quit | C: cancel | S: cart'
                  if online else WINDOW)
        if args.show_ai:
            stack.callback(cv2.destroyAllWindows)
            cv2.namedWindow(window, cv2.WINDOW_NORMAL | cv2.WINDOW_GUI_NORMAL)
            cv2.resizeWindow(window, 1280, 480)
        samples = {"cart": None, "gate": None}
        next_preview, next_status = 0., 0.
        last_result_status = ""
        restarts = [camera.restarts() for camera in cameras]
        state = "WAIT ToF"
        while True:
            now = time.monotonic()
            distance, error = tof.snapshot()
            if error:
                raise RuntimeError(error)
            edges = list(tof.drain())
            if online:
                online_snapshots = [camera.snapshot() for camera in cameras]
                epochs = tuple(camera.restarts() for camera in cameras)
                now = time.monotonic()
                healthy = all(packet is not None and not fault and 0 <= now-packet.stamp <= 1.
                              for packet,_,fault in online_snapshots)
                # Invalidate a queued POST before consuming its preflight reply.
                # A short ENTER+CLEAR must not be mistaken for untracked weight
                # simply because the reader is already CLEAR at this instant.
                for edge, stamp, *_ in edges:
                    online.edge(edge,stamp)
                online.poll(scale.tracker,now,tof.is_clear() and
                            not any(row[0] == 'enter' for row in edges),healthy,epochs)
                if online.take_reset():
                    result.reset_context()
                    if passage:
                        passage.finish()
                    runtime.stop_live()
                    samples = {'cart':None,'gate':None}
                if not online.recognition_allowed:
                    runtime.stop_live()
            # Complete the old clip before a new ENTER can close its passage.
            for source, packet, rows, token in (passage.advance(runtime, now, need_more=False)
                    if passage and (not online or online.recognition_allowed) else ()):
                samples[source] = (packet, rows)
                if result:
                    result.observe(source, packet, rows, now, buffer_token=token)
            for edge, stamp, ranges, *anchors in edges:
                state = "TRIGGER" if edge == "enter" else "CLEAR"
                if online:
                    if edge == 'enter' and not online.can_enter:
                        print(f'V3 FINAL | không mở lượt khi {online.state}; chờ giao dịch hiện tại',flush=True)
                        continue
                if edge == "enter":
                    if result and result.await_clear:
                        print('V3 PASSAGE | Đã chốt; bỏ ENTER lặp khi ToF chưa nhả',flush=True)
                        continue
                    samples = {"cart": None, "gate": None}
                    if result:
                        raw_enter = anchors[1] if len(anchors) >= 2 else None
                        previous = result.enter(raw_enter if raw_enter is not None else stamp, scale.tracker)
                        if online:
                            online.outcome(result.take_outcome(),scale.tracker,time.monotonic())
                            if not online.can_enter or not online.begin(result.event,scale.tracker,
                                    tuple(camera.restarts() for camera in cameras)):
                                result.reset_context()
                                if passage:
                                    passage.finish()
                                runtime.stop_live()
                                continue
                        if previous:
                            if not online:
                                print(previous, flush=True)
                            if passage and args.save_failed_clips and previous.startswith("CHƯA XÁC NHẬN"):
                                passage.save_debug(args.debug_dir,previous,scale.tracker,offset)
                    anchor = anchors[1] if len(anchors) >= 2 and anchors[1] is not None else stamp
                    if passage and result and result.event and passage.token == result.event.number:
                        passage.resume()
                    elif passage:
                        passage.begin(anchor, result.event.number if result and result.event else None,
                                      floor=result.event.evidence_floor if result and result.event else None)
                    else:
                        runtime.extend_live(time.monotonic()+args.live_tail_seconds)
                    if realtime:
                        if hasattr(runtime,'begin_live'):
                            runtime.begin_live(anchor,passage.token if passage else anchor)
                        else:
                            runtime.extend_live(time.monotonic()+args.live_tail_seconds)
                else:
                    if passage:
                        passage.clear(stamp)
                    if result:
                        result.clear(stamp)
                    # Let the shared model finish both angles even if one invoke
                    # lasts longer than the normal 450ms live tail.
                    if realtime:
                        runtime.stop_live()  # In-flight AI finishes; buffered exit frames get priority.
                    else:
                        runtime.extend_live(time.monotonic() + (1.5 if passage else args.live_tail_seconds))
                print(f"V3 ToF | {edge.upper()} | {ranges} | stamp={stamp:.3f}", flush=True)
            if result:
                clear = tof.is_clear()
                wake = (weight_wake.observe(scale.tracker,now,
                                            busy=result.event is not None or not clear)
                        if weight_wake else None)
                if wake is not None:
                    result.enter(wake.stamp,scale.tracker,baseline_override=wake.baseline)
                    passage.begin(wake.stamp,result.event.number,floor=result.event.evidence_floor)
                    passage.clear(now)
                    result.clear(now)
                    state = 'WEIGHT WAKE'
                    samples = {'cart':None,'gate':None}
                    print(f"V3 WEIGHT WAKE | #{result.event.number} | "
                          "ToF clear nhưng cân đổi; phục hồi ảnh, không đoán sản phẩm từ gram", flush=True)
                elif result.event is None and clear:
                    result.remember_ready(scale.tracker,now)
            if realtime and passage and (not online or online.recognition_allowed):
                passage.collect(time.monotonic())
            for source, packet, rows in runtime.drain():
                raw_rows = (rows if source == "cart" else
                            [((int(box[0]), int(box[1]), int(box[2]-box[0]), int(box[3]-box[1])),
                              name_to_id[label], score) for label, score, box in rows])
                if passage:
                    if realtime and passage.token is not None and passage.frames[source]:
                        raw_rows = passage.filter_rows(source,packet,raw_rows)
                        rows = raw_rows if source == 'cart' else gate_rows(raw_rows,names)
                    passage.note(source, packet, raw_rows)
                samples[source] = (packet, rows)
                if result and (not online or online.recognition_allowed):
                    result.observe(source, packet, rows, time.monotonic())
            snapshots = [camera.snapshot() for camera in cameras]
            if passage and result and result.event and (not online or online.recognition_allowed):
                passage.focus_weight(result.capture_window(scale.tracker,time.monotonic()))
                focus = passage.weight_focus
                if (realtime and focus is not None and passage.clear_at is not None
                        and focus.anchor > passage.clear_at):
                    runtime.extend_live(min(time.monotonic()+args.live_tail_seconds,focus.anchor+.75))
            if passage and (not online or online.recognition_allowed):
                passage.collect(time.monotonic())
            for source, packet, rows, token in (passage.advance(runtime, time.monotonic(),
                                                              need_more=False) if passage and (not online or online.recognition_allowed) else ()):
                samples[source] = (packet, rows)
                if result:
                    result.observe(source, packet, rows, time.monotonic(), buffer_token=token)
            event = result.event if result else None
            identity_ready = result.identity_ready() if result else False
            if passage and (not online or online.recognition_allowed):
                passage.advance(runtime, time.monotonic(),
                                need_more=not identity_ready and not (event and event.invalid),
                                poll=False, allow_active=passage.token is not None and (
                                    not realtime or passage.weight_focus is not None and passage.calls < 2))
            weight_text = ""
            if scale:
                now = time.monotonic()
                current_restarts = [camera.restarts() for camera in cameras]
                if (current_restarts != restarts or any(error or packet is None or now-packet.stamp > 1
                                                       for packet, _, error in snapshots)):
                    result.invalidate("Camera mất kết nối trong lượt nhận diện")
                restarts = current_restarts
                plateau = scale.tracker.current(now)
                rows = scale.tracker.samples_since(now - .55, now)
                fresh = bool(rows and now - rows[-1].stamp <= .2)
                shown_raw = (plateau.raw if plateau else
                             statistics.median(row.raw for row in rows[-3:]) if len(rows) >= 3 else None)
                weight_text = (f"Cân {(shown_raw-offset)/scale.tracker.factor:+.1f} g | "
                               f"{'ổn định' if plateau else 'đang dao động'}" if fresh and shown_raw is not None
                               else "Cân: chờ đủ mẫu mới" if fresh else "Cân: chưa có mẫu mới")
                message = (result.tick(scale.tracker,now,tof.is_clear(),
                    recovery_complete=(passage.exhausted(now) and (not realtime or runtime.live_complete()))
                    if passage else runtime.live_complete())
                    if not online or online.recognition_allowed else None)
                if online:
                    online.outcome(result.take_outcome(),scale.tracker,now)
                    if passage and args.save_failed_clips and online.state == 'scan':
                        passage.save_debug(args.debug_dir,online.last_scan_reason,scale.tracker,offset)
                    if not online.recognition_allowed:
                        runtime.stop_live()
                if message:
                    if not online:
                        print(message, flush=True)
                    if passage and args.save_failed_clips and message.startswith("CHƯA XÁC NHẬN"):
                        passage.save_debug(args.debug_dir,message,scale.tracker,offset)
                    if passage:
                        passage.finish()
                elif not online and result.status != last_result_status:
                    print(f"V3 | {result.status}", flush=True)
                last_result_status = result.status
            elif passage and passage.recovery_started is not None and passage.pending is None and (
                    passage.calls >= passage.max_calls or now-passage.recovery_started >= passage.max_seconds):
                passage.finish()
            if now >= next_status:
                print(f"V3 STATUS | CAM0 {snapshots[0][1]:.1f} FPS | "
                      f"CAM2 {snapshots[1][1]:.1f} FPS | ToF {distance} | {state} | {weight_text}", flush=True)
                if scale:
                    print(f"V3 HX711 | {scale_diagnostics(scale)}", flush=True)
                    print(f"V3 COUNTERS | opened={result.number} | {'local candidates' if online else 'confirmed'} "
                          f"ADD={result.confirmed_actions['add']} REMOVE={result.confirmed_actions['remove']}",flush=True)
                if online:
                    print(f'V3 FINAL STATUS | {online.status} | server ACK ADD={online.accepted["add"]} REMOVE={online.accepted["remove"]}',flush=True)
                if callable(getattr(type(tof),'diagnostics',None)):
                    print(f"V3 ToF GUARD | {tof.diagnostics()}",flush=True)
                next_status = now + 5
            key, _ = keys.read()
            if key == "q":
                break
            if online and key in ('c','C'):
                online.cancel(scale.tracker,now,tof.is_clear(),healthy)
            if online and key in ('s','S'):
                print(f'V3 FINAL CART | session {online.session} | {online.snapshot.get("cart")}',flush=True)
            if args.show_ai:
                if now >= next_preview:
                    panels = [render(source, snapshot, samples[source], state, now, args.confidence,
                                     online.status if online else result.status if result else "", weight_text, class_names=names)
                              for source, snapshot in zip(("cart", "gate"), snapshots)]
                    cv2.imshow(window, np.hstack(panels))
                    next_preview = now + 1 / args.preview_fps
                gui_key = cv2.waitKey(5) & 255
                if gui_key in (ord("q"), ord("Q"), 27):
                    break
                if online and gui_key in (ord('c'),ord('C')):
                    online.cancel(scale.tracker,now,tof.is_clear(),healthy)
                if online and gui_key in (ord('s'),ord('S')):
                    print(f'V3 FINAL CART | session {online.session} | {online.snapshot.get("cart")}',flush=True)
                if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                    break
            else:
                time.sleep(.01)

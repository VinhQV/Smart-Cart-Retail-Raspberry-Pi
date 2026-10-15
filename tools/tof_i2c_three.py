#!/usr/bin/env python3
"""Diagnose three VL53L0X sensors on one I2C bus with separate XSHUT pins.

Each sensor needs VIN, GND, SDA, SCL and its own XSHUT connection. The three
default 0x29 addresses are changed at startup; they revert after power loss.
This diagnostic does not run the AI model or change the cart.
"""
from runtime_paths import PI_DIR

import argparse
import time

from fusion_hardware import MultiRangeGate, RangeGate, calibrate_tof_baselines


ADDRESSES = (0x30, 0x31, 0x32)


def scan_addresses(i2c):
    for _ in range(20):
        if i2c.try_lock():
            break
        time.sleep(0.01)
    else:
        raise RuntimeError("I2C bus remained locked during address scan")
    try:
        return set(i2c.scan())
    finally:
        i2c.unlock()


def arguments():
    parser = argparse.ArgumentParser(description="Read three I2C VL53L0X sensors")
    parser.add_argument("--xshut", type=int, nargs=3, default=(17, 27, 22),
                        metavar=("GPIO1", "GPIO2", "GPIO3"),
                        help="Three BCM GPIO numbers wired to the sensors' XSHUT pins")
    parser.add_argument("--tof-trigger-deltas-mm", type=int, nargs=3,
                        default=(100, 70, 100), metavar=("LEFT", "MID", "RIGHT"))
    parser.add_argument("--tof-max-mm", type=int, default=500)
    parser.add_argument("--tof-gate-mode", choices=("absolute", "baseline"),
                        default="absolute")
    parser.add_argument("--tof-empty-baselines-mm", type=int, nargs=3,
                        metavar=("LEFT", "MID", "RIGHT"),
                        help="Optional expected empty ranges; omit to measure a new installation")
    parser.add_argument("--tof-baseline-tolerance-mm", type=int, default=120)
    parser.add_argument("--tof-hits", type=int, default=2)
    parser.add_argument("--tof-clear", type=int, default=5)
    parser.add_argument("--tof-poll", type=float, default=0.05)
    parser.add_argument("--raw-only", action="store_true",
                        help="Print all three raw ranges without empty-basket calibration")
    args = parser.parse_args()
    if len(set(args.xshut)) != 3 or any(pin < 0 for pin in args.xshut):
        parser.error("XSHUT needs three different BCM GPIO numbers")
    if (min(*args.tof_trigger_deltas_mm, args.tof_max_mm, args.tof_hits, args.tof_clear,
            args.tof_baseline_tolerance_mm) < 1 or args.tof_poll <= 0):
        parser.error("ToF settings must be positive")
    return args


def initialize_sensors(i2c, pins, gpios, sensor_factory):
    """Bring each sensor out of reset alone, then assign a unique address."""
    for pin in pins:
        pin.switch_to_output(value=False)
    time.sleep(0.10)
    found = scan_addresses(i2c)
    print("All XSHUT LOW: I2C addresses " +
          (", ".join(f"0x{address:02X}" for address in sorted(found)) or "none"),
          flush=True)
    if 0x29 in found:
        raise RuntimeError(
            "0x29 still responds with all XSHUT LOW: at least one ToF is not "
            "controlled by its XSHUT wire. Check all three XSHUT connections."
        )

    sensors = []
    for number, (pin, gpio, address) in enumerate(
            zip(pins, gpios, ADDRESSES), start=1):
        pin.value = True
        time.sleep(0.10)
        found = scan_addresses(i2c)
        if 0x29 not in found:
            raise RuntimeError(
                f"ToF{number} on XSHUT BCM{gpio} did not appear at 0x29. "
                f"I2C sees {', '.join(f'0x{address:02X}' for address in sorted(found)) or 'no devices'}. "
                "Check this sensor's power, GND, SDA, SCL, XSHUT and BCM pin number."
            )
        try:
            sensor = sensor_factory(i2c, io_timeout_s=5.0)
            sensor.set_address(address)
        except Exception as exc:
            raise RuntimeError(
                f"ToF{number} failed: check its VCC/GND/SDA/SCL and "
                f"XSHUT on BCM{gpio}; all other XSHUT pins must be connected"
            ) from exc
        sensors.append(sensor)
        print(f"ToF{number}: XSHUT BCM{gpio}, I2C 0x{address:02X} OK", flush=True)
    return sensors


def main():
    args = arguments()
    try:
        import board
        import digitalio
        import adafruit_bitbangio as bitbangio
        import adafruit_vl53l0x
    except ImportError as exc:
        raise RuntimeError("Use the Pi environment with Blinka and adafruit_vl53l0x") from exc

    pins = []
    i2c = None
    try:
        for gpio in args.xshut:
            pins.append(digitalio.DigitalInOut(getattr(board, f"D{gpio}")))
        i2c = bitbangio.I2C(board.SCL, board.SDA)
        sensors = initialize_sensors(i2c, pins, args.xshut,
                                     adafruit_vl53l0x.VL53L0X)
        if args.raw_only:
            print("RAW ONLY | 8190/8191 means no usable range; Ctrl+C to stop",
                  flush=True)
            while True:
                readings = []
                for number, sensor in enumerate(sensors, start=1):
                    try:
                        readings.append(f"ToF{number}={sensor.range} mm")
                    except Exception as exc:
                        readings.append(f"ToF{number}=ERROR({exc})")
                print(" | ".join(readings), flush=True)
                time.sleep(max(args.tof_poll, .2))
        if args.tof_gate_mode == "absolute":
            gate = RangeGate(args.tof_max_mm, args.tof_hits, args.tof_clear)
            zone_gates = [RangeGate(args.tof_max_mm, args.tof_hits,
                                    args.tof_clear) for _ in sensors]
            print(f"ABSOLUTE GATE | any ToF <{args.tof_max_mm} mm triggers; "
                  "8190/8191 = clear", flush=True)
        else:
            print("Keep basket empty and hands away during ToF calibration", flush=True)
            samples = []
            for _ in range(24):
                samples.append(tuple(sensor.range for sensor in sensors))
                time.sleep(.05)
            baselines = calibrate_tof_baselines(
                samples, args.tof_empty_baselines_mm, args.tof_baseline_tolerance_mm)
            print("EMPTY BASELINES | " + " ".join(f"{value:.0f}" for value in baselines) +
                  " mm", flush=True)
            gate = MultiRangeGate(baselines, args.tof_trigger_deltas_mm,
                                  args.tof_hits, args.tof_clear)
            zone_gates = None
        last_report = 0.0
        last_states = None

        while True:
            distances = []
            for number, sensor in enumerate(sensors, start=1):
                try:
                    distance = sensor.range
                except Exception as exc:
                    raise RuntimeError(f"ToF{number} I2C read failed: {exc}") from exc
                distances.append(distance)
            edge = gate.update(tuple(distances), time.monotonic())
            if zone_gates is None:
                states = tuple(int(state) for state in gate.states)
            else:
                for zone_gate, distance in zip(zone_gates, distances):
                    zone_gate.update(distance)
                states = tuple(int(zone_gate.present) for zone_gate in zone_gates)
            now = time.monotonic()
            if states != last_states or now - last_report >= 0.5:
                parts = [f"ToF{i}: {distance} mm -> {state}"
                         for i, (distance, state) in enumerate(zip(distances, states), start=1)]
                print(" | ".join(parts) + f" | ANY={int(gate.present)}" +
                      (f" | EDGE={edge.upper()}" if edge else ""), flush=True)
                last_states = states
                last_report = now
            time.sleep(args.tof_poll)
    except KeyboardInterrupt:
        pass
    finally:
        for pin in pins:
            try:
                pin.value = False
                pin.deinit()
            except Exception:
                pass
        if i2c is not None:
            i2c.deinit()


if __name__ == "__main__":
    main()

"""Connect only to local pigpiod, on either loopback address family."""
import argparse
import time
import socket
from types import ModuleType


def connect_local_pigpio(module=None):
    if module is None:
        import pigpio as module
    # Avoid pigpio's full error banner for an expected address-family miss.
    # Some distro packages re-export the class from a submodule. Updating
    # package.show_errors alone does not change __init__'s actual globals.
    namespaces = [vars(module)]
    implementation = getattr(module.pi.__init__, "__globals__", {})
    if implementation is not namespaces[0]:
        namespaces.append(implementation)
    previous = [(namespace, namespace["show_errors"]) for namespace in namespaces
                if "show_errors" in namespace]
    for namespace, _ in previous:
        namespace["show_errors"] = False
    try:
        for host in ("127.0.0.1", "::1"):
            try:
                if isinstance(module,ModuleType):
                    # Probe the address family before calling distro clients
                    # whose error banners cannot be disabled via show_errors.
                    with socket.create_connection((host,8888),timeout=.3):
                        pass
                connection = module.pi(host, 8888)
            except OSError:
                continue
            if connection.connected:
                return connection, host
            connection.stop()
    finally:
        for namespace, value in previous:
            namespace["show_errors"] = value
    raise RuntimeError(
        "Cannot connect to local pigpiod on 127.0.0.1 or ::1 port 8888. "
        "Run: bash v3/setup_hx711_dma.sh")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait-seconds", type=float, default=0.)
    args = parser.parse_args()
    deadline = time.monotonic() + max(0., min(args.wait_seconds, 10.))
    while True:
        try:
            connection, host = connect_local_pigpio()
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                raise SystemExit(str(exc)) from None
            time.sleep(.2)
        else:
            connection.stop()
            print(f"HX711 DMA | pigpiod connected at [{host}]:8888")
            return


if __name__ == "__main__":
    main()

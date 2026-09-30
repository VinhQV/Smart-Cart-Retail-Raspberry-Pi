# Changelog

## 2.0.0-prototype - ToF dual-camera pilot

- Added ToF-triggered inference on both buffered cameras; neither model runs while the cart is idle.
- Added conservative ADD/REMOVE event coordinator; REMOVE needs a second ToF passage, carried product evidence, stable basket decrease and simulated negative-weight key `r`.
- Added GM65 fallback for uncertain single-item events, durable idempotent backend delivery, model asset verification and Pi launch script.
- Added per-event camera evidence and explicit backend-confirmed product ADD/REMOVE messages; ToF edges are labeled as movement only.
- Removed persistent review hold at user request; uncertain events now warn without cart mutation and the next event may proceed.
- Corrected the sole `sua TH` barcode to `8935217400454`.
- Hardware validation, real HX711 and frontend review flow remain pilot gates.

## 1.0.0 - V1 research release candidate

- Added Raspberry Pi edge-AI product detection using a TFLite model.
- Added AI-based product insertion with backend-authoritative cart state.
- Added immediate GM65 barcode removal without an `r` keyboard command.
- Added idempotent online journal and restart recovery.
- Added FastAPI backend with PostgreSQL and SQLite support.
- Added benchmark runner, trial plan and release verification documentation.

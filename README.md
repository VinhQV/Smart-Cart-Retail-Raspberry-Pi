# Smart Cart Retail – Raspberry Pi (Version 1)

Version 1 of an AIoT smart retail cart prototype. A Raspberry Pi performs product detection locally with a TensorFlow Lite model, a GM65 barcode scanner confirms product removal, and a FastAPI backend stores the authoritative cart state in PostgreSQL or SQLite.

## V1 behavior

- **Add:** Edge AI detects a newly introduced product and sends an `add` decision to the backend.
- **Remove:** Every valid GM65 scan is treated as a remove request. The backend only subtracts the product if it is already present in the current cart.
- **State:** The backend is the source of truth. The Pi restores the cart from the active session after a restart.
- **UI:** `--show-ai` displays product boxes, confidence and cart quantity on the Pi.

```mermaid
flowchart LR
    Camera[USB camera] --> Pi[Pi + TFLite inference]
    Pi -->|AI add event| API[FastAPI backend]
    GM65[GM65 scanner] -->|barcode remove event| Pi
    API --> DB[(PostgreSQL / SQLite)]
    API --> Web[Web frontend]
    API -. optional telemetry .-> TB[ThingsBoard]
```

## Repository layout

```text
backend/   FastAPI API, database schema and cart transaction logic
pi/        Raspberry Pi runtime, detector, presence engine and tests
pi/models/ Frozen V1 TFLite model, checksum and model documentation
scripts/   Repeatable startup and verification scripts
docs/      Architecture, deployment and test notes
```

## Hardware used by the reference prototype

- Raspberry Pi running 64-bit Raspberry Pi OS
- Logitech Brio 100 USB camera
- GM65 barcode scanner in USB serial mode
- Windows/Linux backend host with PostgreSQL (SQLite is available for local development)

## 1. Start the backend

PowerShell on the backend computer:

```powershell
cd backend
Copy-Item .env.example .env
# Edit .env and set your own PostgreSQL password.
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000
```

Verify: open `http://127.0.0.1:8000/health` and expect HTTP 200. API documentation is at `http://127.0.0.1:8000/docs`.

## 2. Prepare the Raspberry Pi

```bash
git clone https://github.com/VinhQV/Smart-Cart-Retail-Raspberry-Pi.git
cd Smart-Cart-Retail-Raspberry-Pi/pi
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python verify_release.py
```

List stable device paths before starting:

```bash
ls -l /dev/serial/by-id/
ls -l /dev/v4l/by-id/
```

Run V1 using the helper script:

```bash
cd ../
chmod +x scripts/run_pi_v1.sh
export BACKEND_URL="http://192.168.1.36:8000"
export GM65_PORT="/dev/serial/by-id/YOUR_GM65_DEVICE"
export CAMERA_PATH="/dev/v4l/by-id/YOUR_CAMERA-video-index0"
./scripts/run_pi_v1.sh
```

For an ngrok deployment, replace `BACKEND_URL` with the current HTTPS tunnel address. Do not commit temporary ngrok URLs or credentials.

## Model

The V1 runtime model is `pi/models/best_4.tflite` (about 10 MB). Its SHA-256 checksum is recorded in `pi/models/SHA256SUMS`. The barcode-to-class contract is stored in `pi/ai_10products_mapping.json`.

This file is below GitHub's 100 MiB Git-object limit and can be versioned normally. If later models or datasets become substantially larger, publish them with Git LFS or GitHub Releases instead of adding training datasets to this repository.

## Tests

Run code-level tests without hardware:

```bash
cd pi
python -m unittest -v test_online_presence.py
```

Run the reproducible V1 benchmark after the full system is online:

```bash
python benchmark_v1.py --help
```

See `pi/BENCHMARK_V1.md` and `docs/TESTING.md`. Hardware-in-the-loop validation on the target Pi is required before tagging a release.

## Security and reproducibility

- Never commit `.env`, PostgreSQL passwords, ThingsBoard tokens, local databases or private keys.
- Use `.env.example` as a template only.
- Verify the model checksum after copying it from the tested Raspberry Pi.
- Freeze the exact tested package versions on the Pi with `python -m pip freeze > requirements-lock-pi.txt` before the final research release.
- This repository contains runtime code and the inference model, not private datasets or raw customer imagery.

## Current V1 scope

V1 is a research prototype for 10 trained product classes plus the hand class. Recognition accuracy depends on the camera position, lighting, occlusion and whether the backend catalog contains one unambiguous active SKU for each AI class. See `docs/KNOWN_LIMITATIONS.md`.

## License

No open-source license has been selected yet. Until a license is added, copyright remains with the repository owner and GitHub users do not automatically receive permission to reuse the code or model.


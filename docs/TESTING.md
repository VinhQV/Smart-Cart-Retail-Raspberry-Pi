# Testing and release checklist

## Static and unit checks

From the repository root:

```bash
python -m compileall backend pi
cd pi
python -m unittest -v test_online_presence.py
python verify_release.py
```

## Hardware-in-the-loop matrix

For each trained product, perform at least 30 independent add trials and 30 GM65 remove trials. Randomize product order and reset the scene between trials. Record:

- accepted/rejected result;
- predicted class and confidence;
- end-to-end latency;
- lighting condition;
- occlusion condition;
- whether the backend and frontend totals agree.

Use `pi/benchmark_v1_plan.csv` as the trial plan and `pi/benchmark_v1.py` to collect structured results. Report measured values only; do not invent missing observations.

## Release gate

- [ ] Model hash on the Pi matches `pi/models/SHA256SUMS`.
- [ ] No `.env`, password, token, database or customer image is tracked.
- [ ] Backend `/health` returns HTTP 200.
- [ ] Active session ID is the same on Pi and frontend.
- [ ] All product mappings resolve to exactly one intended active SKU.
- [ ] Add and remove trials meet the study's predefined accuracy and latency targets.
- [ ] Restart/recovery and temporary network loss have been tested.
- [ ] Exact Pi package versions are captured in a lock file.


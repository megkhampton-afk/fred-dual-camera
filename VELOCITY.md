# Extruder-exit velocity/model laboratory (experimental, offline)

This prototype does not change motor or heater commands and is not yet integrated
into the live dashboard. Existing camera CSV exports do not contain velocity.
Start with short videos to establish whether the actual cut end and glitter are
trackable before collecting model-fitting experiments.

Close FrED before recording with this standalone command (two programs must not
open the same camera). This recorder does not run hardware or record both cameras
synchronously. Do not use separate recordings as synchronized mass-flow observations.

```bash
python3 velocity_lab.py record --seconds 15 --output top.avi
```

Recording defaults to the `extruder_exit` source in `cameras.local.yaml` (or
`cameras.yaml` when no local file exists). The lower-camera detector does not import
or run this tool. An explicit `--source` overrides the selection.

Each AVI gets a `.times.txt` file with one monotonic software receipt timestamp
per frame. Keep both files. These are not hardware exposure timestamps. Camera
buffering and compression can affect accuracy and must be checked on the Pi.

Tracking uses an explicit ROI in FULL-FRAME pixels: x, y, width, height. Independently
measure vertical mm/pixel at the stick plane. The values below are examples only;
replace the ROI and scale with your measured values.

```bash
python3 velocity_lab.py track --video top.avi --timestamps top.avi.times.txt --mode end --roi 280 0 60 480 --scale 0.02 --output top_velocity.csv
```

End mode assumes a dark opaque stick on a bright background, with the ROI horizontally
inside the stick and extending above its upper end. It fits position versus time over
up to 15 frames, requiring five observations. Loss or a large jump resets the fit.
Transparent glue or a weak boundary may require different illumination or segmentation.
The ROI must not contain unrelated dark objects. Exit from the ROI yields missing speed.

For glitter use `--mode particles` and a narrow ROI inside the material, excluding
stationary edges/background. This uses sparse optical flow with forward/backward
consistency checks and a median displacement from at least three features. It estimates
local apparent texture motion, not validated particle identities. No valid tracks means
blank velocity, not zero. Downward motion is positive. Reject glare/background tracks by
reviewing source video; automatic validity is not proof of physical correctness.

The CSV includes timestamps, velocity, cut-end position when available, support count,
tracking status, vertical scale, and ROI. Only use `status=ok` observations after validating
accuracy against known motion. Keep videos for visual review.

## Fit a steady-state conservation baseline

Prepare separate training and held-out CSV tables with these columns:

```text
run_id,preform_velocity_mm_s,preform_diameter_mm,fiber_diameter_mm,measured_lower_velocity_mm_s
```

Each row should summarize a validated steady-state window from a synchronized experiment.
Use independent glitter velocity as the target. Never generate that target using the
conservation equation. Split complete runs, not neighboring frames; balance runs so a long
run does not dominate. The tool rejects overlapping run IDs, nonfinite, or nonpositive data.
It does not automatically align transport delays or construct this table from device exports.

```bash
python3 velocity_lab.py fit --train train.csv --test held_out.csv --output mass_flow_model.json
```

The fitted equation is `v_lower = gain * v_preform * (d_preform / d_fiber)^2`.
The effective gain includes density ratio AND measurement bias; it is not a separately
identified density measurement. The report compares held-out MAE/RMSE against the
unfitted equal-density baseline. This assumes circular sections, steady conditions,
and no material loss. It is not a dynamic or temperature-response model.

Next integration work: simultaneous timestamped acquisition in the existing camera
workers, live tracking overlays/settings, synchronized velocity/diameter exports,
experimental validation, then prediction-only control suggestions. Model-based actuator
commands remain disabled. No trained model is supplied because no experimental runs
have been collected yet.

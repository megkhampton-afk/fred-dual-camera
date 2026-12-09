# FrED dual-camera data collection

FrED Raspberry Pi dashboard with two independent measurement stations: the original
**bottom (downstream)** camera and an **extruder exit** camera immediately after the extruder.
Both use the same image-processing pipeline, with independent calibration and settings.

Based on the `fred-device-main` download supplied for this project, originally from
[MIT FrED Factory](https://github.com/mit-fredfactory/fred-device). Original documentation
is preserved in [README_UPSTREAM.md](README_UPSTREAM.md). The initial Git commit preserves
the supplied source. No upstream license file was present in that download; this project
does not assign a new license to the original code.

## Interactive fiber-speed model

[`docs/index.html`](docs/index.html) is a single-file web page that predicts fiber speed from
glue-stick speed (conservation of mass, gravity only, energy balance), loads the camera and
hardware CSVs from a run, and recommends a spool speed for a target fiber diameter. Each model
has its own tab (Model 1 mass, Model 2 gravity, Model 3 energy, Model 1 × k corrected, and the
spool planner) with its equations, inputs, predictions, chart and error against saved trials. An
Overview tab compares all models with the measured data, and the Data and trials tab holds CSV
loading, JSON import and export, and the trial tables. The selected tab is kept in the URL hash
(for example `#energy`), so tabs can be linked directly. It runs in any browser with no install. Trials and predictions stay in the browser's local storage and can
be downloaded as JSON or CSV. With GitHub Pages serving `/docs` from `main`, the page is at
<https://megkhampton-afk.github.io/fred-dual-camera/>.

## Open on the Raspberry Pi

Run in a terminal on your Pi's desktop (the dashboard is a native PyQt application):

```bash
git clone https://github.com/megkhampton-afk/fred-dual-camera.git
cd fred-dual-camera
```

If your existing FrED Python environment already works, use that environment to run
`python3 main.py --cameras-only`. Otherwise, on Raspberry Pi OS with a desktop:

```bash
bash setup_install.sh
bash start_fred.sh --cameras-only
```

The installer uses Raspberry Pi OS packages for Qt/OpenCV/NumPy/Matplotlib and creates
`.venv` for the Adafruit drivers. The inherited hardware code uses `RPi.GPIO` and SPI;
its compatibility with your specific Pi model and wiring must be checked on the device.
The `--cameras-only` option does not initialize GPIO, motors, fan, or heater; the hardware
controls displayed in this mode are inactive.

## Assign the two cameras

```bash
v4l2-ctl --list-devices
ls -l /dev/v4l/by-id/
cp cameras.yaml cameras.local.yaml
nano cameras.local.yaml
```

Set the `downstream` station's `source` to the **bottom camera**: this is the explicit
selection of the camera supplying diameter feedback. Set `extruder_exit` to the other
camera. Only `downstream` fills the original diameter-feedback data; `extruder_exit` is
measurement-only. Swapping USB enumeration must not swap these roles.

Set each station's `source` to a different camera. Defaults are OpenCV indices `0` and
`1`, but Linux may assign the second USB camera `/dev/video2`, and one camera can expose
several video nodes. Prefer quoted `/dev/v4l/by-id/...-video-index0` paths so the stations
remain correctly assigned after reboot. Use `/dev/v4l/by-path/` when identical cameras
lack unique serial IDs. Confirm each preview by briefly covering the corresponding lens.
These sources require cameras exposed through OpenCV/Video4Linux; native CSI/libcamera-only
cameras need a compatible capture interface first.

Set `position_mm` to the measured distance along the fiber path from a common origin
(e.g. the die exit). Leave it `null` until measured. To operate with only the original
camera, set `enabled: false` for `extruder_exit`. Restart after configuration changes.
Machine-specific `*.local.yaml` files are ignored by Git.

## Calibrate and collect

1. Select each camera tab. Both cameras keep running whichever tab is selected.
2. Place a reference wire of known diameter at the measurement plane, approximately
   vertical in the central half of the image. Enter its actual diameter in mm (default
   0.940 mm), adjust that camera's filters if necessary, then click **Calibrate this camera**.
3. Calibration samples arriving frames without blocking the dashboard; it stops after
   50 attempts or 15 seconds and needs at least 10 valid widths. Failed calibration retains
   the prior coefficient. Results save immediately to `calibration.local.yaml`.
4. Calibrate both stations for your optics. The original coefficient is retained for
   compatibility, but the new station starts **uncalibrated** and reports pixels until
   calibrated. Recalibrate after changing magnification, resolution, camera position,
   or processing settings. Both calibration and measurement use the same cropped region.
5. Click **Start / stop camera recording** to log both cameras and update their histories.
   Previews remain live while recording is stopped. The original diameter plot is on the
   left; the extruder-exit plot is inside its tab. Both status readouts appear below the tabs.
6. Enter an experiment filename and click **Download CSV File**. Export before closing;
   measurements are held in memory and are not automatically recovered after exit.

The supplied code's active motor closed loop controls RPM. Its diameter-to-motor
controller is commented out; this change does not enable it or let the new camera
control the motor. Any future diameter controller should use the bottom-camera channel
until a separately validated model is intentionally integrated.

For normal hardware operation after the camera check:

```bash
bash start_fred.sh
```

## Data for the later mass-flow model

Export produces two files:

- `NAME.csv`: existing temperature, extruder command RPM, fan, downstream diameter,
  and measured spooler RPM tables. Existing downstream diameter consumers never mix in
  extruder-exit data. Open-loop spooler readings now use the correct storage field.
- `NAME_cameras.csv`: one row per processed camera sample, including `run_id`, UTC run
  start, station ID, source, position, elapsed timestamp, frame-receipt Unix timestamp,
  sample interval, pixel width, diameter in mm, mm/pixel coefficient, status, and filter
  settings. Blank diameter means unavailable/uncalibrated/invalid, **not zero**. Filter
  settings are a JSON object inside one CSV field. Calibration frames are excluded.

Both camera and hardware timestamps use the same monotonic process clock. Camera times
are **software frame-receipt times**, not exposure timestamps. Cameras are not hardware
synchronized. A GUI timer processes the most recent frame at roughly 5 Hz per station;
older frames are discarded rather than queued. Actual intervals are exported. A missing
camera retries independently; a stalled driver cannot block the other camera's capture.
Plots retain the latest 600 samples, while exports include all recorded samples since launch.
One program launch is one run ID; stopping and restarting recording appends to that run.
Use a fresh launch and a unique filename for each separate experimental run.

This stage collects widths; it does not fit or claim to measure mass flow. Later, for an
approximately circular fiber, use area A = pi*d^2/4 and compare rho*A*v along the fiber.
We still need measured/calibrated local line speeds, density assumptions (including
thermal effects where relevant), transport-delay alignment, uncertainty estimates, and
separate fitting and held-out runs. Motor RPM is not automatically local fiber speed.
The inherited Hough estimator measures horizontal edge span and can include background
edges; use a clean contrasting background and approximately vertical fiber. Validate
against known wires before treating it as a metrology instrument. Raw images are not
archived by this version; pixel widths, calibration, and processing settings are exported.

## Live model and automatic diameter control

The Run tab shows the live comparison between the Dec 4 mass-flow model and what the cameras measure:

- **v1** (glue-stick speed): from the cut-end tracking slope over the last 20 s, or extruder RPM × 2.0 mm/rev when tracking has no steady reading.
- **d1**: the extruder-exit camera median, or the set stick value when that camera has no reading.
- **d2 measured vs d2 predicted**: the downstream camera median against $d_2 = d_1\sqrt{k\,v_1/v_2}$ with k = 1.291 and spool efficiency η = 0.327 (Dec 4 fit).

Turn on **Auto diameter control** to let the spool speed follow the target diameter:

1. **Feedforward:** spool RPM = k·v1·(d1/target)² / (η·π·D/60), with D = 15.2 mm spool diameter.
2. **Delay-aware trim:** the bottom camera sits about 50 mm below the nozzle, so after each change the controller waits for that fiber to reach the camera (50 mm / v2), plus 2 s settle and 3 s of averaging. Then it multiplies the trim by (measured/target)^(2·gain). Trim stays between 0.5 and 2.
3. **Safety:** setpoint clamped to 0–60 RPM, rate-limited to 2 RPM/s, and held when d2, v1 or the target is missing.

Every 0.5 s a row is logged to the **LIVE MODEL DATA** section of the CSV export, so each run can be re-analyzed on the model comparison page (docs/index.html).

Model constants, camera distance, trim gain and rate limit are on the **Advanced** tab and are saved with the calibration data. In simulation with the true η off by 25%, the diameter settled within ±5% of the target in about 47 s and finished within 0.1% (tests/test_live_model.py).
## Running a trial

1. On the **Run** tab, set the temperature, extruder speed, target diameter and spool mode
   (manual setpoint, or **Auto diameter control**), and type an export name.
2. Click **Start run**. Both cameras start recording and the heater heats to the setpoint
   at once. The panel and header show **Heating (xx °C / yy °C)**. The extruder stepper and
   the spool stay off until the measured temperature is within 20 °C of the setpoint, then
   both start and the phase changes to **Running**.
3. **Pause run** stops the extruder, spool and recording; the heater keeps its setpoint and
   recorded data is kept. **Resume run** continues recording into the same dataset and
   restarts the extruder and spool once the temperature is again within 20 °C. The auto
   diameter controller keeps its trim and waits for new fiber before its next correction.
4. Auto-stop arms once both cameras have measured the fiber after the run reaches Running
   (thread the fiber first). If either camera then has no valid diameter for 5 s, the run
   stops. The rule and the 5 s limit are `cameras_that_stop_the_run` and
   `LOST_DETECTION_S` in `run_control.py`.
5. **Stop run**, or an auto-stop, turns off the heater, extruder, spool and recording, then
   asks whether to save. **Save data** writes `NAME.csv` and `NAME_cameras.csv` to the
   Desktop. **Close without saving** leaves the data in memory, so **Export CSV** still works
   until the app closes.

The individual spool, heater + extruder and recording buttons are on the **Advanced** tab
under **Manual control**. They are locked while a run is active.

## Validation

```bash
python -m pip install -r requirements-test.txt
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

Tests exercise synthetic images, independent calibration, missing cameras, recording
start/stop, CSV output, actual slider parameters, capture ownership/shutdown, and both
Qt panels. GitHub Actions runs these without GPIO. Desktop tests do not establish actual
camera accuracy, USB throughput, or Raspberry Pi hardware operation. On the Pi, verify
station assignment, calibrate both cameras, disconnect/reconnect the second camera,
record a short run, and inspect both CSV files before collecting model-fitting runs.

## Diagnose “camera unavailable”

Close the dashboard and other camera apps, then run in the same Python environment:

```bash
git pull
python3 diagnose_cameras.py
```

No additional packages beyond the app dependencies are needed. The command lists Linux
video nodes, stable device paths and access checks, then tests configured cameras and
other discovered nodes separately. Each probe times out after 10 seconds so a stalled
driver does not prevent testing the next device. OpenCV's own error output is retained.
It never saves images or initializes the heater/motors. Use `--source /dev/video2` to
check one specific source. `PASS` means a frame was received at the requested 640x480
setting (the actual returned resolution is printed). An open failure alone does not
identify its cause: check the listed node/access, other apps, and camera interface.
A discovered node can be a metadata node and legitimately fail capture. Separate tests
do not prove both cameras work simultaneously; if both pass separately but not together,
check USB power/bandwidth and simultaneous access. Paste the full output when asking
for help. Do not change calibration to resolve a device-open failure.

## Live upper-cut-end tracking (extruder-exit camera only)

This runs inside the normal dashboard while hardware control operates. It uses the
existing camera connection; do not run the standalone recorder simultaneously.
It does not affect the bottom-camera detector or command motors/heater.

1. Cut-end tracking is always on. Its settings are under **Advanced > Cameras > Extruder exit**;
   the full-frame preview is shown with the other camera images.
2. Adjust ROI left/right percentages so the green vertical strip sits INSIDE the
   stick width, with clear background above its upper end. The full-height preview
   is separate from the cropped width preview. Scroll down if controls are offscreen.
3. Select dark-on-light or light-on-dark and adjust the brightness threshold until
   the red horizontal line follows the actual upper end. It must visibly match the
   physical end; a tracking status of ok is not a metrology guarantee. Transparent
   glue or glare may require different lighting. No boundary means missing data.
4. Set the **vertical mm/pixel**. It is saved to `calibration.local.yaml` and reloaded
   at the next launch. Pick one:
   - **Vertical = horizontal mm/px** copies this camera's horizontal calibration. This is
     right only if the camera's pixels are square at the capture resolution.
   - **Calibrate vertical (wire laid horizontally)** measures the same reference wire
     turned 90 degrees, in the same plane as the stick, and sets vertical = diameter /
     thickness in rows. The status line shows vertical/horizontal: about 1.00 means
     square pixels; about 0.75 means the camera squeezes a 16:9 sensor into 640x480.
   - Type a value measured some other way, such as a ruler's known vertical distance
     divided by its pixel separation at the SAME capture resolution. A typed value
     applies to this session only.
   Zero still records pixel position but leaves physical position/velocity blank.
   Other tracking settings must be entered each launch and are included in the CSV.
5. Click **Start / stop camera recording** before the trial. Confirm the red line
   moves with the end and the numeric y position changes. Stop recording afterward
   and export before closing, as usual. Both CSV files save to Desktop.

`NAME_cameras.csv` now includes `end_y_px` (full-frame coordinate, zero at the top,
positive downward), `end_y_mm` (same origin), `end_velocity_mm_s` (positive downward),
`end_tracking_status`, vertical calibration, ROI, threshold, polarity, and image size.
These fields are populated only for extruder-exit samples with tracking enabled.
The old `position_mm` field remains the fixed station location, not the moving end.

Velocity fits up to 15 observations, requiring five samples spanning at least 0.5 s.
Camera processing remains approximately 5 Hz, independent of graph redraws; receipt
intervals are exported. Large jumps, gaps over 1.5 s, loss, or changed tracking settings
reset the fit. Fast motion may not be resolvable at this rate. Verify against known
motion before using estimates for model fitting. Exported positions allow offline
refitting even if speed is missing. This version does not save video; inspect the
live overlay and a short exported test before committing to a full experiment.

### Checking the vertical scale offline (`pixel_aspect.py`)

Cheap USB microscopes (for example the Cainda X10 or the 2MP 1920x1080 B10) can make
640x480 either by cropping/binning the sensor (square pixels, vertical = horizontal)
or by stretching a 16:9 sensor image (vertical = 0.75 x horizontal). Specifications
do not say which, so measure it. Save a frame with **Save full-resolution calibration
image to Desktop**, then (with FrED closed for `modes`):

```bash
python3 pixel_aspect.py modes --source 1 --horizontal 0.0207358   # resolutions the camera delivers
python3 pixel_aspect.py circle ball.png --horizontal 0.0207358     # any round object, size not needed
python3 pixel_aspect.py wire --vertical-image v.png --horizontal-image h.png --horizontal 0.0207358
python3 pixel_aspect.py wire --horizontal-image h.png --reference-mm 0.94
```

The circle and two-image wire checks use only ratios, so they cancel the object's true
size and most edge-detection bias. Keep the object in the same plane as the stick and
do not change resolution, zoom, or focus between calibration and the run.

### Horizontal cut-end edges

The live cut-end tracker now uses vertical Sobel gradients on the original grayscale
frame to locate horizontal edges. It does not reuse the diameter binary mask or Canny
image. **Horizontal edge strength** replaces the old absolute-brightness threshold;
start at 10 and lower it for faint/translucent edges. Polarity still selects the
light-to-dark or dark-to-light transition. The ROI should lie inside the stick width.
Multiple horizontal boundaries report ambiguous rather than selecting one arbitrarily.
The CSV `end_threshold` now records gradient strength for this detector version.

### Current end detector: topmost three white pixels

The current live tracker replaces Sobel/edge detection with a direct brightness test
on the full, uncropped frame AFTER this camera's enabled Erode, Dilate, Gaussian blur
and Binary threshold filters (the same post-processing as the Processed image; only
the diameter half-height crop is not applied). Coordinates are unchanged by these
filters. The end-tracking preview shows this processed image, so toggling the Advanced
filters changes what the detector sees. It selects the topmost row inside the horizontal
ROI containing at least THREE CONSECUTIVE pixels at or above the brightness threshold.
Default threshold is 200 (0 black to 255 white). No dark/light polarity selection is
used. Use a dark background and keep other bright objects outside the green strip.
A bright background or reflection above the stick WILL be selected by this simple
rule. Inspect the red line before recording. Lower the threshold if the white end
is too dim; raise it to reject dimmer background. CSV end_detector identifies this
algorithm as top_three_white_processed_v3; end_threshold is absolute brightness of
the processed image (with Binary threshold on, pixels are 0 or 255).
The legacy end_dark_on_light field is not used by this version.

### End-position rejection filters

Live tracking now rejects candidates within five pixels of either vertical frame
boundary and jumps faster than the configurable Maximum end speed (pixels/s),
default 20. This is a provisional limit: adjust to your expected motion. Three
consecutive plausible observations are required before accepting a track. Gaps
over 1.5 seconds reset it. Rejected values remain in end_raw_y_px, with a reason
in end_tracking_status; end_y_px and velocity stay blank until acceptance.
These filters do not identify a smoothly moving false object. Visually confirm
tracking and start camera recording only when the real cut end is visible.

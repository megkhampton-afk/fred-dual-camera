"""Live mass-conservation predictions and delay-aware spool control for a target fiber diameter.

Model 1 from the Group 1 analysis, corrected by k from past runs:
    v2 = k * v1 * (d1 / d2)**2
The spool sets the fiber speed through eta (measured fiber speed / spool surface speed):
    v2 = eta * pi * D_spool * RPM / 60
so a target diameter gives a feedforward spool RPM, and the bottom camera trims it.

No Qt or GPIO imports: the hardware thread, the dashboard and the tests all use this module.
"""
import math
import statistics
import threading
from collections import deque
from dataclasses import dataclass, fields

# Dec 4 run: Model 1 gave 6.043 mm/s for a measured 7.8 mm/s at 30 RPM on a 15.2 mm spool.
DEC4_K = 7.8 / (0.010 * (10.89 / 0.443) ** 2)
DEC4_ETA = 7.8 / (math.pi * 15.2 * 30 / 60)

# attribute, calibration key, default, label, unit, minimum, maximum, decimals
SETTINGS = [
    ('k', 'model_k', DEC4_K, 'Correction k (measured fiber speed / Model 1)', '', 0.1, 5.0, 3),
    ('eta', 'model_eta', DEC4_ETA, 'η (fiber speed / spool surface speed)', '', 0.01, 3.0, 3),
    ('feed_mm_per_rev', 'extruder_feed_mm_per_rev', 2.0, 'Stick feed per extruder motor revolution', 'mm/rev', 0.01, 50.0, 3),
    ('stick_diameter_mm', 'stick_diameter_mm', 10.89, 'Stick diameter when the exit camera has no reading', 'mm', 1.0, 20.0, 2),
    ('spool_diameter_mm', 'spool_diameter_mm', 15.2, 'Spool diameter', 'mm', 1.0, 100.0, 1),
    ('camera_distance_mm', 'bottom_camera_distance_mm', 50.0, 'Distance from nozzle to bottom camera', 'mm', 1.0, 1000.0, 0),
    ('trim_gain', 'diameter_trim_gain', 0.5, 'Diameter correction gain (0 = off, 1 = full step)', '', 0.0, 1.0, 2),
    ('max_rate_rpm_s', 'spool_max_rate_rpm_per_s', 2.0, 'Fastest allowed spool setpoint change', 'RPM/s', 0.1, 20.0, 1),
]


@dataclass
class ModelSettings:
    k: float = DEC4_K
    eta: float = DEC4_ETA
    feed_mm_per_rev: float = 2.0
    stick_diameter_mm: float = 10.89
    spool_diameter_mm: float = 15.2
    camera_distance_mm: float = 50.0
    trim_gain: float = 0.5
    max_rate_rpm_s: float = 2.0

    @classmethod
    def load(cls, get):
        """`get(key)` returns -1 for a missing key, like Database.get_calibration_data."""
        settings = cls()
        for attribute, key, default, _label, _unit, low, high, _decimals in SETTINGS:
            try:
                value = float(get(key))
            except (TypeError, ValueError, OSError):
                value = -1
            setattr(settings, attribute, value if low <= value <= high else default)
        return settings

    def spool_surface_per_rpm(self):
        """Fiber speed (mm/s) produced per spool RPM."""
        return self.eta * math.pi * self.spool_diameter_mm / 60


class LiveSignals:
    """Thread-safe recent samples: 'd1', 'd2', 'end_y' (mm) and 'spool_rpm', keyed by Database.elapsed() time."""
    NAMES = ('d1', 'd2', 'end_y', 'spool_rpm')

    def __init__(self, keep_s=120.0):
        self.keep_s = keep_s
        self._lock = threading.Lock()
        self._data = {name: deque() for name in self.NAMES}

    def add(self, name, timestamp, value):
        if value is None or timestamp is None:
            return
        value = float(value)
        if not math.isfinite(value):
            return
        with self._lock:
            samples = self._data[name]
            samples.append((float(timestamp), value))
            while samples and samples[0][0] < timestamp - self.keep_s:
                samples.popleft()

    def latest(self, name):
        """Timestamp of the newest sample, or None."""
        with self._lock:
            samples = self._data[name]
            return samples[-1][0] if samples else None

    def samples(self, name, since, until=math.inf):
        with self._lock:
            return [(t, v) for t, v in self._data[name] if since <= t <= until]

    def median(self, name, since, until=math.inf, minimum=1):
        values = [v for _, v in self.samples(name, since, until)]
        return statistics.median(values) if len(values) >= minimum else None

    def slope(self, name, since, until=math.inf, min_span=10.0, min_points=10, max_gap=3.0, max_step=1.0):
        """Least-squares slope over the most recent continuous stretch (a new stick or lost track breaks it)."""
        points = self.samples(name, since, until)
        start = 0
        for i in range(1, len(points)):
            if points[i][0] - points[i - 1][0] > max_gap or abs(points[i][1] - points[i - 1][1]) > max_step:
                start = i
        points = points[start:]
        if len(points) < min_points or points[-1][0] - points[0][0] < min_span:
            return None
        n = len(points)
        mt = sum(t for t, _ in points) / n
        my = sum(v for _, v in points) / n
        stt = sum((t - mt) ** 2 for t, _ in points)
        return sum((t - mt) * (v - my) for t, v in points) / stt if stt > 0 else None


@dataclass
class LiveState:
    v1: float = None
    v1_source: str = ''
    d1: float = None
    d1_source: str = ''
    d2: float = None
    spool_rpm: float = None
    v2_spool: float = None
    v2_model: float = None
    d2_predicted: float = None

    @property
    def d2_error(self):
        return self.d2 / self.d2_predicted - 1 if self.d2 and self.d2_predicted else None

    @property
    def speed_error(self):
        return self.v2_model / self.v2_spool - 1 if self.v2_model and self.v2_spool else None


V1_WINDOW_S = 20.0
D1_WINDOW_S = 10.0
D2_WINDOW_S = 2.0


def estimate(signals, now, extruder_rpm, settings):
    """Current inputs and Model 1 predictions; any value that cannot be measured stays None."""
    state = LiveState()
    v1 = signals.slope('end_y', now - V1_WINDOW_S, now)
    if v1 is not None and v1 > 0:
        state.v1, state.v1_source = v1, 'top-edge tracking'
    elif extruder_rpm and extruder_rpm > 0:
        state.v1, state.v1_source = extruder_rpm * settings.feed_mm_per_rev / 60, 'extruder RPM × feed'
    d1 = signals.median('d1', now - D1_WINDOW_S, now, minimum=3)
    if d1 is not None and d1 > 0:
        state.d1, state.d1_source = d1, 'exit camera'
    else:
        state.d1, state.d1_source = settings.stick_diameter_mm, 'set value'
    d2 = signals.median('d2', now - D2_WINDOW_S, now, minimum=3)
    state.d2 = d2 if d2 is not None and d2 > 0 else None
    state.spool_rpm = signals.median('spool_rpm', now - 1.0, now)
    if state.spool_rpm is not None and state.spool_rpm > 0:
        state.v2_spool = settings.spool_surface_per_rpm() * state.spool_rpm
    if state.v1 and state.d2:
        state.v2_model = settings.k * state.v1 * (state.d1 / state.d2) ** 2
    if state.v1 and state.v2_spool:
        state.d2_predicted = state.d1 * math.sqrt(settings.k * state.v1 / state.v2_spool)
    return state


class DiameterController:
    """Feedforward spool RPM for a target diameter, trimmed by the bottom camera.

    Fiber made at a new spool speed needs camera_distance / v2 seconds to reach the camera, so the
    trim waits that long (plus settling), averages the measured diameter, then corrects once.
    Because d2 is proportional to 1/sqrt(RPM), the full correction is RPM * (d_measured / d_target)**2.
    """
    MIN_RPM, MAX_RPM = 0.0, 60.0
    TRIM_LIMITS = (0.5, 2.0)
    SETTLE_S = 2.0
    AVERAGE_S = 3.0
    MAX_DELAY_S = 60.0
    MIN_SAMPLES = 5
    D2_TIMEOUT_S = 3.0

    def __init__(self, settings, signals):
        self.settings = settings
        self.signals = signals
        self._lock = threading.Lock()
        self.reset(None)

    def reset(self, start_rpm, now=None):
        with self._lock:
            self.trim = 1.0
            self.setpoint = None if start_rpm is None else min(max(float(start_rpm), self.MIN_RPM), self.MAX_RPM)
            self.feedforward_rpm = None
            self.last_move = now
            self.last_time = now
            self.next_correction_at = None
            self.corrections = 0
            self.status = 'Waiting for the spool to start'

    def resume(self, now):
        """Continue after the spool was stopped. Trim and setpoint are kept; the rate limit and the
        delay-aware wait restart at `now`, so the stopped time neither steps the setpoint nor counts
        fiber made before the stop."""
        with self._lock:
            self.last_time = now
            self.last_move = now
            self.next_correction_at = None
            self.status = 'Resumed: waiting for new fiber to reach the camera'

    def feedforward(self, target, v1, d1):
        return self.settings.k * v1 * (d1 / target) ** 2 / self.settings.spool_surface_per_rpm()

    def update(self, now, target, state):
        """Return the spool setpoint (RPM) for this sample. Call about every 0.1 s."""
        with self._lock:
            if self.setpoint is None:
                self.setpoint = self.MIN_RPM
            dt = 0.0 if self.last_time is None else max(0.0, now - self.last_time)
            self.last_time = now
            if self.last_move is None:
                self.last_move = now
            if not (target and target > 0) or not state.v1 or not state.d1:
                missing = 'target diameter' if not (target and target > 0) else 'stick speed' if not state.v1 else 'stick diameter'
                self.status = f'Holding {self.setpoint:.1f} RPM: no {missing}'
                return self.setpoint

            ff = self.feedforward(target, state.v1, state.d1)
            self.feedforward_rpm = ff
            desired = min(max(ff * self.trim, self.MIN_RPM), self.MAX_RPM)
            step = self.settings.max_rate_rpm_s * dt
            new = self.setpoint + max(-step, min(step, desired - self.setpoint))
            if abs(new - self.setpoint) > 0.002 * max(self.setpoint, 1.0):
                self.last_move = now
            self.setpoint = new

            fiber_speed = self.settings.spool_surface_per_rpm() * max(new, 0.1)
            start = self.last_move + min(self.settings.camera_distance_mm / fiber_speed, self.MAX_DELAY_S) + self.SETTLE_S
            end = start + self.AVERAGE_S
            self.next_correction_at = end
            if self.settings.trim_gain <= 0:
                self.status = f'Feedforward only: {new:.1f} RPM'
                return new
            if now < end:
                self.status = f'Next correction in {end - now:.0f} s (waiting for new fiber to reach the camera)'
                return new
            measured = self.signals.median('d2', start, now, self.MIN_SAMPLES)
            recent = self.signals.median('d2', now - self.D2_TIMEOUT_S, now)
            if measured is None or recent is None:
                self.status = 'Holding correction: no fiber diameter from the bottom camera (fiber break?)'
                return new
            factor = (measured / target) ** (2 * self.settings.trim_gain)
            at_limit = (desired >= self.MAX_RPM and factor > 1) or (desired <= self.MIN_RPM and factor < 1)
            if at_limit:
                self.status = f'At the spool limit: measured {measured:.3f} mm vs target {target:.3f} mm'
            else:
                self.trim = min(max(self.trim * factor, self.TRIM_LIMITS[0]), self.TRIM_LIMITS[1])
                self.corrections += 1
                self.status = f'Corrected: measured {measured:.3f} mm vs target {target:.3f} mm, trim ×{self.trim:.3f}'
            # The next window must only see fiber made after this decision.
            self.last_move = now
            return new


LIVE_FIELDS = ['Timestamp (s)', 'Spool mode', 'Target diameter (mm)', 'v1 (mm/s)', 'v1 source', 'd1 (mm)', 'd1 source',
               'd2 measured (mm)', 'd2 predicted (mm)', 'd2 difference (%)', 'v2 from spool (mm/s)', 'v2 Model 1 x k (mm/s)',
               'Spool measured (RPM)', 'Spool setpoint (RPM)', 'Feedforward (RPM)', 'Trim', 'k', 'eta', 'Controller status']


def live_log_row(now, mode, target, state, setpoint, controller, settings):
    def f(value, digits=4):
        return '' if value is None else f'{value:.{digits}g}'
    automatic = mode == 'auto'
    return [f'{now:.3f}', mode, f(target), f(state.v1), state.v1_source, f(state.d1), state.d1_source,
            f(state.d2), f(state.d2_predicted), '' if state.d2_error is None else f'{state.d2_error * 100:.2f}',
            f(state.v2_spool), f(state.v2_model), f(state.spool_rpm), f(setpoint),
            f(controller.feedforward_rpm) if automatic else '', f(controller.trim) if automatic else '',
            f(settings.k), f(settings.eta), controller.status if automatic else '']

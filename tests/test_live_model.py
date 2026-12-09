"""Tests for the live mass-conservation model, the diameter controller and their logging; no GPIO or Qt required."""
import csv
import math
import random
import statistics
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import live_model
from database import Database
from live_model import (DEC4_ETA, DEC4_K, LIVE_FIELDS, SETTINGS, DiameterController, LiveSignals, LiveState,
                        ModelSettings, estimate, live_log_row)

DEC4_V1 = 0.010      # mm/s stick speed in the Dec 4 run
DEC4_D2 = 0.443      # mm fiber diameter in the Dec 4 run


def ramp(signals, name, t0, t1, rate, start=0.0, dt=0.5):
    t = t0
    while t <= t1 + 1e-9:
        signals.add(name, t, start + rate * (t - t0))
        t += dt


def state_for(v1=DEC4_V1, d1=10.89, d2=None):
    return LiveState(v1=v1, v1_source='test', d1=d1, d1_source='test', d2=d2)


class ConstantsTests(unittest.TestCase):
    def test_dec4_constants(self):
        self.assertAlmostEqual(DEC4_K, 1.291, places=3)
        self.assertAlmostEqual(DEC4_ETA, 0.327, places=3)

    def test_settings_table_matches_dataclass_defaults(self):
        defaults = ModelSettings()
        for attribute, _key, default, _label, _unit, low, high, _decimals in SETTINGS:
            self.assertEqual(getattr(defaults, attribute), default)
            self.assertLessEqual(low, default)
            self.assertLessEqual(default, high)


class LiveSignalsTests(unittest.TestCase):
    def test_empty_signals(self):
        s = LiveSignals()
        for name in LiveSignals.NAMES:
            self.assertEqual(s.samples(name, 0), [])
            self.assertIsNone(s.median(name, 0))
            self.assertIsNone(s.slope(name, 0))

    def test_rejects_missing_and_non_finite_values(self):
        s = LiveSignals()
        for value in (None, math.nan, math.inf, -math.inf):
            s.add('d2', 1.0, value)
        s.add('d2', None, 0.4)
        self.assertEqual(s.samples('d2', -math.inf), [])
        with self.assertRaises(KeyError):
            s.add('unknown', 1.0, 1.0)

    def test_median_window_and_minimum(self):
        s = LiveSignals()
        for t, v in [(0, 9.0), (1, 0.40), (2, 0.42), (3, 0.41), (4, 0.50)]:
            s.add('d2', t, v)
        self.assertAlmostEqual(s.median('d2', 1, 3), 0.41)
        self.assertAlmostEqual(s.median('d2', 1), 0.415)
        self.assertIsNone(s.median('d2', 1, 3, minimum=4))
        self.assertAlmostEqual(s.median('d2', 0, minimum=5), 0.42)
        self.assertIsNone(s.median('d2', 10))

    def test_keep_window_drops_old_samples(self):
        s = LiveSignals(keep_s=10)
        for t in range(30):
            s.add('d1', t, t)
        times = [t for t, _ in s.samples('d1', -math.inf)]
        self.assertEqual(times[0], 19)
        self.assertEqual(times[-1], 29)

    def test_slope_of_linear_ramp(self):
        s = LiveSignals()
        ramp(s, 'end_y', 0, 30, 0.01, start=5.0)
        self.assertAlmostEqual(s.slope('end_y', 0, 30), 0.01, places=9)
        self.assertAlmostEqual(s.slope('end_y', 10, 30), 0.01, places=9)

    def test_slope_with_noise(self):
        rng = random.Random(1)
        s = LiveSignals()
        for i in range(200):
            t = i * 0.1
            s.add('end_y', t, 0.05 * t + rng.gauss(0, 0.002))
        self.assertAlmostEqual(s.slope('end_y', 0, 20), 0.05, delta=0.001)

    def test_slope_needs_span_and_points(self):
        s = LiveSignals()
        ramp(s, 'end_y', 0, 8, 0.01)
        self.assertIsNone(s.slope('end_y', 0))          # 8 s span < 10 s
        s = LiveSignals()
        for t in (0, 2, 4, 6, 8, 10, 12):
            s.add('end_y', t, 0.01 * t)
        self.assertIsNone(s.slope('end_y', 0, max_gap=5))  # 7 points < 10
        self.assertAlmostEqual(s.slope('end_y', 0, max_gap=5, min_points=5), 0.01)

    def test_slope_uses_last_stretch_after_gap(self):
        s = LiveSignals()
        ramp(s, 'end_y', 0, 20, 0.05)
        ramp(s, 'end_y', 25, 45, 0.01, start=1.0)    # 5 s gap > max_gap
        self.assertAlmostEqual(s.slope('end_y', 0), 0.01, places=9)

    def test_slope_breaks_on_jump(self):
        s = LiveSignals()
        ramp(s, 'end_y', 0, 20, 0.05)
        ramp(s, 'end_y', 20.5, 40, 0.02, start=-3.0)   # new stick: position jumps back
        self.assertAlmostEqual(s.slope('end_y', 0), 0.02, places=9)
        # A recent stretch that is too short means no estimate rather than a stale one.
        s.add('end_y', 41, 10.0)
        self.assertIsNone(s.slope('end_y', 0))

    def test_flat_signal_has_zero_slope(self):
        s = LiveSignals()
        ramp(s, 'end_y', 0, 20, 0.0, start=3.0)
        self.assertEqual(s.slope('end_y', 0), 0.0)

    def test_concurrent_writers_and_readers(self):
        s = LiveSignals(keep_s=1e9)
        errors = []
        per_thread = 2000

        def writer(offset):
            try:
                for i in range(per_thread):
                    s.add('d2', offset + i * 1e-3, 0.4)
            except Exception as error:  # pragma: no cover - reported below
                errors.append(error)

        def reader():
            try:
                for _ in range(300):
                    s.median('d2', -math.inf)
                    s.slope('d2', -math.inf)
            except Exception as error:  # pragma: no cover
                errors.append(error)

        threads = [threading.Thread(target=writer, args=(k * 10,)) for k in range(4)]
        threads += [threading.Thread(target=reader) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(s.samples('d2', -math.inf)), 4 * per_thread)


class ModelSettingsTests(unittest.TestCase):
    def test_missing_values_give_defaults(self):
        self.assertEqual(ModelSettings.load(lambda key: -1), ModelSettings())

    def test_valid_values_are_loaded(self):
        values = {'model_k': 1.5, 'model_eta': '0.25', 'extruder_feed_mm_per_rev': 1.0, 'stick_diameter_mm': 12,
                  'spool_diameter_mm': 20, 'bottom_camera_distance_mm': 100, 'diameter_trim_gain': 0.0,
                  'spool_max_rate_rpm_per_s': 5}
        settings = ModelSettings.load(values.get)
        self.assertEqual(settings, ModelSettings(1.5, 0.25, 1.0, 12.0, 20.0, 100.0, 0.0, 5.0))

    def test_bad_and_out_of_bounds_values_fall_back(self):
        def raise_os(_key):
            raise OSError('calibration file missing')
        self.assertEqual(ModelSettings.load(raise_os), ModelSettings())
        values = {'model_k': 'abc', 'model_eta': None, 'extruder_feed_mm_per_rev': [1],
                  'stick_diameter_mm': 0.5, 'spool_diameter_mm': 101, 'bottom_camera_distance_mm': -1,
                  'diameter_trim_gain': 1.5, 'spool_max_rate_rpm_per_s': 'nan'}
        self.assertEqual(ModelSettings.load(values.get), ModelSettings())

    def test_bounds_are_inclusive(self):
        low = ModelSettings.load({key: lo for _a, key, _d, _l, _u, lo, _h, _p in SETTINGS}.get)
        high = ModelSettings.load({key: hi for _a, key, _d, _l, _u, _lo, hi, _p in SETTINGS}.get)
        for attribute, _key, _d, _l, _u, lo, hi, _p in SETTINGS:
            self.assertEqual(getattr(low, attribute), lo)
            self.assertEqual(getattr(high, attribute), hi)

    def test_spool_surface_per_rpm(self):
        settings = ModelSettings(eta=0.5, spool_diameter_mm=20)
        self.assertAlmostEqual(settings.spool_surface_per_rpm(), 0.5 * math.pi * 20 / 60)


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.settings = ModelSettings()
        self.signals = LiveSignals()
        self.now = 100.0

    def test_nothing_measured(self):
        state = estimate(self.signals, self.now, 0, self.settings)
        self.assertIsNone(state.v1)
        self.assertEqual(state.v1_source, '')
        self.assertEqual((state.d1, state.d1_source), (10.89, 'set value'))
        for value in (state.d2, state.spool_rpm, state.v2_spool, state.v2_model, state.d2_predicted,
                      state.d2_error, state.speed_error):
            self.assertIsNone(value)

    def test_v1_from_extruder_rpm_when_not_tracked(self):
        state = estimate(self.signals, self.now, 0.3, self.settings)
        self.assertAlmostEqual(state.v1, 0.3 * 2.0 / 60)
        self.assertEqual(state.v1_source, 'extruder RPM × feed')

    def test_v1_from_top_edge_tracking(self):
        ramp(self.signals, 'end_y', 70, 100, 0.02)
        state = estimate(self.signals, self.now, 0.3, self.settings)
        self.assertAlmostEqual(state.v1, 0.02, places=9)
        self.assertEqual(state.v1_source, 'top-edge tracking')

    def test_backward_or_stale_tracking_falls_back(self):
        ramp(self.signals, 'end_y', 70, 100, -0.02, start=5)
        state = estimate(self.signals, self.now, 0.3, self.settings)
        self.assertEqual(state.v1_source, 'extruder RPM × feed')
        # Tracking that ended more than the window ago is not used.
        signals = LiveSignals()
        ramp(signals, 'end_y', 40, 75, 0.02)
        self.assertEqual(estimate(signals, self.now, 0.3, self.settings).v1_source, 'extruder RPM × feed')
        self.assertIsNone(estimate(signals, self.now, 0, self.settings).v1)

    def test_d1_from_exit_camera_needs_three_recent_samples(self):
        for t, v in [(80, 9.0), (95, 10.5), (96, 10.6)]:
            self.signals.add('d1', t, v)
        self.assertEqual(estimate(self.signals, self.now, 0.3, self.settings).d1_source, 'set value')
        self.signals.add('d1', 97, 10.7)
        state = estimate(self.signals, self.now, 0.3, self.settings)
        self.assertEqual((state.d1, state.d1_source), (10.6, 'exit camera'))

    def test_d2_prediction_matches_mass_conservation(self):
        v1 = 0.3 * 2.0 / 60     # 0.01 mm/s, as on Dec 4
        for i in range(10):
            self.signals.add('spool_rpm', self.now - 0.05 * i, 30.0)
            self.signals.add('d2', self.now - 0.1 * i, 0.47)
        state = estimate(self.signals, self.now, 0.3, self.settings)
        v2 = DEC4_ETA * math.pi * 15.2 * 30 / 60
        self.assertAlmostEqual(state.v2_spool, v2)
        self.assertAlmostEqual(v2, 7.8)
        # Mass conservation: v1 * d1^2 * k = v2 * d2^2  ->  d2 = d1 * sqrt(k * v1 / v2)
        hand = 10.89 * math.sqrt(DEC4_K * v1 / v2)
        self.assertAlmostEqual(state.d2_predicted, hand)
        self.assertAlmostEqual(state.d2_predicted, DEC4_D2, places=9)
        self.assertAlmostEqual(DEC4_K * v1 * 10.89 ** 2, v2 * state.d2_predicted ** 2)
        self.assertAlmostEqual(state.d2, 0.47)
        self.assertAlmostEqual(state.v2_model, DEC4_K * v1 * (10.89 / 0.47) ** 2)
        self.assertAlmostEqual(state.d2_error, 0.47 / DEC4_D2 - 1)
        self.assertAlmostEqual(state.speed_error, state.v2_model / v2 - 1)
        # Consistent pair: d2 error e means the speed error is 1/(1+e)^2 - 1.
        self.assertAlmostEqual(state.speed_error, 1 / (1 + state.d2_error) ** 2 - 1)

    def test_d2_needs_three_samples_in_last_two_seconds(self):
        self.signals.add('d2', 90, 0.4)
        self.signals.add('d2', 99, 0.4)
        self.signals.add('d2', 99.5, 0.4)
        self.assertIsNone(estimate(self.signals, self.now, 0.3, self.settings).d2)
        self.signals.add('d2', 99.9, 0.4)
        self.assertEqual(estimate(self.signals, self.now, 0.3, self.settings).d2, 0.4)

    def test_stopped_spool_gives_no_prediction(self):
        self.signals.add('spool_rpm', self.now, 0.0)
        state = estimate(self.signals, self.now, 0.3, self.settings)
        self.assertEqual(state.spool_rpm, 0.0)
        self.assertIsNone(state.v2_spool)
        self.assertIsNone(state.d2_predicted)


class DiameterControllerTests(unittest.TestCase):
    def setUp(self):
        self.settings = ModelSettings()
        self.signals = LiveSignals()
        self.controller = DiameterController(self.settings, self.signals)

    def run_until(self, start, end, target, state, dt=0.1, d2=None):
        t = start
        result = None
        while t <= end + 1e-9:
            if d2 is not None:
                self.signals.add('d2', t, d2)
            result = self.controller.update(t, target, state)
            t = round(t + dt, 6)
        return result

    def test_feedforward_matches_hand_calculation(self):
        # Dec 4 numbers: 0.01 mm/s stick, 10.89 mm stick, 0.443 mm fiber -> 30 RPM on the 15.2 mm spool.
        self.assertAlmostEqual(self.controller.feedforward(DEC4_D2, DEC4_V1, 10.89), 30.0, places=9)
        settings = ModelSettings(k=1.2, eta=0.4, spool_diameter_mm=20)
        hand = 1.2 * 0.02 * (11 / 0.5) ** 2 / (0.4 * math.pi * 20 / 60)
        self.assertAlmostEqual(DiameterController(settings, self.signals).feedforward(0.5, 0.02, 11), hand)

    def test_initial_status_and_reset_clamps(self):
        self.assertEqual(self.controller.status, 'Waiting for the spool to start')
        self.assertIsNone(self.controller.setpoint)
        self.controller.reset(80)
        self.assertEqual(self.controller.setpoint, 60.0)
        self.controller.reset(-5)
        self.assertEqual(self.controller.setpoint, 0.0)
        self.assertEqual(self.controller.trim, 1.0)

    def test_rate_limit_and_clamp(self):
        self.controller.reset(0, now=0.0)
        self.assertEqual(self.controller.update(0.0, DEC4_D2, state_for()), 0.0)  # first call: dt = 0
        previous = 0.0
        for i in range(1, 101):
            value = self.controller.update(i * 0.1, DEC4_D2, state_for())
            self.assertLessEqual(value - previous, 2.0 * 0.1 + 1e-9)
            previous = value
        self.assertAlmostEqual(previous, 20.0, places=6)    # 10 s at 2 RPM/s
        self.run_until(10.1, 40, DEC4_D2, state_for())
        self.assertAlmostEqual(self.controller.setpoint, 30.0, places=6)
        # A target needing far more than 60 RPM stops at the limit, at the same rate.
        self.assertAlmostEqual(self.controller.update(40.1, 0.1, state_for()), 30.2, places=6)
        self.run_until(40.2, 80, 0.1, state_for())
        self.assertEqual(self.controller.setpoint, 60.0)
        # A long gap between calls still respects the rate (dt-based step).
        self.assertAlmostEqual(self.controller.update(81.0, 10.0, state_for()), 58.0, places=6)

    def test_negative_time_step_does_not_move(self):
        self.controller.reset(10, now=5.0)
        self.assertEqual(self.controller.update(4.0, DEC4_D2, state_for()), 10.0)

    def test_holds_without_inputs(self):
        self.controller.reset(25, now=0.0)
        cases = [(None, state_for(), 'no target diameter'), (0, state_for(), 'no target diameter'),
                 (DEC4_D2, state_for(v1=None), 'no stick speed'), (DEC4_D2, state_for(v1=0), 'no stick speed'),
                 (DEC4_D2, state_for(d1=None), 'no stick diameter')]
        for i, (target, state, missing) in enumerate(cases):
            self.assertEqual(self.controller.update(i + 1.0, target, state), 25.0)
            self.assertEqual(self.controller.status, f'Holding 25.0 RPM: {missing}')
            self.assertEqual(self.controller.trim, 1.0)
            self.assertEqual(self.controller.corrections, 0)

    def test_holds_correction_without_bottom_camera(self):
        self.controller.reset(30, now=0.0)
        self.run_until(0, 60, DEC4_D2, state_for())
        self.assertEqual(self.controller.trim, 1.0)
        self.assertIn('no fiber diameter from the bottom camera', self.controller.status)
        self.assertAlmostEqual(self.controller.setpoint, 30.0)   # feedforward still drives the spool

    def test_correction_waits_for_delay_settle_and_average(self):
        self.controller.reset(30, now=0.0)
        delay = 50.0 / 7.8                  # camera distance / fiber speed at 30 RPM
        wait = delay + DiameterController.SETTLE_S + DiameterController.AVERAGE_S
        t = 0.0
        while t < wait - 0.05:
            self.signals.add('d2', t, 0.5)
            self.controller.update(t, DEC4_D2, state_for())
            self.assertEqual(self.controller.trim, 1.0, f'corrected too early at {t:.1f} s')
            self.assertTrue(self.controller.status.startswith('Next correction in'))
            t = round(t + 0.1, 6)
        self.assertAlmostEqual(self.controller.next_correction_at, wait)
        self.run_until(t, wait + 0.15, DEC4_D2, state_for(), d2=0.5)
        self.assertEqual(self.controller.corrections, 1)
        self.assertAlmostEqual(self.controller.trim, 0.5 / DEC4_D2)   # (measured/target)^(2*0.5)
        self.assertTrue(self.controller.status.startswith('Corrected: measured 0.500 mm'))
        # The next correction waits a full window again, measured from the new decision.
        corrected_at = self.controller.last_move
        self.run_until(corrected_at + 0.1, corrected_at + 3, DEC4_D2, state_for(), d2=0.5)
        self.assertEqual(self.controller.corrections, 1)

    def test_only_fiber_after_the_delay_is_averaged(self):
        self.controller.reset(30, now=0.0)
        delay = 50.0 / 7.8
        start = delay + DiameterController.SETTLE_S
        t = 0.0
        while t <= start + DiameterController.AVERAGE_S + 0.15:
            # Old fiber is far off; fiber made at the current speed reads exactly 0.48.
            self.signals.add('d2', t, 0.48 if t >= start else 2.0)
            self.controller.update(t, DEC4_D2, state_for())
            t = round(t + 0.1, 6)
        self.assertEqual(self.controller.corrections, 1)
        self.assertAlmostEqual(self.controller.trim, 0.48 / DEC4_D2)

    def test_trim_limits(self):
        for measured, expected in ((3 * 0.2, 2.0), (0.1 * 0.2, 0.5)):
            settings = ModelSettings(trim_gain=1.0)
            controller = DiameterController(settings, LiveSignals())
            controller.signals = self.signals = LiveSignals()
            self.controller = controller
            controller.reset(10, now=0.0)
            # Choose v1 so the feedforward for a 0.2 mm target is 10 RPM.
            v1 = 10 * settings.spool_surface_per_rpm() / (settings.k * (10.89 / 0.2) ** 2)
            self.assertAlmostEqual(controller.feedforward(0.2, v1, 10.89), 10)
            self.run_until(0, 300, 0.2, state_for(v1=v1), d2=measured)
            self.assertEqual(controller.trim, expected)
            self.assertGreaterEqual(controller.corrections, 1)

    def test_at_spool_limit_does_not_wind_up(self):
        self.controller.reset(60, now=0.0)
        # Target needs 60+ RPM and the fiber is still too thick: trimming up cannot help.
        self.assertGreater(self.controller.feedforward(0.30, DEC4_V1, 10.89), 60)
        statuses = set()
        for i in range(600):
            self.signals.add('d2', i * 0.1, 0.34)
            self.controller.update(i * 0.1, 0.30, state_for())
            statuses.add(self.controller.status.split(':')[0])
        self.assertEqual(self.controller.setpoint, 60.0)
        self.assertEqual(self.controller.trim, 1.0)
        self.assertEqual(self.controller.corrections, 0)
        self.assertIn('At the spool limit', statuses)

    def test_feedforward_only_when_gain_is_zero(self):
        self.settings.trim_gain = 0.0
        self.controller.reset(30, now=0.0)
        self.run_until(0, 30, DEC4_D2, state_for(), d2=0.6)
        self.assertEqual(self.controller.trim, 1.0)
        self.assertEqual(self.controller.status, 'Feedforward only: 30.0 RPM')

    def test_status_sequence(self):
        self.controller.reset(0, now=0.0)
        statuses = []
        t = 0.0
        while t < 90:
            if t >= 5:
                self.signals.add('d2', t, 0.46)
            target = None if t < 2 else DEC4_D2
            self.controller.update(t, target, state_for())
            kind = self.controller.status.split(':')[0].split(' in ')[0]
            if not statuses or statuses[-1] != kind:
                statuses.append(kind)
            t = round(t + 0.1, 6)
        self.assertEqual(statuses[:2], ['Holding 0.0 RPM', 'Next correction'])
        self.assertIn('Corrected', statuses)


class Plant:
    """Spool, fiber draw and bottom camera with the real eta and transport delay."""

    def __init__(self, settings, true_eta, true_k, v1, d1, seed=0, noise=0.01, motor_tau=0.5):
        self.settings, self.true_eta, self.true_k, self.v1, self.d1 = settings, true_eta, true_k, v1, d1
        self.rng = random.Random(seed)
        self.noise, self.motor_tau = noise, motor_tau
        self.rpm = 0.0
        self.fiber = []        # (time the fiber reaches the camera, diameter)
        self.position = 0.0    # fiber length drawn so far (mm)
        self.camera_d2 = None

    def step(self, t, dt, setpoint):
        self.rpm += (setpoint - self.rpm) * min(1.0, dt / self.motor_tau)
        v2 = self.true_eta * math.pi * self.settings.spool_diameter_mm * max(self.rpm, 0.0) / 60
        self.position += v2 * dt
        if v2 > 0:
            d2 = self.d1 * math.sqrt(self.true_k * self.v1 / v2)
            # Fiber made now reaches the camera once another camera_distance of fiber has been drawn.
            self.fiber.append((self.position + self.settings.camera_distance_mm, d2))
        arrived = None
        while self.fiber and self.fiber[0][0] <= self.position:
            arrived = self.fiber.pop(0)[1]
        if arrived is not None:
            self.camera_d2 = arrived
        if self.camera_d2 is None:
            return None
        return self.camera_d2 * (1 + self.rng.gauss(0, self.noise))


def simulate(duration, target_at, true_eta=0.25, true_k=DEC4_K, extruder_rpm=0.3, d1_signal=None,
             end_y=False, seed=0, dt=0.1, settings=None):
    settings = settings or ModelSettings()
    signals = LiveSignals()
    controller = DiameterController(settings, signals)
    controller.reset(0, now=0.0)
    v1 = extruder_rpm * settings.feed_mm_per_rev / 60
    plant = Plant(settings, true_eta, true_k, v1, 10.89, seed=seed)
    rng = random.Random(seed + 1)
    log = []
    setpoint = 0.0
    for i in range(int(round(duration / dt)) + 1):
        t = i * dt
        measured = plant.step(t, dt, setpoint)
        signals.add('spool_rpm', t, plant.rpm)
        if measured is not None:
            signals.add('d2', t, measured)
        if d1_signal is not None:
            signals.add('d1', t, d1_signal + rng.gauss(0, 0.05))
        if end_y:
            signals.add('end_y', t, v1 * t + rng.gauss(0, 0.003))
        target = target_at(t)
        state = estimate(signals, t, extruder_rpm, settings)
        setpoint = controller.update(t, target, state)
        log.append((t, target, measured, plant.camera_d2, setpoint, controller.trim))
    return log, controller


def settling_time(log, tolerance=0.05, since=0.0):
    """Last time the noise-free camera diameter was outside the band, after `since`."""
    last_outside = since
    for t, target, _measured, true_d2, _sp, _trim in log:
        if t >= since and (true_d2 is None or abs(true_d2 / target - 1) > tolerance):
            last_outside = t
    return last_outside - since


def window(log, start, end):
    return [row for row in log if start <= row[0] <= end]


class ClosedLoopSimulationTests(unittest.TestCase):
    """Ten simulated minutes at 0.1 s steps with the true eta 0.25 while the setting is 0.327."""

    def check_converged(self, log, start, end, target):
        rows = window(log, start, end)
        measured = [m for _t, _tg, m, _d, _sp, _tr in rows if m is not None]
        mean = statistics.mean(measured)
        self.assertLess(abs(mean / target - 1), 0.05)
        # Camera noise is 1 %, so a std near 1 % means the loop is not oscillating.
        self.assertLess(statistics.pstdev(measured) / target, 0.02)
        self.assertLess(statistics.pstdev([sp for *_r, sp, _tr in rows]), 0.5)
        return mean / target - 1

    def test_converges_despite_wrong_eta(self):
        log, controller = simulate(600, lambda t: DEC4_D2)
        self.assertTrue(all(0.0 <= row[4] <= 60.0 for row in log))
        error = self.check_converged(log, 480, 600, DEC4_D2)
        settle = settling_time(log)
        self.assertLess(settle, 180)
        # Without the trim the 0.327 vs 0.25 eta mistake leaves the fiber ~14 % thick.
        self.assertAlmostEqual(controller.feedforward_rpm, 30.0, places=6)
        self.assertAlmostEqual(controller.trim, DEC4_ETA / 0.25, delta=0.03)
        early = window(log, 480, 600)
        late = window(log, 360, 480)
        self.assertLessEqual(statistics.pstdev([r[4] for r in early]), statistics.pstdev([r[4] for r in late]) + 0.2)
        print(f'\n  wrong eta: final error {error * 100:+.2f} %, settled (±5 %) after {settle:.1f} s, '
              f'{controller.corrections} corrections, trim {controller.trim:.3f}')

    def test_target_step(self):
        log, controller = simulate(600, lambda t: DEC4_D2 if t < 300 else 0.50)
        self.assertTrue(all(0.0 <= row[4] <= 60.0 for row in log))
        self.check_converged(log, 200, 300, DEC4_D2)
        error = self.check_converged(log, 480, 600, 0.50)
        settle = settling_time(log, since=300)
        self.assertLess(settle, 120)
        print(f'\n  target step 0.443 -> 0.500 mm: final error {error * 100:+.2f} %, settled after {settle:.1f} s')

    def test_noisy_stick_measurements(self):
        log, controller = simulate(600, lambda t: DEC4_D2, d1_signal=10.89, end_y=True, seed=3)
        self.assertTrue(all(0.0 <= row[4] <= 60.0 for row in log))
        self.assertGreater(controller.corrections, 3)
        error = self.check_converged(log, 480, 600, DEC4_D2)
        print(f'\n  noisy d1 and end_y: final error {error * 100:+.2f} %, settled after {settling_time(log):.1f} s')

    def test_target_beyond_spool_range_stays_within_limits(self):
        log, controller = simulate(300, lambda t: 0.35)
        self.assertTrue(all(0.0 <= row[4] <= 60.0 for row in log))
        self.assertEqual(log[-1][4], 60.0)
        self.assertLessEqual(controller.trim, DiameterController.TRIM_LIMITS[1])


class LiveLoggingTests(unittest.TestCase):
    def test_log_row_matches_fields(self):
        settings = ModelSettings()
        controller = DiameterController(settings, LiveSignals())
        state = LiveState(v1=0.01, v1_source='extruder RPM × feed', d1=10.89, d1_source='set value', d2=0.45,
                          spool_rpm=30, v2_spool=7.8, v2_model=7.56, d2_predicted=0.443)
        auto = live_log_row(12.3456, 'auto', DEC4_D2, state, 30.0, controller, settings)
        manual = live_log_row(12.3456, 'manual', DEC4_D2, state, 30.0, controller, settings)
        self.assertEqual(len(auto), len(LIVE_FIELDS))
        self.assertEqual(len(manual), len(LIVE_FIELDS))
        row = dict(zip(LIVE_FIELDS, auto))
        self.assertEqual(row['Timestamp (s)'], '12.346')
        self.assertEqual(row['d2 difference (%)'], f'{(0.45 / 0.443 - 1) * 100:.2f}')
        self.assertEqual(row['Trim'], '1')
        self.assertEqual(row['Controller status'], 'Waiting for the spool to start')
        self.assertEqual(row['Feedforward (RPM)'], '')    # not computed yet
        manual_row = dict(zip(LIVE_FIELDS, manual))
        self.assertEqual([manual_row[k] for k in ('Feedforward (RPM)', 'Trim', 'Controller status')], ['', '', ''])
        empty = live_log_row(1, 'manual', None, LiveState(), None, controller, settings)
        self.assertEqual(len(empty), len(LIVE_FIELDS))

    def test_database_exports_live_rows(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(Database, 'root', Path(tmp)), \
                patch.object(Database, 'live_rows', []), \
                patch.object(Database, 'camera_samples', []):
            settings = ModelSettings()
            controller = DiameterController(settings, LiveSignals())
            for t in (0.5, 1.0):
                Database.record_live(live_log_row(t, 'manual', DEC4_D2, LiveState(d1=10.89, d1_source='set value'),
                                                  20.0, controller, settings))
            path = Path(tmp) / 'trial'
            Database.generate_csv(str(path))
            with open(str(path) + '.csv', newline='', encoding='utf-8') as file:
                rows = list(csv.reader(file))
        index = rows.index(['LIVE MODEL DATA'])
        self.assertEqual(rows[index + 1], LIVE_FIELDS)
        live = rows[index + 2:]
        self.assertEqual(len(live), 2)
        self.assertEqual([r[0] for r in live], ['0.500', '1.000'])
        self.assertEqual(live[0][LIVE_FIELDS.index('d1 source')], 'set value')


def import_spooler():
    """Import spooler with GPIO, SPI and the Qt user interface replaced by stubs."""
    rpi = types.ModuleType('RPi')
    rpi.GPIO = MagicMock()
    ui = types.ModuleType('user_interface')
    ui.UserInterface = object
    stubs = {'RPi': rpi, 'RPi.GPIO': rpi.GPIO, 'spidev': MagicMock(), 'user_interface': ui}
    with patch.dict(sys.modules, stubs):
        sys.modules.pop('spooler', None)
        import spooler
        sys.modules.pop('spooler', None)
    return spooler


class Value:
    def __init__(self, value):
        self._value = value

    def value(self):
        return self._value


class SpoolerLiveTests(unittest.TestCase):
    def make(self, enabled):
        spooler = import_spooler()
        settings = ModelSettings()
        live = LiveSignals()
        controller = DiameterController(settings, live)
        controller.reset(0, now=0.0)
        gui = SimpleNamespace(live=live, model_settings=settings, diameter_control=controller,
                              diameter_control_enabled=enabled, target_diameter=Value(DEC4_D2),
                              motor_setpoint=Value(12.0), motor_kp=Value(0.1), motor_ki=Value(0.0),
                              motor_kd=Value(0.0), motor_plot=MagicMock(), show_message=MagicMock(),
                              spooler_status='')
        gui.live_state = lambda t: estimate(live, t, 0.3, settings)
        s = spooler.Spooler.__new__(spooler.Spooler)
        s.gui = gui
        s.pwm = MagicMock()
        s.slope, s.intercept, s.motor_calibration = 1.0, 0.0, True
        s.previous_time = 0.0
        s.previous_position = 0
        s.integral_motor = s.previous_error_motor = 0.0
        s.duty_cycle = 0.0
        s.last_live_log = -1.0
        s.read_encoder = MagicMock(return_value=0)
        return s, gui

    def run_spooler(self, enabled, duration=10.0, dt=0.11):
        s, gui = self.make(enabled)
        names = ['spooler_timestamps', 'spooler_delta_time', 'spooler_readings', 'spooler_setpoint',
                 'spooler_dutycycle', 'spooler_kp', 'spooler_ki', 'spooler_kd', 'live_rows']
        patches = [patch.object(Database, name, []) for name in names]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        real_update = gui.diameter_control.update
        self.returned = []

        def recording_update(*args):
            self.returned.append(real_update(*args))
            return self.returned[-1]
        with patch.object(gui.diameter_control, 'update', side_effect=recording_update) as update:
            t = dt
            while t <= duration:
                s.dc_motor_close_loop_control(t)
                t = round(t + dt, 6)
        gui.show_message.assert_not_called()
        return s, gui, update

    def test_live_rows_every_half_second(self):
        _s, _gui, _update = self.run_spooler(False)
        times = [float(row[0]) for row in Database.live_rows]
        self.assertGreaterEqual(len(times), 15)
        self.assertLessEqual(len(times), 20)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(all(0.5 - 1e-9 <= g <= 0.5 + 0.11 + 1e-9 for g in gaps), gaps)
        self.assertTrue(all(len(row) == len(LIVE_FIELDS) for row in Database.live_rows))

    def test_manual_mode_does_not_use_controller(self):
        _s, _gui, update = self.run_spooler(False)
        update.assert_not_called()
        self.assertTrue(all(sp == 12.0 for sp in Database.spooler_setpoint))
        self.assertTrue(all(row[1] == 'manual' for row in Database.live_rows))

    def test_automatic_mode_applies_controller(self):
        _s, gui, update = self.run_spooler(True)
        self.assertEqual(update.call_count, len(Database.spooler_setpoint))
        self.assertEqual(Database.spooler_setpoint, self.returned)
        self.assertEqual([c.args[1] for c in update.call_args_list], [DEC4_D2] * update.call_count)
        self.assertAlmostEqual(Database.spooler_setpoint[-1], gui.diameter_control.setpoint)
        self.assertGreater(Database.spooler_setpoint[-1], 15.0)    # ramping toward the 30 RPM feedforward
        self.assertTrue(all(b - a <= 2.0 * 0.11 + 1e-6 for a, b in
                            zip(Database.spooler_setpoint, Database.spooler_setpoint[1:])))
        self.assertTrue(all(row[1] == 'auto' for row in Database.live_rows))
        self.assertEqual(Database.live_rows[-1][LIVE_FIELDS.index('Feedforward (RPM)')], '30')
        self.assertEqual(len(gui.live.samples('spool_rpm', -math.inf)), len(Database.spooler_setpoint))


if __name__ == '__main__':
    unittest.main()

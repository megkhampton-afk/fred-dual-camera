"""RunController phases without Qt or hardware: heating gate, pause/resume, lost-detection auto-stop."""
import unittest

from run_control import (CAMERAS, HEATING, IDLE, LOST_DETECTION_S, PAUSED, RUNNING, STOPPED,
                         TEMPERATURE_BAND_C, RunController, cameras_that_stop_the_run, within_band)


class Rig:
    """Clock, thermometer, camera detections and recorded outputs for one controller."""
    def __init__(self, setpoint=95.0, temperature=25.0):
        self.now = 0.0
        self.temperature = temperature
        self.setpoint = setpoint
        self.detections = {'d1': None, 'd2': None}
        self.heater = self.motion = self.recording = False
        self.calls = []
        self.stops = []
        self.run = RunController(
            clock=lambda: self.now, temperature=lambda: self.temperature, setpoint=lambda: self.setpoint,
            last_detection=self.detections.get,
            set_heater=lambda on: self._set('heater', on), set_motion=lambda on: self._set('motion', on),
            set_recording=lambda on: self._set('recording', on), on_stopped=self.stops.append)

    def _set(self, name, on):
        setattr(self, name, on)
        self.calls.append((name, on))

    def see(self, *keys):
        for key in keys:
            self.detections[key] = self.now

    def advance(self, seconds, see=()):
        """Move the clock in 0.25 s ticks, with the given cameras detecting the fiber at every tick."""
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now = round(self.now + 0.25, 6)
            self.see(*see)
            self.run.tick()

    def start_running(self):
        self.temperature = self.setpoint
        self.run.start()
        assert self.run.state == RUNNING


class HeatingGateTests(unittest.TestCase):
    def test_start_heats_and_records_but_motors_wait(self):
        rig = Rig(temperature=25.0)
        self.assertTrue(rig.run.start())
        self.assertEqual(rig.run.state, HEATING)
        self.assertTrue(rig.heater)
        self.assertTrue(rig.recording)
        self.assertFalse(rig.motion)
        self.assertEqual(rig.run.phase_text(), 'Heating (25 \u00b0C / 95 \u00b0C)')
        self.assertEqual(rig.run.pill(), ('Heating 25/95 \u00b0C', 'warn'))
        rig.advance(10)
        self.assertEqual(rig.run.state, HEATING)
        self.assertFalse(rig.motion)

    def test_gate_from_below_opens_at_exactly_20_c(self):
        rig = Rig(setpoint=95.0, temperature=74.9)
        rig.run.start()
        rig.run.tick()
        self.assertEqual(rig.run.state, HEATING)
        self.assertFalse(rig.motion)
        rig.temperature = 75.0
        rig.run.tick()
        self.assertEqual(rig.run.state, RUNNING)
        self.assertTrue(rig.motion)
        self.assertEqual(rig.run.phase_text(), 'Running')

    def test_gate_from_above_opens_at_exactly_20_c(self):
        rig = Rig(setpoint=95.0, temperature=115.1)
        rig.run.start()
        self.assertEqual(rig.run.state, HEATING)
        rig.temperature = 115.0
        rig.run.tick()
        self.assertEqual(rig.run.state, RUNNING)

    def test_no_reading_keeps_heating(self):
        rig = Rig()
        rig.temperature = None
        rig.run.start()
        rig.run.tick()
        self.assertEqual(rig.run.state, HEATING)
        self.assertEqual(rig.run.phase_text(), 'Heating (\u2014 \u00b0C / 95 \u00b0C)')

    def test_within_band_helper(self):
        self.assertEqual(TEMPERATURE_BAND_C, 20.0)
        self.assertTrue(within_band(75.0, 95.0))
        self.assertTrue(within_band(115.0, 95.0))
        self.assertFalse(within_band(74.99, 95.0))
        self.assertFalse(within_band(115.01, 95.0))
        self.assertFalse(within_band(float('nan'), 95.0))
        self.assertFalse(within_band(None, 95.0))

    def test_start_is_ignored_while_active(self):
        rig = Rig()
        rig.run.start()
        self.assertFalse(rig.run.start())


class PauseResumeTests(unittest.TestCase):
    def test_pause_stops_motors_and_recording_but_not_heater(self):
        rig = Rig()
        rig.start_running()
        rig.calls.clear()
        self.assertTrue(rig.run.toggle_pause())
        self.assertEqual(rig.run.state, PAUSED)
        self.assertFalse(rig.motion)
        self.assertFalse(rig.recording)
        self.assertTrue(rig.heater)
        self.assertNotIn(('heater', False), rig.calls)
        self.assertEqual(rig.run.phase_text(), 'Paused')
        self.assertEqual(rig.stops, [])

    def test_resume_regates_on_temperature(self):
        rig = Rig()
        rig.start_running()
        rig.run.pause()
        rig.temperature = 60.0
        self.assertTrue(rig.run.toggle_pause())
        self.assertEqual(rig.run.state, HEATING)
        self.assertTrue(rig.recording)
        self.assertFalse(rig.motion)
        rig.advance(5)
        self.assertFalse(rig.motion)
        rig.temperature = 75.0
        rig.run.tick()
        self.assertEqual(rig.run.state, RUNNING)
        self.assertTrue(rig.motion)

    def test_resume_at_temperature_runs_immediately(self):
        rig = Rig()
        rig.start_running()
        rig.run.pause()
        rig.run.resume()
        self.assertEqual(rig.run.state, RUNNING)
        self.assertTrue(rig.motion and rig.recording and rig.heater)

    def test_pause_while_heating(self):
        rig = Rig(temperature=30.0)
        rig.run.start()
        self.assertTrue(rig.run.pause())
        self.assertEqual(rig.run.state, PAUSED)
        self.assertTrue(rig.heater)
        self.assertFalse(rig.recording)
        rig.temperature = 95.0
        rig.run.tick()
        self.assertEqual(rig.run.state, PAUSED)
        self.assertFalse(rig.motion)


class LostDetectionTests(unittest.TestCase):
    def test_constants_and_rule(self):
        self.assertEqual(LOST_DETECTION_S, 5.0)
        self.assertEqual([key for key, _ in CAMERAS], ['d2', 'd1'])
        self.assertEqual(cameras_that_stop_the_run(['d1']), ['d1'])
        self.assertEqual(cameras_that_stop_the_run([]), [])

    def check_camera_loss(self, lost, label):
        rig = Rig()
        rig.start_running()
        rig.advance(3, see=('d1', 'd2'))
        self.assertTrue(rig.run.armed)
        kept = 'd1' if lost == 'd2' else 'd2'
        last_seen = rig.now
        rig.advance(4.75, see=(kept,))
        self.assertEqual(rig.run.state, RUNNING, 'stopped before 5 s')
        self.assertLess(rig.now - last_seen, LOST_DETECTION_S)
        rig.advance(0.25, see=(kept,))
        self.assertEqual(rig.now - last_seen, LOST_DETECTION_S)
        self.assertEqual(rig.run.state, STOPPED)
        self.assertEqual(rig.stops, [f'{label} lost the fiber for 5 s'])
        self.assertFalse(rig.heater or rig.motion or rig.recording)

    def test_bottom_camera_loss_stops_after_5_s(self):
        self.check_camera_loss('d2', 'Bottom camera')

    def test_exit_camera_loss_stops_after_5_s(self):
        self.check_camera_loss('d1', 'Extruder-exit camera')

    def test_both_lost_names_both(self):
        rig = Rig()
        rig.start_running()
        rig.advance(1, see=('d1', 'd2'))
        rig.advance(6)
        self.assertEqual(rig.stops, ['Bottom camera and Extruder-exit camera lost the fiber for 5 s'])

    def test_not_armed_until_both_cameras_detect_after_running(self):
        rig = Rig()
        rig.see('d1', 'd2')        # detections before Running (e.g. while heating) do not arm
        rig.advance(1)
        rig.start_running()
        rig.advance(30, see=('d2',))
        self.assertEqual(rig.run.state, RUNNING)
        self.assertFalse(rig.run.armed)
        self.assertIn('arms once both', rig.run.detail_text())
        rig.advance(0.25, see=('d1', 'd2'))
        self.assertTrue(rig.run.armed)
        self.assertIn('Auto-stop armed', rig.run.detail_text())
        rig.advance(10, see=('d2',))
        self.assertEqual(rig.run.state, STOPPED)

    def test_no_stop_while_heating(self):
        rig = Rig(temperature=30.0)
        rig.run.start()
        rig.see('d1', 'd2')
        rig.advance(30)
        self.assertEqual(rig.run.state, HEATING)
        self.assertEqual(rig.stops, [])

    def test_no_stop_while_paused_and_rearm_after_resume(self):
        rig = Rig()
        rig.start_running()
        rig.advance(2, see=('d1', 'd2'))
        self.assertTrue(rig.run.armed)
        rig.run.pause()
        self.assertFalse(rig.run.armed)
        rig.advance(60)
        self.assertEqual(rig.run.state, PAUSED)
        rig.run.resume()
        self.assertEqual(rig.run.state, RUNNING)
        rig.advance(20)          # stale pre-pause detections do not arm (fiber not re-threaded yet)
        self.assertEqual(rig.run.state, RUNNING)
        self.assertFalse(rig.run.armed)
        rig.advance(1, see=('d1', 'd2'))
        rig.advance(5)
        self.assertEqual(rig.run.state, STOPPED)


class StopTests(unittest.TestCase):
    def test_manual_stop_turns_everything_off_and_prompts(self):
        rig = Rig()
        rig.start_running()
        rig.calls.clear()
        self.assertTrue(rig.run.stop())
        self.assertEqual(rig.run.state, STOPPED)
        self.assertIn(('heater', False), rig.calls)
        self.assertIn(('motion', False), rig.calls)
        self.assertIn(('recording', False), rig.calls)
        self.assertEqual(rig.stops, [None])
        self.assertEqual(rig.run.phase_text(), 'Run stopped')
        self.assertFalse(rig.run.active)

    def test_stop_from_heating_and_paused(self):
        for pause in (False, True):
            rig = Rig(temperature=30.0)
            rig.run.start()
            if pause:
                rig.run.pause()
            rig.run.stop()
            self.assertEqual(rig.run.state, STOPPED)
            self.assertFalse(rig.heater)
            self.assertEqual(rig.stops, [None])

    def test_stop_when_idle_does_nothing(self):
        rig = Rig()
        self.assertEqual(rig.run.state, IDLE)
        self.assertFalse(rig.run.stop())
        self.assertEqual(rig.stops, [])
        self.assertEqual(rig.calls, [])

    def test_restart_after_stop(self):
        rig = Rig()
        rig.start_running()
        rig.run.stop('test')
        self.assertIn('test', rig.run.detail_text())
        rig.temperature = 40.0
        self.assertTrue(rig.run.start())
        self.assertEqual(rig.run.state, HEATING)
        self.assertIsNone(rig.run.stop_reason)
        self.assertTrue(rig.heater)


if __name__ == '__main__':
    unittest.main()

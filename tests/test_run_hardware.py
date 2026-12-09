"""Hardware-side pieces of the run workflow with GPIO, SPI and ADC replaced by mocks."""
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from database import Database
from live_model import DiameterController, LiveSignals, LiveState, ModelSettings
import main


def flags(**overrides):
    values = dict(start_motor_calibration=False, dc_motor_open_loop_enabled=False,
                  dc_motor_close_loop_enabled=False, device_started=False, heater_enabled=False,
                  extruder_enabled=False, heater_open_loop_enabled=False)
    values.update(overrides)
    return SimpleNamespace(**values)


def step(gui):
    fan, spooler, extruder = MagicMock(), MagicMock(), MagicMock()
    main.control_step(gui, fan, spooler, extruder, 12.0)
    fan.control_loop.assert_called_once_with(12.0)
    return spooler, extruder


class ControlStepTests(unittest.TestCase):
    def test_heating_or_paused_runs_heater_only(self):
        spooler, extruder = step(flags(heater_enabled=True))
        extruder.temperature_control_loop.assert_called_once_with(12.0)
        extruder.stepper_control_loop.assert_not_called()
        extruder.stop_stepper.assert_called_once()
        extruder.heater_off.assert_not_called()
        spooler.hold_stopped.assert_called_once()
        spooler.dc_motor_close_loop_control.assert_not_called()

    def test_running_runs_heater_stepper_and_spool(self):
        spooler, extruder = step(flags(heater_enabled=True, extruder_enabled=True, dc_motor_close_loop_enabled=True))
        extruder.temperature_control_loop.assert_called_once_with(12.0)
        extruder.stepper_control_loop.assert_called_once_with(12.0)
        spooler.dc_motor_close_loop_control.assert_called_once_with(12.0)
        spooler.hold_stopped.assert_not_called()

    def test_nothing_enabled_turns_heater_off(self):
        spooler, extruder = step(flags())
        extruder.heater_off.assert_called_once()
        extruder.stop_stepper.assert_called_once()
        extruder.temperature_control_loop.assert_not_called()
        extruder.temperature_open_loop_control.assert_not_called()
        spooler.hold_stopped.assert_called_once()

    def test_manual_modes_unchanged(self):
        _spooler, extruder = step(flags(device_started=True))
        extruder.temperature_control_loop.assert_called_once()
        extruder.stepper_control_loop.assert_called_once()
        _spooler, extruder = step(flags(heater_open_loop_enabled=True))
        extruder.temperature_open_loop_control.assert_called_once()
        extruder.stepper_control_loop.assert_called_once()
        extruder.heater_off.assert_not_called()
        spooler, _extruder = step(flags(dc_motor_open_loop_enabled=True))
        spooler.dc_motor_open_loop_control.assert_called_once()


def import_with_stubs(name, extra):
    rpi = types.ModuleType('RPi')
    rpi.GPIO = MagicMock()
    ui = types.ModuleType('user_interface')
    ui.UserInterface = object
    stubs = {'RPi': rpi, 'RPi.GPIO': rpi.GPIO, 'user_interface': ui, **{key: MagicMock() for key in extra}}
    with patch.dict(sys.modules, stubs):
        sys.modules.pop(name, None)
        module = __import__(name)
        sys.modules.pop(name, None)
    return module


class Value:
    def __init__(self, value):
        self._value = value

    def value(self):
        return self._value


class ExtruderTests(unittest.TestCase):
    def setUp(self):
        extruder = import_with_stubs('extruder', ['busio', 'board', 'digitalio', 'adafruit_mcp3xxx',
                                                  'adafruit_mcp3xxx.mcp3008', 'adafruit_mcp3xxx.analog_in'])
        self.gui = SimpleNamespace(target_temperature=Value(95), temperature_kp=Value(1.0), temperature_ki=Value(0.1),
                                   temperature_kd=Value(0.0), temperature_plot=MagicMock(), show_message=MagicMock(),
                                   extrusion_motor_speed=Value(6.0), measured_temperature=None)
        self.extruder = extruder.Extruder(self.gui)
        self.extruder.thermistor.get_temperature = lambda: 80.0
        names = ['temperature_timestamps', 'temperature_delta_time', 'temperature_readings', 'temperature_filtered',
                 'temperature_setpoint', 'temperature_dutycycle', 'temperature_kp', 'temperature_ki',
                 'temperature_kd', 'extruder_motor_timestamps', 'extruder_motor_rpm']
        for name in names:
            p = patch.object(Database, name, [])
            p.start()
            self.addCleanup(p.stop)

    def test_heater_off_sets_zero_duty_and_resets_pid(self):
        e = self.extruder
        e.temperature_control_loop(1.0)
        self.assertGreater(e.heater.duty_cycle, 0)
        self.assertNotEqual(e.pid.integral, 0)
        timestamp, value = self.gui.measured_temperature
        self.assertEqual(timestamp, 1.0)
        self.assertAlmostEqual(value, 80.0)
        e.heater.pwm.ChangeDutyCycle.reset_mock()
        e.heater_off()
        e.heater.pwm.ChangeDutyCycle.assert_called_once_with(0)
        self.assertEqual(e.heater.duty_cycle, 0)
        self.assertEqual(e.pid.integral, 0)
        e.heater_off()
        e.heater.pwm.ChangeDutyCycle.assert_called_once_with(0)

    def test_stop_stepper(self):
        e = self.extruder
        e.stepper_control_loop(1.0)
        self.assertEqual(e.stepper_motor.current_rpm, 6.0)
        e.stop_stepper()
        self.assertEqual(e.stepper_motor.current_rpm, 0)
        e.stepper_motor.pwm.stop.assert_called_once()
        e.stop_stepper()
        e.stepper_motor.pwm.stop.assert_called_once()


class SpoolerRestartTests(unittest.TestCase):
    def setUp(self):
        spooler = import_with_stubs('spooler', ['spidev'])
        settings = ModelSettings()
        live = LiveSignals()
        self.gui = SimpleNamespace(live=live, model_settings=settings, diameter_control=DiameterController(settings, live),
                                   diameter_control_enabled=False, target_diameter=Value(0.4),
                                   motor_setpoint=Value(30.0), motor_kp=Value(0.5), motor_ki=Value(0.5),
                                   motor_kd=Value(0.0), motor_plot=MagicMock(), show_message=MagicMock(),
                                   spooler_status='', live_state=lambda t: LiveState())
        s = spooler.Spooler.__new__(spooler.Spooler)
        s.gui = self.gui
        s.pwm = MagicMock()
        s.slope, s.intercept, s.motor_calibration = 1.0, 0.0, True
        s.previous_time, s.previous_position = 0.0, 0
        s.integral_motor = s.previous_error_motor = 0.0
        s.duty_cycle, s.last_live_log = 0.0, -1.0
        s.read_encoder = MagicMock(return_value=0)
        self.spooler = s
        names = ['spooler_timestamps', 'spooler_delta_time', 'spooler_readings', 'spooler_setpoint',
                 'spooler_dutycycle', 'spooler_kp', 'spooler_ki', 'spooler_kd', 'live_rows']
        for name in names:
            p = patch.object(Database, name, [])
            p.start()
            self.addCleanup(p.stop)

    def test_stopped_time_is_not_integrated_after_resume(self):
        s = self.spooler
        s.update_duty_cycle(40)
        s.hold_stopped()
        self.assertEqual(s.duty_cycle, 0)
        self.assertTrue(s.restart_pending)
        s.dc_motor_close_loop_control(100.0)       # first sample after a 100 s stop only re-references
        self.assertEqual(Database.spooler_readings, [])
        self.assertEqual(s.previous_time, 100.0)
        self.assertEqual(s.integral_motor, 0.0)
        s.dc_motor_close_loop_control(100.2)
        self.assertAlmostEqual(s.integral_motor, 30.0 * 0.2)
        self.assertEqual(len(Database.spooler_readings), 1)
        self.gui.show_message.assert_not_called()


class DiameterResumeTests(unittest.TestCase):
    def test_resume_keeps_trim_and_setpoint_and_limits_the_first_step(self):
        settings, live = ModelSettings(), LiveSignals()
        controller = DiameterController(settings, live)
        controller.reset(10.0, now=0.0)
        controller.trim = 1.3
        controller.resume(500.0)
        self.assertEqual(controller.trim, 1.3)
        self.assertEqual(controller.setpoint, 10.0)
        self.assertEqual(controller.last_move, 500.0)
        state = LiveState(v1=0.1, d1=10.89)
        setpoint = controller.update(500.1, 0.4, state)
        self.assertLessEqual(setpoint - 10.0, settings.max_rate_rpm_s * 0.1 + 1e-9)

    def test_latest_detection_timestamp(self):
        live = LiveSignals()
        self.assertIsNone(live.latest('d2'))
        live.add('d2', 1.0, 0.4)
        live.add('d2', 2.0, None)
        live.add('d2', 3.0, float('nan'))
        self.assertEqual(live.latest('d2'), 1.0)
        live.add('d2', 4.0, 0.41)
        self.assertEqual(live.latest('d2'), 4.0)


if __name__ == '__main__':
    unittest.main()

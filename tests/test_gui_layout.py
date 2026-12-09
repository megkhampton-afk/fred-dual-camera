"""Dashboard smoke tests: layout, live readout, auto-control toggle and wheel protection (offscreen, no GPIO)."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import numpy as np
from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QDialog, QDoubleSpinBox, QSlider
from database import Database
import main
from fiber_camera import CameraReader, FiberCamera
from camera_config import load_cameras
from live_model import LiveSignals, SETTINGS, estimate
from run_control import HEATING, IDLE, PAUSED, RUNNING, STOPPED

APP = QApplication.instance() or QApplication([])


def wheel(widget, steps=3):
    center = QPointF(widget.rect().center())
    event = QWheelEvent(center, QPointF(widget.mapToGlobal(widget.rect().center())), QPoint(0, 0),
                        QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    APP.processEvents()


class GuiFixture(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root_patch = patch.object(Database, 'root', Path(self.directory.name))
        self.root_patch.start()
        (Database.root / 'calibration.yaml').write_text('diameter_coefficient: 0.0045\n'
                                                        'extruder_exit_diameter_coefficient: 0.0908\n')
        Database.camera_samples = []
        with patch('user_interface.QApplication', return_value=APP), patch.object(CameraReader, 'start'):
            from user_interface import UserInterface
            self.ui = UserInterface()

    def tearDown(self):
        self.ui.window.close()
        for camera in self.ui.cameras:
            camera.stop()
        self.root_patch.stop()
        self.directory.cleanup()


class GuiTests(GuiFixture):
    def test_run_and_advanced_tabs(self):
        tabs = self.ui.main_tabs
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], ['Run', 'Advanced'])
        run, advanced = tabs.widget(0), tabs.widget(1)
        for widget in (self.ui.target_diameter, self.ui.motor_setpoint, self.ui.extrusion_motor_speed,
                       self.ui.target_temperature, self.ui.auto_control_toggle, self.ui.csv_filename):
            self.assertTrue(run.isAncestorOf(widget))
        for widget in (self.ui.camera_tabs, self.ui.motor_kp, self.ui.temperature_kp, self.ui.fan_duty_cycle,
                       *self.ui.model_setting_inputs.values()):
            self.assertTrue(advanced.isAncestorOf(widget))
        self.assertEqual(set(self.ui.model_setting_inputs), {s[0] for s in SETTINGS})
        self.assertFalse(any('Track upper' in box.text() for box in self.ui.content.findChildren(QCheckBox)))
        self.assertTrue(self.ui.extruder_camera.track_end)
        self.assertEqual(self.ui.readout_timer.interval(), 500)

    def test_readout_updates_from_live_feed(self):
        live, now = self.ui.live, 100.0
        self.assertEqual(self.ui.readout['d2'].text(), '\u2014')
        for i in range(60):
            t = now - 12 + i * 0.2
            live.add('end_y', t, 10 + 0.01 * (t - now))
            live.add('d1', t, 10.9)
            live.add('d2', t, 0.45)
            live.add('spool_rpm', t, 30.0)
        state = self.ui.update_readout(now)
        expected = estimate(live, now, 0.0, self.ui.model_settings)
        self.assertAlmostEqual(state.d2_predicted, expected.d2_predicted)
        self.assertEqual(self.ui.readout['d2'].text(), '0.450 mm')
        self.assertEqual(self.ui.readout['d2_predicted'].text(), f'{expected.d2_predicted:.3f} mm')
        self.assertEqual(self.ui.readout['d2_error'].text(), f'{expected.d2_error * 100:+.1f} %')
        self.assertEqual(self.ui.readout['v1'].text(), '0.010 mm/s')
        self.assertEqual(self.ui.readout['v1_detail'].text(), 'top-edge tracking')
        self.assertEqual(self.ui.readout['d1'].text(), '10.90 mm')
        self.assertIn('30.0 RPM', self.ui.readout['spool_rpm'].text())
        self.assertIn(f'{expected.v2_spool:.2f}', self.ui.readout['v2'].text())
        self.assertIn('off', self.ui.readout['status'].text())

    def test_extruder_rpm_used_only_while_extruder_runs(self):
        self.ui.extrusion_motor_speed.setValue(6.0)
        self.assertIsNone(self.ui.live_state(10.0).v1)
        self.ui.device_started = True
        state = self.ui.live_state(10.0)
        self.assertAlmostEqual(state.v1, 6.0 * self.ui.model_settings.feed_mm_per_rev / 60)
        self.assertEqual(state.v1_source, 'extruder RPM \u00d7 feed')

    def test_cameras_feed_live_signals(self):
        self.ui.extruder_camera.end_scale = 0.1
        for i in range(5):
            bottom = np.full((480, 640, 3), 235, np.uint8)
            bottom[:, 270:370] = 25
            top = np.zeros((480, 640, 3), np.uint8)
            top[100 + i:, 260:380] = 230
            for camera, image in zip(self.ui.cameras, (bottom, top)):
                camera.reader.latest = (i * 0.2, 0, image)
                camera.camera_loop()
        self.assertFalse(self.ui.camera_feedback_enabled)
        self.assertEqual(Database.camera_samples, [])
        self.assertAlmostEqual(self.ui.live.median('d2', 0, 1), 0.45, delta=0.02)
        self.assertAlmostEqual(self.ui.live.median('d1', 0, 1), 10.9, delta=0.3)
        self.assertEqual(len(self.ui.live.samples('end_y', 0, 1)), 3)

    def test_auto_toggle_sets_flag_and_resets_controller(self):
        controller = self.ui.diameter_control
        controller.trim = 1.7
        self.ui.auto_control_toggle.setChecked(True)
        self.assertTrue(self.ui.diameter_control_enabled)
        self.assertEqual(controller.trim, 1.0)
        self.assertEqual(controller.setpoint, 30.0)
        self.assertFalse(self.ui.motor_setpoint.isEnabled())
        self.assertIn('Auto', self.ui.mode_pill.text())
        controller.setpoint = 41.5
        self.ui.auto_control_toggle.setChecked(False)
        self.assertFalse(self.ui.diameter_control_enabled)
        self.assertTrue(self.ui.motor_setpoint.isEnabled())
        self.assertEqual(self.ui.motor_setpoint.value(), 41.5)

    def test_model_settings_apply_save_and_reload(self):
        self.ui.model_setting_inputs['camera_distance_mm'].setValue(80)
        self.assertEqual(self.ui.model_settings.camera_distance_mm, 80)
        self.assertIs(self.ui.diameter_control.settings, self.ui.model_settings)
        self.ui.save_model_settings()
        self.assertEqual(Database.get_calibration_data('bottom_camera_distance_mm'), 80)
        self.ui.model_setting_inputs['camera_distance_mm'].setValue(20)
        self.ui.load_model_settings()
        self.assertEqual(self.ui.model_settings.camera_distance_mm, 80)
        self.assertEqual(self.ui.model_setting_inputs['camera_distance_mm'].value(), 80)

    def test_mouse_wheel_never_changes_values(self):
        self.ui.window.resize(1400, 900)
        self.ui.window.show()
        self.ui.main_tabs.setCurrentIndex(1)
        APP.processEvents()
        spin = self.ui.model_setting_inputs['trim_gain']
        slider = self.ui.fan_duty_cycle
        widgets = [spin, self.ui.motor_kp, slider, self.ui.camera_tabs.widget(1).findChildren(QSlider)[0],
                   self.ui.camera_tabs.widget(1).findChildren(QDoubleSpinBox)[0]]
        for widget in widgets:
            self.assertEqual(widget.focusPolicy(), Qt.StrongFocus)
            before = widget.value()
            wheel(widget, -3)
            self.assertEqual(widget.value(), before)
            widget.setFocus()
            APP.processEvents()
            wheel(widget, 3)
            self.assertEqual(widget.value(), before)
        later = QDoubleSpinBox(self.ui.content)
        later.ensurePolished()
        self.assertEqual(later.focusPolicy(), Qt.StrongFocus)
        later.setValue(5)
        wheel(later)
        self.assertEqual(later.value(), 5)
        spin.setFocus()
        spin.selectAll()
        QTest.keyClicks(spin, '0.25')
        QTest.keyClick(spin, Qt.Key_Return)
        self.assertEqual(spin.value(), 0.25)
        self.assertEqual(self.ui.model_settings.trim_gain, 0.25)
        QTest.keyClick(spin, Qt.Key_Up)
        self.assertAlmostEqual(spin.value(), 0.26)

    def test_wheel_over_value_widget_scrolls_the_page(self):
        self.ui.window.resize(1400, 900)
        self.ui.window.show()
        self.ui.main_tabs.setCurrentIndex(1)
        APP.processEvents()
        bar = self.ui.advanced_tab.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(0)
        wheel(self.ui.camera_tabs.widget(0).findChildren(QDoubleSpinBox)[0], -3)
        self.assertGreater(bar.value(), 0)


class RunWorkflowTests(GuiFixture):
    """One-button run: buttons, phases, flags for the hardware thread, and the stop popup."""
    def setUp(self):
        super().setUp()
        from user_interface import RunStoppedDialog
        self.dialog_class = RunStoppedDialog
        self.ui.hardware_ready = True
        self.shown = []

    def set_temperature(self, value):
        self.ui.measured_temperature = (Database.elapsed(), value)

    def patch_dialog(self, result, name=None):
        def exec_(dialog):
            self.shown.append(dialog.message.text())
            if name is not None:
                dialog.name.setText(name)
            return result
        return patch.object(self.dialog_class, 'exec_', exec_)

    def start_running(self):
        self.set_temperature(self.ui.target_temperature.value())
        self.ui.run_button.click()
        self.assertEqual(self.ui.run_control.state, RUNNING)

    def visible(self, widget):
        return not widget.isHidden()

    def test_run_card_is_on_top_of_the_run_tab(self):
        run_tab, advanced = self.ui.main_tabs.widget(0), self.ui.main_tabs.widget(1)
        for widget in (self.ui.run_button, self.ui.pause_button, self.ui.stop_run_button, self.ui.run_phase):
            self.assertTrue(run_tab.isAncestorOf(widget))
        for widget in (self.ui.spool_button, self.ui.heater_button, self.ui.recording_button):
            self.assertTrue(advanced.isAncestorOf(widget))
        layout = self.ui.run_tab.widget().layout()
        self.assertTrue(layout.itemAt(0).widget().isAncestorOf(self.ui.run_button))
        self.assertEqual(self.ui.run_control.state, IDLE)
        self.assertEqual(self.ui.run_button.text(), 'Start run')
        self.assertEqual(self.ui.run_button.property('variant'), 'primary')
        self.assertTrue(self.visible(self.ui.run_button))
        self.assertFalse(self.visible(self.ui.pause_button))
        self.assertFalse(self.visible(self.ui.stop_run_button))
        self.assertEqual(self.ui.run_phase.text(), 'Ready')
        self.assertEqual(self.ui.run_pill.text(), 'Run idle')

    def test_start_heats_then_runs_within_20_c(self):
        self.set_temperature(30.0)
        self.ui.run_button.click()
        ui = self.ui
        self.assertEqual(ui.run_control.state, HEATING)
        self.assertEqual(ui.run_phase.text(), 'Heating (30 °C / 95 °C)')
        self.assertEqual(ui.run_pill.text(), 'Heating 30/95 °C')
        self.assertTrue(ui.heater_enabled and ui.camera_feedback_enabled)
        self.assertFalse(ui.extruder_enabled or ui.dc_motor_close_loop_enabled or ui.device_started)
        self.assertEqual(ui.recording_pill.text(), 'Recording')
        self.assertFalse(self.visible(ui.run_button))
        self.assertTrue(self.visible(ui.pause_button) and self.visible(ui.stop_run_button))
        self.assertEqual(ui.pause_button.text(), 'Pause run')
        for widget in (ui.spool_button, ui.heater_button, ui.recording_button, ui.heater_open_loop_button,
                       ui.dc_motor_open_loop_button):
            self.assertFalse(widget.isEnabled())
        self.set_temperature(74.0)
        ui.update_run()
        self.assertEqual(ui.run_control.state, HEATING)
        self.set_temperature(75.0)
        ui.update_run()
        self.assertEqual(ui.run_control.state, RUNNING)
        self.assertEqual(ui.run_phase.text(), 'Running')
        self.assertEqual(ui.run_pill.text(), 'Running')
        self.assertTrue(ui.extruder_enabled and ui.dc_motor_close_loop_enabled and ui.heater_enabled)
        self.assertEqual(ui.spool_button.text(), 'Stop spool')

    def test_stale_temperature_does_not_open_the_gate(self):
        self.ui.measured_temperature = (Database.elapsed() - 10, 95.0)
        self.ui.run_button.click()
        self.assertEqual(self.ui.run_control.state, HEATING)

    def test_auto_mode_is_kept_and_controller_resumed(self):
        self.ui.auto_control_toggle.setChecked(True)
        self.ui.diameter_control.trim = 1.2
        self.start_running()
        self.assertTrue(self.ui.diameter_control_enabled)
        self.assertEqual(self.ui.diameter_control.trim, 1.2)
        self.assertAlmostEqual(self.ui.diameter_control.last_time, Database.elapsed(), delta=1.0)

    def test_pause_and_resume(self):
        self.start_running()
        ui = self.ui
        ui.pause_button.click()
        self.assertEqual(ui.run_control.state, PAUSED)
        self.assertEqual(ui.pause_button.text(), 'Resume run')
        self.assertEqual(ui.pause_button.property('variant'), 'primary')
        self.assertEqual(ui.run_pill.text(), 'Paused')
        self.assertTrue(ui.heater_enabled)
        self.assertFalse(ui.extruder_enabled or ui.dc_motor_close_loop_enabled or ui.camera_feedback_enabled)
        fan, spooler, extruder = MagicMock(), MagicMock(), MagicMock()
        main.control_step(ui, fan, spooler, extruder, 1.0)
        extruder.temperature_control_loop.assert_called_once()
        extruder.stepper_control_loop.assert_not_called()
        spooler.hold_stopped.assert_called_once()
        self.set_temperature(40.0)
        ui.pause_button.click()
        self.assertEqual(ui.run_control.state, HEATING)
        self.assertTrue(ui.camera_feedback_enabled)
        self.assertFalse(ui.extruder_enabled)
        self.assertEqual(ui.pause_button.text(), 'Pause run')
        self.set_temperature(95.0)
        ui.update_run()
        self.assertEqual(ui.run_control.state, RUNNING)
        self.assertTrue(ui.extruder_enabled and ui.dc_motor_close_loop_enabled)

    def test_manual_stop_turns_heater_off_and_saves(self):
        self.start_running()
        with self.patch_dialog(QDialog.Accepted, 'trial_7'), \
                patch.object(self.ui, 'set_download_csv') as export:
            self.ui.stop_run_button.click()
        self.assertEqual(self.shown, ['Run stopped'])
        export.assert_called_once_with()
        self.assertEqual(self.ui.csv_filename.text(), 'trial_7')
        ui = self.ui
        self.assertEqual(ui.run_control.state, STOPPED)
        self.assertFalse(ui.heater_enabled or ui.device_started or ui.heater_open_loop_enabled)
        self.assertFalse(ui.extruder_enabled or ui.dc_motor_close_loop_enabled or ui.camera_feedback_enabled)
        self.assertTrue(self.visible(ui.run_button))
        self.assertFalse(self.visible(ui.stop_run_button))
        self.assertEqual(ui.run_phase.text(), 'Run stopped')
        self.assertTrue(ui.spool_button.isEnabled())
        extruder = MagicMock()
        main.control_step(ui, MagicMock(), MagicMock(), extruder, 1.0)
        extruder.heater_off.assert_called_once()
        extruder.temperature_control_loop.assert_not_called()

    def test_save_writes_csv_through_export(self):
        self.start_running()
        desktop = Path(self.directory.name) / 'Desktop'
        with self.patch_dialog(QDialog.Accepted, 'trial_csv'), \
                patch('user_interface.QStandardPaths.writableLocation', return_value=str(desktop)), \
                patch('user_interface.QMessageBox.information') as information:
            self.ui.stop_run_button.click()
        self.assertTrue((desktop / 'trial_csv.csv').exists())
        self.assertTrue((desktop / 'trial_csv_cameras.csv').exists())
        self.assertEqual(information.call_args.args[1], 'Export complete')

    def test_lost_detection_stops_and_offers_save(self):
        self.start_running()
        ui, clock = self.ui, [Database.elapsed()]
        ui.run_control.clock = lambda: clock[0]
        for i in range(8):
            clock[0] += 0.5
            ui.live.add('d1', clock[0], 10.9)
            ui.live.add('d2', clock[0], 0.4)
            ui.update_run()
        self.assertTrue(ui.run_control.armed)
        last_d2 = clock[0]
        with self.patch_dialog(QDialog.Rejected), patch.object(ui, 'set_download_csv') as export:
            for _ in range(19):         # up to 4.75 s without a bottom-camera diameter
                clock[0] += 0.25
                ui.live.add('d1', clock[0], 10.9)
                ui.update_run()
            self.assertEqual(ui.run_control.state, RUNNING)
            clock[0] = last_d2 + 5.0
            ui.update_run()
        self.assertEqual(self.shown, ['Run stopped: Bottom camera lost the fiber for 5 s'])
        export.assert_not_called()
        self.assertEqual(ui.run_control.state, STOPPED)
        self.assertFalse(ui.heater_enabled or ui.extruder_enabled or ui.dc_motor_close_loop_enabled)
        self.assertIn('Bottom camera lost the fiber', ui.run_detail.text())

    def test_start_requires_hardware(self):
        self.ui.hardware_ready = False
        with patch('user_interface.QMessageBox.information') as information:
            self.ui.run_button.click()
        information.assert_called_once()
        self.assertEqual(self.ui.run_control.state, IDLE)
        self.assertFalse(self.ui.heater_enabled)

    def test_manual_heater_button_toggles(self):
        self.ui.heater_button.click()
        self.assertTrue(self.ui.device_started)
        self.assertEqual(self.ui.heater_button.text(), 'Stop heater + extruder')
        self.ui.heater_button.click()
        self.assertFalse(self.ui.device_started)
        self.assertEqual(self.ui.heater_button.text(), 'Start heater + extruder')

    def test_wheel_guard_covers_run_tab(self):
        self.ui.window.resize(1400, 900)
        self.ui.window.show()
        self.ui.main_tabs.setCurrentIndex(0)
        APP.processEvents()
        for widget in (self.ui.target_temperature, self.ui.extrusion_motor_speed, self.ui.target_diameter,
                       self.ui.motor_setpoint):
            self.assertEqual(widget.focusPolicy(), Qt.StrongFocus)
            before = widget.value()
            widget.setFocus()
            APP.processEvents()
            wheel(widget, 3)
            wheel(widget, -3)
            self.assertEqual(widget.value(), before)


class CameraLiveFeedTests(unittest.TestCase):
    def test_simple_gui_without_live_signals_still_works(self):
        directory = tempfile.TemporaryDirectory()
        with patch.object(Database, 'root', Path(directory.name)):
            (Database.root / 'calibration.yaml').write_text('diameter_coefficient: 0.0045\n')
            target = QDoubleSpinBox()
            with_live = SimpleNamespace(camera_feedback_enabled=False, diameter_plot=None, live=LiveSignals())
            without = SimpleNamespace(camera_feedback_enabled=False, diameter_plot=None)
            image = np.full((480, 640, 3), 235, np.uint8)
            image[:, 270:370] = 25
            for gui in (with_live, without):
                camera = FiberCamera(target, gui, load_cameras()[0], start_reader=False)
                camera.reader.latest = (1.0, 0, image)
                camera.camera_loop()
        directory.cleanup()
        self.assertAlmostEqual(with_live.live.median('d2', 0, 2), 0.45, delta=0.02)


if __name__ == '__main__':
    unittest.main()

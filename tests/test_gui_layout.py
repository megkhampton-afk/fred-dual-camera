"""Dashboard smoke tests: layout, live readout, auto-control toggle and wheel protection (offscreen, no GPIO)."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QSlider
from database import Database
from fiber_camera import CameraReader, FiberCamera
from camera_config import load_cameras
from live_model import LiveSignals, SETTINGS, estimate

APP = QApplication.instance() or QApplication([])


def wheel(widget, steps=3):
    center = QPointF(widget.rect().center())
    event = QWheelEvent(center, QPointF(widget.mapToGlobal(widget.rect().center())), QPoint(0, 0),
                        QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    APP.processEvents()


class GuiTests(unittest.TestCase):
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

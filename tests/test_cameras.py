"""Regression tests with synthetic images and camera I/O doubles; no GPIO required."""
import csv
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PyQt5.QtWidgets import QApplication, QDoubleSpinBox
from database import Database
from fiber_camera import FiberCamera, CameraReader
from camera_config import load_cameras

APP = QApplication.instance() or QApplication([])


def frame(width=100):
    image = np.full((480, 640, 3), 255, dtype=np.uint8)
    image[:, 250:250 + width] = 0
    return image


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root_patch = patch.object(Database, 'root', Path(self.directory.name))
        self.root_patch.start()
        (Database.root / 'calibration.yaml').write_text('diameter_coefficient: 0.01\n')
        Database.camera_samples = []
        Database.diameter_readings = []
        Database.diameter_delta_time = []
        Database.diameter_setpoint = []
        Database.camera_timestamps = []
        self.gui = SimpleNamespace(camera_feedback_enabled=True, diameter_plot=None)
        self.target = QDoubleSpinBox()
        self.target.setValue(0.35)
        self.cameras = [FiberCamera(self.target, self.gui, c, start_reader=False) for c in load_cameras()]

    def tearDown(self):
        for camera in self.cameras:
            camera.stop()
        self.root_patch.stop()
        self.directory.cleanup()

    def deliver(self, camera, image, timestamp=1):
        camera.reader.latest = (timestamp, 1700000000 + timestamp, image)
        camera.camera_loop()

    def test_same_pipeline_separate_calibration_and_export(self):
        downstream, extruder = self.cameras
        extruder.diameter_coefficient = 0.02
        for camera in self.cameras:
            self.deliver(camera, frame())
        first, second = Database.camera_samples
        self.assertAlmostEqual(first['width_px'], 100, delta=2)
        self.assertAlmostEqual(second['diameter_mm'], first['diameter_mm'] * 2)
        self.assertEqual(len(Database.diameter_readings), 1)
        self.assertEqual(first['timestamp_s'], second['timestamp_s'])
        path = Path(self.directory.name) / 'trial'
        Database.generate_csv(str(path))
        with open(str(path) + '_cameras.csv', newline='') as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([r['camera_id'] for r in rows], ['downstream', 'extruder_exit'])
        self.assertEqual(rows[1]['target_diameter_mm'], '')
        self.assertTrue(rows[0]['run_id'])
        self.assertTrue(Path(str(path) + '.csv').exists())

    def test_uncalibrated_and_missing_edges_are_not_zero_diameters(self):
        self.deliver(self.cameras[1], frame())
        self.deliver(self.cameras[0], np.full((480, 640, 3), 255, dtype=np.uint8))
        self.deliver(self.cameras[1], None, 2)
        self.assertEqual([r['status'] for r in Database.camera_samples],
                         ['uncalibrated', 'no_edges', 'camera_unavailable'])
        self.assertTrue(all(r['diameter_mm'] is None for r in Database.camera_samples))
        self.assertEqual(Database.diameter_readings, [])

    def test_live_cut_end_is_exported_only_for_extruder_camera(self):
        camera = self.cameras[1]
        camera.track_end = True
        camera.end_scale = .1
        for i in range(8):
            image = np.zeros((480,640,3),dtype=np.uint8)
            image[100+i:,280:360] = 255
            self.deliver(camera,image,i*.2)
        row = Database.camera_samples[-1]
        # Default binary threshold (100) after blur restores the true edge row.
        self.assertEqual(row['end_y_px'],107)
        self.assertAlmostEqual(row['end_velocity_mm_s'],.5,places=5)
        path = Path(self.directory.name) / 'tracking.csv'
        Database.export_camera_csv(path)
        with path.open() as file:
            exported = list(csv.DictReader(file))
        self.assertEqual(float(exported[-1]['end_y_px']),107)
        self.deliver(self.cameras[0],frame(),2)
        self.assertIsNone(Database.camera_samples[-1]['end_y_px'])

    def test_cut_end_search_uses_filtered_frame(self):
        camera = self.cameras[1]
        camera.track_end = True
        image = np.zeros((480,640,3),dtype=np.uint8)
        image[150:,280:360] = 255
        image[50:53,300:303] = 255  # small glare speck above the real end
        for i in range(3):
            self.deliver(camera,image,i*.2)
        # Erode/dilate removes the speck; blur then binary threshold keeps the true end row.
        self.assertEqual(Database.camera_samples[-1]['end_y_px'],150)
        camera.erode_enabled = camera.dilate_enabled = camera.gaussian_enabled = False
        camera.end_tracker.reset()
        for i in range(3):
            self.deliver(camera,image,1+i*.2)
        self.assertEqual(Database.camera_samples[-1]['end_y_px'],50)

    def test_cut_end_detector_and_preview_use_processed_image(self):
        camera = self.cameras[1]
        image = np.zeros((480,640,3),dtype=np.uint8)
        image[60:,280:360] = 140  # dim stick: below the 200 end threshold
        image[200:,280:360] = 255
        camera.erode_enabled = camera.dilate_enabled = camera.gaussian_enabled = False
        camera.binary_enabled = True
        seen = []
        measure = camera.end_tracker.measure
        def spy(filtered, *args):
            seen.append(filtered.copy())
            return measure(filtered, *args)
        shown = []
        with patch.object(camera.end_tracker, 'measure', side_effect=spy), \
             patch.object(FiberCamera, 'show_image', side_effect=lambda label, f, fmt: shown.append((label, f.copy()))):
            for i in range(3):
                self.deliver(camera,image,i*.2)
            # Binary threshold (100) lifts the dim stick to 255, so its real top is found.
            self.assertEqual(Database.camera_samples[-1]['end_y_px'],60)
            self.assertTrue(set(np.unique(seen[-1])) <= {0, 255})
            processed = [f for label, f in shown if label is camera.processed_image][-1]
            preview = [f for label, f in shown if label is camera.end_image][-1]
            np.testing.assert_array_equal(seen[-1][120:360], processed)
            np.testing.assert_array_equal(preview[300, 320], [255, 255, 255])
            self.assertEqual(preview[60, 300].tolist(), [255, 0, 0])  # red detection line
            camera.binary_enabled = False
            camera.erode_enabled = True
            camera.end_tracker.reset()
            for i in range(3):
                self.deliver(camera,image,1+i*.2)
            # Without binary the dim stick stays below 200; erosion pulls the bright top down 4 rows.
            self.assertIn(140, np.unique(seen[-1]))
            self.assertEqual(Database.camera_samples[-1]['end_y_px'],204)

    def test_vertical_scale_from_horizontal_is_persisted(self):
        camera = self.cameras[1]
        seen = []
        camera.on_end_scale_changed = seen.append
        camera.use_horizontal_scale()
        self.assertEqual(camera.end_scale, 0.0)
        camera.diameter_coefficient = 0.0207
        camera.use_horizontal_scale()
        self.assertEqual(camera.end_scale, 0.0207)
        self.assertEqual(seen, [0.0207])
        self.assertIn('1.0000', camera.end_status.text())
        reloaded = FiberCamera(self.target, self.gui, camera.config, start_reader=False)
        self.assertEqual(reloaded.end_scale, 0.0207)
        self.assertEqual(FiberCamera(self.target, self.gui, self.cameras[0].config, start_reader=False).end_scale, 0.0)

    def test_vertical_calibration_with_horizontal_wire(self):
        camera = self.cameras[1]
        camera.diameter_coefficient = 0.02
        image = np.full((480, 640, 3), 255, dtype=np.uint8)
        image[200:250, :] = 0
        camera.calibrate_vertical(1.0)
        for i in range(50):
            self.deliver(camera, image, i * .1)
        self.assertIsNone(camera.vertical_calibration)
        self.assertAlmostEqual(camera.end_scale, 1.0 / 50, places=4)
        self.assertEqual(Database.camera_samples, [])
        self.assertAlmostEqual(Database.get_calibration_data('extruder_exit_vertical_mm_per_pixel'), 0.02, places=4)
        camera.calibrate_vertical(1.0)
        for i in range(50):
            self.deliver(camera, np.full((480, 640, 3), 255, dtype=np.uint8), 10 + i * .1)
        self.assertAlmostEqual(camera.end_scale, 0.02, places=4)
        self.assertIn('failed', camera.end_status.text())

    def test_failure_of_second_camera_does_not_stop_first(self):
        self.deliver(self.cameras[1], None)
        self.deliver(self.cameras[0], frame())
        self.assertEqual(Database.camera_samples[-1]['status'], 'ok')

    def test_calibration_independent_persisted_and_no_bad_overwrite(self):
        camera = self.cameras[1]
        camera.calibrate(0.94)
        for _ in range(50):
            camera.collect_calibration(100)
        self.assertAlmostEqual(camera.diameter_coefficient, 0.0094)
        self.assertAlmostEqual(Database.get_calibration_data(camera.config['calibration_key']), 0.0094)
        self.assertEqual(Database.get_calibration_data('diameter_coefficient'), 0.01)
        camera.calibrate()
        for _ in range(50):
            camera.collect_calibration(None)
        self.assertAlmostEqual(camera.diameter_coefficient, 0.0094)
        self.assertIn('failed', camera.status_label.text())

    def test_recording_gate_and_single_consumption(self):
        self.gui.camera_feedback_enabled = False
        self.deliver(self.cameras[0], frame())
        self.assertEqual(Database.camera_samples, [])
        self.gui.camera_feedback_enabled = True
        self.deliver(self.cameras[0], frame(), 4)
        self.cameras[0].camera_loop()
        self.assertEqual(len(Database.camera_samples), 1)
        self.assertIsNone(Database.camera_samples[0]['dt_s'])

    def test_threshold_controls_reach_opencv(self):
        camera = self.cameras[1]
        camera.canny_lower, camera.canny_upper, camera.hough_threshold = 15, 300, 55
        with patch('fiber_camera.cv2.Canny', wraps=__import__('cv2').Canny) as canny, \
             patch('fiber_camera.cv2.HoughLinesP', return_value=None) as hough:
            camera.process_frame(frame())
        self.assertEqual(canny.call_args.args[1:3], (15, 300))
        self.assertEqual(hough.call_args.args[3], 55)

    def test_bottom_camera_keeps_original_thresholds(self):
        camera = self.cameras[0]
        camera.canny_lower, camera.canny_upper, camera.hough_threshold = 15, 300, 55
        with patch('fiber_camera.cv2.Canny', wraps=__import__('cv2').Canny) as canny, \
             patch('fiber_camera.cv2.HoughLinesP', return_value=None) as hough:
            camera.process_frame(frame())
        self.assertEqual(canny.call_args.args[1:3], (100, 250))
        self.assertEqual(hough.call_args.args[3], 30)

    def test_capture_owned_and_released_by_reader_thread(self):
        owners = []
        released = threading.Event()
        class Capture:
            def __init__(self, source):
                owners.append(threading.get_ident())
            def set(self, *args):
                pass
            def read(self):
                owners.append(threading.get_ident())
                return True, frame()
            def release(self):
                owners.append(threading.get_ident())
                released.set()
        with patch('fiber_camera.cv2.VideoCapture', Capture):
            reader = CameraReader(0)
            reader.start()
            deadline = time.monotonic() + 3
            while reader.latest is None and time.monotonic() < deadline:
                time.sleep(0.01)
            reader.stop()
        self.assertTrue(released.is_set())
        self.assertEqual(len(set(owners)), 1)
        self.assertNotEqual(owners[0], threading.get_ident())
        self.assertFalse(reader.is_alive())


class DashboardTests(unittest.TestCase):
    def test_both_panels_and_station_specific_controls(self):
        from user_interface import UserInterface
        from PyQt5.QtWidgets import QCheckBox
        with patch('user_interface.QApplication', return_value=APP), patch.object(CameraReader, 'start'):
            ui = UserInterface()
        self.assertEqual(ui.camera_tabs.count(), 2)
        self.assertIsNotNone(ui.extruder_camera.plot)
        checkbox = ui.camera_tabs.widget(1).findChildren(QCheckBox)[0]
        checkbox.setChecked(False)
        self.assertFalse(ui.extruder_camera.erode_enabled)
        self.assertTrue(ui.fiber_camera.erode_enabled)
        ui.window.close()


if __name__ == '__main__':
    unittest.main()

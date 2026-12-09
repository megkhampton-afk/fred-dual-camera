from end_tracker import EndTracker
from pixel_aspect import wire_thickness_px
"""Two independent camera readers; all image processing and Qt updates use the GUI thread."""
import math
import threading
import time
import cv2
import numpy as np
from PyQt5.QtWidgets import QWidget, QLabel
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtCore import Qt
from database import Database


class CameraReader(threading.Thread):
    """Own the capture in one thread; keep only the latest frame (no growing queue)."""
    def __init__(self, source):
        super().__init__(daemon=True, name=f'camera-{source}')
        self.source = source
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.latest = None

    def run(self):
        capture = None
        try:
            while not self.stopping.is_set():
                try:
                    if capture is None:
                        capture = cv2.VideoCapture(self.source)
                    success, frame = capture.read()
                except cv2.error:
                    success, frame = False, None
                packet = (Database.elapsed(), time.time(), frame if success else None)
                with self.lock:
                    self.latest = packet
                if not success:
                    if capture is not None:
                        capture.release()
                    capture = None
                    self.stopping.wait(1.0)
                else:
                    self.stopping.wait(0.05)
        finally:
            if capture is not None:
                capture.release()

    def take(self):
        with self.lock:
            packet, self.latest = self.latest, None
        return packet

    def stop(self):
        self.stopping.set()
        if self.is_alive():
            self.join(timeout=1.0)


class FiberCamera(QWidget):
    """Identical measurement pipeline for each station; coefficients never shared."""
    def __init__(self, target_diameter, gui, config, start_reader=True):
        super().__init__()
        self.target_diameter = target_diameter
        self.gui = gui
        self.config = config
        self.camera_id = config['id']
        self.raw_image = QLabel('Waiting for camera')
        self.canny_image = QLabel()
        self.processed_image = QLabel('Waiting for camera')
        self.status_label = QLabel('Waiting for camera' if config.get('enabled', True) else 'Disabled')
        self.status_label.setWordWrap(True)
        self.diameter_coefficient = Database.get_calibration_data(config['calibration_key'])
        self.previous_time = None
        self.last_received = time.monotonic()
        self.erode_enabled = self.dilate_enabled = True
        self.gaussian_enabled = self.binary_enabled = True
        self.use_binary_for_edges = True
        self.canny_lower, self.canny_upper, self.hough_threshold = 100, 250, 30
        self.calibration = None
        self.plot = None
        self.end_tracker = EndTracker()
        # The cut end is always tracked; it feeds the live stick-speed estimate.
        self.track_end = True
        self.last_full_frame = None
        self.end_left, self.end_right = 45.0, 55.0
        self.end_threshold = 200
        self.end_max_speed = 20.0
        self.end_dark = True
        self.vertical_key = f'{self.camera_id}_vertical_mm_per_pixel'
        stored = Database.get_calibration_data(self.vertical_key)
        self.end_scale = stored if math.isfinite(stored) and stored > 0 else 0.0
        self.vertical_calibration = None
        self.on_end_scale_changed = None
        self.end_notice_until = 0.0
        self.end_image = QLabel('Waiting for camera')
        self.end_status = QLabel('Cut-end tracking: waiting for frames')
        self.reader = CameraReader(config['source'])
        if start_reader and config.get('enabled', True):
            self.reader.start()

    def filter_gray(self, frame):
        """Grayscale plus the enabled erode/dilate/blur; size and pixel coordinates are unchanged."""
        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        kernel = np.ones((5, 5), np.uint8)
        if self.erode_enabled:
            gray = cv2.erode(gray, kernel, iterations=2)
        if self.dilate_enabled:
            gray = cv2.dilate(gray, kernel, iterations=2)
        if self.gaussian_enabled:
            gray = cv2.GaussianBlur(gray, (5, 5), 0)
        return gray

    def apply_binary(self, gray):
        """The enabled binary threshold; this is the image shown as Processed."""
        return cv2.threshold(gray, 100, 255, cv2.THRESH_BINARY)[1] if self.binary_enabled else gray.copy()

    def get_edges(self, frame):
        gray = self.filter_gray(frame)
        binary = self.apply_binary(gray)
        # Restore the original fixed detection settings for the bottom camera.
        lower, upper = (100, 250) if self.camera_id == 'downstream' else (self.canny_lower, self.canny_upper)
        use_binary = True if self.camera_id == 'downstream' else self.use_binary_for_edges
        edges = cv2.Canny(binary if use_binary else gray, lower, upper, apertureSize=3)
        return edges, binary

    def get_fiber_diameter_in_pixels(self, lines):
        """Preserve FrED's horizontal Hough-edge span estimator (vertical fiber)."""
        if lines is None or len(lines) < 2:
            return None
        endpoints = np.asarray(lines).reshape(-1, 4)[:, [0, 2]]
        width = ((endpoints.min(axis=1).max() - endpoints.min()) +
                 (endpoints.max() - endpoints.max(axis=1).min())) / 2.0
        return float(width) if width > 0 and math.isfinite(width) else None

    def get_fiber_diameter(self, lines):
        pixels = self.get_fiber_diameter_in_pixels(lines)
        coefficient = self.diameter_coefficient
        if pixels is None or not math.isfinite(coefficient) or coefficient <= 0:
            return None
        return pixels * coefficient

    def process_frame(self, frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height = rgb.shape[0]
        rgb = np.ascontiguousarray(rgb[height // 4:3 * height // 4, :])
        edges, binary = self.get_edges(rgb)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180,
                                30 if self.camera_id == 'downstream' else self.hough_threshold,
                                minLineLength=30, maxLineGap=100)
        pixels = self.get_fiber_diameter_in_pixels(lines)
        if lines is not None:
            for x0, y0, x1, y1 in lines.reshape(-1, 4):
                cv2.line(rgb, (x0, y0), (x1, y1), (255, 0, 0), 2)
        return pixels, rgb, edges, binary

    @staticmethod
    def show_image(label, frame, image_format):
        if not label.isVisible():
            return
        image = QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0], image_format).copy()
        width, height = label.width(), label.height()
        if width < 40 or height < 30:
            width, height = 380, 150
        label.setPixmap(QPixmap.fromImage(image).scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def camera_loop(self):
        if not self.config.get('enabled', True):
            return
        packet = self.reader.take()
        if self.calibration is not None and time.monotonic() - self.calibration['started'] >= 15:
            self.collect_calibration(None)
        if self.vertical_calibration is not None and time.monotonic() - self.vertical_calibration['started'] >= 15:
            self.collect_vertical_calibration(None)
        if packet is None:
            if time.monotonic() - self.last_received > 2:
                self.status_label.setText('No recent frame - check camera connection')
                self.last_full_frame = None
                self.end_tracker.reset()
                self.end_status.setText('Cut-end tracking: no recent frame')
                self.end_image.setText('No recent frame')
                self.raw_image.setText('No recent frame')
                self.processed_image.setText('No recent frame')
            return
        self.last_received = time.monotonic()
        timestamp, unix_timestamp, frame = packet
        self.last_full_frame = frame
        if self.vertical_calibration is not None:
            # Calibration frames are not experimental observations.
            self.collect_vertical_calibration(frame)
            return
        tracking = None
        if self.camera_id == 'extruder_exit' and self.track_end:
            # Search the full, uncropped frame after the same post-processing as the Processed image.
            filtered = None if frame is None else self.apply_binary(
                self.filter_gray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
            tracking = self.end_tracker.measure(filtered, timestamp, self.end_left, self.end_right,
                                                self.end_threshold, self.end_dark, self.end_scale, self.end_max_speed)
            if time.monotonic() >= self.end_notice_until:
                self.end_status.setText(self.describe_tracking(tracking))
            if filtered is not None:
                preview = cv2.cvtColor(filtered, cv2.COLOR_GRAY2RGB)
                h,w=preview.shape[:2]
                x0,x1=int(w*self.end_left/100),int(w*self.end_right/100)
                cv2.rectangle(preview,(x0,0),(x1,h-1),(0,255,0),1)
                if tracking['end_y_px'] is not None:
                    y=int(tracking['end_y_px'])
                    cv2.line(preview,(x0,y),(x1,y),(255,0,0),2)
                self.show_image(self.end_image, preview, QImage.Format_RGB888)
            else:
                self.end_image.setText('No frame')
        else:
            self.end_tracker.reset()
        pixels, diameter = None, None
        status = 'camera_unavailable'
        if frame is not None:
            try:
                pixels, rgb, edges, binary = self.process_frame(frame)
                self.show_image(self.raw_image, rgb, QImage.Format_RGB888)
                self.show_image(self.canny_image, edges, QImage.Format_Grayscale8)
                self.show_image(self.processed_image, binary, QImage.Format_Grayscale8)
                coefficient = self.diameter_coefficient
                if pixels is None:
                    status = 'no_edges'
                elif not math.isfinite(coefficient) or coefficient <= 0:
                    status = 'uncalibrated'
                else:
                    diameter, status = pixels * coefficient, 'ok'
            except cv2.error:
                status = 'processing_error'
        else:
            self.raw_image.setText('Camera unavailable - retrying')
            self.processed_image.setText('No frame')
        if self.calibration is not None:
            self.collect_calibration(pixels)
            # Calibration frames are not experimental observations.
            return
        text = f'{diameter:.3f} mm' if diameter is not None else status.replace('_', ' ')
        if pixels is not None:
            text += f' | {pixels:.1f} px'
        self.status_label.setText(text)
        # Live signals feed the model and diameter controller whether or not recording is on.
        live = getattr(self.gui, 'live', None)
        if live is not None:
            live.add('d2' if self.camera_id == 'downstream' else 'd1', timestamp, diameter)
            if tracking is not None:
                live.add('end_y', timestamp, tracking.get('end_y_mm'))
        if not self.gui.camera_feedback_enabled:
            self.previous_time = None
            return
        dt = None if self.previous_time is None else timestamp - self.previous_time
        self.previous_time = timestamp
        Database.record_camera(self.config, timestamp, unix_timestamp, dt, pixels,
                               diameter, self.diameter_coefficient, status,
                               self.target_diameter.value(), self.processing_settings(), tracking)
        plot = self.gui.diameter_plot if self.camera_id == 'downstream' else self.plot
        if plot is not None:
            target = self.target_diameter.value() if self.camera_id == 'downstream' else float('nan')
            plot.update_plot(timestamp, diameter if diameter is not None else float('nan'), target)

    def processing_settings(self):
        return {name: getattr(self, name) for name in (
            'erode_enabled', 'dilate_enabled', 'gaussian_enabled', 'binary_enabled',
            'use_binary_for_edges', 'canny_lower', 'canny_upper', 'hough_threshold')}

    def calibrate(self, reference_mm=0.94):
        if not self.config.get('enabled', True):
            self.status_label.setText('Enable this camera in cameras.local.yaml first')
            return
        if not math.isfinite(reference_mm) or reference_mm <= 0:
            raise ValueError('Reference diameter must be positive and finite.')
        self.calibration = {'reference': reference_mm, 'widths': [], 'attempts': 0,
                            'started': time.monotonic()}
        self.status_label.setText('Calibrating: keep the reference wire still')

    def collect_calibration(self, pixels):
        calibration = self.calibration
        calibration['attempts'] += 1
        if pixels is not None and pixels > 0:
            calibration['widths'].append(pixels)
        self.status_label.setText(f"Calibrating: {len(calibration['widths'])}/50 valid frames")
        if calibration['attempts'] < 50 and time.monotonic() - calibration['started'] < 15:
            return
        self.calibration = None
        if len(calibration['widths']) < 10:
            self.status_label.setText('Calibration failed: insufficient edges; previous calibration retained')
            return
        coefficient = calibration['reference'] / float(np.mean(calibration['widths']))
        try:
            Database.update_calibration_data(self.config['calibration_key'], str(coefficient))
        except OSError as error:
            self.status_label.setText(f'Calibration could not be saved: {error}')
            return
        self.diameter_coefficient = coefficient
        self.status_label.setText(f'Calibration saved: {coefficient:.6g} mm/px')

    @staticmethod
    def describe_tracking(tracking):
        parts = [f"End: {tracking['end_tracking_status'].replace('_', ' ')}"]
        y_px, y_mm, speed = tracking['end_y_px'], tracking['end_y_mm'], tracking['end_velocity_mm_s']
        if y_px is not None:
            parts.append(f'y = {y_px:.0f} px' + ('' if y_mm is None else f' ({y_mm:.2f} mm)'))
        if speed is not None:
            parts.append(f'{speed:.4f} mm/s')
        return ' | '.join(parts)

    def show_end_notice(self, text, seconds=8.0):
        """Calibration results stay visible for a while instead of being replaced by the next tracking update."""
        self.end_status.setText(text)
        self.end_notice_until = time.monotonic() + seconds

    def _save_end_scale(self, value, how):
        try:
            Database.update_calibration_data(self.vertical_key, str(value))
        except OSError as error:
            self.show_end_notice(f'Vertical scale could not be saved: {error}')
            return
        self.end_scale = value
        ratio = ''
        if math.isfinite(self.diameter_coefficient) and self.diameter_coefficient > 0:
            ratio = f' (vertical/horizontal = {value / self.diameter_coefficient:.4f})'
        self.show_end_notice(f'Vertical scale {how}: {value:.6g} mm/px{ratio}')
        if self.on_end_scale_changed is not None:
            self.on_end_scale_changed(value)

    def use_horizontal_scale(self):
        """Square-pixel assumption: vertical mm/px equals this camera's horizontal calibration."""
        coefficient = self.diameter_coefficient
        if not math.isfinite(coefficient) or coefficient <= 0:
            self.show_end_notice('Calibrate this camera (horizontal) first')
            return
        self._save_end_scale(coefficient, 'set from horizontal (square pixels assumed)')

    def calibrate_vertical(self, reference_mm=0.94):
        """Measure a known wire laid HORIZONTALLY across the frame at the tracking plane."""
        if not self.config.get('enabled', True):
            self.end_status.setText('Enable this camera in cameras.local.yaml first')
            return
        if not math.isfinite(reference_mm) or reference_mm <= 0:
            raise ValueError('Reference diameter must be positive and finite.')
        self.vertical_calibration = {'reference': reference_mm, 'thickness': [], 'tilt': [],
                                     'attempts': 0, 'started': time.monotonic()}
        self.end_status.setText('Vertical calibration: lay the reference wire horizontally and keep it still')

    def collect_vertical_calibration(self, frame):
        calibration = self.vertical_calibration
        calibration['attempts'] += 1
        if frame is not None:
            try:
                thickness, tilt, _ = wire_thickness_px(frame, 'horizontal')
                calibration['thickness'].append(thickness)
                calibration['tilt'].append(tilt)
            except (ValueError, cv2.error):
                pass
        self.end_status.setText(f"Vertical calibration: {len(calibration['thickness'])}/50 valid frames")
        if calibration['attempts'] < 50 and time.monotonic() - calibration['started'] < 15:
            return
        self.vertical_calibration = None
        if len(calibration['thickness']) < 10:
            self.show_end_notice('Vertical calibration failed: wire not found; previous scale retained')
            return
        tilt = float(np.median(calibration['tilt']))
        if abs(tilt) > 5:
            self.show_end_notice(f'Vertical calibration failed: wire tilted {tilt:.1f} deg; previous scale retained')
            return
        thickness = float(np.median(calibration['thickness']))
        self._save_end_scale(calibration['reference'] / thickness, f'calibrated ({thickness:.1f} px wire)')

    def stop(self):
        self.reader.stop()

    def closeEvent(self, event):
        self.stop()
        event.accept()

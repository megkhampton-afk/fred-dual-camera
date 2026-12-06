from pathlib import Path
import threading
from typing import Tuple
from PyQt5.QtWidgets import QApplication, QWidget, QGridLayout, QLabel, QDoubleSpinBox, QSlider, QPushButton, QMessageBox, QLineEdit, QCheckBox, QVBoxLayout, QHBoxLayout, QTabWidget, QScrollArea
from PyQt5.QtCore import QTimer, Qt, pyqtSignal, QObject, QStandardPaths
from PyQt5.QtGui import QPixmap, QImage, QFont
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from database import Database
from fiber_camera import FiberCamera
from camera_config import load_cameras


class MessageBridge(QObject):
    message = pyqtSignal(str, str)


class UserInterface():
    """"Graphical User Interface Class"""
    def __init__(self) -> None:
        self.app = QApplication([])
        self.app.setFont(QFont('Arial', 9))
        self.window = QScrollArea()
        self.window.setWidgetResizable(True)
        self.content = QWidget()
        self.window.setWidget(self.content)
        self.messages = MessageBridge()
        self.messages.message.connect(lambda title, message: QMessageBox.information(self.window, title, message))
        self.layout = QGridLayout()
        for column, stretch in [(0, 4), (6, 2), (8, 4), (9, 2)]:
            self.layout.setColumnStretch(column, stretch)

        self.motor_plot, self.temperature_plot, self.diameter_plot = self.add_plots()
        self.target_diameter = self.add_diameter_controls()
        self.extrusion_motor_speed = self.add_motor_controls()
        self.target_temperature_label, self.target_temperature, \
            self.temperature_kp, self.temperature_ki, self.temperature_kd = self.add_temperature_controls()
        self.fan_duty_cycle_label, self.fan_duty_cycle = self.add_fan_controls()
        self.heater_open_loop_pwm_label, self.heater_open_loop_pwm = self.add_heater_open_loop_pwm_control()
        self.dc_motor_pwm_label, self.dc_motor_pwm = self.add_dc_motor_controls()
        self.motor_setpoint, self.motor_kp, self.motor_ki, self.motor_kd = self.add_motor_pid_controls()

        self.hardware_ready = False
        self.hardware_status = "Hardware not initialized"
        self.spooler_status = "Spooler: no control samples yet"
        self.device_started = False
        self.start_motor_calibration = False
        self.heater_open_loop_enabled = False
        self.dc_motor_open_loop_enabled = False
        self.camera_feedback_enabled = False
        self.dc_motor_close_loop_enabled = False
        self.break_level1_enabled = False
        self.break_level2_enabled = False
        self.break_level3_enabled = False

        self.cameras = [FiberCamera(self.target_diameter, self, config) for config in load_cameras()]
        self.fiber_camera, self.extruder_camera = self.cameras
        self.camera_tabs = QTabWidget()
        for camera in self.cameras:
            self.camera_tabs.addTab(self.make_camera_panel(camera), camera.config['label'])
        self.layout.addWidget(self.camera_tabs, 1, 8, 22, 1)
        self.camera_summary = QLabel('Both cameras: waiting for frames')
        self.camera_summary.setWordWrap(True)
        self.layout.addWidget(self.camera_summary, 23, 8)
        self.csv_filename = QLineEdit('fred_run')
        self.layout.addWidget(self.csv_filename, 25, 8)
        self.layout.addWidget(QLabel('Export name (hardware + camera CSV files)'), 24, 8)

        self.hardware_label = QLabel()
        self.hardware_label.setWordWrap(True)
        self.layout.addWidget(self.hardware_label, 26, 8)
        self.add_buttons()

        self.content.setLayout(self.layout)
        self.window.setWindowTitle("MIT FrED")
        self.window.setGeometry(100, 100, 1600, 1000)
        self.content.setMinimumSize(1450, 950)
        self.window.setAutoFillBackground(True)

    def make_camera_panel(self, camera):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(4)
        layout.addWidget(camera.status_label)
        layout.addWidget(QLabel('Raw image (detected edges overlaid)'))
        layout.addWidget(camera.raw_image)
        layout.addWidget(QLabel('Processed image'))
        layout.addWidget(camera.processed_image)
        for label, attribute in [('Erode', 'erode_enabled'), ('Dilate', 'dilate_enabled'),
                                 ('Gaussian blur', 'gaussian_enabled'), ('Binary threshold', 'binary_enabled'),
                                 ('Use binary for edges', 'use_binary_for_edges')]:
            checkbox = QCheckBox(label)
            checkbox.setChecked(getattr(camera, attribute))
            if camera.camera_id == "downstream" and attribute == "use_binary_for_edges":
                checkbox.setEnabled(False)
            checkbox.toggled.connect(lambda checked, c=camera, a=attribute: setattr(c, a, checked))
            layout.addWidget(checkbox)
        for label, attribute, low, high in [('Canny lower', 'canny_lower', 0, 150),
                                           ('Canny upper', 'canny_upper', 150, 500),
                                           ('Hough threshold', 'hough_threshold', 5, 500)]:
            row = QHBoxLayout()
            slider = QSlider(Qt.Horizontal)
            slider.setRange(low, high)
            slider.setValue(getattr(camera, attribute))
            if camera.camera_id == "downstream":
                slider.setEnabled(False)
                slider.setToolTip("Original bottom-camera detection uses fixed thresholds.")
            value = QLabel(str(slider.value()))
            slider.valueChanged.connect(lambda v, c=camera, a=attribute, l=value: (setattr(c, a, v), l.setText(str(v))))
            row.addWidget(QLabel(label))
            row.addWidget(slider)
            row.addWidget(value)
            layout.addLayout(row)
        row = QHBoxLayout()
        reference = QDoubleSpinBox()
        reference.setRange(0.001, 100)
        reference.setDecimals(3)
        reference.setValue(0.94)
        row.addWidget(QLabel('Reference wire (mm)'))
        row.addWidget(reference)
        layout.addLayout(row)
        calibrate = QPushButton('Calibrate this camera')
        calibrate.clicked.connect(lambda checked=False, c=camera, r=reference: c.calibrate(r.value()))
        layout.addWidget(calibrate)
        if camera.camera_id == 'extruder_exit':
            tracking_toggle = QCheckBox('Track upper cut end (full frame)')
            tracking_toggle.toggled.connect(lambda checked: setattr(camera, 'track_end', checked))
            layout.addWidget(tracking_toggle)
            snapshot = QPushButton('Save full-resolution calibration image to Desktop')
            snapshot.clicked.connect(lambda: self.save_calibration_image(camera))
            layout.addWidget(snapshot)
            layout.addWidget(camera.end_image)
            camera.end_status.setWordWrap(True)
            layout.addWidget(camera.end_status)
            for label, attribute, maximum, decimals in [
                ('ROI left (%)', 'end_left', 100, 1),
                ('ROI right (%)', 'end_right', 100, 1),
                ('White-pixel brightness threshold', 'end_threshold', 255, 0),
                ('Maximum end speed (pixels/s)', 'end_max_speed', 10000, 1),
                ('Vertical mm/pixel (0 = uncalibrated)', 'end_scale', 100, 6)]:
                row = QHBoxLayout()
                control = QDoubleSpinBox()
                control.setRange(0, maximum)
                control.setDecimals(decimals)
                control.setSingleStep(0.0001 if attribute == 'end_scale' else 1)
                control.setValue(getattr(camera, attribute))
                control.valueChanged.connect(lambda value, a=attribute: setattr(camera, a, value))
                row.addWidget(QLabel(label)); row.addWidget(control)
                layout.addLayout(row)
                if attribute == 'end_scale':
                    camera.on_end_scale_changed = control.setValue
            row = QHBoxLayout()
            same = QPushButton('Vertical = horizontal mm/px')
            same.setToolTip('Square-pixel assumption: copy this camera\'s horizontal calibration.')
            same.clicked.connect(lambda checked=False: camera.use_horizontal_scale())
            vertical = QPushButton('Calibrate vertical (wire laid horizontally)')
            vertical.setToolTip('Uses the reference wire diameter above. Check the status line for vertical/horizontal.')
            vertical.clicked.connect(lambda checked=False, r=reference: camera.calibrate_vertical(r.value()))
            row.addWidget(same); row.addWidget(vertical)
            layout.addLayout(row)
            layout.addWidget(QLabel('Tracks the top row with 3 adjacent white pixels. Use a dark background.'))
            camera.plot = self.Plot('Extruder exit width', 'Width (mm)')
            camera.plot.setpoint_line.set_visible(False)
            camera.plot.setpoint_line.set_label('_nolegend_')
            camera.plot.axes.legend()
            camera.plot.setMinimumHeight(220)
            layout.addWidget(camera.plot)
        else:
            layout.addWidget(QLabel('Bottom camera: diameter feedback source. History is shown on the left.'))
        return panel

    def save_calibration_image(self, camera):
        import cv2
        from datetime import datetime
        if camera.last_full_frame is None:
            self.show_message('No image', 'Wait for a current camera frame.')
            return
        desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation) or str(Path.home() / 'Desktop'))
        try:
            desktop.mkdir(parents=True, exist_ok=True)
            path = desktop / ('extruder_calibration_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.png')
            if not cv2.imwrite(str(path), camera.last_full_frame):
                raise OSError('Image could not be saved.')
        except (OSError, cv2.error) as error:
            self.show_message('Snapshot failed', str(error))
            return
        self.show_message('Calibration image saved', str(path))

    def update_cameras(self):
        self.hardware_label.setText(self.hardware_status + "\n" + self.spooler_status)
        for camera in self.cameras:
            camera.camera_loop()
        self.camera_summary.setText('\n'.join(
            f"{camera.config['label']}: {camera.status_label.text()}" for camera in self.cameras))

    def stop_cameras(self):
        self.camera_timer.stop()
        for camera in self.cameras:
            camera.stop()

    def add_plots(self):
        font_style = "font-size: 16px; font-weight: bold;"
        binary_checkbox = QCheckBox("Binary")
        binary_checkbox.setStyleSheet(font_style)
        motor_plot = self.Plot("DC Spooling Motor", "Speed (RPM)")
        temperature_plot = self.Plot("Temperature", "Temperature (C)")
        diameter_plot = self.Plot("Bottom camera diameter", "Diameter (mm)")

        diameter_plot.setMinimumWidth(400)
        self.layout.addWidget(diameter_plot, 2, 0, 8, 4)
        self.layout.addWidget(motor_plot, 11, 0, 8, 4)
        self.layout.addWidget(temperature_plot, 19, 0, 8, 4)

        return motor_plot, temperature_plot, diameter_plot

    def add_diameter_controls(self) -> QDoubleSpinBox:
        font_style = "font-size: %ipx; font-weight: bold;"
        target_diameter_label = QLabel("Target Diameter (mm)")
        target_diameter_label.setStyleSheet(font_style % 16)
        target_diameter = QDoubleSpinBox()
        target_diameter.setMinimum(0.3)
        target_diameter.setMaximum(0.6)
        target_diameter.setValue(0.35)
        target_diameter.setSingleStep(0.01)
        target_diameter.setDecimals(2)

        self.layout.addWidget(target_diameter_label, 16, 9)
        self.layout.addWidget(target_diameter, 17, 9)
        return target_diameter

    def add_motor_controls(self) -> QDoubleSpinBox:
        font_style = "font-size: %ipx; font-weight: bold;"
        extrusion_motor_speed_label = QLabel("Extrusion Motor Speed (RPM)")
        extrusion_motor_speed_label.setStyleSheet(font_style % 16)
        extrusion_motor_speed = QDoubleSpinBox()
        extrusion_motor_speed.setMinimum(0.0)
        extrusion_motor_speed.setMaximum(20.0)
        extrusion_motor_speed.setValue(0.0)
        extrusion_motor_speed.setSingleStep(0.1)
        extrusion_motor_speed.setDecimals(2)

        self.layout.addWidget(extrusion_motor_speed_label, 11, 6)
        self.layout.addWidget(extrusion_motor_speed, 12, 6)
        return extrusion_motor_speed

    def add_temperature_controls(self):
        font_style = "font-size: %ipx; font-weight: bold;"
        target_temperature_label = QLabel("Temperature Setpoint(C)")
        target_temperature_label.setStyleSheet(font_style % 16)
        target_temperature = QSlider(Qt.Horizontal)
        target_temperature.setMinimum(65)
        target_temperature.setMaximum(150)
        target_temperature.setValue(95)
        target_temperature.valueChanged.connect(self.update_temperature_slider_label)

        temperature_kp_label = QLabel("Temperature Kp")
        temperature_kp_label.setStyleSheet(font_style % 14)
        temperature_kp = QDoubleSpinBox()
        temperature_kp.setDecimals(5)
        temperature_kp.setSingleStep(0.001)
        temperature_kp.setMinimum(0.0)
        temperature_kp.setMaximum(2.0)
        temperature_kp.setValue(1.0)

        temperature_ki_label = QLabel("Temperature Ki")
        temperature_ki_label.setStyleSheet(font_style % 14)
        temperature_ki = QDoubleSpinBox()
        temperature_ki.setDecimals(5)
        temperature_ki.setSingleStep(0.001)
        temperature_ki.setMinimum(0.0)
        temperature_ki.setMaximum(2.0)
        temperature_ki.setValue(0.001)

        temperature_kd_label = QLabel("Temperature Kd")
        temperature_kd_label.setStyleSheet(font_style % 14)
        temperature_kd = QDoubleSpinBox()
        temperature_kd.setDecimals(5)
        temperature_kd.setSingleStep(0.001)
        temperature_kd.setMinimum(0.0)
        temperature_kd.setMaximum(2.0)
        temperature_kd.setValue(0.05)

        self.layout.addWidget(target_temperature_label, 14, 6)
        self.layout.addWidget(target_temperature, 15, 6)
        self.layout.addWidget(temperature_kp_label, 16, 6)
        self.layout.addWidget(temperature_kp, 17, 6)
        self.layout.addWidget(temperature_ki_label, 18, 6)
        self.layout.addWidget(temperature_ki, 19, 6)
        self.layout.addWidget(temperature_kd_label, 20, 6)
        self.layout.addWidget(temperature_kd, 21, 6)

        return target_temperature_label, target_temperature, temperature_kp, temperature_ki, temperature_kd

    def add_fan_controls(self):
        font_style = "font-size: %ipx; font-weight: bold;"
        fan_duty_cycle_label = QLabel("Fan Duty Cycle (%)")
        fan_duty_cycle_label.setStyleSheet(font_style % 14)
        fan_duty_cycle = QSlider(Qt.Horizontal)
        fan_duty_cycle.setMinimum(0)
        fan_duty_cycle.setMaximum(100)
        fan_duty_cycle.setValue(30)
        fan_duty_cycle.valueChanged.connect(self.update_fan_slider_label)

        self.layout.addWidget(fan_duty_cycle_label, 22, 6)
        self.layout.addWidget(fan_duty_cycle, 23, 6)

        return fan_duty_cycle_label, fan_duty_cycle

    def add_heater_open_loop_pwm_control(self):
        font_style = "font-size: %ipx; font-weight: bold;"
        heater_open_loop_pwm_label = QLabel("Heater Open Loop PWM (%)")
        heater_open_loop_pwm_label.setStyleSheet(font_style % 14)
        heater_open_loop_pwm = QDoubleSpinBox()
        heater_open_loop_pwm.setMinimum(0)
        heater_open_loop_pwm.setMaximum(100)
        heater_open_loop_pwm.setValue(0)
        heater_open_loop_pwm.setSingleStep(1)
        heater_open_loop_pwm.setDecimals(0)
        self.layout.addWidget(heater_open_loop_pwm_label, 3, 9)
        self.layout.addWidget(heater_open_loop_pwm, 4, 9)
        return heater_open_loop_pwm_label, heater_open_loop_pwm

    def add_dc_motor_controls(self):
        font_style = "font-size: %ipx; font-weight: bold;"
        dc_motor_pwm_label = QLabel("DC Motor PWM (%)")
        dc_motor_pwm_label.setStyleSheet(font_style % 14)
        dc_motor_pwm = QDoubleSpinBox()
        dc_motor_pwm.setMinimum(0)
        dc_motor_pwm.setMaximum(100)
        dc_motor_pwm.setValue(0)
        dc_motor_pwm.setSingleStep(1)
        dc_motor_pwm.setDecimals(0)
        self.layout.addWidget(dc_motor_pwm_label, 7, 9)
        self.layout.addWidget(dc_motor_pwm, 8, 9)
        return dc_motor_pwm_label, dc_motor_pwm

    def add_motor_pid_controls(self):
        font_style = "font-size: %ipx; font-weight: bold;"
        motor_setpoint_label = QLabel("Motor Setpoint (RPM)")
        motor_setpoint_label.setStyleSheet(font_style % 14)
        motor_setpoint = QDoubleSpinBox()
        motor_setpoint.setMinimum(0)
        motor_setpoint.setMaximum(60)
        motor_setpoint.setValue(30)
        motor_setpoint.setSingleStep(1)
        motor_setpoint.setDecimals(1)

        motor_kp_label = QLabel("Motor Kp")
        motor_kp_label.setStyleSheet(font_style % 14)
        motor_kp = QDoubleSpinBox()
        motor_kp.setDecimals(3)
        motor_kp.setSingleStep(0.01)
        motor_kp.setMinimum(0)
        motor_kp.setMaximum(10)
        motor_kp.setValue(0.50)

        motor_ki_label = QLabel("Motor Ki")
        motor_ki_label.setStyleSheet(font_style % 14)
        motor_ki = QDoubleSpinBox()
        motor_ki.setDecimals(3)
        motor_ki.setSingleStep(0.01)
        motor_ki.setMinimum(0)
        motor_ki.setMaximum(10)
        motor_ki.setValue(0.5)

        motor_kd_label = QLabel("Motor Kd")
        motor_kd_label.setStyleSheet(font_style % 14)
        motor_kd = QDoubleSpinBox()
        motor_kd.setDecimals(3)
        motor_kd.setSingleStep(0.01)
        motor_kd.setMinimum(0)
        motor_kd.setMaximum(10)
        motor_kd.setValue(0.05)

        self.layout.addWidget(motor_setpoint_label, 3, 6)
        self.layout.addWidget(motor_setpoint, 4, 6)
        self.layout.addWidget(motor_kp_label, 5, 6)
        self.layout.addWidget(motor_kp, 6, 6)
        self.layout.addWidget(motor_ki_label, 7, 6)
        self.layout.addWidget(motor_ki, 8, 6)
        self.layout.addWidget(motor_kd_label, 9, 6)
        self.layout.addWidget(motor_kd, 10, 6)

        return motor_setpoint, motor_kp, motor_ki, motor_kd

    def add_buttons(self):
        font_style = "background-color: green; font-size: 14px; font-weight: bold;"
        motor_close_loop = QPushButton("Start Motor Close Loop")
        motor_close_loop.setStyleSheet(font_style)
        motor_close_loop.clicked.connect(self.set_motor_close_loop)

        start_device = QPushButton("Start Temperature Close Loop")
        start_device.setStyleSheet(font_style)
        start_device.clicked.connect(self.set_start_device)


        download_csv = QPushButton("Download CSV File")
        download_csv.setStyleSheet(font_style)
        download_csv.clicked.connect(self.set_download_csv)

        heater_open_loop = QPushButton("Start Heater Open Loop")
        heater_open_loop.setStyleSheet(font_style)
        heater_open_loop.clicked.connect(self.set_heater_open_loop)

        dc_motor_open_loop = QPushButton("Start DC Motor Open Loop")
        dc_motor_open_loop.setStyleSheet(font_style)
        dc_motor_open_loop.clicked.connect(self.set_dc_motor_open_loop)

        camera_feedback = QPushButton("Start / stop camera recording")
        camera_feedback.setStyleSheet(font_style)
        camera_feedback.clicked.connect(self.set_camera_feedback)

        self.layout.addWidget(camera_feedback, 9, 9)
        self.layout.addWidget(motor_close_loop, 2, 6)
        self.layout.addWidget(start_device, 13, 6)
        self.layout.addWidget(download_csv, 24, 6)
        self.layout.addWidget(heater_open_loop, 2, 9)
        self.layout.addWidget(dc_motor_open_loop, 6, 9)

    def update_temperature_slider_label(self, value) -> None:
        self.target_temperature_label.setText(f"Temperature: {value} C")

    def update_fan_slider_label(self, value) -> None:
        self.fan_duty_cycle_label.setText(f"Fan Duty Cycle: {value} %")

    def set_heater_open_loop(self) -> None:
        if not self.hardware_ready:
            self.show_message("Hardware unavailable", self.hardware_status)
            return
        if self.device_started:
            QMessageBox.warning(self.app.activeWindow(), "Control Error", 
                "Cannot start open loop control while close loop is running.\n"
                "Please restart the program.")
            return
        self.heater_open_loop_enabled = not self.heater_open_loop_enabled
        if self.heater_open_loop_enabled:
            QMessageBox.information(self.app.activeWindow(), 
                "Heater Control", "Heater open loop control started.")
        else:
            QMessageBox.information(self.app.activeWindow(), 
                "Heater Control", "Heater open loop control stopped.")

    def set_dc_motor_open_loop(self) -> None:
        if not self.hardware_ready:
            self.show_message("Hardware unavailable", self.hardware_status)
            return
        if self.dc_motor_close_loop_enabled:
            QMessageBox.warning(self.app.activeWindow(), 
                              "Control Error",
                              "Cannot enable open loop control while close loop is active.\n"
                              "Please restart the program.")
            return
        self.dc_motor_open_loop_enabled = not self.dc_motor_open_loop_enabled
        if self.dc_motor_open_loop_enabled:
            QMessageBox.information(self.app.activeWindow(), 
                                  "DC Motor Control",
                                  "DC Motor open loop control started.")
        else:
            QMessageBox.information(self.app.activeWindow(), 
                                  "DC Motor Control",
                                  "DC Motor open loop control stopped.")

    def set_motor_close_loop(self) -> None:
        if not self.hardware_ready:
            self.show_message("Hardware unavailable", self.hardware_status)
            return
        if self.dc_motor_open_loop_enabled:
            QMessageBox.warning(self.app.activeWindow(), 
                              "Control Error",
                              "Cannot start Close Loop while Open Loop is running.\n"
                              "Please stop Open Loop control first.")
            return
        self.dc_motor_close_loop_enabled = not self.dc_motor_close_loop_enabled
        if self.dc_motor_close_loop_enabled:
            QMessageBox.information(self.app.activeWindow(), 
                                  "Motor Control",
                                  "Motor close loop control started.")
        else:
            QMessageBox.information(self.app.activeWindow(), 
                                  "Motor Control",
                                  "Motor close loop control stopped.")

    def set_camera_feedback(self) -> None:
        self.camera_feedback_enabled = not self.camera_feedback_enabled
        for camera in self.cameras:
            camera.previous_time = None
            camera.end_tracker.reset()
        if self.camera_feedback_enabled:
            QMessageBox.information(self.app.activeWindow(), 
                "Camera Feedback", "Camera feedback started.")
        else:
            QMessageBox.information(self.app.activeWindow(), 
                "Camera Feedback", "Camera feedback stopped.")

    def set_start_device(self) -> None:
        if not self.hardware_ready:
            self.show_message("Hardware unavailable", self.hardware_status)
            return
        if self.heater_open_loop_enabled:
            QMessageBox.warning(self.app.activeWindow(), 
                "Control Error",
                "Cannot start Close Loop while open loop control is running.\n"
                "Please restart the program.")
            return
        QMessageBox.information(self.app.activeWindow(), "Device Start",
            "Device is starting.")
        self.device_started = True

    def set_download_csv(self) -> None:
        try:
            desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation) or str(Path.home() / 'Desktop'))
            desktop.mkdir(parents=True, exist_ok=True)
            filename = Path(self.csv_filename.text().strip() or 'fred_run').name
            if filename in ('', '.', '..'):
                filename = 'fred_run'
            output = desktop / filename
            if output.suffix.lower() != '.csv':
                output = Path(str(output) + '.csv')
            original = output
            suffix = 1
            while output.exists() or output.with_name(output.stem + '_cameras.csv').exists():
                output = original.with_name(f'{original.stem}_{suffix}.csv')
                suffix += 1
            Database.generate_csv(str(output))
        except Exception as error:
            self.show_message('Export failed', str(error))
            return
        positions = sum(row.get('end_y_px') is not None for row in Database.camera_samples)
        detail = f'Camera rows: {len(Database.camera_samples)} | Valid end positions: {positions}'
        if positions == 0:
            detail += '\nNO END POSITIONS SAVED. Enable cut-end tracking AND camera recording; verify the red line follows the end.'
        self.show_message('Export complete', f'Saved to Desktop:\n{output}\n{output.with_name(output.stem + "_cameras.csv")}\n\n{detail}')

    def show_message(self, title: str, message: str) -> None:
        self.messages.message.emit(title, message)

    class Plot(FigureCanvas):
        requested_update = pyqtSignal(float, float, float)
        def __init__(self, title: str, y_label: str) -> None:
            self.figure = Figure(figsize=(4, 2.4))
            self.figure.subplots_adjust(left=0.18, bottom=0.23, right=0.96, top=0.86)
            self.axes = self.figure.add_subplot(111)
            super(UserInterface.Plot, self).__init__(self.figure)
            self.axes.set_title(title)
            self.axes.set_xlabel("Time (s)")
            self.axes.set_ylabel(y_label)
            self.progress_line, = self.axes.plot([], [], lw=2, label=title)
            self.setpoint_line, = self.axes.plot([], [], lw=2, color='r',
                                                 label=f'Target {title}')
            self.axes.legend()
            self.x_data = []
            self.y_data = []
            self.setpoint_data = []
            self.pending_lock = threading.Lock()
            self.pending_sample = None
            self.render_timer = QTimer(self)
            self.render_timer.timeout.connect(self.render_latest)
            self.render_timer.start(500)

        def render_latest(self):
            # Keep only the latest display update; full measurements remain in Database.
            if not self.isVisible():
                return
            with self.pending_lock:
                sample, self.pending_sample = self.pending_sample, None
            if sample is not None:
                self._update_plot(*sample)
        def update_plot(self, x: float, y: float, setpoint: float) -> None:
            with self.pending_lock:
                self.pending_sample = (x, y, setpoint)

        def _update_plot(self, x: float, y: float, setpoint: float) -> None:
            self.x_data.append(x)
            self.y_data.append(y)
            self.setpoint_data.append(setpoint)
            self.x_data = self.x_data[-600:]
            self.y_data = self.y_data[-600:]
            self.setpoint_data = self.setpoint_data[-600:]
            self.progress_line.set_data(self.x_data, self.y_data)
            self.setpoint_line.set_data(self.x_data, self.setpoint_data)
            self.axes.relim()
            self.axes.autoscale_view()
            self.draw_idle()

    def start_gui(self) -> None:
        self.camera_timer = QTimer()
        self.camera_timer.timeout.connect(self.update_cameras)
        self.camera_timer.start(200)
        self.app.aboutToQuit.connect(self.stop_cameras)
        self.window.show()
        self.app.exec_()

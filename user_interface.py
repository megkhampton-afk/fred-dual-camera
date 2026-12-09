from pathlib import Path
import math
import tempfile
import threading
from PyQt5.QtWidgets import (QApplication, QWidget, QGridLayout, QLabel, QDoubleSpinBox, QSlider, QPushButton,
                             QMessageBox, QLineEdit, QCheckBox, QVBoxLayout, QHBoxLayout, QTabWidget, QScrollArea,
                             QFrame, QSizePolicy, QAbstractSpinBox, QComboBox, QAbstractSlider, QScrollBar,
                             QAbstractScrollArea, QDialog)
from PyQt5.QtCore import (QTimer, Qt, pyqtSignal, QObject, QStandardPaths, QRectF, QPointF, QSize, QEvent,
                          QCoreApplication)
from PyQt5.QtGui import QFont, QFontDatabase, QPainter, QColor, QPen, QPixmap, QPalette, QWheelEvent
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from database import Database
from fiber_camera import FiberCamera
from camera_config import load_cameras
from live_model import SETTINGS, DiameterController, LiveSignals, ModelSettings, estimate
from run_control import PAUSED, RunController

FOREGROUND, MUTED, BORDER, SUBTLE, PRIMARY = '#09090b', '#71717a', '#e4e4e7', '#f4f4f5', '#18181b'
FONT_FAMILIES = ('Segoe UI', 'Inter', 'Noto Sans', 'DejaVu Sans', 'Liberation Sans', 'Arial')
DASH = '\u2014'

STYLE = """
QWidget#Page { background: #fafafa; }
QWidget#Transparent { background: transparent; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget#qt_scrollarea_viewport { background: transparent; }
QFrame#Header { background: #ffffff; border: none; border-bottom: 1px solid #e4e4e7; }
QFrame#Footer { background: #ffffff; border: none; border-top: 1px solid #e4e4e7; }
QLabel { color: #09090b; font-size: 13px; }
QLabel#AppTitle { font-size: 17px; font-weight: 600; }
QLabel#Muted { color: #71717a; font-size: 12px; }
QLabel#CardTitle { font-size: 14px; font-weight: 600; }
QLabel#Section { color: #3f3f46; font-size: 12px; font-weight: 600; }
QLabel#Field { color: #3f3f46; }
QLabel#Value { font-weight: 600; }
QLabel#MetricCaption { color: #71717a; font-size: 12px; }
QLabel#MetricValue { font-size: 22px; font-weight: 600; }
QLabel#Phase { font-size: 20px; font-weight: 600; }
QDialog { background: #ffffff; }
QLabel#Image { background: #f4f4f5; border: 1px solid #e4e4e7; border-radius: 6px; color: #a1a1aa; font-size: 12px; }
QLabel#Pill { background: #ffffff; color: #3f3f46; border: 1px solid #e4e4e7; border-radius: 11px; padding: 2px 10px; font-size: 12px; font-weight: 500; }
QLabel#Pill[tone="good"] { background: #f0fdf4; color: #15803d; border-color: #bbf7d0; }
QLabel#Pill[tone="warn"] { background: #fffbeb; color: #b45309; border-color: #fde68a; }
QFrame#Card { background: #ffffff; border: 1px solid #e4e4e7; border-radius: 8px; }
QFrame#Tile { background: #fafafa; border: 1px solid #f4f4f5; border-radius: 6px; }
QFrame#Separator { background: #f4f4f5; border: none; max-height: 1px; min-height: 1px; }
QPushButton { background: #ffffff; color: #09090b; border: 1px solid #e4e4e7; border-radius: 6px;
              padding: 7px 14px; font-size: 13px; font-weight: 500; }
QPushButton:hover { background: #f4f4f5; }
QPushButton:pressed { background: #e4e4e7; }
QPushButton:disabled { background: #fafafa; color: #a1a1aa; }
QPushButton[variant="primary"] { background: #18181b; color: #fafafa; border-color: #18181b; }
QPushButton[variant="primary"]:hover { background: #27272a; }
QPushButton[variant="primary"]:disabled { background: #a1a1aa; border-color: #a1a1aa; color: #fafafa; }
QPushButton[variant="destructive"] { background: #dc2626; color: #ffffff; border-color: #dc2626; }
QPushButton[variant="destructive"]:hover { background: #b91c1c; }
QPushButton[size="large"] { padding: 10px 18px; font-size: 14px; font-weight: 600; }
QDoubleSpinBox, QLineEdit { background: #ffffff; color: #09090b; border: 1px solid #e4e4e7; border-radius: 6px;
                            padding: 4px 8px; min-height: 22px; font-size: 13px;
                            selection-background-color: #18181b; selection-color: #fafafa; }
QDoubleSpinBox:focus, QLineEdit:focus { border: 1px solid #71717a; }
QDoubleSpinBox:disabled { background: #fafafa; color: #a1a1aa; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 18px; border: none; background: transparent; }
QTabWidget::pane { border: none; }
QTabWidget::tab-bar { left: 0px; }
QTabBar::tab { background: #f4f4f5; color: #71717a; border: 3px solid #f4f4f5; padding: 4px 16px;
               font-size: 13px; font-weight: 500; }
QTabBar::tab:first { border-top-left-radius: 8px; border-bottom-left-radius: 8px; }
QTabBar::tab:last { border-top-right-radius: 8px; border-bottom-right-radius: 8px; }
QTabBar::tab:selected { background: #ffffff; color: #09090b; border-radius: 6px; }
QTabBar::tab:hover:!selected { color: #09090b; }
QCheckBox { spacing: 8px; font-size: 13px; color: #09090b; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #a1a1aa; border-radius: 4px; background: #ffffff; }
QCheckBox::indicator:checked { background: #18181b; border-color: #18181b; image: url(%CHECK%); }
QCheckBox::indicator:disabled { background: #f4f4f5; border-color: #d4d4d8; }
QSlider::groove:horizontal { height: 4px; background: #e4e4e7; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #18181b; border-radius: 2px; }
QSlider::sub-page:horizontal:disabled { background: #a1a1aa; }
QSlider::handle:horizontal { background: #ffffff; border: 1px solid #18181b; width: 14px; height: 14px;
                             margin: -6px 0; border-radius: 8px; }
QSlider::handle:horizontal:disabled { border-color: #a1a1aa; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #d4d4d8; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:horizontal { background: #d4d4d8; border-radius: 3px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QToolTip { background: #18181b; color: #fafafa; border: none; padding: 4px 8px; }
"""


def check_icon_path():
    """Checkbox tick rendered once to PNG, so it works without the Qt SVG plugin."""
    path = Path(tempfile.gettempdir()) / 'fred_ui_check.png'
    if not path.exists():
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#fafafa'), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPointF(8, 17), QPointF(14, 23), QPointF(25, 10))
        painter.end()
        pixmap.save(str(path), 'PNG')
    return path.as_posix()


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def label(text='', name=None, wrap=False):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, slot, variant=None):
    widget = QPushButton(text)
    widget.setCursor(Qt.PointingHandCursor)
    if variant:
        widget.setProperty('variant', variant)
    widget.clicked.connect(lambda checked=False: slot())
    return widget


def spinbox(low, high, value, decimals, step):
    widget = QDoubleSpinBox()
    widget.setRange(low, high)
    widget.setDecimals(decimals)
    widget.setSingleStep(step)
    widget.setValue(value)
    return widget


def card(title=None, subtitle=None, action=None):
    frame = QFrame()
    frame.setObjectName('Card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    if title or subtitle:
        header = QHBoxLayout()
        header.setSpacing(12)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        if title:
            heading.addWidget(label(title, 'CardTitle'))
        if subtitle:
            heading.addWidget(label(subtitle, 'Muted', wrap=True))
        header.addLayout(heading, 1)
        if action is not None:
            header.addWidget(action, 0, Qt.AlignVCenter)
        layout.addLayout(header)
    return frame, layout


def scrolling(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    widget.setObjectName('Transparent')
    area.setWidget(widget)
    return area


def tabs():
    widget = QTabWidget()
    widget.setDocumentMode(True)
    widget.tabBar().setDrawBase(False)
    return widget


def fit_current_page(tab_widget):
    """Size a QTabWidget to its current page instead of its largest page (QTabWidget uses the largest)."""
    def update(index):
        page = tab_widget.widget(index)
        if page is not None:
            tab_widget.setFixedHeight(tab_widget.tabBar().sizeHint().height() + page.sizeHint().height() + 4)
    tab_widget.currentChanged.connect(update)
    update(tab_widget.currentIndex())


def number(value, digits, unit=''):
    if value is None or not math.isfinite(value):
        return DASH
    return f'{value:.{digits}f} {unit}'.strip()


class Switch(QCheckBox):
    """A QCheckBox drawn as a sliding switch."""
    TRACK_W, TRACK_H = 36, 20

    def sizeHint(self):
        return QSize(self.TRACK_W + 10 + self.fontMetrics().horizontalAdvance(self.text()), 26)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track = QRectF(0, (self.height() - self.TRACK_H) / 2, self.TRACK_W, self.TRACK_H)
        on, enabled = self.isChecked(), self.isEnabled()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PRIMARY if on else BORDER) if enabled else QColor('#d4d4d8'))
        painter.drawRoundedRect(track, self.TRACK_H / 2, self.TRACK_H / 2)
        painter.setBrush(QColor('#ffffff'))
        knob = self.TRACK_H - 4
        x = track.right() - knob - 2 if on else track.left() + 2
        painter.drawEllipse(QRectF(x, track.top() + 2, knob, knob))
        painter.setPen(QColor(FOREGROUND if enabled else '#a1a1aa'))
        painter.setFont(self.font())
        painter.drawText(QRectF(self.TRACK_W + 10, 0, self.width() - self.TRACK_W - 10, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self.text())


def is_value_widget(widget):
    if isinstance(widget, (QAbstractSpinBox, QComboBox)):
        return True
    return isinstance(widget, QAbstractSlider) and not isinstance(widget, QScrollBar)


class WheelGuard(QObject):
    """Application-wide filter: the mouse wheel never changes a value; it scrolls the page instead.

    Value widgets also get Qt.StrongFocus (click or Tab only), including widgets created later,
    which are caught by their Polish event.
    """
    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Polish and is_value_widget(watched):
            watched.setFocusPolicy(Qt.StrongFocus)
        elif kind == QEvent.Wheel and is_value_widget(watched):
            parent = watched.parentWidget()
            while parent is not None:
                if isinstance(parent, QAbstractScrollArea):
                    copy = QWheelEvent(event.posF(), event.globalPosF(), event.pixelDelta(), event.angleDelta(),
                                       event.buttons(), event.modifiers(), event.phase(), event.inverted())
                    copy.ignore()
                    QCoreApplication.sendEvent(parent.viewport(), copy)
                    if copy.isAccepted():
                        break
                parent = parent.parentWidget()
            return True
        return False

    @staticmethod
    def apply(root):
        for widget in root.findChildren(QWidget):
            if is_value_widget(widget):
                widget.setFocusPolicy(Qt.StrongFocus)


class RunStoppedDialog(QDialog):
    """Shown when a run stops: save the data under an export name, or close without saving."""
    def __init__(self, parent, reason, export_name):
        super().__init__(parent)
        self.setWindowTitle('Run stopped')
        self.setModal(True)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        self.message = label(f'Run stopped: {reason}' if reason else 'Run stopped', 'CardTitle', wrap=True)
        layout.addWidget(self.message)
        layout.addWidget(label('The heater, extruder, spool and recording are off. Save the data as CSV on the '
                               'Desktop? Closing keeps it in memory until the app closes, so Export CSV still works.',
                               'Muted', wrap=True))
        layout.addWidget(label('Export name', 'Field'))
        self.name = QLineEdit(export_name)
        self.name.setPlaceholderText('Export name')
        layout.addWidget(self.name)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.close_button = button('Close without saving', self.reject)
        self.save_button = button('Save data', self.accept, 'primary')
        self.save_button.setDefault(True)
        row.addWidget(self.close_button)
        row.addWidget(self.save_button)
        layout.addLayout(row)


class MessageBridge(QObject):
    message = pyqtSignal(str, str)


class UserInterface():
    """"Graphical User Interface Class"""
    READOUT_INTERVAL_MS = 500
    RUN_INTERVAL_MS = 250
    TEMPERATURE_FRESH_S = 2.0

    def __init__(self) -> None:
        self.app = QApplication([])
        families = set(QFontDatabase().families())
        family = next((name for name in FONT_FAMILIES if name in families), self.app.font().family())
        self.app.setFont(QFont(family, 10))
        self.app.setStyle('Fusion')
        palette = self.app.palette()
        palette.setColor(QPalette.Window, QColor('#fafafa'))
        palette.setColor(QPalette.Base, QColor('#ffffff'))
        palette.setColor(QPalette.Highlight, QColor(PRIMARY))
        self.app.setPalette(palette)
        self.app.setStyleSheet(STYLE.replace('%CHECK%', check_icon_path()))
        self.wheel_guard = WheelGuard()
        self.app.installEventFilter(self.wheel_guard)

        self.window = QScrollArea()
        self.window.setWidgetResizable(True)
        self.window.setFrameShape(QFrame.NoFrame)
        self.content = QWidget()
        self.content.setObjectName('Page')
        self.window.setWidget(self.content)
        self.messages = MessageBridge()
        self.messages.message.connect(lambda title, message: QMessageBox.information(self.window, title, message))

        self.hardware_ready = False
        self.hardware_status = "Hardware not initialized"
        self.spooler_status = "Spooler: no control samples yet"
        self.device_started = False
        # Set by the run: closed-loop heater and the extruder stepper as separate steps.
        self.heater_enabled = False
        self.extruder_enabled = False
        # (Database.elapsed() time, filtered temperature in C), written by the hardware thread.
        self.measured_temperature = None
        self.start_motor_calibration = False
        self.heater_open_loop_enabled = False
        self.dc_motor_open_loop_enabled = False
        self.camera_feedback_enabled = False
        self.dc_motor_close_loop_enabled = False
        self.break_level1_enabled = False
        self.break_level2_enabled = False
        self.break_level3_enabled = False

        # Live model shared with the camera loop (GUI thread) and the spooler (hardware thread).
        self.live = LiveSignals()
        self.model_settings = ModelSettings.load(Database.get_calibration_data)
        self.diameter_control = DiameterController(self.model_settings, self.live)
        self.diameter_control_enabled = False

        self.motor_plot = self.Plot("Spool motor", "Speed (RPM)")
        self.temperature_plot = self.Plot("Temperature", "Temperature (C)")
        self.diameter_plot = self.Plot("Fiber diameter (d2)", "Diameter (mm)")

        self.target_diameter = spinbox(0.3, 0.6, 0.35, 2, 0.01)
        self.motor_setpoint = spinbox(0, 60, 30, 1, 1)
        self.extrusion_motor_speed = spinbox(0.0, 20.0, 0.0, 2, 0.1)
        self.target_temperature_label = label('95 \u00b0C', 'Value')
        self.target_temperature = QSlider(Qt.Horizontal)
        self.target_temperature.setRange(65, 150)
        self.target_temperature.setValue(95)
        self.target_temperature.valueChanged.connect(self.update_temperature_slider_label)
        self.temperature_kp = spinbox(0.0, 2.0, 1.0, 5, 0.001)
        self.temperature_ki = spinbox(0.0, 2.0, 0.001, 5, 0.001)
        self.temperature_kd = spinbox(0.0, 2.0, 0.05, 5, 0.001)
        self.motor_kp = spinbox(0, 10, 0.5, 3, 0.01)
        self.motor_ki = spinbox(0, 10, 0.5, 3, 0.01)
        self.motor_kd = spinbox(0, 10, 0.05, 3, 0.01)
        self.fan_duty_cycle_label = label('30 %', 'Value')
        self.fan_duty_cycle = QSlider(Qt.Horizontal)
        self.fan_duty_cycle.setRange(0, 100)
        self.fan_duty_cycle.setValue(30)
        self.fan_duty_cycle.valueChanged.connect(self.update_fan_slider_label)
        self.heater_open_loop_pwm_label = label('Heater open-loop PWM (%)', 'Field')
        self.heater_open_loop_pwm = spinbox(0, 100, 0, 0, 1)
        self.dc_motor_pwm_label = label('Spool open-loop PWM (%)', 'Field')
        self.dc_motor_pwm = spinbox(0, 100, 0, 0, 1)
        self.csv_filename = QLineEdit('fred_run')
        self.csv_filename.setPlaceholderText('Export name')

        self.cameras = [FiberCamera(self.target_diameter, self, config) for config in load_cameras()]
        self.fiber_camera, self.extruder_camera = self.cameras
        self.run_control = RunController(
            clock=Database.elapsed, temperature=self.current_temperature,
            setpoint=lambda: float(self.target_temperature.value()), last_detection=self.live.latest,
            set_heater=self.set_run_heater, set_motion=self.set_run_motion, set_recording=self.set_recording,
            on_stopped=self.prompt_save_run)
        self.camera_summary = label('Both cameras: waiting for frames', 'Muted', wrap=True)
        self.hardware_label = label('', 'Muted', wrap=True)

        page = QVBoxLayout(self.content)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self.build_header())
        body = QHBoxLayout()
        body.setContentsMargins(16, 14, 16, 14)
        body.setSpacing(16)
        self.main_tabs = tabs()
        self.main_tabs.setFixedWidth(540)
        self.run_tab = scrolling(self.build_run_tab())
        self.advanced_tab = scrolling(self.build_advanced_tab())
        self.main_tabs.addTab(self.run_tab, 'Run')
        self.main_tabs.addTab(self.advanced_tab, 'Advanced')
        body.addWidget(self.main_tabs)
        body.addWidget(self.build_monitor(), 1)
        page.addLayout(body, 1)
        page.addWidget(self.build_footer())

        self.readout_timer = QTimer()
        self.readout_timer.setInterval(self.READOUT_INTERVAL_MS)
        self.readout_timer.timeout.connect(self.update_readout)
        self.update_readout(0.0)
        self.run_timer = QTimer()
        self.run_timer.setInterval(self.RUN_INTERVAL_MS)
        self.run_timer.timeout.connect(self.update_run)
        self.refresh_run_panel()

        self.window.setWindowTitle("MIT FrED")
        self.window.setGeometry(100, 100, 1400, 900)
        self.content.setMinimumSize(1280, 800)
        self.window.setAutoFillBackground(True)
        WheelGuard.apply(self.content)

    # Layout -----------------------------------------------------------------------------------------------

    def build_header(self):
        header = QFrame()
        header.setObjectName('Header')
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(8)
        layout.addWidget(label('MIT FrED', 'AppTitle'))
        layout.addWidget(label('Fiber extrusion  \u00b7  live diameter model', 'Muted'))
        layout.addStretch(1)
        self.run_pill = label('', 'Pill')
        self.hardware_pill = label('', 'Pill')
        self.recording_pill = label('', 'Pill')
        self.mode_pill = label('', 'Pill')
        for pill in (self.run_pill, self.mode_pill, self.recording_pill, self.hardware_pill):
            layout.addWidget(pill)
        return header

    def build_footer(self):
        footer = QFrame()
        footer.setObjectName('Footer')
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(20, 6, 20, 6)
        layout.setSpacing(24)
        layout.addWidget(self.hardware_label, 1)
        layout.addWidget(self.camera_summary, 1)
        return footer

    def build_run_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 6, 0)
        layout.setSpacing(12)
        layout.addWidget(self.build_run_card())
        layout.addWidget(self.build_readout_card())
        layout.addWidget(self.build_spool_card())
        layout.addWidget(self.build_process_card())
        layout.addWidget(self.build_recording_card())
        layout.addStretch(1)
        return page

    def build_run_card(self):
        frame, layout = card()
        self.run_phase = label('', 'Phase')
        self.run_detail = label('', 'Muted', wrap=True)
        layout.addWidget(self.run_phase)
        layout.addWidget(self.run_detail)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.run_button = button('Start run', self.start_run, 'primary')
        self.run_button.setToolTip('Records both cameras and heats now; starts the extruder and spool near the setpoint.')
        self.pause_button = button('Pause run', self.toggle_pause_run)
        self.pause_button.setToolTip('Stops the extruder, spool and recording; the heater keeps its setpoint.')
        self.stop_run_button = button('Stop run', self.stop_run, 'destructive')
        self.stop_run_button.setToolTip('Turns off the heater, extruder, spool and recording, then offers to save.')
        for widget in (self.run_button, self.pause_button, self.stop_run_button):
            widget.setProperty('size', 'large')
            row.addWidget(widget, 1)
        layout.addLayout(row)
        return frame

    def build_readout_card(self):
        frame, layout = card('Live model', 'Measured vs Model 1 \u00d7 k prediction, refreshed twice a second')
        self.readout = {}
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        for key, caption in [('d2', 'd2 measured'), ('d2_predicted', 'd2 predicted'), ('d2_error', 'Difference')]:
            tile = QFrame()
            tile.setObjectName('Tile')
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(12, 8, 12, 10)
            tile_layout.setSpacing(2)
            tile_layout.addWidget(label(caption, 'MetricCaption'))
            self.readout[key] = label(DASH, 'MetricValue')
            tile_layout.addWidget(self.readout[key])
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        rows = [('v1', 'Stick speed v1'), ('d1', 'Stick diameter d1'), ('v2', 'Fiber speed v2'),
                ('spool_rpm', 'Spool speed')]
        for row, (key, caption) in enumerate(rows):
            grid.addWidget(label(caption, 'Field'), row, 0)
            self.readout[key] = label(DASH, 'Value')
            grid.addWidget(self.readout[key], row, 1)
            self.readout[key + '_detail'] = label('', 'Muted')
            grid.addWidget(self.readout[key + '_detail'], row, 2, Qt.AlignRight)
        layout.addLayout(grid)
        separator = QFrame()
        separator.setObjectName('Separator')
        layout.addWidget(separator)
        status = QHBoxLayout()
        status.setSpacing(12)
        status.addWidget(label('Controller', 'Field'), 0, Qt.AlignTop)
        self.readout['status'] = label('', wrap=True)
        status.addWidget(self.readout['status'], 1)
        layout.addLayout(status)
        return frame

    def build_spool_card(self):
        frame, layout = card('Spool and diameter')
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.addWidget(label('Target diameter (mm)', 'Field'), 0, 0)
        grid.addWidget(label('Spool setpoint (RPM)', 'Field'), 0, 1)
        grid.addWidget(self.target_diameter, 1, 0)
        grid.addWidget(self.motor_setpoint, 1, 1)
        layout.addLayout(grid)
        row = QHBoxLayout()
        self.auto_control_toggle = Switch('Auto diameter control')
        self.auto_control_toggle.setToolTip('Spool speed follows the live model; the bottom camera trims it.')
        self.auto_control_toggle.toggled.connect(self.set_auto_diameter_control)
        row.addWidget(self.auto_control_toggle)
        row.addSpacing(8)
        row.addWidget(label('model sets the spool speed; the bottom camera trims it', 'Muted'), 1)
        layout.addLayout(row)
        return frame

    def build_process_card(self):
        frame, layout = card('Heater and extruder')
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        temperature = QHBoxLayout()
        temperature.addWidget(label('Temperature setpoint', 'Field'))
        temperature.addStretch(1)
        temperature.addWidget(self.target_temperature_label)
        grid.addLayout(temperature, 0, 0)
        grid.addWidget(self.target_temperature, 1, 0)
        grid.addWidget(label('Extruder speed (RPM)', 'Field'), 0, 1)
        grid.addWidget(self.extrusion_motor_speed, 1, 1)
        layout.addLayout(grid)
        return frame

    def build_recording_card(self):
        frame, layout = card('Export')
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.csv_filename, 1)
        export = button('Export CSV', self.set_download_csv)
        export.setToolTip('Saves NAME.csv (hardware + live model) and NAME_cameras.csv to the Desktop.')
        row.addWidget(export)
        layout.addLayout(row)
        return frame

    def build_advanced_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 6, 0)
        layout.setSpacing(12)

        frame, card_layout = card('Manual control', 'Individual controls for setup and testing. Start run on the '
                                                    'Run tab drives them; they are locked while a run is active.')
        row = QHBoxLayout()
        row.setSpacing(8)
        self.spool_button = button('Start spool', self.set_motor_close_loop)
        self.heater_button = button('Start heater + extruder', self.set_start_device)
        self.recording_button = button('Start recording', self.set_camera_feedback)
        for widget in (self.spool_button, self.heater_button, self.recording_button):
            row.addWidget(widget, 1)
        card_layout.addLayout(row)
        layout.addWidget(frame)

        frame, card_layout = card('Cameras', 'Filters, edge detection, calibration and cut-end ROI for each station.')
        self.camera_tabs = tabs()
        for camera in self.cameras:
            self.camera_tabs.addTab(self.make_camera_panel(camera), camera.config['label'])
        fit_current_page(self.camera_tabs)
        card_layout.addWidget(self.camera_tabs)
        layout.addWidget(frame)

        layout.addWidget(self.build_model_settings_card())

        frame, card_layout = card('Spool motor PID')
        card_layout.addLayout(self.gain_row([('Kp', self.motor_kp), ('Ki', self.motor_ki), ('Kd', self.motor_kd)]))
        layout.addWidget(frame)

        frame, card_layout = card('Temperature PID')
        card_layout.addLayout(self.gain_row([('Kp', self.temperature_kp), ('Ki', self.temperature_ki),
                                             ('Kd', self.temperature_kd)]))
        layout.addWidget(frame)

        frame, card_layout = card('Fan and open-loop control', 'Open-loop modes bypass the PID loops above.')
        fan = QHBoxLayout()
        fan.addWidget(label('Fan duty cycle', 'Field'))
        fan.addStretch(1)
        fan.addWidget(self.fan_duty_cycle_label)
        card_layout.addLayout(fan)
        card_layout.addWidget(self.fan_duty_cycle)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.heater_open_loop_button = button('Start heater open loop', self.set_heater_open_loop)
        self.dc_motor_open_loop_button = button('Start spool open loop', self.set_dc_motor_open_loop)
        grid.addWidget(self.heater_open_loop_pwm_label, 0, 0)
        grid.addWidget(self.heater_open_loop_pwm, 1, 0)
        grid.addWidget(self.heater_open_loop_button, 1, 1)
        grid.addWidget(self.dc_motor_pwm_label, 2, 0)
        grid.addWidget(self.dc_motor_pwm, 3, 0)
        grid.addWidget(self.dc_motor_open_loop_button, 3, 1)
        card_layout.addLayout(grid)
        layout.addWidget(frame)
        layout.addStretch(1)
        return page

    @staticmethod
    def gain_row(gains):
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        for column, (name, control) in enumerate(gains):
            grid.addWidget(label(name, 'Field'), 0, column)
            grid.addWidget(control, 1, column)
            grid.setColumnStretch(column, 1)
        return grid

    def build_model_settings_card(self):
        frame, layout = card('Live model settings', 'Applied immediately. Save to keep them for the next launch '
                                                    '(calibration.local.yaml).')
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        self.model_setting_inputs = {}
        for row, (attribute, _key, _default, text, unit, low, high, decimals) in enumerate(SETTINGS):
            caption = label(text + (f' ({unit})' if unit else ''), 'Field', wrap=True)
            control = spinbox(low, high, getattr(self.model_settings, attribute), decimals,
                              10 ** -min(decimals, 2))
            control.setMinimumWidth(130)
            control.valueChanged.connect(lambda value, a=attribute: setattr(self.model_settings, a, value))
            self.model_setting_inputs[attribute] = control
            grid.addWidget(caption, row, 0)
            grid.addWidget(control, row, 1)
        layout.addLayout(grid)
        row = QHBoxLayout()
        self.model_settings_status = label('', 'Muted', wrap=True)
        row.addWidget(self.model_settings_status, 1)
        row.addWidget(button('Reload saved', self.load_model_settings))
        row.addWidget(button('Save settings', self.save_model_settings, 'primary'))
        layout.addLayout(row)
        return frame

    def build_monitor(self):
        monitor = QWidget()
        layout = QVBoxLayout(monitor)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        frame, card_layout = card()
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        downstream, extruder = self.fiber_camera, self.extruder_camera
        columns = [('Bottom camera', downstream.status_label, [downstream.raw_image, downstream.processed_image]),
                   ('Extruder exit', extruder.status_label, [extruder.raw_image, extruder.processed_image]),
                   ('Cut end (full frame)', extruder.end_status, [extruder.end_image])]
        for column, (title, status, images) in enumerate(columns):
            grid.addWidget(label(title, 'CardTitle'), 0, column)
            status.setObjectName('Muted')
            status.setWordWrap(True)
            status.setMinimumHeight(32)
            status.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            grid.addWidget(status, 1, column)
            for row, image in enumerate(images):
                image.setObjectName('Image')
                image.setAlignment(Qt.AlignCenter)
                image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
                image.setMinimumSize(120, 90)
                grid.addWidget(image, 2 + row, column, 2 if len(images) == 1 else 1, 1)
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(2, 1)
        grid.setRowStretch(3, 1)
        card_layout.addLayout(grid)
        layout.addWidget(frame, 5)

        extruder.plot = self.Plot('Extruder exit width (d1)', 'Width (mm)')
        extruder.plot.setpoint_line.set_visible(False)
        extruder.plot.setpoint_line.set_label('_nolegend_')
        extruder.plot.show_legend()
        frame, card_layout = card()
        plots = QGridLayout()
        plots.setSpacing(8)
        for index, plot in enumerate([self.diameter_plot, extruder.plot, self.motor_plot, self.temperature_plot]):
            plot.setMinimumHeight(170)
            plots.addWidget(plot, index // 2, index % 2)
        card_layout.addLayout(plots)
        layout.addWidget(frame, 6)
        return monitor

    def make_camera_panel(self, camera):
        panel = QWidget()
        panel.setObjectName('Transparent')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        filters = QGridLayout()
        filters.setHorizontalSpacing(16)
        filters.setVerticalSpacing(6)
        for index, (text, attribute) in enumerate([('Erode', 'erode_enabled'), ('Dilate', 'dilate_enabled'),
                                                   ('Gaussian blur', 'gaussian_enabled'),
                                                   ('Binary threshold', 'binary_enabled'),
                                                   ('Use binary for edges', 'use_binary_for_edges')]):
            checkbox = QCheckBox(text, panel)
            checkbox.setChecked(getattr(camera, attribute))
            if camera.camera_id == "downstream" and attribute == "use_binary_for_edges":
                checkbox.setEnabled(False)
            checkbox.toggled.connect(lambda checked, c=camera, a=attribute: setattr(c, a, checked))
            filters.addWidget(checkbox, index // 3, index % 3)
        layout.addWidget(label('Filters', 'Section'))
        layout.addLayout(filters)

        layout.addWidget(label('Edge detection', 'Section'))
        sliders = QGridLayout()
        sliders.setHorizontalSpacing(12)
        sliders.setVerticalSpacing(6)
        sliders.setColumnStretch(1, 1)
        for row, (text, attribute, low, high) in enumerate([('Canny lower', 'canny_lower', 0, 150),
                                                            ('Canny upper', 'canny_upper', 150, 500),
                                                            ('Hough threshold', 'hough_threshold', 5, 500)]):
            slider = QSlider(Qt.Horizontal)
            slider.setRange(low, high)
            slider.setValue(getattr(camera, attribute))
            if camera.camera_id == "downstream":
                slider.setEnabled(False)
                slider.setToolTip("Original bottom-camera detection uses fixed thresholds.")
            value = label(str(slider.value()), 'Value')
            value.setMinimumWidth(32)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.valueChanged.connect(lambda v, c=camera, a=attribute, l=value: (setattr(c, a, v), l.setText(str(v))))
            sliders.addWidget(label(text, 'Field'), row, 0)
            sliders.addWidget(slider, row, 1)
            sliders.addWidget(value, row, 2)
        layout.addLayout(sliders)
        if camera.camera_id == 'downstream':
            layout.addWidget(label('The bottom camera keeps the original fixed thresholds (100 / 250 / 30). '
                                   'It is the diameter feedback source.', 'Muted', wrap=True))

        layout.addWidget(label('Calibration', 'Section'))
        row = QHBoxLayout()
        row.setSpacing(8)
        reference = spinbox(0.001, 100, 0.94, 3, 0.01)
        row.addWidget(label('Reference wire (mm)', 'Field'))
        row.addWidget(reference)
        row.addStretch(1)
        calibrate = QPushButton('Calibrate this camera')
        calibrate.clicked.connect(lambda checked=False, c=camera, r=reference: c.calibrate(r.value()))
        row.addWidget(calibrate)
        layout.addLayout(row)
        if camera.camera_id == 'extruder_exit':
            layout.addWidget(label('Cut-end tracking (always on)', 'Section'))
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(0, 1)
            for row_index, (text, attribute, maximum, decimals) in enumerate([
                    ('ROI left (%)', 'end_left', 100, 1),
                    ('ROI right (%)', 'end_right', 100, 1),
                    ('White-pixel brightness threshold', 'end_threshold', 255, 0),
                    ('Maximum end speed (pixels/s)', 'end_max_speed', 10000, 1),
                    ('Vertical mm/pixel (0 = uncalibrated)', 'end_scale', 100, 6)]):
                control = spinbox(0, maximum, getattr(camera, attribute), decimals,
                                  0.0001 if attribute == 'end_scale' else 1)
                control.setMinimumWidth(130)
                control.valueChanged.connect(lambda value, a=attribute: setattr(camera, a, value))
                grid.addWidget(label(text, 'Field'), row_index, 0)
                grid.addWidget(control, row_index, 1)
                if attribute == 'end_scale':
                    camera.on_end_scale_changed = control.setValue
            layout.addLayout(grid)
            row = QHBoxLayout()
            row.setSpacing(8)
            same = QPushButton('Vertical = horizontal mm/px')
            same.setToolTip('Square-pixel assumption: copy this camera\'s horizontal calibration.')
            same.clicked.connect(lambda checked=False: camera.use_horizontal_scale())
            vertical = QPushButton('Calibrate vertical (wire horizontal)')
            vertical.setToolTip('Uses the reference wire diameter above. Check the status line for vertical/horizontal.')
            vertical.clicked.connect(lambda checked=False, r=reference: camera.calibrate_vertical(r.value()))
            row.addWidget(same, 1)
            row.addWidget(vertical, 1)
            layout.addLayout(row)
            snapshot = QPushButton('Save full-resolution calibration image to Desktop')
            snapshot.clicked.connect(lambda: self.save_calibration_image(camera))
            layout.addWidget(snapshot)
            layout.addWidget(label('Tracks the top row with 3 adjacent white pixels inside the green strip. '
                                   'Use a dark background. The end position in mm feeds the stick speed v1.',
                                   'Muted', wrap=True))
        layout.addStretch(1)
        return panel

    # Live model -------------------------------------------------------------------------------------------

    def live_state(self, now):
        """Model inputs and predictions at `now` (Database.elapsed() time); safe to call from any thread."""
        extruder_running = self.device_started or self.extruder_enabled or self.heater_open_loop_enabled
        extruder_rpm = self.extrusion_motor_speed.value() if extruder_running else 0.0
        return estimate(self.live, now, extruder_rpm, self.model_settings)

    def set_auto_diameter_control(self, enabled):
        if enabled:
            now = Database.elapsed()
            measured = self.live.median('spool_rpm', now - 1.0, now)
            start = measured if self.dc_motor_close_loop_enabled and measured is not None else self.motor_setpoint.value()
            # Reset before enabling so the spooler never reads a stale trim or setpoint.
            self.diameter_control.reset(start, now)
            self.diameter_control_enabled = True
        else:
            self.diameter_control_enabled = False
            if self.diameter_control.setpoint is not None:
                self.motor_setpoint.setValue(self.diameter_control.setpoint)
        self.motor_setpoint.setEnabled(not enabled)
        self.update_readout()

    # Run -------------------------------------------------------------------------------------------------

    def current_temperature(self):
        """Latest filtered temperature, or None when the heater loop has not reported recently."""
        reading = self.measured_temperature
        if reading is None:
            return None
        timestamp, value = reading
        return value if Database.elapsed() - timestamp <= self.TEMPERATURE_FRESH_S else None

    def set_run_heater(self, on):
        self.heater_enabled = on
        if not on:
            # Stopping a run turns every heater mode off, including the manual ones.
            self.device_started = False
            self.heater_open_loop_enabled = False

    def set_run_motion(self, on):
        """Extruder stepper and spool together; the spool keeps its manual or automatic mode."""
        if on and self.diameter_control_enabled:
            self.diameter_control.resume(Database.elapsed())
        self.extruder_enabled = on
        self.dc_motor_close_loop_enabled = on
        if not on:
            self.device_started = False
            self.dc_motor_open_loop_enabled = False

    def start_run(self):
        if not self.hardware_ready:
            self.show_message("Hardware unavailable", self.hardware_status)
            return
        if self.heater_open_loop_enabled or self.dc_motor_open_loop_enabled:
            QMessageBox.warning(self.app.activeWindow(), "Control Error",
                                "Stop the open-loop heater and spool modes on the Advanced tab first.")
            return
        self.run_control.start()
        self.refresh_run_panel()

    def toggle_pause_run(self):
        self.run_control.toggle_pause()
        self.refresh_run_panel()

    def stop_run(self):
        self.run_control.stop()
        self.refresh_run_panel()

    def update_run(self):
        self.run_control.tick()
        self.refresh_run_panel()

    def prompt_save_run(self, reason):
        self.refresh_run_panel()
        dialog = RunStoppedDialog(self.window, reason, self.csv_filename.text())
        if dialog.exec_() == QDialog.Accepted:
            self.csv_filename.setText(dialog.name.text())
            self.set_download_csv()

    def refresh_run_panel(self):
        run = self.run_control
        active, paused = run.active, run.state == PAUSED
        self.run_phase.setText(run.phase_text())
        self.run_detail.setText(run.detail_text())
        self.run_button.setVisible(not active)
        self.pause_button.setVisible(active)
        self.stop_run_button.setVisible(active)
        self.set_running(self.pause_button, paused, 'Pause run', 'Resume run', None, 'primary')
        self.set_pill(self.run_pill, *run.pill())
        for widget in (self.spool_button, self.heater_button, self.recording_button,
                       self.heater_open_loop_button, self.dc_motor_open_loop_button):
            widget.setEnabled(not active)
        self.set_running(self.spool_button, self.dc_motor_close_loop_enabled, 'Start spool', 'Stop spool', None)
        self.set_running(self.heater_button, self.device_started, 'Start heater + extruder',
                         'Stop heater + extruder', None)
        self.set_running(self.recording_button, self.camera_feedback_enabled, 'Start recording', 'Stop recording', None)
        self.set_running(self.heater_open_loop_button, self.heater_open_loop_enabled,
                         'Start heater open loop', 'Stop heater open loop', None)
        self.set_running(self.dc_motor_open_loop_button, self.dc_motor_open_loop_enabled,
                         'Start spool open loop', 'Stop spool open loop', None)

    def update_readout(self, now=None):
        now = Database.elapsed() if now is None else now
        state = self.live_state(now)
        r = self.readout
        r['d2'].setText(number(state.d2, 3, 'mm'))
        r['d2_predicted'].setText(number(state.d2_predicted, 3, 'mm'))
        error = state.d2_error
        r['d2_error'].setText(DASH if error is None else f'{error * 100:+.1f} %')
        tone = '' if error is None else '#15803d' if abs(error) <= 0.05 else '#b45309'
        r['d2_error'].setStyleSheet(f'color: {tone};' if tone else '')
        r['v1'].setText(number(state.v1, 3, 'mm/s'))
        r['v1_detail'].setText(state.v1_source or 'no cut-end track or extruder RPM')
        r['d1'].setText(number(state.d1, 2, 'mm'))
        r['d1_detail'].setText(state.d1_source)
        r['v2'].setText(f'model {number(state.v2_model, 2)}  \u00b7  spool {number(state.v2_spool, 2)} mm/s')
        speed_error = state.speed_error
        r['v2_detail'].setText('' if speed_error is None else f'model vs spool {speed_error * 100:+.1f} %')
        automatic = self.diameter_control_enabled
        setpoint = self.diameter_control.setpoint if automatic else self.motor_setpoint.value()
        r['spool_rpm'].setText(f'{number(state.spool_rpm, 1, "RPM")} measured')
        detail = f'setpoint {number(setpoint, 1)}'
        if state.v1 and state.d1:
            feedforward = self.diameter_control.feedforward(self.target_diameter.value(), state.v1, state.d1)
            detail += f'  \u00b7  model {feedforward:.1f} RPM'
        r['spool_rpm_detail'].setText(detail)
        if automatic:
            status = self.diameter_control.status
            if not self.dc_motor_close_loop_enabled:
                status += ' (start the spool to apply)'
        else:
            status = 'Auto diameter control off: the spool follows the setpoint.'
        r['status'].setText(status)
        self.set_pill(self.mode_pill, 'Auto diameter' if automatic else 'Manual spool', 'good' if automatic else '')
        self.set_pill(self.recording_pill, 'Recording' if self.camera_feedback_enabled else 'Not recording',
                      'warn' if self.camera_feedback_enabled else '')
        self.set_pill(self.hardware_pill, 'Hardware ready' if self.hardware_ready else 'Hardware offline',
                      'good' if self.hardware_ready else 'warn')
        return state

    @staticmethod
    def set_pill(pill, text, tone):
        pill.setText(text)
        if pill.property('tone') != tone:
            pill.setProperty('tone', tone)
            repolish(pill)

    def save_model_settings(self):
        try:
            for attribute, key, *_ in SETTINGS:
                Database.update_calibration_data(key, str(getattr(self.model_settings, attribute)))
        except OSError as error:
            self.model_settings_status.setText(f'Could not save: {error}')
            return
        self.model_settings_status.setText('Saved to calibration.local.yaml')

    def load_model_settings(self):
        saved = ModelSettings.load(Database.get_calibration_data)
        for attribute, *_ in SETTINGS:
            # Update in place: the diameter controller holds a reference to this object.
            setattr(self.model_settings, attribute, getattr(saved, attribute))
            self.model_setting_inputs[attribute].setValue(getattr(saved, attribute))
        self.model_settings_status.setText('Loaded saved settings')

    # Cameras ----------------------------------------------------------------------------------------------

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
        self.hardware_label.setText(self.hardware_status + "  |  " + self.spooler_status)
        for camera in self.cameras:
            camera.camera_loop()
        self.camera_summary.setText('  |  '.join(
            f"{camera.config['label']}: {camera.status_label.text()}" for camera in self.cameras))

    def stop_cameras(self):
        self.camera_timer.stop()
        self.readout_timer.stop()
        self.run_timer.stop()
        for camera in self.cameras:
            camera.stop()

    # Controls ---------------------------------------------------------------------------------------------

    def update_temperature_slider_label(self, value) -> None:
        self.target_temperature_label.setText(f"{value} \u00b0C")

    def update_fan_slider_label(self, value) -> None:
        self.fan_duty_cycle_label.setText(f"{value} %")

    @staticmethod
    def set_running(widget, running, start_text, stop_text, idle_variant='primary', running_variant='destructive'):
        widget.setText(stop_text if running else start_text)
        variant = running_variant if running else idle_variant
        if widget.property('variant') != variant:
            widget.setProperty('variant', variant)
            repolish(widget)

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
        self.set_running(self.heater_open_loop_button, self.heater_open_loop_enabled,
                         'Start heater open loop', 'Stop heater open loop', None)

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
        self.set_running(self.dc_motor_open_loop_button, self.dc_motor_open_loop_enabled,
                         'Start spool open loop', 'Stop spool open loop', None)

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
        self.set_running(self.spool_button, self.dc_motor_close_loop_enabled, 'Start spool', 'Stop spool', None)

    def set_camera_feedback(self) -> None:
        self.set_recording(not self.camera_feedback_enabled)

    def set_recording(self, enabled) -> None:
        """Camera rows are logged only while enabled; data already recorded is kept."""
        self.camera_feedback_enabled = enabled
        for camera in self.cameras:
            camera.previous_time = None
            camera.end_tracker.reset()
        self.set_running(self.recording_button, self.camera_feedback_enabled, 'Start recording', 'Stop recording', None)
        self.update_readout()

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
        self.device_started = not self.device_started
        self.set_running(self.heater_button, self.device_started, 'Start heater + extruder',
                         'Stop heater + extruder', None)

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
            detail += '\nNO END POSITIONS SAVED. Start camera recording and verify the red line follows the end.'
        self.show_message('Export complete', f'Saved to Desktop:\n{output}\n{output.with_name(output.stem + "_cameras.csv")}\n\n{detail}')

    def show_message(self, title: str, message: str) -> None:
        self.messages.message.emit(title, message)

    class Plot(FigureCanvas):
        requested_update = pyqtSignal(float, float, float)
        def __init__(self, title: str, y_label: str) -> None:
            self.figure = Figure(figsize=(4, 2.4), facecolor='#ffffff')
            self.figure.subplots_adjust(left=0.15, bottom=0.2, right=0.97, top=0.87)
            self.axes = self.figure.add_subplot(111)
            super(UserInterface.Plot, self).__init__(self.figure)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.axes.set_title(title, loc='left', fontsize=9, color=FOREGROUND, fontweight='bold')
            self.axes.set_xlabel("Time (s)", fontsize=8, color=MUTED)
            self.axes.set_ylabel(y_label, fontsize=8, color=MUTED)
            self.axes.tick_params(labelsize=7, colors=MUTED, length=0, pad=4)
            for side in ('top', 'right'):
                self.axes.spines[side].set_visible(False)
            for side in ('left', 'bottom'):
                self.axes.spines[side].set_color(BORDER)
            self.axes.grid(True, color=SUBTLE, linewidth=0.8)
            self.axes.set_axisbelow(True)
            self.progress_line, = self.axes.plot([], [], lw=1.6, color=PRIMARY, label='Measured')
            self.setpoint_line, = self.axes.plot([], [], lw=1.2, color='#ef4444', linestyle='--', label='Target')
            self.show_legend()
            self.x_data = []
            self.y_data = []
            self.setpoint_data = []
            self.pending_lock = threading.Lock()
            self.pending_sample = None
            self.render_timer = QTimer(self)
            self.render_timer.timeout.connect(self.render_latest)
            self.render_timer.start(500)

        def show_legend(self):
            # Legend sits beside the left-aligned title, outside the data area.
            self.axes.legend(fontsize=7, frameon=False, loc='lower right', bbox_to_anchor=(1.0, 1.0),
                             ncol=2, borderaxespad=0.2, handlelength=1.6)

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
        self.readout_timer.start()
        self.run_timer.start()
        self.app.aboutToQuit.connect(self.stop_cameras)
        self.window.show()
        self.app.exec_()

"""Run phases for the one-button workflow: idle -> heating -> running <-> paused -> stopped.

No Qt or GPIO imports. The dashboard calls tick() from a GUI timer, and the callbacks only set the
flags the hardware thread already polls, so the controller itself never touches hardware.
"""
import math

IDLE, HEATING, RUNNING, PAUSED, STOPPED = 'idle', 'heating', 'running', 'paused', 'stopped'
ACTIVE = (HEATING, RUNNING, PAUSED)

TEMPERATURE_BAND_C = 20.0   # extruder and spool start once |T - setpoint| <= this
LOST_DETECTION_S = 5.0      # seconds without a valid diameter before the run stops

# Keys match LiveSignals names; labels are used in the stop message.
CAMERAS = (('d2', 'Bottom camera'), ('d1', 'Extruder-exit camera'))


def cameras_that_stop_the_run(silent):
    """The auto-stop rule, in one place: the run stops when EITHER camera has been silent.

    `silent` lists the camera keys with no valid diameter for LOST_DETECTION_S. To stop only when
    BOTH cameras lose the fiber, return `list(silent) if len(silent) == len(CAMERAS) else []`.
    """
    return list(silent)


def within_band(temperature, setpoint, band=TEMPERATURE_BAND_C):
    if temperature is None or setpoint is None:
        return False
    if not (math.isfinite(temperature) and math.isfinite(setpoint)):
        return False
    return abs(temperature - setpoint) <= band


def _degrees(value):
    return '\u2014' if value is None or not math.isfinite(value) else f'{value:.0f}'


class RunController:
    """Inputs (all callables): clock() -> seconds, temperature() -> measured C or None,
    setpoint() -> C, last_detection(key) -> timestamp of the camera's latest valid diameter or None.

    Outputs: set_heater(bool), set_motion(bool) for the extruder stepper and spool together,
    set_recording(bool), and on_stopped(reason) where reason is None for a manual stop.
    """

    def __init__(self, clock, temperature, setpoint, last_detection,
                 set_heater, set_motion, set_recording, on_stopped):
        self.clock = clock
        self.temperature = temperature
        self.setpoint = setpoint
        self.last_detection = last_detection
        self.set_heater = set_heater
        self.set_motion = set_motion
        self.set_recording = set_recording
        self.on_stopped = on_stopped
        self.state = IDLE
        self.stop_reason = None
        self.running_since = None
        self.armed = False

    @property
    def active(self):
        return self.state in ACTIVE

    def start(self):
        if self.active:
            return False
        self.stop_reason = None
        self.set_motion(False)
        self.set_heater(True)
        self.set_recording(True)
        self._enter(HEATING)
        self.tick()
        return True

    def pause(self):
        if self.state not in (HEATING, RUNNING):
            return False
        self.set_motion(False)
        self.set_recording(False)
        self._enter(PAUSED)
        return True

    def resume(self):
        if self.state != PAUSED:
            return False
        self.set_recording(True)
        self._enter(HEATING)
        self.tick()
        return True

    def toggle_pause(self):
        return self.resume() if self.state == PAUSED else self.pause()

    def stop(self, reason=None):
        if not self.active:
            return False
        self.set_motion(False)
        self.set_recording(False)
        self.set_heater(False)
        self.stop_reason = reason
        self._enter(STOPPED)
        self.on_stopped(reason)
        return True

    def tick(self):
        """Advance the phase; call a few times a second from the GUI thread."""
        now = self.clock()
        if self.state == HEATING and within_band(self.temperature(), self.setpoint()):
            self.set_motion(True)
            self._enter(RUNNING)
            self.running_since = now
        elif self.state == RUNNING:
            lost = self.lost_cameras(now)
            if lost:
                names = ' and '.join(label for key, label in CAMERAS if key in lost)
                self.stop(f'{names} lost the fiber for {LOST_DETECTION_S:g} s')
        return self.state

    def lost_cameras(self, now):
        """Camera keys that stop the run now; empty until both cameras have seen the fiber in this Running phase."""
        last = {key: self.last_detection(key) for key, _label in CAMERAS}
        if not self.armed:
            self.armed = all(t is not None and t >= self.running_since for t in last.values())
            if not self.armed:
                return []
        silent = [key for key, t in last.items() if t is None or now - t >= LOST_DETECTION_S]
        return cameras_that_stop_the_run(silent)

    def _enter(self, state):
        self.state = state
        self.armed = False
        self.running_since = None

    # Display text ---------------------------------------------------------------------------------------

    def phase_text(self):
        if self.state == HEATING:
            return f'Heating ({_degrees(self.temperature())} \u00b0C / {_degrees(self.setpoint())} \u00b0C)'
        return {IDLE: 'Ready', RUNNING: 'Running', PAUSED: 'Paused', STOPPED: 'Run stopped'}[self.state]

    def detail_text(self):
        band = f'{TEMPERATURE_BAND_C:g} \u00b0C'
        if self.state == IDLE:
            return (f'Start run records both cameras and heats to the setpoint. The extruder and spool '
                    f'start once the temperature is within {band}.')
        if self.state == HEATING:
            return f'Recording. The extruder and spool start once the temperature is within {band} of the setpoint.'
        if self.state == RUNNING:
            if self.armed:
                return f'Auto-stop armed: the run stops if a camera loses the fiber for {LOST_DETECTION_S:g} s.'
            return 'Auto-stop arms once both cameras have measured the fiber.'
        if self.state == PAUSED:
            return (f'Extruder, spool and recording paused. The heater holds {_degrees(self.setpoint())} \u00b0C. '
                    f'Resume restarts them once the temperature is within {band}.')
        return (self.stop_reason + '. ' if self.stop_reason else '') + 'Heater, extruder, spool and recording are off.'

    def pill(self):
        """Header pill text and tone ('good', 'warn' or '')."""
        if self.state == HEATING:
            return f'Heating {_degrees(self.temperature())}/{_degrees(self.setpoint())} \u00b0C', 'warn'
        return {IDLE: ('Run idle', ''), RUNNING: ('Running', 'good'), PAUSED: ('Paused', 'warn'),
                STOPPED: ('Run stopped', '')}[self.state]

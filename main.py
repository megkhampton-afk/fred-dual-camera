"""Main file to run the FrED device"""
import threading
import time
import argparse
from database import Database
from user_interface import UserInterface

def control_step(gui: UserInterface, fan, spooler, extruder, current_time: float) -> None:
    """One pass of the hardware loop; every decision comes from flags set on the GUI thread."""
    if gui.start_motor_calibration:
        spooler.calibrate()
        gui.start_motor_calibration = False

    # DC Motor Control Logic
    if gui.dc_motor_open_loop_enabled and not gui.dc_motor_close_loop_enabled:
        spooler.dc_motor_open_loop_control(current_time)
    elif gui.dc_motor_close_loop_enabled and not gui.dc_motor_open_loop_enabled:
        spooler.dc_motor_close_loop_control(current_time)
    else:
        spooler.hold_stopped()

    # Heater Control Logic: the manual heater + extruder button (device_started) runs both;
    # a run heats first (heater_enabled) and adds the stepper later (extruder_enabled).
    if gui.device_started or gui.heater_enabled:
        extruder.temperature_control_loop(current_time)
        if gui.device_started or gui.extruder_enabled:
            extruder.stepper_control_loop(current_time)
        else:
            extruder.stop_stepper()
    elif gui.heater_open_loop_enabled:
        extruder.temperature_open_loop_control(current_time)
        extruder.stepper_control_loop(current_time)
    else:
        extruder.heater_off()
        extruder.stop_stepper()

    # Fan controls is always on
    fan.control_loop(current_time)


def hardware_control(gui: UserInterface, stop_event: threading.Event) -> None:
    """Thread to handle hardware control"""
    fan = spooler = extruder = None
    GPIO = None
    gui.hardware_ready = False
    try:
        import RPi.GPIO as GPIO
        from fan import Fan
        from spooler import Spooler
        from extruder import Extruder
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        fan = Fan(gui)
        spooler = Spooler(gui)
        extruder = Extruder(gui)
        
        fan.start(50) # Start fan at 50% duty cycle
        spooler.start(1000, 0)
        gui.hardware_ready = True
        gui.hardware_status = "Hardware initialized"
    except Exception as e:
        gui.hardware_status = f"Hardware startup failed: {type(e).__name__}: {e}"
        print(gui.hardware_status, flush=True)
        gui.show_message("Error while starting the device", str(e))
        for device in (fan, spooler, extruder):
            if device is not None:
                device.stop()
        if GPIO is not None:
            GPIO.cleanup()
        return

    while not stop_event.is_set():
        try:
            current_time = Database.elapsed()
            Database.time_readings.append(current_time)
            control_step(gui, fan, spooler, extruder, current_time)
            stop_event.wait(0.05)
        except Exception as e:
            gui.hardware_ready = False
            gui.hardware_status = f"Hardware loop failed: {e}"
            print(gui.hardware_status, flush=True)
            gui.show_message("Error in hardware control loop",
                             "Please restart the program.")
            fan.stop()
            spooler.stop()
            extruder.stop()
            break

    gui.hardware_ready = False
    for device in (fan, spooler, extruder):
        device.stop()
    GPIO.cleanup()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='FrED dual-camera dashboard')
    parser.add_argument('--cameras-only', action='store_true',
                        help='Run dashboard/cameras without initializing motors, heater, or GPIO')
    args = parser.parse_args()
    print('Starting FrED Device...')
    ui = UserInterface()
    stop_event = threading.Event()
    hardware_thread = None
    if not args.cameras_only:
        hardware_thread = threading.Thread(target=hardware_control, args=(ui, stop_event))
        hardware_thread.start()
    else:
        ui.hardware_status = 'Cameras-only mode: hardware disabled'
        ui.window.setWindowTitle('MIT FrED â€” cameras only (hardware controls inactive)')
    ui.app.aboutToQuit.connect(stop_event.set)
    try:
        ui.start_gui()
    except KeyboardInterrupt:
        ui.stop_cameras()
    finally:
        stop_event.set()
        if hardware_thread is not None:
            hardware_thread.join()
    print('FrED Device Closed.')

from end_tracker import FIELDS as END_FIELDS
from live_model import LIVE_FIELDS
import yaml
import csv
import json
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

class Database():
    """Class to store the raw data and generate the CSV file"""
    root = Path(__file__).resolve().parent
    start_monotonic = time.monotonic()
    run_id = str(uuid.uuid4())
    run_started_utc = datetime.now(timezone.utc).isoformat()
    camera_samples = []

    @classmethod
    def elapsed(cls):
        return time.monotonic() - cls.start_monotonic

    @classmethod
    def record_camera(cls, config, timestamp, unix_timestamp, dt, pixels, diameter,
                      coefficient, status, target, settings, tracking=None):
        cls.camera_samples.append({
            **{field: (tracking or {}).get(field) for field in END_FIELDS},
            'run_id': cls.run_id, 'run_started_utc': cls.run_started_utc,
            'camera_id': config['id'], 'camera_label': config['label'],
            'camera_source': config['source'], 'position_mm': config.get('position_mm'),
            'timestamp_s': timestamp, 'frame_received_unix_s': unix_timestamp,
            'dt_s': dt, 'width_px': pixels, 'diameter_mm': diameter,
            'mm_per_pixel': coefficient if coefficient > 0 else None,
            'status': status,
            'target_diameter_mm': target if config['id'] == 'downstream' else None,
            'processing_settings': json.dumps(settings, sort_keys=True),
        })
        # Existing diameter consumers continue to receive ONLY valid downstream data.
        if config['id'] == 'downstream' and diameter is not None:
            cls.camera_timestamps.append(timestamp)
            cls.diameter_delta_time.append(dt if dt is not None else 0.0)
            cls.diameter_readings.append(diameter)
            cls.diameter_setpoint.append(target)

    @classmethod
    def export_camera_csv(cls, filename):
        fields = ['run_id', 'run_started_utc', 'camera_id', 'camera_label',
                  'camera_source', 'position_mm', 'timestamp_s', 'frame_received_unix_s',
                  'dt_s', 'width_px', 'diameter_mm', 'mm_per_pixel', 'status',
                  'target_diameter_mm', 'processing_settings'] + END_FIELDS
        with open(filename, 'w', newline='', encoding='utf-8') as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(list(cls.camera_samples))

    time_readings = []
    
    temperature_timestamps = []  # For future temperature measurements
    temperature_delta_time = []
    temperature_readings = []
    temperature_filtered = []
    temperature_setpoint = []
    temperature_dutycycle = []
    temperature_kp = []
    temperature_ki = []
    temperature_kd = []

    extruder_motor_timestamps = []
    extruder_motor_rpm = []
    
    camera_timestamps = []  # Timestamps for diameter measurements
    diameter_delta_time = []
    diameter_readings = []
    diameter_setpoint = []

    spooler_timestamps = []  # For future spooler measurements
    spooler_delta_time = []
    spooler_readings = []
    spooler_setpoint = []
    spooler_dutycycle = []
    spooler_kp = []
    spooler_ki = []
    spooler_kd = []

    fan_timestamps = []
    fan_delta_time = []
    fan_duty_cycle = []

    live_rows = []  # live_model.live_log_row rows, written as LIVE MODEL DATA

    @classmethod
    def record_live(cls, row):
        cls.live_rows.append(row)

    @classmethod
    def generate_csv(cls, filename: str) -> None:
        """Generate a CSV file with the data"""
        filename = str(filename)
        if not filename.lower().endswith('.csv'):
            filename += '.csv'
        cls.export_camera_csv(str(Path(filename).with_suffix('')) + '_cameras.csv')
        with open(filename, mode='w', newline='', encoding='utf-8') as file:
            writer = csv.writer(file)
        
            # Obtener el tiempo total de ejecución
            # total_time = cls.time_readings[-1] if cls.time_readings else 0
            
            # Temperature Table con timestamps reales
            writer.writerow(["TEMPERATURE DATA"])
            writer.writerow(["Timestamp (s)", 
                             "dt (s)", 
                             "Temperature (C)",
                             "Temperature filtered (C)", 
                             "Temperature setpoint (C)", 
                             "Temperature Duty Cycle %", 
                             "Temperature Kp",
                             "Temperature Ki", 
                             "Temperature Kd"])
            
            temp_samples = len([x for x in cls.temperature_readings if x != ""])
            for i in range(temp_samples):
                row = [f"{cls.temperature_timestamps[i]:.3f}" if i < len(cls.temperature_timestamps) else "",
                        f"{cls.temperature_delta_time[i]:.3f}" if i < len(cls.temperature_delta_time) else "",
                        cls.temperature_readings[i] if i < len(cls.temperature_readings) else "",
                        cls.temperature_filtered[i] if i < len(cls.temperature_filtered) else "",
                        cls.temperature_setpoint[i] if i < len(cls.temperature_setpoint) else "",
                        cls.temperature_dutycycle[i] if i < len(cls.temperature_dutycycle) else "",
                        cls.temperature_kp[i] if i < len(cls.temperature_kp) else "",
                        cls.temperature_ki[i] if i < len(cls.temperature_ki) else "",
                        cls.temperature_kd[i] if i < len(cls.temperature_kd) else ""]
                writer.writerow(row)

            
            
            # Separadores entre tablas
            writer.writerow([])
            writer.writerow([])
            
            # Extruder Motor Table with actual timestamps
            writer.writerow(["EXTRUDER MOTOR DATA"])
            writer.writerow(["Timestamp (s)", 
                             "Extruder RPM",])
        
            extruder_motor_samples = len(cls.extruder_motor_timestamps)
            for i in range(extruder_motor_samples):
                row = [f"{cls.extruder_motor_timestamps[i]:.3f}" if i < len(cls.extruder_motor_timestamps) else "",
                      cls.extruder_motor_rpm[i] if i < len(cls.extruder_motor_rpm) else ""]
                writer.writerow(row)

            


            # Separadores entre tablas
            writer.writerow([])
            writer.writerow([])
            
            # Cooling Table with actual timestamps
            writer.writerow(["COOLING DATA"])
            writer.writerow(["Timestamp (s)",
                             "dt (s)",  
                             "Fan Duty Cycle %",])
        
            fan_samples = len(cls.fan_timestamps)
            for i in range(fan_samples):
                row = [f"{cls.fan_timestamps[i]:.3f}" if i < len(cls.fan_timestamps) else "",
                        f"{cls.fan_delta_time[i]:.3f}" if i < len(cls.fan_delta_time) else "",
                        cls.fan_duty_cycle[i] if i < len(cls.fan_duty_cycle) else ""]
                writer.writerow(row)




            # Separadores entre tablas
            writer.writerow([])
            writer.writerow([])
            
            # Diameter Table with actual timestamps
            writer.writerow(["DIAMETER DATA"])
            writer.writerow(["Timestamp (s)", 
                             "dt (s)",
                             "Diameter (mm)",
                             "Diameter setpoint (mm)"])
        
            diameter_samples = len(cls.diameter_readings)
            for i in range(diameter_samples):
                row = [f"{cls.camera_timestamps[i]:.3f}" if i < len(cls.camera_timestamps) else "",
                       f"{cls.diameter_delta_time[i]:.3f}" if i < len(cls.diameter_delta_time) else "",
                      cls.diameter_readings[i] if i < len(cls.diameter_readings) else "",
                      cls.diameter_setpoint[i] if i < len(cls.diameter_setpoint) else ""]
                writer.writerow(row)
            



            # Separadores entre tablas
            writer.writerow([])
            writer.writerow([])
            
            # SPOOLER Motor Table
            writer.writerow(["SPOOLER DATA"])
            writer.writerow(["Timestamp (s)",
                             "dt (s)",  
                             "Spooler RPM",
                             "Spooler setpoint (RPM)", 
                             "Spooler Duty Cycle %", 
                             "Spooler Kp", 
                             "Spooler Ki", 
                             "Spooler Kd"])
            
            motor_samples = len([x for x in cls.spooler_readings if x != ""])
            for i in range(motor_samples):
                row = [f"{cls.spooler_timestamps[i]:.3f}" if i < len(cls.spooler_timestamps) else "",
                       f"{cls.spooler_delta_time[i]:.3f}" if i < len(cls.spooler_delta_time) else "",
                      cls.spooler_readings[i] if i < len(cls.spooler_readings) else "",
                      cls.spooler_setpoint[i] if i < len(cls.spooler_setpoint) else "",
                      cls.spooler_dutycycle[i] if i < len(cls.spooler_dutycycle) else "",
                      cls.spooler_kp[i] if i < len(cls.spooler_kp) else "",  
                      cls.spooler_ki[i] if i < len(cls.spooler_ki) else "",  
                      cls.spooler_kd[i] if i < len(cls.spooler_kd) else ""]  
                writer.writerow(row)

            writer.writerow([])
            writer.writerow([])
            # Live predicted-vs-measured values and every automatic spool decision.
            writer.writerow(["LIVE MODEL DATA"])
            writer.writerow(LIVE_FIELDS)
            writer.writerows(list(cls.live_rows))
        print(f"CSV file {filename} generated.")



    @classmethod
    def get_calibration_data(cls, field: str) -> float:
        data = yaml.safe_load((cls.root / 'calibration.yaml').read_text(encoding='utf-8')) or {}
        local = cls.root / 'calibration.local.yaml'
        if local.exists():
            data.update(yaml.safe_load(local.read_text(encoding='utf-8')) or {})
        return float(data.get(field, -1))

    @classmethod
    def update_calibration_data(cls, field: str, value: str) -> None:
        path = cls.root / 'calibration.local.yaml'
        data = yaml.safe_load(path.read_text(encoding='utf-8')) if path.exists() else {}
        data = data or {}
        data[field] = float(value)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(yaml.safe_dump(data), encoding='utf-8')
        temporary.replace(path)

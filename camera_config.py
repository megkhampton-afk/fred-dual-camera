"""Machine-local camera configuration, with stable station identities."""
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent


def load_cameras():
    path = ROOT / 'cameras.local.yaml'
    if not path.exists():
        path = ROOT / 'cameras.yaml'
    cameras = yaml.safe_load(path.read_text(encoding='utf-8'))['cameras']
    if len(cameras) != 2 or {c['id'] for c in cameras} != {'downstream', 'extruder_exit'}:
        raise ValueError('Configure exactly the downstream and extruder_exit stations.')
    sources = []
    keys = []
    for camera in cameras:
        source = camera['source']
        if isinstance(source, bool) or not isinstance(source, (str, int)):
            raise ValueError('Camera source must be an integer or device path.')
        if isinstance(source, str) and source.isdecimal():
            source = camera['source'] = int(source)
        if camera.get('enabled', True):
            sources.append(source)
        keys.append(camera['calibration_key'])
    if len(set(sources)) != len(sources) or len(set(keys)) != len(keys):
        raise ValueError('Each camera needs a different source and calibration key.')
    return sorted(cameras, key=lambda c: c['id'] != 'downstream')

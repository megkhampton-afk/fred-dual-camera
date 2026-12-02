"""Read-only camera diagnostics; run with the dashboard and other camera apps closed."""
import argparse
import glob
import os
from pathlib import Path
import subprocess
import sys
from camera_config import load_cameras


def probe(source):
    import cv2
    source = int(source) if source.isdecimal() else source
    capture = cv2.VideoCapture(source)
    try:
        if not capture.isOpened():
            print('OPEN FAILED: device missing, inaccessible, busy, or unsupported.', flush=True)
            return 1
        print('Opened with backend:', capture.getBackendName(), flush=True)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        for _ in range(5):
            success, frame = capture.read()
            if success and frame is not None:
                print(f'PASS: received {frame.shape[1]} x {frame.shape[0]} frame.', flush=True)
                return 0
        print('READ FAILED: opened device but received no frames. Check format, USB connection/bandwidth, or another camera app.', flush=True)
        return 1
    finally:
        capture.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', help='Test just one index or device path')
    parser.add_argument('--probe', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe is not None:
        return probe(args.probe)
    print('Close FrED and all other camera applications before running this check.')
    print('Python:', sys.executable)
    print('Each device is tested separately; no images are saved or hardware outputs initialized.')
    if sys.platform.startswith('linux'):
        nodes = sorted(glob.glob('/dev/video*'))
        print('\nVideo nodes:', ', '.join(nodes) or '(none)')
        for directory in ('/dev/v4l/by-id', '/dev/v4l/by-path'):
            for path in sorted(glob.glob(directory + '/*')):
                print(f'  {path} -> {os.path.realpath(path)}')
        for node in nodes:
            print(f'  {node}: read/write access={os.access(node, os.R_OK | os.W_OK)}')
        try:
            result = subprocess.run(['v4l2-ctl', '--list-devices'], capture_output=True, text=True, timeout=5)
            print(result.stdout or result.stderr)
        except FileNotFoundError:
            print('Optional v4l2-ctl is not installed; continuing without it.')
        except subprocess.TimeoutExpired:
            print('v4l2-ctl timed out; continuing.')
    if args.source is not None:
        sources = [('requested', args.source)]
    else:
        cameras = load_cameras()
        sources = [(camera['label'], str(camera['source'])) for camera in cameras if camera.get('enabled', True)]
        if sys.platform.startswith('linux'):
            # Also discover alternate video nodes, including ones not in the config.
            configured = {os.path.realpath('/dev/video' + source if source.isdecimal() else source)
                          for _, source in sources}
            sources.extend(('discovered', node) for node in nodes if os.path.realpath(node) not in configured)
    failures = 0
    for label, source in sources:
        print(f'\n[{label}] source={source}', flush=True)
        try:
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--probe', source], timeout=10)
            failures += result.returncode != 0
        except subprocess.TimeoutExpired:
            print('TIMEOUT: camera driver did not respond within 10 seconds.')
            failures += 1
    print('\nA failed discovered node may be a metadata-only node, not a broken camera.')
    print('Set the working bottom-camera source under downstream in cameras.local.yaml;')
    print('set the other working source under extruder_exit. Verify roles by covering each lens.')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())

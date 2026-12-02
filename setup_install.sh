#!/bin/bash
# Raspberry Pi OS with a desktop. Reuse distro Qt/OpenCV builds on ARM.
set -euo pipefail
cd "$(dirname "$0")"
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip python3-pyqt5 python3-opencv \
  python3-numpy python3-matplotlib python3-yaml python3-spidev python3-rpi.gpio v4l-utils
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install 'adafruit-blinka==8.67.0' 'adafruit-circuitpython-mcp3xxx==1.4.22'
printf '\nSetup complete. Run bash start_fred.sh --cameras-only to check both cameras first.\n'

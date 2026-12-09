"""Vertical mm/pixel for a camera whose horizontal mm/pixel is already calibrated.

Square pixels make vertical = horizontal, but a cheap USB camera can deliver 640x480 by
squeezing a 16:9 sensor image, which makes pixels non-square. These checks measure the
pixel aspect ratio from an image at the SAME capture resolution and position used for
tracking, so the vertical scale follows from the horizontal calibration:

  round object (any size):      vertical = horizontal * width_px / height_px
  wire, vertical then horizontal: vertical = horizontal * width_x_px / thickness_y_px
  known wire laid horizontally:   vertical = reference_mm / thickness_y_px

Usage (run with FrED closed when probing a live camera):
  python pixel_aspect.py circle IMAGE --horizontal 0.0207358
  python pixel_aspect.py wire --vertical-image V.png --horizontal-image H.png --horizontal 0.0207358
  python pixel_aspect.py wire --horizontal-image H.png --reference-mm 0.94
  python pixel_aspect.py modes --source 1
"""
import argparse
import math
import sys

import cv2
import numpy as np

TILT_WARNING_DEG = 5.0
PROBE_SIZES = [(640, 480), (800, 600), (1024, 768), (1280, 720), (1280, 960), (1280, 1024),
               (1600, 1200), (1920, 1080), (2048, 1536), (2560, 1440), (2592, 1944), (3840, 2160)]


def _gray(image):
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def foreground_mask(image):
    """Otsu threshold, choosing the polarity in which the object is the minority class."""
    gray = cv2.GaussianBlur(_gray(image), (5, 5), 0)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = mask > 0
    return ~mask if mask.mean() > 0.5 else mask


def wire_thickness_px(image, orientation):
    """Thickness of a straight wire crossing the frame, in pixels along the perpendicular
    image axis: x for a vertical wire, y for a horizontal wire. Uses the central half of
    the wire length and corrects for small tilt. Returns (thickness_px, tilt_deg, samples)."""
    mask = foreground_mask(image)
    if orientation == 'vertical':
        mask = mask.T
    elif orientation != 'horizontal':
        raise ValueError("orientation must be 'horizontal' or 'vertical'")
    rows, cols = mask.shape
    lengths, centers, positions = [], [], []
    for c in range(cols // 4, 3 * cols // 4):
        column = mask[:, c].astype(np.int8)
        edges = np.flatnonzero(np.diff(np.concatenate(([0], column, [0]))))
        if len(edges) < 2:
            continue
        starts, ends = edges[::2], edges[1::2]
        k = int(np.argmax(ends - starts))
        if starts[k] == 0 or ends[k] == rows:
            continue  # touches the border, so the true thickness is unknown
        lengths.append(ends[k] - starts[k])
        centers.append((starts[k] + ends[k] - 1) / 2)
        positions.append(c)
    if len(lengths) < 20:
        raise ValueError('Wire not found: need a straight, contrasting wire across the central half of the frame.')
    slope = np.polyfit(positions, centers, 1)[0]
    tilt = math.atan(slope)
    return float(np.median(lengths) * math.cos(tilt)), math.degrees(tilt), len(lengths)


def round_object_aspect(image):
    """Width/height in pixels of the largest round object not touching the border, from
    second moments (sub-pixel, independent of the object's size). Returns (width_px, height_px)."""
    mask = foreground_mask(image).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    h, w = mask.shape
    best = None
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        if x == 0 or y == 0 or x + bw == w or y + bh == h or area < 200:
            continue
        if best is None or area > stats[best][4]:
            best = i
    if best is None:
        raise ValueError('No round object found fully inside the frame.')
    m = cv2.moments((labels == best).astype(np.uint8), binaryImage=True)
    # For a filled ellipse, the diameter along an axis is 4*sqrt(second central moment / area).
    width = 4 * math.sqrt(m['mu20'] / m['m00'])
    height = 4 * math.sqrt(m['mu02'] / m['m00'])
    return width, height


def vertical_from_aspect(horizontal_mm_per_px, width_px, height_px):
    return horizontal_mm_per_px * width_px / height_px


def candidate_vertical_scales(horizontal_mm_per_px, native, capture):
    """Vertical scale if the driver crops/bins the native frame (square pixels) versus
    stretching the whole native frame to the capture size."""
    (nw, nh), (cw, ch) = native, capture
    return {'cropped_or_binned': horizontal_mm_per_px,
            'stretched': horizontal_mm_per_px * (nh / ch) / (nw / cw)}


def probe_modes(source):
    capture = cv2.VideoCapture(int(source) if str(source).isdecimal() else source)
    if not capture.isOpened():
        raise ValueError('Camera could not be opened; close FrED and other camera apps.')
    found = []
    try:
        for w, h in PROBE_SIZES:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            ok, frame = capture.read()
            if ok and frame is not None:
                size = (frame.shape[1], frame.shape[0])
                if size not in found:
                    found.append(size)
    finally:
        capture.release()
    return found


def _report(vertical, horizontal):
    print(f'vertical mm/pixel: {vertical:.9g}')
    if horizontal:
        ratio = vertical / horizontal
        print(f'vertical/horizontal: {ratio:.4f}', '(square pixels)' if abs(ratio - 1) < 0.02 else '(NON-square pixels)')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    c = sub.add_parser('circle', help='Round object (ball, washer, printed dot) of any size')
    c.add_argument('image')
    c.add_argument('--horizontal', type=float, required=True, help='Calibrated horizontal mm/pixel')
    w = sub.add_parser('wire', help='Straight wire: horizontal image, optionally plus vertical image')
    w.add_argument('--horizontal-image', required=True, help='Wire laid horizontally across the frame')
    w.add_argument('--vertical-image', help='Same wire, same plane, laid vertically')
    w.add_argument('--horizontal', type=float, help='Calibrated horizontal mm/pixel (needed with --vertical-image)')
    w.add_argument('--reference-mm', type=float, help='Actual wire diameter in mm')
    m = sub.add_parser('modes', help='List capture resolutions a camera actually delivers')
    m.add_argument('--source', required=True)
    m.add_argument('--horizontal', type=float, help='Also print crop vs stretch candidates for 640x480')
    args = parser.parse_args(argv)

    if args.command == 'circle':
        image = cv2.imread(args.image)
        if image is None:
            parser.error(f'cannot read {args.image}')
        width, height = round_object_aspect(image)
        print(f'object: {width:.2f} px wide, {height:.2f} px tall')
        _report(vertical_from_aspect(args.horizontal, width, height), args.horizontal)
    elif args.command == 'wire':
        image = cv2.imread(args.horizontal_image)
        if image is None:
            parser.error(f'cannot read {args.horizontal_image}')
        thick_y, tilt, n = wire_thickness_px(image, 'horizontal')
        print(f'horizontal wire: {thick_y:.2f} px thick (tilt {tilt:.1f} deg, {n} columns)')
        if abs(tilt) > TILT_WARNING_DEG:
            print('warning: wire is tilted; straighten it for an accurate result')
        if args.vertical_image:
            if not args.horizontal:
                parser.error('--vertical-image needs --horizontal')
            vimage = cv2.imread(args.vertical_image)
            if vimage is None:
                parser.error(f'cannot read {args.vertical_image}')
            thick_x, vtilt, vn = wire_thickness_px(vimage, 'vertical')
            print(f'vertical wire: {thick_x:.2f} px wide (tilt {vtilt:.1f} deg, {vn} rows)')
            _report(vertical_from_aspect(args.horizontal, thick_x, thick_y), args.horizontal)
        elif args.reference_mm:
            _report(args.reference_mm / thick_y, args.horizontal)
        else:
            parser.error('give --reference-mm, or --vertical-image with --horizontal')
    else:
        modes = probe_modes(args.source)
        print('delivered resolutions:', ', '.join(f'{a}x{b}' for a, b in modes) or '(none)')
        if modes:
            native = max(modes, key=lambda s: s[0] * s[1])
            print(f'largest: {native[0]}x{native[1]} (aspect {native[0] / native[1]:.3f}; 640x480 is 1.333)')
            if args.horizontal and abs(native[0] / native[1] - 4 / 3) > 0.01:
                cands = candidate_vertical_scales(args.horizontal, native, (640, 480))
                print('640x480 is a different shape from the sensor, so it is either cropped or stretched:')
                for name, value in cands.items():
                    print(f'  {name}: vertical = {value:.9g} mm/px')
                print('Run the circle or wire check to tell which.')
    return 0


if __name__ == '__main__':
    sys.exit(main())

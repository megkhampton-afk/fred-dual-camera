import unittest
import cv2
import numpy as np
from pixel_aspect import (wire_thickness_px, round_object_aspect, vertical_from_aspect,
                          candidate_vertical_scales, main)


def horizontal_wire(thickness=40, slope=0.0, dark=True):
    image = np.full((480, 640, 3), 255 if dark else 0, np.uint8)
    for x in range(640):
        top = int(round(220 + slope * (x - 320)))
        image[top:top + thickness, x] = 0 if dark else 255
    return image


class PixelAspectTests(unittest.TestCase):
    def test_wire_thickness_both_orientations_and_polarities(self):
        self.assertAlmostEqual(wire_thickness_px(horizontal_wire(40), 'horizontal')[0], 40, delta=0.5)
        self.assertAlmostEqual(wire_thickness_px(horizontal_wire(40, dark=False), 'horizontal')[0], 40, delta=0.5)
        vertical = np.ascontiguousarray(horizontal_wire(40)[:, :480].transpose(1, 0, 2))
        self.assertAlmostEqual(wire_thickness_px(vertical, 'vertical')[0], 40, delta=0.5)

    def test_small_tilt_is_corrected(self):
        thickness, tilt, _ = wire_thickness_px(horizontal_wire(40, slope=0.05), 'horizontal')
        self.assertAlmostEqual(tilt, np.degrees(np.arctan(0.05)), delta=0.3)
        self.assertAlmostEqual(thickness, 40, delta=1.0)

    def test_missing_wire_is_an_error(self):
        with self.assertRaises(ValueError):
            wire_thickness_px(np.full((480, 640, 3), 255, np.uint8), 'horizontal')

    def test_round_object_recovers_pixel_aspect(self):
        # A circle imaged with pixels 4/3 taller than wide appears 120 px wide and 90 px tall.
        image = np.full((480, 640, 3), 255, np.uint8)
        cv2.ellipse(image, (320, 240), (60, 45), 0, 0, 360, (0, 0, 0), -1)
        width, height = round_object_aspect(image)
        self.assertAlmostEqual(width / height, 120 / 90, delta=0.01)
        self.assertAlmostEqual(vertical_from_aspect(0.02, width, height), 0.02 * 4 / 3, delta=0.0003)

    def test_square_pixels_give_equal_scales(self):
        image = np.full((480, 640, 3), 255, np.uint8)
        cv2.circle(image, (300, 250), 80, (0, 0, 0), -1)
        width, height = round_object_aspect(image)
        self.assertAlmostEqual(vertical_from_aspect(0.0207, width, height), 0.0207, delta=0.0002)

    def test_crop_versus_stretch_candidates(self):
        c = candidate_vertical_scales(0.02, (1920, 1080), (640, 480))
        self.assertEqual(c['cropped_or_binned'], 0.02)
        self.assertAlmostEqual(c['stretched'], 0.015)

    def test_cli_wire_pair(self):
        import tempfile, os, io, contextlib
        with tempfile.TemporaryDirectory() as tmp:
            h, v = os.path.join(tmp, 'h.png'), os.path.join(tmp, 'v.png')
            cv2.imwrite(h, horizontal_wire(30))
            cv2.imwrite(v, np.ascontiguousarray(horizontal_wire(40)[:, :480].transpose(1, 0, 2)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(['wire', '--horizontal-image', h, '--vertical-image', v, '--horizontal', '0.03'])
            self.assertIn('vertical mm/pixel: 0.04', out.getvalue())
            self.assertIn('NON-square', out.getvalue())


if __name__ == '__main__':
    unittest.main()

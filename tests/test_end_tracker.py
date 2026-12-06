import unittest
import numpy as np
from end_tracker import EndTracker

class EndTests(unittest.TestCase):
    def test_three_white_pixels_and_speed(self):
        tracker=EndTracker()
        for i in range(10):
            frame=np.zeros((100,100,3),np.uint8)
            frame[20+i,48:51]=255
            frame[5,45:47]=255  # two pixels must not qualify
            result=tracker.measure(frame,i*.2,45,55,200,True,.1)
        self.assertEqual(result['end_y_px'],29)
        self.assertAlmostEqual(result['end_velocity_mm_s'],.5,places=5)
        result=tracker.measure(np.zeros_like(frame),2,45,55,200,True,.1)
        self.assertIsNone(result['end_y_px'])
        self.assertIsNone(result['end_velocity_mm_s'])

    def test_threshold_and_uncalibrated(self):
        frame=np.zeros((100,100,3),np.uint8)
        frame[30,48:51]=180
        tracker=EndTracker()
        self.assertIsNone(tracker.measure(frame,0,45,55,200,True,0)['end_y_px'])
        for i in range(3):
            result=tracker.measure(frame,1+i*.2,45,55,170,True,0)
        self.assertEqual(result['end_y_px'],30)
        self.assertIsNone(result['end_y_mm'])
        self.assertEqual(result['end_tracking_status'],'uncalibrated')

    def test_boundary_and_jump_are_retained_as_raw_only(self):
        tracker=EndTracker()
        def sample(y,t):
            frame=np.zeros((100,100,3),np.uint8);frame[y,48:51]=255
            return tracker.measure(frame,t,45,55,200,True,.1)
        result=sample(0,0)
        self.assertEqual(result['end_tracking_status'],'boundary_rejected')
        self.assertEqual(result['end_raw_y_px'],0)
        self.assertIsNone(result['end_y_px'])
        for i in range(3): result=sample(20+i,1+i*.2)
        self.assertEqual(result['end_y_px'],22)
        result=sample(70,1.6)
        self.assertEqual(result['end_tracking_status'],'jump_rejected')
        self.assertEqual(result['end_raw_y_px'],70)
        self.assertIsNone(result['end_velocity_mm_s'])
        self.assertIsNone(result['end_y_px'])

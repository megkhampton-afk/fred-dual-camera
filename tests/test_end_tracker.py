import unittest
import numpy as np
from end_tracker import EndTracker

class EndTests(unittest.TestCase):
    def test_speed_and_loss(self):
        tracker=EndTracker()
        for i in range(10):
            frame=np.full((100,100,3),255,np.uint8)
            frame[20+i:,40:60]=0
            result=tracker.measure(frame,i*.2,45,55,10,True,.1)
        self.assertAlmostEqual(result['end_velocity_mm_s'],.5,places=5)
        self.assertEqual(result['end_y_px'],29)
        blank=tracker.measure(np.full((100,100,3),255,np.uint8),2,45,55,10,True,.1)
        self.assertIsNone(blank['end_velocity_mm_s'])
        self.assertIsNone(blank['end_y_px'])

    def test_uncalibrated_and_bad_roi(self):
        tracker=EndTracker(); frame=np.full((100,100,3),255,np.uint8);frame[30:,40:60]=0
        result=tracker.measure(frame,0,45,55,10,True,0)
        self.assertEqual(result['end_y_px'],30)
        self.assertIsNone(result['end_y_mm'])
        self.assertEqual(result['end_tracking_status'],'uncalibrated')
        self.assertEqual(tracker.measure(frame,1,60,40,10,True,.1)['end_tracking_status'],'invalid_roi')

    def test_faint_horizontal_edge_without_solid_dark_stick(self):
        frame=np.full((100,100,3),200,np.uint8)
        frame[35:,40:60]=160
        result=EndTracker().measure(frame,0,45,55,5,True,.1)
        self.assertEqual(result['end_y_px'],35)

    def test_vertical_edges_are_not_a_cut_end(self):
        frame=np.full((100,100,3),255,np.uint8)
        frame[:,40:60]=0
        result=EndTracker().measure(frame,0,30,70,5,True,.1)
        self.assertIsNone(result['end_y_px'])

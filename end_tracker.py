"""Lightweight cut-end tracker. Coordinates refer to the uncropped camera frame.
Accepts a BGR frame or an already-filtered grayscale frame of the same size."""
import cv2
import numpy as np

FIELDS = ['end_raw_y_px', 'end_max_speed_px_s', 'end_boundary_margin_px', 'end_detector', 'end_y_px', 'end_y_mm', 'end_velocity_mm_s', 'end_tracking_status',
          'vertical_mm_per_pixel', 'end_roi_left_percent', 'end_roi_right_percent',
          'end_threshold', 'end_dark_on_light', 'frame_width_px', 'frame_height_px']

class EndTracker:
    def __init__(self):
        self.history = []
        self.settings = None

    def reset(self):
        self.history = []

    def measure(self, frame, timestamp, left, right, threshold, dark, scale, max_speed=20.0, margin=5):
        result = dict.fromkeys(FIELDS)
        result.update(end_max_speed_px_s=max_speed, end_boundary_margin_px=margin, end_detector='top_three_white_processed_v3', end_tracking_status='lost', vertical_mm_per_pixel=scale if scale > 0 else None,
                      end_roi_left_percent=left, end_roi_right_percent=right,
                      end_threshold=threshold, end_dark_on_light=dark)
        if frame is None:
            self.reset()
            result['end_tracking_status'] = 'no_frame'
            return result
        h,w=frame.shape[:2]
        result.update(frame_width_px=w, frame_height_px=h)
        settings=(left,right,threshold,dark,scale,h,w,max_speed,margin)
        if settings != self.settings:
            self.reset(); self.settings=settings
        x0,x1=int(w*left/100),int(w*right/100)
        if x1-x0<3:
            self.reset(); result['end_tracking_status']='invalid_roi'; return result
        roi=frame[:,x0:x1]
        gray=roi if roi.ndim==2 else cv2.cvtColor(roi,cv2.COLOR_BGR2GRAY)
        # Scan the grayscale ROI from top to bottom. A candidate is
        # the first row containing three adjacent pixels above the threshold.
        white = gray >= threshold
        three_wide = white[:, :-2] & white[:, 1:-1] & white[:, 2:]
        rows = np.flatnonzero(np.any(three_wide, axis=1))
        if not len(rows):
            self.reset(); return result
        y=float(rows[0]); result['end_raw_y_px']=y
        if y < margin or y >= h-margin:
            self.reset(); result['end_tracking_status']='boundary_rejected'; return result
        if self.history:
            dt=timestamp-self.history[-1][0]
            if dt<=0 or dt>1.5:
                self.reset()
            elif abs(y-self.history[-1][1])>max_speed*dt:
                self.reset(); result['end_tracking_status']='jump_rejected'; return result
        self.history.append((timestamp,y)); self.history=self.history[-15:]
        if len(self.history)<3:
            result['end_tracking_status']='confirming'; return result
        result['end_y_px']=y
        if scale<=0 or not np.isfinite(scale):
            result['end_tracking_status']='uncalibrated'; return result
        result['end_y_mm']=y*scale
        result['end_tracking_status']='warming_up'
        if len(self.history)>=5:
            t,p=np.array(self.history).T
            if t[-1]-t[0]>=.5:
                result['end_velocity_mm_s']=float(np.polyfit(t-t[0],p*scale,1)[0])
                result['end_tracking_status']='ok'
        return result

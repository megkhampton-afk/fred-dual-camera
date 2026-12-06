"""Lightweight cut-end tracker. Coordinates refer to the uncropped camera frame."""
import cv2
import numpy as np

FIELDS = ['end_detector', 'end_y_px', 'end_y_mm', 'end_velocity_mm_s', 'end_tracking_status',
          'vertical_mm_per_pixel', 'end_roi_left_percent', 'end_roi_right_percent',
          'end_threshold', 'end_dark_on_light', 'frame_width_px', 'frame_height_px']

class EndTracker:
    def __init__(self):
        self.history = []
        self.settings = None

    def reset(self):
        self.history = []

    def measure(self, frame, timestamp, left, right, threshold, dark, scale):
        result = dict.fromkeys(FIELDS)
        result.update(end_detector='horizontal_sobel_v1', end_tracking_status='lost', vertical_mm_per_pixel=scale if scale > 0 else None,
                      end_roi_left_percent=left, end_roi_right_percent=right,
                      end_threshold=threshold, end_dark_on_light=dark)
        if frame is None:
            self.reset()
            result['end_tracking_status'] = 'no_frame'
            return result
        h,w=frame.shape[:2]
        result.update(frame_width_px=w, frame_height_px=h)
        settings=(left,right,threshold,dark,scale,h,w)
        if settings != self.settings:
            self.reset(); self.settings=settings
        x0,x1=int(w*left/100),int(w*right/100)
        if x1-x0<3:
            self.reset(); result['end_tracking_status']='invalid_roi'; return result
        gray=cv2.cvtColor(frame[:,x0:x1],cv2.COLOR_BGR2GRAY)
        # Differentiate vertically to find horizontal boundaries in the original
        # grayscale image, without the diameter pipeline's binary mask/Canny.
        smooth=cv2.GaussianBlur(gray,(3,3),0)
        gradient=cv2.Sobel(smooth,cv2.CV_32F,0,1,ksize=3,scale=1/8)
        signed=-gradient if dark else gradient
        score=np.median(signed,axis=1)
        support=np.mean(signed>=max(1,threshold),axis=1)
        candidates=np.flatnonzero((score>=max(1,threshold)) & (support>=.6))
        candidates=candidates[(candidates>=3)&(candidates<h-3)]
        if not len(candidates):
            self.reset(); return result
        groups=np.split(candidates,np.flatnonzero(np.diff(candidates)>3)+1)
        peaks=[]
        for group in groups:
            maximum=score[group].max()
            peaks.append(int(group[np.flatnonzero(score[group]==maximum)[-1]]))
        # Do not arbitrarily choose between multiple horizontal objects.
        if len(peaks)!=1:
            self.reset(); result['end_tracking_status']='ambiguous'; return result
        y=float(peaks[0]); result['end_y_px']=y
        if self.history and (timestamp<=self.history[-1][0] or timestamp-self.history[-1][0]>1.5
                             or abs(y-self.history[-1][1])>h*.15):
            self.reset()
        self.history.append((timestamp,y)); self.history=self.history[-15:]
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

"""Offline velocity measurements and held-out mass-conservation model evaluation.
No hardware-control modules are imported. See VELOCITY.md for acquisition and usage.
"""
import argparse
import csv
import json
from pathlib import Path
import cv2
import numpy as np


def track(video, timestamps, mode, roi, scale, output):
    times = np.loadtxt(timestamps, ndmin=1)
    if len(times) < 2 or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Frame timestamps must be finite and strictly increasing.')
    if scale <= 0 or not np.isfinite(scale):
        raise ValueError('Vertical mm/pixel must be positive.')
    capture = cv2.VideoCapture(video)
    if not capture.isOpened():
        raise ValueError('Cannot open video.')
    x, y, w, h = roi
    previous = None
    history = []
    rows = []
    try:
        for i, timestamp in enumerate(times):
            ok, frame = capture.read()
            if not ok:
                raise ValueError('Video has fewer frames than timestamp file.')
            if min(x, y) < 0 or min(w, h) < 10 or x+w > frame.shape[1] or y+h > frame.shape[0]:
                raise ValueError('ROI is outside the video or too small.')
            gray = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY)
            position = velocity = None
            count = 0
            status = 'lost'
            if mode == 'end':
                # Dark, opaque preform on a bright background; upper end only.
                _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
                occupancy = np.mean(mask > 0, axis=1)
                candidates = [r for r in range(5, h-10)
                              if np.mean(occupancy[r-5:r]) < .15
                              and np.min(occupancy[r:r+10]) > .5]
                if candidates:
                    position = float(candidates[0] + y)
                    if history and (timestamp-history[-1][0] > .5 or abs(position-history[-1][1]) > h*.2):
                        history = []
                    history.append((timestamp, position))
                    history = history[-15:]
                    count = len(history)
                    status = 'warming_up'
                    if count >= 5 and history[-1][0]-history[0][0] >= .1:
                        t, p = np.array(history).T
                        velocity = float(np.polyfit(t-t[0], p*scale, 1)[0])
                        status = 'ok'
                else:
                    history = []
            elif previous is not None and timestamp-times[i-1] <= .5:
                points = cv2.goodFeaturesToTrack(previous, maxCorners=60, qualityLevel=.03,
                                                minDistance=7, blockSize=7)
                if points is not None:
                    moved, valid, _ = cv2.calcOpticalFlowPyrLK(previous, gray, points, None)
                    if moved is not None:
                        back, back_valid, _ = cv2.calcOpticalFlowPyrLK(gray, previous, moved, None)
                        if back is not None:
                            a, b = points.reshape(-1,2), moved.reshape(-1,2)
                            keep = (valid.ravel()>0) & (back_valid.ravel()>0)
                            keep &= np.linalg.norm(back.reshape(-1,2)-a, axis=1) < 1
                            keep &= (b[:,0]>=0)&(b[:,0]<w)&(b[:,1]>=0)&(b[:,1]<h)
                            keep &= np.abs(b[:,0]-a[:,0]) < 5
                            dy = (b-a)[keep,1]
                            if len(dy) >= 3:
                                median = np.median(dy)
                                good = np.abs(dy-median) <= max(1,3*np.median(np.abs(dy-median)))
                                count = int(good.sum())
                                if count >= 3:
                                    velocity = float(np.median(dy[good])*scale/(timestamp-times[i-1]))
                                    status = 'ok'
            previous = gray
            rows.append(dict(timestamp_s=float(timestamp), mode=mode, position_px=position,
                             velocity_mm_s=velocity, support_count=count, status=status,
                             vertical_mm_per_pixel=scale, roi=json.dumps(roi)))
        if capture.read()[0]:
            raise ValueError('Video has more frames than timestamp file.')
    finally:
        capture.release()
    with open(output,'w',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=rows[0].keys())
        writer.writeheader(); writer.writerows(rows)


def load_model_rows(path):
    with open(path,newline='') as file:
        rows=list(csv.DictReader(file))
    if not rows:
        raise ValueError('Empty experiment table.')
    x=[]; observed=[]; runs=set()
    for row in rows:
        runs.add(row['run_id'])
        if not row['run_id'].strip():
            raise ValueError('Every observation needs a run_id.')
        v, dp, df, measured = [float(row[k]) for k in (
            'preform_velocity_mm_s','preform_diameter_mm','fiber_diameter_mm','measured_lower_velocity_mm_s')]
        if not np.isfinite([v,dp,df,measured]).all() or min(v,dp,df,measured)<=0:
            raise ValueError('Use only valid, positive steady-state observations.')
        x.append(v*(dp/df)**2); observed.append(measured)
    return np.array(x),np.array(observed),runs


def fit(train, test, output):
    x,y,train_runs=load_model_rows(train)
    xt,yt,test_runs=load_model_rows(test)
    if train_runs & test_runs:
        raise ValueError('Training and test run IDs overlap; split by complete run.')
    gain=float(np.dot(x,y)/np.dot(x,x))
    def metrics(a,b):
        return {'n':len(a),'mae_mm_s':float(np.mean(np.abs(a-b))),
                'rmse_mm_s':float(np.sqrt(np.mean((a-b)**2)))}
    result={'model':'v_lower = effective_gain * v_preform * (d_preform/d_fiber)^2',
            'effective_gain':gain,'training_runs':sorted(train_runs),'test_runs':sorted(test_runs),
            'training':metrics(gain*x,y),'held_out':metrics(gain*xt,yt),
            'held_out_equal_density_baseline':metrics(xt,yt),
            'control_enabled':False,
            'limitations':'Steady-state, circular cross-sections only. Gain conflates density ratio and measurement bias; not a temperature or dynamic control model.'}
    Path(output).write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


def record(source, output, seconds):
    """Record for offline analysis in the camera thread's equivalent acquisition path."""
    import time
    if seconds <= 0 or not np.isfinite(seconds):
        raise ValueError('seconds must be positive and finite')
    if source is None:
        from camera_config import load_cameras
        camera = next(c for c in load_cameras() if c['id'] == 'extruder_exit')
        if not camera.get('enabled', True):
            raise ValueError('The extruder-exit camera is disabled in camera configuration.')
        source = str(camera['source'])
    print(f'Recording extruder-exit experiment from source {source}', flush=True)
    capture=cv2.VideoCapture(int(source) if source.isdecimal() else source)
    writer=None; times=[]
    try:
        if not capture.isOpened():
            raise ValueError('Camera could not be opened; close FrED first.')
        capture.set(cv2.CAP_PROP_FRAME_WIDTH,640)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT,480)
        start=time.monotonic()
        while time.monotonic()-start < seconds:
            ok,frame=capture.read()
            timestamp=time.monotonic()-start
            if not ok:
                raise ValueError('Camera read failed.')
            if writer is None:
                writer=cv2.VideoWriter(output,cv2.VideoWriter_fourcc(*'MJPG'),20,
                                       (frame.shape[1],frame.shape[0]))
                if not writer.isOpened():
                    raise ValueError('Video writer could not open; use an .avi output.')
            writer.write(frame); times.append(timestamp)
    finally:
        capture.release()
        if writer is not None: writer.release()
        np.savetxt(output+'.times.txt',times)
    print(f'Saved {len(times)} frames. Tracking uses receipt timestamps, not playback FPS.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    r=commands.add_parser('record'); r.add_argument('--source',help='Optional override; defaults to the configured extruder_exit camera')
    r.add_argument('--output',required=True); r.add_argument('--seconds',type=float,default=15)
    t=commands.add_parser('track'); t.add_argument('--video',required=True)
    t.add_argument('--timestamps',required=True); t.add_argument('--mode',choices=['end','particles'],required=True)
    t.add_argument('--roi',type=int,nargs=4,required=True,metavar=('X','Y','WIDTH','HEIGHT'))
    t.add_argument('--scale',type=float,required=True,help='Independently calibrated vertical mm/pixel')
    t.add_argument('--output',required=True)
    f=commands.add_parser('fit'); f.add_argument('--train',required=True)
    f.add_argument('--test',required=True); f.add_argument('--output',required=True)
    args=vars(parser.parse_args()); command=args.pop('command')
    {'record':record,'track':track,'fit':fit}[command](**args)


if __name__=='__main__':
    main()

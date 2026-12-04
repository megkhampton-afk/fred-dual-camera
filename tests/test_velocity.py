import csv,json,tempfile,unittest
from pathlib import Path
import cv2
import numpy as np
from velocity_lab import track,fit

class VelocityTests(unittest.TestCase):
    def test_cut_end_known_speed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); video=str(p/'end.avi')
            writer=cv2.VideoWriter(video,cv2.VideoWriter_fourcc(*'MJPG'),20,(100,100))
            for i in range(20):
                image=np.full((100,100,3),255,np.uint8)
                image[20+i:,30:70]=0
                writer.write(image)
            writer.release()
            np.savetxt(p/'times',np.arange(20)*.05)
            track(video,str(p/'times'),'end',[32,0,36,100],.1,str(p/'out.csv'))
            with open(p/'out.csv') as file: rows=list(csv.DictReader(file))
            self.assertAlmostEqual(float(rows[-1]['velocity_mm_s']),2,places=2)

    def test_fit_and_run_leakage(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            header='run_id,preform_velocity_mm_s,preform_diameter_mm,fiber_diameter_mm,measured_lower_velocity_mm_s\n'
            (p/'train').write_text(header+'train,1,2,1,4.8\ntrain,2,2,1,9.6\n')
            (p/'test').write_text(header+'test,3,2,1,14.4\n')
            fit(p/'train',p/'test',p/'model')
            self.assertAlmostEqual(json.loads((p/'model').read_text())['effective_gain'],1.2)
            with self.assertRaises(ValueError): fit(p/'train',p/'train',p/'model')

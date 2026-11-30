from dataclasses import replace
import cv2
import numpy as np

from sample_backend.services.waveform_detection import BaselineROI, WaveSettings, WaveLayout, WaveformDetector, measure_baseline


def test_baseline_measurement_is_directional_and_ignores_red():
    roi = BaselineROI(10, 80, 180, 40, 90)
    cfg = WaveSettings()
    frame = np.zeros((140,200,3),np.uint8)
    cv2.line(frame,(10,102),(189,102),(0,0,255),2)
    assert measure_baseline(frame,roi,cfg) is None
    cv2.line(frame,(10,97),(189,97),(0,255,0),2)
    assert measure_baseline(frame,roi,cfg) == 97
    frame[:]=0
    cv2.line(frame,(10,87),(189,87),(0,255,0),2)
    assert measure_baseline(frame,roi,cfg) == 87


def test_seventh_region_does_not_change_six_metrics_and_reports_downward_shift():
    layout=WaveLayout(240,180,120,10,60,135,100,55,45)
    roi=BaselineROI(20,138,200,40,145)
    frame=np.zeros((180,240,3),np.uint8)
    for n in (1,3,5):
        x,y,x1,y1=layout.rectangles()[n]
        cv2.line(frame,(x+3,y+3),(x1-4,y1-4),(0,255,0),2)
    frame[:,120:]=np.fliplr(frame[:,:120])
    cv2.line(frame,(20,155),(219,155),(0,255,0),2)
    cfg=WaveSettings(entropy_ranges=((0,1),)*6,ng_hold_s=0,recover_hold_s=0)
    old=WaveformDetector(layout,cfg).process(frame,0)
    detector=WaveformDetector(replace(layout,baseline=roi),cfg)
    new=detector.process(frame,0)
    assert new['entropy']==old['entropy'] and new['symmetry']==old['symmetry']
    assert new['baseline_offset_px']==10
    assert new['bad_regions']==[7] and new['status']=='NG'
    frame[138:]=0
    result=detector.process(frame,.1)
    assert result['status']=='UNKNOWN' and 7 in result['invalid_regions']

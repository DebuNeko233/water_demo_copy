from dataclasses import replace
import cv2
import numpy as np

from zhuru_wave_backend.services.waveform_detection import BaselineROI, WaveSettings, WaveLayout, WaveformDetector, count_baseline_intrusion
from zhuru_wave_backend.services.waveform_profile import WaveProfile


def test_empty_roi_is_normal_and_only_green_intrusion_counts():
    roi=BaselineROI(10,80,180,40)
    cfg=WaveSettings()
    frame=np.zeros((140,200,3),np.uint8)
    cv2.line(frame,(10,75),(189,75),(0,255,0),2)
    cv2.line(frame,(10,102),(189,102),(0,0,255),2)
    assert count_baseline_intrusion(frame,roi,cfg)==0
    frame[82,50]=(0,255,0)
    assert count_baseline_intrusion(frame,roi,cfg)==0
    cv2.line(frame,(30,80),(85,82),(0,255,0),1)
    assert count_baseline_intrusion(frame,roi,cfg)>=cfg.baseline_min_pixels


def test_R7_preserves_six_metrics_and_empty_frame_is_not_global_OK():
    layout=WaveLayout(240,180,120,10,60,135,100,55,45)
    roi=BaselineROI(20,138,200,40)
    frame=np.zeros((180,240,3),np.uint8)
    for n in (1,3,5):
        x,y,x1,y1=layout.rectangles()[n]
        cv2.line(frame,(x+3,y+3),(x1-4,y1-4),(0,255,0),2)
    frame[:,120:]=np.fliplr(frame[:,:120])
    cfg=WaveSettings(role_detection=False,entropy_ranges=((0,1),)*6,ng_hold_s=.5,recover_hold_s=0)
    detector=WaveformDetector(replace(layout,baseline=roi),cfg)
    old=WaveformDetector(layout,cfg).process(frame,0)
    result=detector.process(frame,0)
    assert result['status']=='OK' and result['baseline_pixels']==0
    assert not result['baseline_bad'] and 7 not in result['invalid_regions']
    cv2.line(frame,(20,155),(219,155),(0,255,0),2)
    new=detector.process(frame,.1)
    assert new['entropy']==old['entropy'] and new['symmetry']==old['symmetry']
    assert new['bad_regions']==[7] and new['status']=='WARMUP'
    assert detector.process(frame,.35)['status']=='WARMUP'
    assert detector.process(frame,.6)['status']=='NG'
    # R7 remains observable even when original ROIs are invalid.
    frame[:138]=0
    assert detector.process(frame,.7)['status']=='NG'
    frame[:]=0
    result=detector.process(frame,.8)
    assert result['status']=='UNKNOWN' and result['baseline_pixels']==0


def test_legacy_R7_requires_recalibration_but_six_regions_are_retained():
    from dataclasses import asdict
    layout=WaveLayout(240,180,120,10,60,135,100,55,45)
    raw=asdict(layout)
    raw['baseline']={'x':20,'y':130,'width':200,'height':40,'reference_y':140}
    profile=WaveProfile.model_validate({'version':2,'layout':raw,'settings':{
        'entropy_ranges':[[0,1]]*6,'baseline_down_px':5}})
    assert profile.layout==layout
    assert len(profile.settings.entropy_ranges)==6
    assert profile.settings.baseline_min_pixels==12

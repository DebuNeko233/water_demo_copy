"""临时原始数据实验台；不写入设备配置、不启动视频或采集硬件。"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from zhuru_wave_backend.services.raw_signal_detection import MAX_CSV_CHARS, calibrate, read_csv
from zhuru_wave_backend.services.raw_signal_session import RawSessionExpired, catalog, demo_reference
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.collector_csv import read_signal_csv

router = APIRouter(prefix='/api/raw-signal')


class DemoInput(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    case: str = Field(default='normal', max_length=40)
    seed: int = Field(default=42, ge=0, le=2147483647)
    duration: float = Field(default=6, ge=1, le=12)
    sample_rate: int = Field(default=20000, ge=10000, le=40000)


class CSVInput(BaseModel):
    csv: str = Field(min_length=1, max_length=MAX_CSV_CHARS)
    reference_csv: str | None = Field(default=None, max_length=MAX_CSV_CHARS)
    scan_channel: Literal['X1', 'Y1', 'X2', 'Y2'] = 'X1'
    beam_channel: Literal['X1', 'Y1', 'X2', 'Y2'] = 'Y1'


class SessionInput(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class ViewInput(SessionInput):
    model_config = ConfigDict(allow_inf_nan=False)
    start_s: float = Field(default=0, ge=0, le=120)
    window_s: float = Field(default=.5, ge=.02, le=2)


@router.get('/scenarios')
def scenarios():
    return catalog()


@router.post('/demo')
def demo(req: DemoInput, request: Request):
    try:
        data = generate(req.case, req.seed, req.duration, req.sample_rate)
        label = next(s['label'] for s in catalog() if s['key'] == req.case)
        return request.app.state.raw_signal.load(data, demo_reference(), 'synthetic', label)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post('/csv')
def load_csv(req: CSVInput, request: Request):
    try:
        data, acquisition = read_signal_csv(req.csv, req.scan_channel, req.beam_channel)
        if acquisition:
            return request.app.state.raw_signal.load(data, None, 'imported', 'Wave Collector',
                                                     acquisition=acquisition, original_csv=req.csv)
        if req.reference_csv and 'zhuru-wave-v1' in req.reference_csv:
            raise ValueError('采集参考的窗口连续性未验证，不能作为跨窗正常参考')
        model = calibrate(read_csv(req.reference_csv)) if req.reference_csv else None
        return request.app.state.raw_signal.load(data, model, 'imported', '导入 CSV')
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post('/view')
def view(req: ViewInput, request: Request):
    try:
        return request.app.state.raw_signal.view(req.session_id, req.start_s, req.window_s)
    except RawSessionExpired as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post('/export')
def export(req: SessionInput, request: Request):
    try:
        return {'csv': request.app.state.raw_signal.export(req.session_id)}
    except RawSessionExpired as exc:
        raise HTTPException(409, detail=str(exc)) from exc

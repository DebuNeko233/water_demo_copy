/** Only recognized backend errors may instruct users to replace an approved ROI. */
export function describeVideoOpenError(reason) {
  const text = String(reason)
  const marker = 'Python API 422: '
  const start = text.indexOf(marker)
  if (start >= 0) {
    try {
      const response = JSON.parse(text.slice(start + marker.length))
      const detail = response?.detail
      if (detail?.code === 'CALIBRATION_RESOLUTION_MISMATCH' &&
          [detail.video_width, detail.video_height, detail.calibration_width,
            detail.calibration_height].every(Number.isInteger)) {
        return {
          kind: 'mismatch',
          message: `波形坐标系 ${detail.video_width}×${detail.video_height}，标定 ${detail.calibration_width}×${detail.calibration_height}。需重新标注七个区域`,
        }
      }
      if (typeof detail === 'string' && detail.length <= 150 &&
          !detail.toLowerCase().includes('rtsp://')) {
        return { kind: 'other', message: detail }
      }
    } catch {
      // An invalid API reply should not be shown verbatim in the UI.
    }
  }
  return { kind: 'other', message: '数据打开失败，请检查信号源或查看启动日志' }
}

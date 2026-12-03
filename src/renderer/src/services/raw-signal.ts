/** 模拟场景目录；检测仍使用 waveform/video 的统一会话。 */
export interface RawScenario { key: string; label: string; description: string }
export const rawScenarios = (): Promise<RawScenario[]> => window.desktop.backend.request('GET', '/api/raw-signal/scenarios')

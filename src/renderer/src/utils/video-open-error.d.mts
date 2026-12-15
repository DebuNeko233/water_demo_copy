export type VideoOpenIssueKind = 'mismatch' | 'other'
export interface VideoOpenErrorInfo {
  kind: VideoOpenIssueKind
  message: string
}
export declare function describeVideoOpenError(reason: unknown): VideoOpenErrorInfo

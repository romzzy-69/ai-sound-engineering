// Shapes shared by the engine, the main process and the interface.

/** An instrument the engine knows. The engine lists them, so the interface never falls behind. */
export type Role = string
export type Mic = 'close' | 'far' | 'di'

/** A stretch of a recording, and where it plays in the song, in seconds. The path is there when it is not the track's own recording. */
export interface Clip { at_s: number; from_s: number; to_s: number; path?: string }
/** One track. Without clips, its whole recording plays from offset_s. */
export interface FileChoice { path: string; name: string; mic: Mic; offset_s: number; clips?: Clip[] | null }
export interface PartChoice { name: string; role: Role; focus: boolean; files: FileChoice[] }
export interface SuggestedPart extends PartChoice { why: string; sure: boolean }

export interface FileDetails {
  path: string; name: string; sample_rate: number; channels: number; format: string; duration_s: number; shape: string
  analysis: { loudness_lufs: number | null; sample_peak_db: number; clipped_runs: number }
}
export interface Suggestion { files: FileDetails[]; warnings: string[]; parts: SuggestedPart[] }

export interface Instrument { id: Role; label: string; name: string; group: string }
export interface Named { id: string; description: string }
export interface EngineInfo { version: string; styles: Named[]; deliveries: Named[]; roles: Instrument[]; mics: Mic[] }

export interface TrackInfo {
  name: string; part: string; file: string; original: string; listen: string; offset_s: number; original_gain_db: number
}
/** The timeline of a finished version. `file` is a name in the project's Originals folder, and null in a clip means the track's own. */
export interface Arrangement {
  recordings: { file: string; duration_s: number; shape: string }[]
  tracks: { name: string; part: string; role: Role; file: string; offset_s: number; clips: KeptClip[] | null }[]
}
export interface KeptClip extends Omit<Clip, 'path'> { file: string | null }
/** What the player can play: the master, the processed tracks, or the untouched recordings. */
export type ListenTo = 'master' | 'mix' | 'originals'

export interface Version {
  number: number; created: string; style: string; delivery: string; duration_s: number; sample_rate: number
  parent: number | null; request: string; changes: string[]
  assisted?: { provider: string; model: string } | null // missing in versions made before 0.2.0
  tracks: TrackInfo[]; returns: string[]; levels: Record<ListenTo, { lufs: number | null; peak_db: number }>
}

export interface Measurements {
  integrated_lufs: number | null; loudness_range_lu: number | null; true_peak_dbtp: number
  stereo_correlation: number | null; mono_loss_lu: number | null
}
export interface PlanPart {
  name: string; pan: number
  operations: { op: string; reason: string; freq_hz?: number; gain_db?: number; ratio?: number; threshold_db?: number }[]
}
export interface Report {
  report: {
    warnings: string[]; mix_decisions: string[]; master_decisions: string[]
    measurements: Record<'Mix (unmastered)' | 'Master', Measurements>
  }
  plan: { mix: { parts: PlanPart[] } }
  timeline: { parts: { name: string; level: number[] }[] }
  changes_allowed: boolean
}

export interface ProjectSummary { name: string; folder: string; changed: string; versions: number; missing: boolean }
export interface OpenProject { name: string; folder: string; key: string; versions: Version[] }
export interface Progress { stage: string; done: number }
export type ExportItem = 'master' | 'mix' | 'tracks' | 'originals' | 'report'

/** Every call resolves to this, so the interface can show what went wrong instead of throwing. */
export type Result<T> = { ok: true; value: T } | { ok: false; kind: string; message: string; until?: number }

export interface AiModel { id: string; name: string }
/** What the interface may know about the user's AI settings. Never the key itself. */
export interface AiState { provider: string; ready: boolean; remembered: boolean; model: string }
export interface AiSuggestion {
  id: number; changes: string[]; questions: string[]; cannot: string[]
  instead?: { wanted: string; used: string } // the chosen model was overloaded, so another one answered
}

export interface Api {
  engineInfo(): Promise<Result<EngineInfo>>
  /** Recordings the user chose. Empty when they closed the window without choosing. */
  pickAudio(): Promise<Result<string[]>>
  pickFolder(): Promise<Result<string[]>>
  /** The recordings among dropped files and inside dropped folders. */
  gather(paths: string[]): Promise<Result<string[]>>
  pathOf(file: File): string
  suggest(paths: string[]): Promise<Result<Suggestion>>
  create(job: { name: string; parts: PartChoice[]; style: string; delivery: string; request: string }): Promise<Result<OpenProject>>
  listProjects(): Promise<ProjectSummary[]>
  openProject(folder: string): Promise<Result<OpenProject>>
  findProject(): Promise<Result<OpenProject> | null>
  report(folder: string, version: number): Promise<Result<Report>>
  checkRequest(folder: string, version: number, request: string): Promise<Result<{ changes: string[]; questions: string[] }>>
  revise(folder: string, version: number, request: string): Promise<Result<OpenProject>>
  /** Addresses the player can use for recordings that are not in a project yet. */
  previewUrls(paths: string[]): Promise<Result<string[]>>
  arrangement(folder: string, version: number): Promise<Result<Arrangement>>
  /** Places and cuts tracks differently, by name, and makes a new version. An empty list takes a track out. */
  rearrange(folder: string, version: number, clips: Record<string, KeptClip[] | null>): Promise<Result<OpenProject>>
  aiState(): Promise<AiState>
  /** Checks the key with the provider, then saves it. Answers with the models it can use. */
  aiSetKey(key: string): Promise<Result<AiModel[]>>
  aiModels(): Promise<Result<AiModel[]>>
  aiSetModel(model: string): Promise<AiState>
  aiForget(): Promise<AiState>
  aiAgree(): Promise<void>
  /** Kind 'consent' means nothing was sent yet, and the message is what would be. */
  aiPropose(folder: string, version: number, request: string): Promise<Result<AiSuggestion>>
  aiApply(id: number): Promise<Result<OpenProject>>
  openKeyPage(): void
  /** Light or dark, for the whole app and its window. Remembered. */
  setDark(dark: boolean): void
  cancel(): void
  exportFiles(job: { folder: string; version: number; items: ExportItem[]; bit_depth: string; sample_rate: number | null }):
    Promise<Result<string> | null>
  showFolder(folder: string): void
  openBlindTest(folder: string, version: number): void
  onProgress(listener: (progress: Progress) => void): () => void
}

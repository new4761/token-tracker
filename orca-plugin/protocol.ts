export type Days = 1 | 7 | 30
export type Sort = 'updated' | 'input' | 'output'
export type Totals = { input: number; output: number }
export type Session = Totals & {
  key: string
  sessionRef: string | null
  agent: 'codex' | 'claude' | 'muse' | 'pi' | 'antigravity'
  title: string
  project: string
  updated: number
}
export type Summary = Totals & {
  cached: number
  count: number
  unreadable: number
  sessions: Session[]
}
export type TraceSpan = {
  id: number
  parentId: number | null
  group: string
  kind: 'turn' | 'model' | 'tool'
  label: string
  offsetMs: number | null
  durationMs: number | null
  input?: number | null
  output?: number | null
  cached?: number | null
  added?: number | null
  resent?: number | null
}
export type Trace = {
  key: string
  sessionRef: string
  lineageIncomplete: boolean
  input: number | null
  output: number | null
  cached: number | null
  spanCount: number
  elapsedMs: number | null
  spans: TraceSpan[]
  requestCount: number
  requests: { input: number; output: number | null; cached: number | null; label: string; offsetMs: number | null }[]
  categories: { name: string; added: number; resent: number }[]
}
export type Reply<T> = { data: T; error?: never } | { error: string; data?: never }

declare module 'orca' {
  interface PluginRequests {
    'usage.summary': { input: { days: Days; sort: Sort }; output: Reply<Summary> }
    'usage.trace': { input: { key: string; sessionRef: string }; output: Reply<Trace> }
    'usage.openWeb': { input: null; output: Reply<null> }
  }
}

import type { Trace, TraceSpan } from './protocol'
import { isCount } from './trace-view'

export type SpanRow = { span: TraceSpan; depth: number; parent: TraceSpan | null }
export type SpanOrder = 'time' | 'tree'

export function inspectSpans(trace: Trace, order: SpanOrder = 'time') {
  const raw = Array.isArray(trace.spans) ? trace.spans : []
  const byId = new Map<number, TraceSpan>()
  for (const span of raw) {
    if (!span || !isCount(span.id) || byId.has(span.id) ||
      !(span.parentId === null || isCount(span.parentId)) ||
      !['turn', 'model', 'tool'].includes(span.kind) ||
      typeof span.label !== 'string' || typeof span.group !== 'string' ||
      !(span.offsetMs === null || isCount(span.offsetMs)) ||
      !(span.durationMs === null || isCount(span.durationMs)) ||
      (span.durationMs !== null && (span.offsetMs === null || !Number.isSafeInteger(span.offsetMs + span.durationMs)))) continue
    byId.set(span.id, span)
  }
  // Preserve the source links; reject cycles/orphans instead of inventing parents.
  const rows: SpanRow[] = []
  for (const span of byId.values()) {
    let current = span
    const seen = new Set([span.id])
    let valid = true
    let depth = 0
    while (current.parentId !== null) {
      const parent = byId.get(current.parentId)
      if (!parent || seen.has(parent.id)) { valid = false; break }
      seen.add(parent.id)
      current = parent
      depth++
    }
    if (valid) rows.push({ span, depth, parent: span.parentId === null ? null : byId.get(span.parentId)! })
  }
  const chronological = rows.sort((a, b) => (a.span.offsetMs ?? Infinity) - (b.span.offsetMs ?? Infinity) || a.span.id - b.span.id)
  const children = new Map<number | null, SpanRow[]>()
  for (const row of chronological) {
    const group = children.get(row.span.parentId) ?? []
    group.push(row)
    children.set(row.span.parentId, group)
  }
  const tree: SpanRow[] = []
  function walk(parent: number | null) {
    for (const row of children.get(parent) ?? []) {
      tree.push(row)
      walk(row.span.id)
    }
  }
  if (order === 'tree') walk(null)
  const elapsed = isCount(trace.elapsedMs) ? trace.elapsedMs : null
  const count = isCount(trace.spanCount) && trace.spanCount >= raw.length ? trace.spanCount : null
  return { rows: order === 'tree' ? tree : chronological, elapsed, count, skipped: raw.length - rows.length, returned: raw.length }
}

// Orca Box accepts only whole percentages. Round outward, with a 1% marker
// for short spans, without overrunning the track or inventing a time offset.
export function waterfallGeometry(span: TraceSpan, elapsed: number | null) {
  if (!isCount(elapsed) || !isCount(span.offsetMs) || span.offsetMs + (span.durationMs ?? 0) > elapsed) return null
  if (elapsed === 0) return { start: 0, width: 1 }
  const start = Math.min(99, Math.floor(100 * span.offsetMs / elapsed))
  const end = Math.min(100, Math.max(start + 1, Math.ceil(100 * (span.offsetMs + (span.durationMs ?? 0)) / elapsed)))
  return { start, width: end - start }
}

import type { Trace } from './protocol'

const requestLabel = /^(Lead|Subagent [0-9]+) · model request ([0-9]+)$/
const unclassified = 'Unclassified'

export function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

export type VisibleRequest = {
  index: number
  input: number
  output: number | null
  cached: number | null
  label: string
  title: string
  group: string
  offsetMs: number | null
  previousInput?: number
}

export type RequestGroup = { input: number; output: number | null; name: string; requests: VisibleRequest[] }

function compareByTime(a: VisibleRequest, b: VisibleRequest) {
  const aTime = a.offsetMs ?? Infinity
  const bTime = b.offsetMs ?? Infinity
  return aTime === bTime ? a.index - b.index : aTime - bTime
}

export function inspectTrace(trace: Trace) {
  const requests = trace.requests.flatMap((row, index): VisibleRequest[] => {
    if (!isCount(row?.input)) return []
    const label = typeof row.label === 'string' && row.label ? row.label : 'Label unavailable'
    const candidate = requestLabel.exec(label)
    const match = candidate?.[0] === label ? candidate : null
    return [{
      index, label,
      title: match ? `Request ${match[2]}` : label,
      group: match?.[1] ?? unclassified,
      offsetMs: isCount(row.offsetMs) ? row.offsetMs : null,
      input: row.input,
      output: isCount(row.output) ? row.output : null,
      cached: isCount(row.cached) ? row.cached : null,
    }]
  }).sort(compareByTime)

  const byName = new Map<string, RequestGroup>()
  let largest: VisibleRequest | undefined
  let input = 0
  let output: number | null = 0
  for (const request of requests) {
    let group = byName.get(request.group)
    if (!group) {
      group = { name: request.group, requests: [], input: 0, output: 0 }
      byName.set(request.group, group)
    }
    const previous = group.requests[group.requests.length - 1]
    if (group.name !== unclassified && request.offsetMs !== null && previous) {
      request.previousInput = previous.input
    }
    group.requests.push(request)
    group.input += request.input
    group.output = group.output === null || request.output === null ? null : group.output + request.output
    input += request.input
    output = output === null || request.output === null ? null : output + request.output
    if (!largest || request.input > largest.input) largest = request
  }

  const returned = trace.requests.length
  const requestCount = isCount(trace.requestCount) && trace.requestCount >= returned ? trace.requestCount : null
  const totalsMismatch = requestCount === returned && isCount(trace.input) && isCount(trace.output)
    && (input !== trace.input || output !== trace.output)

  return {
    requests,
    groups: [...byName.values()].sort((a, b) => b.input - a.input || a.name.localeCompare(b.name)),
    largest,
    input,
    returned,
    requestCount,
    totalsMismatch,
    skipped: returned - requests.length,
  }
}

export function inspectCategories(categories: Trace['categories']) {
  const rows = categories.map((category, index) => {
    const added = isCount(category?.added) ? category.added : null
    const resent = isCount(category?.resent) ? category.resent : null
    return {
      index,
      name: typeof category?.name === 'string' && category.name ? category.name : 'Category unavailable',
      added,
      resent,
    }
  }).sort((a, b) => (b.resent ?? -1) - (a.resent ?? -1))

  return {
    rows,
    resent: rows.reduce((sum, row) =>
      row.added === null || row.resent === null ? sum : sum + row.resent, 0),
    incomplete: rows.some(row => row.added === null || row.resent === null),
  }
}

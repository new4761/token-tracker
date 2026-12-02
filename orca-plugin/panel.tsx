import {
  atom, read, set, plugin, Badge, Box, Button, Callout, Collapsible, EmptyState, Grid,
  Heading, IconButton, List, ListItem, RelativeTime, Row, Select, Spinner,
  Stack, Switch, Text,
} from 'orca'
import type { PanelSetup } from 'orca'
import type { Days, Reply, Session, Sort, Summary, Trace, TraceSpan } from './protocol'
import { inspectCategories, inspectTrace, isCount } from './trace-view'
import type { RequestGroup, VisibleRequest } from './trace-view'
import { inspectSpans, waterfallGeometry } from './span-view'
import type { SpanOrder, SpanRow } from './span-view'

const number = new Intl.NumberFormat()
const percent = new Intl.NumberFormat(undefined, {
  style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1,
})
const compact = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 2 })
const seconds = new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 })
const signed = new Intl.NumberFormat(undefined, { signDisplay: 'exceptZero' })
const signedPercent = new Intl.NumberFormat(undefined, {
  style: 'percent', signDisplay: 'exceptZero', maximumFractionDigits: 1,
})
const dayOptions = [
  { value: '1', label: 'Last 24 hours' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
]
const sortOptions = [
  { value: 'updated', label: 'Most recent' },
  { value: 'input', label: 'Most input' },
  { value: 'output', label: 'Most output' },
]
const agentNames = { codex: 'Codex', claude: 'Claude Code', muse: 'Muse', pi: 'Pi', antigravity: 'Antigravity' }
const traceableAgents = new Set<Session['agent']>(['codex', 'pi', 'antigravity'])
const days = atom<Days>(7)
const sort = atom<Sort>('updated')
const summary = atom<Reply<Summary> | null>(null)
const scanning = atom(false)
const exactCounts = atom(false)
const showSettings = atom(false)
const openingWeb = atom(false)
const webError = atom<string | null>(null)
type TraceTab = 'trace' | 'agents' | 'timeline' | 'context'
const traceViews = [
  { value: 'trace', label: 'Waterfall' },
  { value: 'agents', label: 'Agents' },
  { value: 'timeline', label: 'Requests' },
  { value: 'context', label: 'Context' },
]
const traceTab = atom<TraceTab>('trace')
const spanOrder = atom<SpanOrder>('tree')
const spanPageSize = atom(24)
const selectedSpan = atom<number | null>(null)
const collapsedTurns = atom<readonly number[]>([])
const collapsedAgents = atom<readonly string[]>([])
const expandedGroups = atom<readonly string[]>([])
const selectedRequest = atom<{ index: number; viaHotspot?: boolean } | null>(null)
const allAgents = 'all'
const timelineGroup = atom(allAgents)
type DetailView = { session: Session; reply: Reply<Trace> | null }

const detailView = atom<DetailView | null>(null)
let detailRequest: AbortController | undefined

export const setup: PanelSetup = ({ signal }) => {
  void loadSessions(read(days), read(sort), signal)
  signal.addEventListener('abort', () => detailRequest?.abort(), { once: true })
}

async function loadSessions(range = read(days), order = read(sort), signal?: AbortSignal) {
  if (read(scanning)) return
  set(days, range)
  set(sort, order)
  set(scanning, true)
  try {
    const reply = await plugin.request('usage.summary', { days: range, sort: order }, { signal, timeoutMs: 120_000 })
    if (!signal?.aborted) set(summary, reply)
  } catch {
    if (!signal?.aborted) set(summary, { error: 'The session read was interrupted. Try again.' })
  } finally {
    if (!signal?.aborted) set(scanning, false)
  }
}

async function openWebDashboard() {
  if (read(openingWeb)) return
  set(openingWeb, true)
  set(webError, null)
  try {
    const reply = await plugin.request('usage.openWeb', null, { timeoutMs: 15_000 })
    set(webError, reply.error ?? null)
  } catch {
    set(webError, 'Could not open the local dashboard. Try again.')
  } finally {
    set(openingWeb, false)
  }
}

async function openDetail(session: Session) {
  if (!traceableAgents.has(session.agent) || !session.sessionRef) return
  detailRequest?.abort()
  set(traceTab, 'trace')
  set(spanOrder, 'tree')
  set(spanPageSize, 24)
  set(selectedSpan, null)
  set(collapsedTurns, [])
  set(collapsedAgents, [])
  set(expandedGroups, [])
  set(selectedRequest, null)
  set(timelineGroup, allAgents)
  const request = new AbortController()
  detailRequest = request
  const options = { signal: request.signal, timeoutMs: 120_000 }
  set(detailView, { session, reply: null })
  try {
    const reply = await plugin.request('usage.trace', { key: session.key, sessionRef: session.sessionRef }, options)
    if (!request.signal.aborted) {
      const data = reply?.data
      const checked = data && !Array.isArray(data.spans)
        ? { error: 'The worker returned an incompatible trace format. Reload the Token Tracker plugin.' }
        : data && (data.key !== session.key || data.sessionRef !== session.sessionRef)
          ? { error: 'The worker returned a different Codex session. Refresh sessions and retry.' }
          : reply
      set(detailView, { session, reply: checked })
    }
  } catch {
    if (!request.signal.aborted) {
      set(detailView, { session, reply: { error: 'Orca did not receive a reply from the Token Tracker worker.' } })
    }
  } finally {
    if (detailRequest === request) detailRequest = undefined
  }
}

function closeDetail() {
  detailRequest?.abort()
  set(detailView, null)
}

function tokenPair(totals: { input: number | null; output: number | null }) {
  const input = isCount(totals.input) ? `${number.format(totals.input)} input` : 'Input unavailable'
  const output = isCount(totals.output) ? `${number.format(totals.output)} output` : 'Output unavailable'
  return `${input} · ${output}`
}

function formatCount(count: unknown) {
  return isCount(count) ? number.format(count) : 'Unavailable'
}

function wrappedTitle(title: string) {
  // Orca wraps at word boundaries. Add break opportunities to long identifiers and URLs.
  return title.replace(/[!-~]{16}(?=[!-~])/g, '$&\u200b')
}

function tileCount(count: number | null) {
  if (!isCount(count)) return formatCount(count)
  if (!read(exactCounts) && count >= 1_000) return compact.format(count)
  return count >= 1_000_000_000
    ? number.formatToParts(count).map(part => part.type === 'group' ? part.value + '\u200b' : part.value).join('')
    : formatCount(count)
}

function formatShare(part: number, total: number) {
  return isCount(part) && isCount(total) && total > 0 ? percent.format(part / total) : null
}

function TokenTotals({ input, output, cache }: { input: number | null; output: number | null; cache?: string }) {
  return (
    <Grid columns={cache === undefined ? 2 : 3} gap="xs">
      <Box direction="column" padding="xs" gap="none" background="muted" radius="md">
        <Text size="xs" muted>Input tokens</Text>
        <Text weight="semibold">{isCount(input) ? tileCount(input) : '—'}</Text>
      </Box>
      <Box direction="column" padding="xs" gap="none" background="muted" radius="md">
        <Text size="xs" muted>Output tokens</Text>
        <Text weight="semibold">{isCount(output) ? tileCount(output) : '—'}</Text>
      </Box>
      {cache !== undefined && <Box direction="column" padding="xs" gap="none" background="muted" radius="md">
        <Text size="xs" muted>Cache hit</Text>
        <Text weight="semibold">{cache}</Text>
      </Box>}
    </Grid>
  )
}

function SessionList({ data }: { data: Summary }) {
  return (
    <Stack gap="sm">
      <TokenTotals input={data.input} output={data.output}
        cache={(data.cached <= data.input ? formatShare(data.cached, data.input) : null) ?? '—'} />
      {data.unreadable > 0 && (
        <Callout title="Some logs couldn’t be read" tone="warning">
          <Text>{`${number.format(data.unreadable)} skipped`}</Text>
        </Callout>
      )}
      {data.sessions.length ? (
        <Stack gap="xs">
          <Row justify="between" align="center" wrap>
            <Heading level={2}>Sessions</Heading>
            <Text muted size="sm">{data.sessions.length === data.count ? number.format(data.count)
              : `${number.format(data.sessions.length)} of ${number.format(data.count)}`}</Text>
          </Row>
          <List label="Recent sessions">
            {data.sessions.map(session => {
              const canTrace = traceableAgents.has(session.agent) && Boolean(session.sessionRef)
              const project = session.project === session.title ? '' : session.project
              const agent = agentNames[session.agent]
              const metadata = (session.agent === 'codex' ? [project, agent] : [agent, project])
                .filter(Boolean).join(' · ')
              return (
                <ListItem key={session.key} onPress={canTrace ? () => openDetail(session) : undefined}>
                  <Stack gap="none">
                    <Row gap="sm" align="start">
                      <Box grow shrink minWidth={0}>
                        <Text weight="semibold" truncate>{session.title}</Text>
                      </Box>
                      <Box shrink={false}><Text size="xs" muted>{`${tileCount(session.input)} in · ${tileCount(session.output)} out`}</Text></Box>
                    </Row>
                    <Row gap="xs" justify="between" align="center" wrap>
                      <Row gap="xs" align="center" wrap>
                        <Text size="xs" muted>{wrappedTitle(metadata)}</Text>
                        <RelativeTime at={session.updated} muted />
                        {canTrace && <Text size="xs" muted>{`#${session.sessionRef?.slice(0, 6)}`}</Text>}
                      </Row>
                      {canTrace && <Text size="sm" weight="semibold" tone="accent">Trace ›</Text>}
                    </Row>
                  </Stack>
                </ListItem>
              )
            })}
          </List>
        </Stack>
      ) : (
        <EmptyState icon="file-text" title="No sessions in this range"
          description="Try a longer time range or check your local log folders." />
      )}
    </Stack>
  )
}

function offsetText(request: VisibleRequest) {
  return request.offsetMs === null ? 'Offset unavailable' : `+${seconds.format(request.offsetMs / 1000)}s`
}

function RequestInspector({ request }: { request: VisibleRequest }) {
  const previous = request.previousInput
  const delta = previous === undefined ? null : request.input - previous
  const relativeChange = previous && delta !== null ? ` (${signedPercent.format(delta / previous)})` : ''
  return (
    <Box padding="sm" gap="xs" background="muted" radius="md">
      <Text size="sm" weight="semibold">Request details</Text>
      <Text size="sm">{request.label}</Text>
      <Text size="sm">{tokenPair(request)}</Text>
      <Text size="xs" muted>{`Cached input ${formatCount(request.cached)}`}</Text>
      <Text size="xs" muted>{offsetText(request)}</Text>
      {delta !== null && (
        <Text size="sm">{`${signed.format(delta)} input vs previous visible request${relativeChange}`}</Text>
      )}
    </Box>
  )
}

function RequestList({ requests, showGroup = false }: {
  requests: VisibleRequest[]; showGroup?: boolean
}) {
  const selected = read(selectedRequest)
  return (
    <List label={showGroup ? 'Timeline requests' : 'Group requests'}>
      {requests.map(request => (
        <ListItem key={request.index}
          title={showGroup ? `${request.group} · ${request.title}` : request.title}
          current={selected?.index === request.index} onPress={() => set(selectedRequest, { index: request.index })}>
          <Text size="xs">{tokenPair(request)}</Text>
          <Text size="xs" muted>{offsetText(request)}</Text>
          {selected?.index === request.index && (showGroup || !selected.viaHotspot)
            && <RequestInspector request={request} />}
        </ListItem>
      ))}
    </List>
  )
}

function AgentGroup({ group, visibleInput }: { group: RequestGroup; visibleInput: number }) {
  const expanded = read(expandedGroups)
  const open = expanded.includes(group.name)
  const selected = read(selectedRequest)
  const count = group.requests.length
  const share = formatShare(group.input, visibleInput)
  function toggle() {
    set(expandedGroups, open ? expanded.filter(name => name !== group.name) : [...expanded, group.name])
    if (open && group.requests.some(request => request.index === selected?.index)) set(selectedRequest, null)
  }
  return (
    <Box border radius="md" padding="sm" gap="sm">
      <Row gap="xs" justify="between" align="center" wrap>
        <Heading level={3}>{group.name}</Heading>
        <Text size="xs" muted>{`${number.format(count)} ${count === 1 ? 'request' : 'requests'}`}</Text>
      </Row>
      <Text size="sm">{tokenPair(group)}</Text>
      <Row gap="xs" justify="between" align="center" wrap>
        <Text size="xs" muted>{share ? `${share} of visible input` : 'Visible input share unavailable'}</Text>
        <Button size="sm" variant="outline" onPress={toggle}>
          {open ? 'Hide requests' : `Show ${number.format(count)} ${count === 1 ? 'request' : 'requests'}`}
        </Button>
      </Row>
      {open && <RequestList requests={group.requests} />}
    </Box>
  )
}

function Agents({ view }: { view: ReturnType<typeof inspectTrace> }) {
  const { largest } = view
  if (!largest) return <EmptyState title="No model request usage available" icon="activity" />
  const selected = read(selectedRequest)
  function inspectLargest(request: VisibleRequest) {
    const expanded = read(expandedGroups)
    if (!expanded.includes(request.group)) set(expandedGroups, [...expanded, request.group])
    set(selectedRequest, { index: request.index, viaHotspot: true })
  }
  return (
    <Stack gap="md">
      <Callout title="Largest visible input">
        <Row gap="sm" justify="between" align="center" wrap>
          <Text size="sm" weight="medium">
            {`${largest.group} · ${largest.title} · ${number.format(largest.input)} input`}
          </Text>
          <Button size="sm" variant="outline" onPress={() => inspectLargest(largest)}>Inspect request</Button>
        </Row>
      </Callout>
      {selected?.viaHotspot && <RequestInspector request={largest} />}
      <Stack gap="sm">
        <Text muted size="xs">Visible request input by label group</Text>
        {view.groups.map(group => <AgentGroup key={group.name} group={group} visibleInput={view.input} />)}
      </Stack>
    </Stack>
  )
}

function Timeline({ view }: { view: ReturnType<typeof inspectTrace> }) {
  if (!view.requests.length) return <EmptyState title="No model request usage available" icon="activity" />
  const group = read(timelineGroup)
  const filtered = group !== allAgents
  const requests = filtered ? view.requests.filter(request => request.group === group) : view.requests
  const timed = requests.filter(request => request.offsetMs !== null)
  const untimed = requests.filter(request => request.offsetMs === null)
  return (
    <Stack gap="sm">
      <Select label="Agent" options={[{ value: allAgents, label: 'All agents' },
        ...view.groups.map(({ name }) => ({ value: name, label: name }))]}
        value={group} onChange={value => set(timelineGroup, value)} />
      {filtered && (
        <Text muted size="xs">{`Showing ${number.format(requests.length)} of ${number.format(view.returned)} returned ${view.returned === 1 ? 'request' : 'requests'}`}</Text>
      )}
      {timed.length ? <RequestList requests={timed} showGroup /> : (
        <Text muted size="sm">No timed model requests</Text>
      )}
      {untimed.length > 0 && (
        <Stack gap="xs">
          <Heading level={3}>Untimed requests</Heading>
          <RequestList requests={untimed} showGroup />
        </Stack>
      )}
    </Stack>
  )
}

function Context({ categories }: { categories: Trace['categories'] }) {
  const { rows, resent, incomplete } = inspectCategories(categories)
  return (
    <Stack gap="sm">
      <Heading level={3}>Estimated repeated input</Heading>
      <Text size="xs" muted>Estimates from logged context. Repeated input can be expected and may include cached tokens.</Text>
      {incomplete && <Callout tone="warning" title="Some category values are unavailable" />}
      {rows.length ? (
        <List label="Estimated input categories">
          {rows.map(row => {
            const share = row.added === null || row.resent === null ? null : formatShare(row.resent, resent)
            return (
              <ListItem key={row.index}>
                <Text size="sm" weight="semibold">{wrappedTitle(row.name)}</Text>
                <Text size="sm">{`Resent ${formatCount(row.resent)} · Added ${formatCount(row.added)}`}</Text>
                {share && <Text size="xs" muted>{`${share} of estimated resent sum`}</Text>}
              </ListItem>
            )
          })}
        </List>
      ) : <EmptyState title="No attribution recorded" icon="activity" />}
    </Stack>
  )
}

function spanLabel(span: TraceSpan) {
  if (span.kind === 'turn') return `${span.group} · ${span.label}`
  if (span.kind === 'model') return `${span.group} · ${span.label.replace(/^model request /, 'Model ')}`
  return `${span.group} · ${span.label}`
}

function duration(ms: number) {
  if (ms < 60_000) return `${seconds.format(ms / 1000)}s`
  const minutes = Math.floor(ms / 60_000)
  const hours = Math.floor(minutes / 60)
  return `${hours ? `${hours}h ` : ''}${minutes % 60}m ${Math.floor(ms / 1000) % 60}s`
}

function spanTiming(span: TraceSpan) {
  if (span.offsetMs === null) return 'Timestamp unavailable'
  const at = `+${duration(span.offsetMs)}`
  return span.durationMs === null
    ? `${at} · ${span.kind === 'model' ? 'usage recorded' : 'duration unavailable'}`
    : `${at} · ${duration(span.durationMs)}`
}

function SpanTrack({ span, elapsed }: { span: TraceSpan; elapsed: number | null }) {
  const geometry = waterfallGeometry(span, elapsed)
  if (!geometry) return null
  return (
    <Box direction="row" gap="none" width="100%" height={6} background="muted" radius="sm" align="center">
      {geometry.start > 0 && <Box width={`${geometry.start}%`} height={6} shrink={false} />}
      <Box width={`${geometry.width}%`} height={6} shrink={false} radius="sm"
        background={span.kind === 'model' ? 'none' : span.kind === 'tool' ? 'success' : 'accent'}
        border={span.kind === 'tool' ? 'success' : 'accent'} />
    </Box>
  )
}

function SpanInspector({ row }: { row: SpanRow }) {
  const { span, parent } = row
  return (
    <Box background="muted" radius="md" padding="sm" gap="xs">
      <Text weight="semibold" size="sm">Span details</Text>
      <Text size="sm">{parent ? `Parent: ${spanLabel(parent)}` : 'Parent unavailable in the log'}</Text>
      <Text size="sm">{spanTiming(span)}</Text>
      {span.kind === 'model' && <>
        <Text size="sm">{`Input ${formatCount(span.input)} · Output ${formatCount(span.output)}`}</Text>
        <Text size="sm">{`Cached input ${formatCount(span.cached)}`}</Text>
        <Text size="xs" muted>Provider request duration unavailable.</Text>
      </>}
      {span.kind === 'tool' && <Text size="sm">{`Estimated context added ${formatCount(span.added)} · resent ${formatCount(span.resent)}`}</Text>}
      {span.kind !== 'model' && <Text size="xs" muted>Timing uses recorded log timestamps.</Text>}
    </Box>
  )
}

function SpanWaterfall({ data, onRetry }: { data: Trace; onRetry: () => void }) {
  const order = read(spanOrder)
  const limit = read(spanPageSize)
  const chosen = read(selectedSpan)
  const turns = read(collapsedTurns)
  const agents = read(collapsedAgents)
  const view = inspectSpans(data, order)
  if (!view.rows.length) return (
    <Callout icon="activity" title="Waterfall unavailable" tone="warning">
      <Text size="sm">{view.returned ? 'The worker returned invalid span records.' : 'The log returned no usable span records.'}</Text>
      <Button size="sm" variant="outline" onPress={onRetry}>Retry trace</Button>
    </Callout>
  )

  const byId = new Map(view.rows.map(row => [row.span.id, row]))
  const groups = [...new Set(view.rows.map(row => row.span.group))]
  const parentRows = new Set(view.rows.flatMap(row => row.parent ? [row.parent.id] : []))
  const visible = view.rows.filter(row => {
    if (agents.includes(row.span.group)) return false
    let parent = row.parent
    while (parent) {
      if (turns.includes(parent.id)) return false
      parent = byId.get(parent.id)?.parent ?? null
    }
    return true
  })
  const rows = visible.slice(0, limit)
  return (
    <Stack gap="xs">
      <Row align="center" justify="between" wrap>
        <Heading level={3}>Span waterfall</Heading>
        <Text size="xs" muted>{view.count === null ? `${view.returned} returned` : `${view.returned} of ${view.count} spans`}</Text>
      </Row>
      {view.count !== null && view.returned < view.count && <Text size="xs" muted>Partial trace · recent spans and their ancestors.</Text>}
      {view.skipped > 0 && <Callout title="Some span rows were invalid" tone="warning"><Text size="sm">{`${view.skipped} skipped`}</Text></Callout>}
      <Row gap="xs" align="start" wrap>
        <Select label="Span order" labelHidden value={order}
          options={[{ value: 'tree', label: 'By parent' }, { value: 'time', label: 'By time' }]}
          onChange={value => { set(spanOrder, value as SpanOrder); set(spanPageSize, 24); set(selectedSpan, null) }} />
        <Collapsible title="Agent groups">
          <Stack gap="xs">
            {groups.map(group => <Switch key={group} label={group} checked={!agents.includes(group)}
              onChange={visible => set(collapsedAgents, visible ? agents.filter(name => name !== group) : [...agents, group])} />)}
          </Stack>
        </Collapsible>
      </Row>
      <Row justify="between" align="center" wrap>
        <Text size="xs" muted>0s</Text>
        <Text size="xs" muted>{view.elapsed === null ? 'Time scale unavailable' : duration(view.elapsed)}</Text>
      </Row>
      <Text size="xs" muted>Model marks show when usage was recorded.</Text>
      <List label="Run spans">
        {rows.map(row => {
          const span = row.span
          const branch = order === 'tree' && row.depth ? `${'│ '.repeat(Math.min(3, row.depth - 1))}↳ ` : ''
          const label = `${branch}${spanLabel(span)}`
          const expandable = span.kind === 'turn' && parentRows.has(span.id)
          const collapsed = turns.includes(span.id)
          const badge = span.kind === 'tool' ? 'Tool' : span.kind === 'model' ? 'Model' : 'Turn'
          return (
            <ListItem key={String(span.id)} title={wrappedTitle(label)} current={chosen === span.id}
              onPress={() => {
                set(selectedSpan, expandable || chosen !== span.id ? span.id : null)
                if (expandable) set(collapsedTurns, collapsed ? turns.filter(id => id !== span.id) : [...turns, span.id])
              }}>
              <Row justify="between" align="center" wrap gap="xs">
                <Text size="xs" muted>{`${badge} · ${spanTiming(span)}`}</Text>
                {expandable && <Text size="xs" tone="accent">{collapsed ? 'Show children' : 'Hide children'}</Text>}
                {span.kind === 'model' && <Text size="xs" weight="medium">{`${tileCount(span.input ?? null)} in`}</Text>}
              </Row>
              <SpanTrack span={span} elapsed={view.elapsed} />
              {row.parent && row.parent.group !== span.group && <Text size="xs" muted>{`↳ ${spanLabel(row.parent)}`}</Text>}
              {chosen === span.id && <SpanInspector row={row} />}
            </ListItem>
          )
        })}
      </List>
      {!rows.length && <Text size="sm" muted>Show an agent group to see its spans.</Text>}
      {rows.length < visible.length && <Button variant="outline" size="sm" onPress={() => set(spanPageSize, limit + 24)}>
        {`Show more · ${rows.length} of ${visible.length}`}
      </Button>}
    </Stack>
  )
}

function coverageText({ returned, requestCount, groups }: ReturnType<typeof inspectTrace>) {
  if (requestCount === null) {
    return `${number.format(returned)} returned ${returned === 1 ? 'request' : 'requests'} · total count unavailable`
  }
  if (returned < requestCount) {
    return `Latest ${number.format(returned)} of ${number.format(requestCount)} requests · visible groups only`
  }
  const groupCount = groups.length
  return `${number.format(returned)} of ${number.format(requestCount)} ${requestCount === 1 ? 'request' : 'requests'} · ${number.format(groupCount)} label ${groupCount === 1 ? 'group' : 'groups'}`
}

function TraceContent({ data, onRetry }: { data: Trace; onRetry: () => void }) {
  const view = inspectTrace(data)
  const activeTab = read(traceTab)
  return (
    <Stack gap="md">
      <Stack gap="xs">
        <TokenTotals input={data.input} output={data.output} cache={formatShare(data.cached ?? -1, data.input ?? -1) ?? '—'} />
        <Text size="sm">{coverageText(view)}</Text>
        <Collapsible title="Recorded run totals">
          <Text size="sm">{tokenPair(data)}</Text>
          <Text size="sm">{`Cached input ${formatCount(data.cached)}`}</Text>
        </Collapsible>
      </Stack>
      {view.skipped > 0 && (
        <Callout tone="warning" title="Some request rows have unavailable usage">
          <Text>{`${number.format(view.skipped)} skipped`}</Text>
        </Callout>
      )}
      {view.totalsMismatch && <Callout tone="warning" title="Request totals do not reconcile" />}
      {data.lineageIncomplete && <Callout title="Some related logs are unavailable" tone="warning" />}
      <Select label="Trace breakdown" labelHidden value={activeTab} options={traceViews}
        onChange={value => set(traceTab, value as TraceTab)} />
      {activeTab === 'trace' && <SpanWaterfall data={data} onRetry={onRetry} />}
      {activeTab === 'agents' && <Agents view={view} />}
      {activeTab === 'timeline' && <Timeline view={view} />}
      {activeTab === 'context' && <Context categories={data.categories} />}
    </Stack>
  )
}

function Detail({ view: { session, reply } }: { view: DetailView }) {
  return (
    <Box direction="column" padding="sm" gap="sm">
      <Row justify="between" align="center" wrap>
        <Button size="sm" variant="ghost" onPress={closeDetail}>Back to sessions</Button>
        <Badge>{agentNames[session.agent]}</Badge>
      </Row>
      <Heading level={1}>{wrappedTitle(session.title)}</Heading>
      <Row gap="xs" align="center" wrap>
        {session.project && session.project !== session.title && <Text size="sm" muted>{wrappedTitle(session.project)}</Text>}
        <Text size="sm" muted>{`Session #${session.sessionRef?.slice(0, 6)}`}</Text>
        <RelativeTime at={session.updated} muted />
      </Row>
      {!reply && <Spinner label="Reading trace" />}
      {reply?.error && (
        <Callout tone="danger" title="Trace unavailable">
          <Stack gap="sm">
            <Text>{reply.error}</Text>
            <Button size="sm" variant="outline" onPress={() => openDetail(session)}>Retry trace</Button>
          </Stack>
        </Callout>
      )}
      {reply?.data && <TraceContent data={reply.data} onRetry={() => openDetail(session)} />}
    </Box>
  )
}

export default function Panel() {
  const detail = read(detailView)
  if (detail) return <Detail view={detail} />

  const report = read(summary)
  const loading = read(scanning)
  const opening = read(openingWeb)
  const launchError = read(webError)
  const settings = read(showSettings)
  return (
    <Box direction="column" padding="sm" gap="sm">
      <Row gap="xs" align="center" justify="between" wrap>
        <Heading level={1}>Token usage</Heading>
        <Row gap="none" align="center">
          <IconButton icon="refresh" label="Refresh sessions" size="sm" disabled={loading} onPress={() => loadSessions()} />
          <IconButton icon="open-external" label="Open web dashboard" size="sm" disabled={opening} onPress={openWebDashboard} />
          <IconButton icon="settings" label="Display settings" size="sm" variant={settings ? 'outline' : 'ghost'}
            onPress={() => set(showSettings, !settings)} />
        </Row>
      </Row>
      <Row gap="xs">
        <Box grow shrink width="50%" minWidth={0}>
          <Select label="Time range" labelHidden options={dayOptions} value={String(read(days))}
            disabled={loading} onChange={value => loadSessions(Number(value) as Days)} />
        </Box>
        <Box grow shrink width="50%" minWidth={0}>
          <Select label="Sort sessions" labelHidden options={sortOptions} value={read(sort)}
            disabled={loading} onChange={value => loadSessions(read(days), value as Sort)} />
        </Box>
      </Row>
      {settings && <Box padding="xs" gap="xs" background="muted" radius="sm">
        <Switch label="Exact token counts" checked={read(exactCounts)} onChange={value => set(exactCounts, value)} />
        {report?.data && <Text size="xs" muted>{`${formatCount(report.data.cached)} cached input tokens`}</Text>}
        <Text size="xs" muted>The range uses each session’s last update. Totals cover full sessions.</Text>
      </Box>}
      {opening && <Spinner label="Opening web dashboard" />}
      {launchError && (
        <Callout tone="danger" title="Web dashboard unavailable"><Text>{launchError}</Text></Callout>
      )}
      {loading && <Spinner label="Reading local sessions" />}
      {!loading && report?.error && (
        <Callout tone="danger" title="Sessions unavailable">
          <Stack gap="sm">
            <Text>{report.error}</Text>
            <Button size="sm" variant="outline" onPress={() => loadSessions()}>Retry sessions</Button>
          </Stack>
        </Callout>
      )}
      {!loading && report?.data && <SessionList data={report.data} />}
    </Box>
  )
}

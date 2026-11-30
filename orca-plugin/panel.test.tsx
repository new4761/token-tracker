import { assert, mockHost, mount, test } from 'orca/testing'
import type { TestPanel } from 'orca/testing'
import * as panel from './panel'
import type { Reply, Summary, Trace } from './protocol'

const codex = {
  key: 'a'.repeat(64), sessionRef: 'e'.repeat(64), agent: 'codex' as const, title: 'Sample checkout review', project: 'sample',
  input: 900, output: 200, updated: 1_800_000_000_000,
}
const sessions: Summary = {
  input: 1_020, output: 250, cached: 600, count: 3, unreadable: 1,
  sessions: [codex, { ...codex, key: 'b'.repeat(64), sessionRef: null, agent: 'claude', title: 'Review notes', input: 120, output: 50 }],
}
const identity = { key: codex.key, sessionRef: codex.sessionRef }
const trace: Trace = {
  ...identity, cached: null, lineageIncomplete: false, spanCount: 0, elapsedMs: null, spans: [],
  input: 1_000, output: 50, requestCount: 5,
  requests: [
    { label: 'Lead · model request 2', offsetMs: 3000, input: 400, output: 15, cached: null },
    { label: 'Subagent 1 · model request 2', offsetMs: 2000, input: 275, output: 15, cached: null },
    { label: 'Lead · model request 1', offsetMs: 1250, input: 200, output: 10, cached: null },
    { label: 'Subagent 1 · model request 1', offsetMs: 1250, input: 100, output: 5, cached: null },
    { label: 'Other request', offsetMs: -1, input: 25, output: 5, cached: null },
  ],
  categories: [{ name: 'file reads', added: 20, resent: 20 }, { name: 'startup prefix', added: 20, resent: 80 }],
}
const breakdown = { label: 'Trace breakdown' }

function checkPanel(view: TestPanel) {
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.warnings, [])
  assert.deepEqual(view.refusals, [])
  assert.ok(!/NaN|Infinity/.test(JSON.stringify(view.tree())))
}

function rowTitles(view: TestPanel) {
  return view.findAll({ type: 'ListItem' }).map(item => item.props.title)
}

function sessionKeys(view: TestPanel) {
  return view.findAll({ type: 'ListItem' }).map(item => item.key)
}

test('automatically loads the last seven days, sorts sessions and returns to the same list', async () => {
  const selections: string[] = []
  const host = mockHost({ requests: {
    'usage.summary': input => {
      selections.push(`${input.days}/${input.sort}`)
      return { data: sessions }
    },
    'usage.trace': input => {
      assert.deepEqual(input, identity)
      return { data: trace }
    },
  } })
  const view = await mount(panel, { host })
  try {
    assert.deepEqual(selections, ['7/updated'])
    assert.equal(view.find({ text: 'Load sessions' }), null)
    assert.ok(view.find({ text: 'Input tokens' }))
    assert.ok(view.find({ text: 'Output tokens' }))
    assert.ok(view.find({ text: '58.8%' }))
    assert.equal(view.find({ label: 'Exact token counts' }), null)
    await view.press({ label: 'Display settings' })
    assert.ok(view.find({ label: 'Exact token counts' }))
    await view.press({ label: 'Display settings' })
    const codexRow = view.find({ type: 'ListItem', text: /Trace ›/ })
    assert.match(codexRow?.text ?? '', /^Sample checkout review\b/)
    assert.match(codexRow?.text ?? '', /sample.*Codex/)
    assert.match(codexRow?.text ?? '', /#eeeeee/)
    assert.match(codexRow?.text ?? '', /900 in · 200 out/)
    assert.ok(view.find({ text: '1 skipped' }))
    assert.ok(view.find({ text: '2 of 3' }))
    await view.select({ label: 'Time range' }, '30')
    await view.select({ label: 'Sort sessions' }, 'output')
    assert.deepEqual(selections, ['7/updated', '30/updated', '30/output'])
    const notes = view.find({ type: 'ListItem', text: /Review notes/ })
    assert.ok(notes)
    assert.equal(notes.props.onPress, undefined)
    await view.press({ testId: codex.key })
    assert.ok(view.find({ type: 'Heading', text: 'Sample checkout review' }))
    assert.ok(view.find({ text: 'Session #eeeeee' }))
    assert.ok(view.find({ text: '5 of 5 requests · 3 label groups' }))
    assert.equal(view.find({ text: /Cached share of input/ }), null)
    await view.press({ text: 'Back to sessions' })
    assert.deepEqual(sessionKeys(view), sessions.sessions.map(session => session.key))
    assert.equal(view.valueOf({ label: 'Time range' }), '30')
    assert.equal(view.valueOf({ label: 'Sort sessions' }), 'output')
    assert.deepEqual(selections, ['7/updated', '30/updated', '30/output'])
    checkPanel(view)
  } finally {
    await view.unmount()
  }
})

test('opens a Codex trace and keeps expansion, inspection and filtering across tabs', async () => {
  let traceReads = 0
  const host = mockHost({ requests: {
    'usage.summary': { data: sessions },
    'usage.trace': () => { traceReads++; return { data: trace } },
  } })
  const view = await mount(panel, { host })
  try {
    await view.press({ testId: codex.key })
    assert.equal(view.valueOf(breakdown), 'trace')
    await view.select(breakdown, 'agents')
    assert.deepEqual(rowTitles(view), [])
    assert.ok(view.find({ text: '600 input · 25 output' }))
    assert.ok(view.find({ text: '60.0% of visible input' }))
    await view.press({ text: 'Inspect request' })
    assert.deepEqual(rowTitles(view), ['Request 1', 'Request 2'])
    assert.ok(view.find({ text: '+200 input vs previous visible request (+100%)' }))
    await view.press({ text: 'Show 2 requests' })
    await view.press({ text: 'Show 1 request' })
    assert.equal(rowTitles(view).length, 5)
    await view.select(breakdown, 'timeline')
    assert.deepEqual(rowTitles(view), [
      'Lead · Request 1', 'Subagent 1 · Request 1', 'Subagent 1 · Request 2', 'Lead · Request 2', 'Unclassified · Other request',
    ])
    assert.ok(view.find({ text: '+1.25s' }))
    await view.select({ label: 'Agent' }, 'Subagent 1')
    assert.ok(view.find({ text: 'Showing 2 of 5 returned requests' }))
    await view.press({ type: 'ListItem', label: 'Subagent 1 · Request 2' })
    assert.ok(view.find({ text: '+175 input vs previous visible request (+175%)' }))
    await view.select(breakdown, 'context')
    const categories = view.findAll({ type: 'ListItem' })
    assert.match(categories[0].text, /^startup prefix/)
    assert.match(categories[1].text, /^file reads/)
    assert.ok(view.find({ text: '80.0% of estimated resent sum' }))
    await view.select(breakdown, 'timeline')
    assert.equal(view.valueOf({ label: 'Agent' }), 'Subagent 1')
    await view.select(breakdown, 'agents')
    assert.equal(rowTitles(view).length, 5)
    await view.press(view.findAll({ type: 'Button', text: 'Hide requests' })[1])
    assert.equal(view.find({ text: 'Request details' }), null)
    await view.press({ text: 'Back to sessions' })
    assert.deepEqual(sessionKeys(view), sessions.sessions.map(session => session.key))
    await view.press({ testId: codex.key })
    assert.equal(view.valueOf(breakdown), 'trace')
    await view.select(breakdown, 'agents')
    assert.deepEqual(rowTitles(view), [])
    assert.equal(traceReads, 2)
    checkPanel(view)
  } finally {
    await view.unmount()
  }
})

test('reports caps and keeps full run totals separate from visible group totals', async () => {
  const capped: Trace = {
    ...trace, input: 140, output: 280, requestCount: 140, categories: [],
    requests: Array.from({ length: 100 }, (_, index) => ({
      label: `Lead · model request ${index + 41}`, offsetMs: index, input: 1, output: 2, cached: null,
    })),
  }
  const host = mockHost({ requests: { 'usage.summary': { data: sessions }, 'usage.trace': { data: capped } } })
  const view = await mount(panel, { host })
  try {
    await view.press({ testId: codex.key })
    assert.ok(view.find({ text: 'Latest 100 of 140 requests · visible groups only' }))
    assert.ok(view.find({ text: '140' }))
    await view.select(breakdown, 'agents')
    assert.ok(view.find({ text: '100 input · 200 output' }))
    assert.ok(view.find({ text: 'Lead · Request 41 · 1 input' }))
    assert.equal(view.find({ label: 'Request totals do not reconcile' }), null)
    await view.select(breakdown, 'timeline')
    assert.equal(rowTitles(view).length, 100)
    checkPanel(view)
  } finally {
    await view.unmount()
  }
})

test('discloses invalid, duplicate, untimed and non-reconciling request data', async () => {
  const incomplete: Trace = {
    ...trace, input: 4, output: 17, requestCount: 6,
    requests: [
      { label: 'Lead · model request 1', offsetMs: 10, input: 0, output: 4, cached: null },
      { label: 'Lead · model request 1', offsetMs: 10, input: 1, output: 5, cached: null },
      { label: 'Lead · model request 2 extra', offsetMs: 10, input: 1, output: 1, cached: null },
      { label: 'Lead · model request 3', offsetMs: null, input: 1, output: 1, cached: null },
      { label: 'Lead · model request 4', offsetMs: 30, input: -1, output: 2, cached: null },
      { label: 'Lead · model request 5', offsetMs: 40, input: 2, output: null, cached: null },
    ],
    categories: [{ name: 'invalid', added: -1, resent: 50 }, { name: 'zero', added: 1, resent: 0 }],
  }
  const host = mockHost({ requests: { 'usage.summary': { data: sessions }, 'usage.trace': { data: incomplete } } })
  const view = await mount(panel, { host })
  try {
    await view.press({ testId: codex.key })
    assert.ok(view.find({ text: '1 skipped' }))
    assert.ok(view.find({ label: 'Request totals do not reconcile' }))
    await view.select(breakdown, 'timeline')
    const rows = view.findAll({ type: 'ListItem' })
    assert.deepEqual(rowTitles(view), [
      'Lead · Request 1', 'Lead · Request 1', 'Unclassified · Lead · model request 2 extra', 'Lead · Request 5', 'Lead · Request 3',
    ])
    await view.press(rows[1])
    assert.ok(view.find({ text: '+1 input vs previous visible request' }))
    await view.press(rows[2])
    assert.equal(view.find({ text: /vs previous visible request/ }), null)
    await view.press(rows[4])
    assert.ok(view.find({ text: 'Offset unavailable' }))
    assert.equal(view.find({ text: /vs previous visible request/ }), null)
    await view.select(breakdown, 'context')
    assert.ok(view.find({ label: 'Some category values are unavailable' }))
    assert.ok(view.find({ text: 'Resent 50 · Added Unavailable' }))
    assert.equal(view.find({ text: /of estimated resent sum/ }), null)
    checkPanel(view)
  } finally {
    await view.unmount()
  }
})

test('keeps context accessible without timed rows and displays unknown coverage and zero denominators', async () => {
  const withNoTime: Trace = {
    ...trace, input: 0, output: 1, requestCount: -1, categories: trace.categories,
    requests: [{ label: 'Lead · model request 1', offsetMs: -1, input: 0, output: 1, cached: null }],
  }
  let current = withNoTime
  const host = mockHost({ requests: {
    'usage.trace': () => ({ data: current }),
    'usage.summary': { data: { ...sessions, input: 0, cached: 1 } },
  } })
  const view = await mount(panel, { host })
  try {
    assert.ok(view.find({ text: '—' }))
    await view.press({ testId: codex.key })
    assert.ok(view.find({ text: '1 returned request · total count unavailable' }))
    await view.select(breakdown, 'agents')
    assert.ok(view.find({ text: 'Visible input share unavailable' }))
    await view.select(breakdown, 'timeline')
    assert.ok(view.find({ text: 'No timed model requests' }))
    await view.select(breakdown, 'context')
    assert.ok(view.find({ text: '80.0% of estimated resent sum' }))
    await view.press({ text: 'Back to sessions' })
    current = { ...withNoTime, requests: [] }
    await view.press({ testId: codex.key })
    await view.select(breakdown, 'agents')
    assert.ok(view.find({ label: 'No model request usage available' }))
    await view.select(breakdown, 'context')
    assert.ok(view.find({ text: '80.0% of estimated resent sum' }))
    checkPanel(view)
  } finally {
    await view.unmount()
  }
})

test('supports retry after read errors, disables load while reading, and discards a reply after Back', async () => {
  let sessionAttempts = 0
  let traceAttempts = 0
  let finishSessions: (reply: Reply<Summary>) => void = () => {}
  const deferredSessions = new Promise<Reply<Summary>>(resolve => { finishSessions = resolve })
  let finishTrace: (reply: Reply<Trace>) => void = () => {}
  const deferredTrace = new Promise<Reply<Trace>>(resolve => { finishTrace = resolve })
  const host = mockHost({ requests: {
    'usage.summary': () => ++sessionAttempts === 2 ? deferredSessions : { data: sessions },
    'usage.trace': () => {
      traceAttempts++
      if (traceAttempts === 1) return { error: 'Could not read this trace.' }
      if (traceAttempts === 2) return deferredTrace
      return { data: trace }
    },
  } })
  const view = await mount(panel, { host })
  const waitForRender = async (predicate: () => boolean, description: string) => {
    for (let attempt = 0; attempt < 100; attempt++) {
      if (predicate()) return
      await new Promise<void>(resolve => setTimeout(resolve, 5))
    }
    assert.fail(`Orca did not render ${description}`)
  }
  try {
    const refresh = view.press({ label: 'Refresh sessions' })
    await waitForRender(() => Boolean(view.find({ label: 'Refresh sessions' })?.disabled), 'the pending refresh')
    assert.ok(view.find({ label: 'Time range' })?.disabled)
    assert.ok(view.find({ label: 'Open web dashboard' }))
    finishSessions({ error: 'Could not read local logs.' })
    await refresh
    assert.ok(view.find({ label: 'Sessions unavailable' }))
    await view.press({ text: 'Retry sessions' })
    await view.press({ testId: codex.key })
    assert.ok(view.find({ label: 'Trace unavailable' }))
    const retry = view.press({ text: 'Retry trace' })
    await waitForRender(() => Boolean(view.find({ label: 'Reading trace' })), 'the pending trace')
    const back = view.press({ text: 'Back to sessions' })
    await waitForRender(() => Boolean(view.find({ label: 'Refresh sessions' })), 'the overview after Back')
    finishTrace({ error: 'Late reply' })
    await Promise.all([back, retry])
    assert.deepEqual(sessionKeys(view), sessions.sessions.map(session => session.key))
    await view.press({ testId: codex.key })
    assert.equal(view.valueOf(breakdown), 'trace')
    await view.select(breakdown, 'agents')
    assert.equal(view.find({ text: 'Late reply' }), null)
    assert.equal(sessionAttempts, 3)
    assert.equal(traceAttempts, 3)
    checkPanel(view)
  } finally {
    finishSessions({ data: sessions })
    finishTrace({ data: trace })
    await view.unmount()
  }
})

test('launches the web dashboard on demand and keeps the button available after an error', async () => {
  let finishLaunch: (reply: Reply<null>) => void = () => {}
  const launchReply = new Promise<Reply<null>>(resolve => { finishLaunch = resolve })
  let launches = 0
  let scans = 0
  const host = mockHost({ requests: {
    'usage.openWeb': () => ++launches === 1 ? launchReply : { data: null },
    'usage.summary': () => { scans++; return { data: sessions } },
  } })
  const view = await mount(panel, { host })
  try {
    assert.equal(view.find({ text: 'Example' }), null)
    assert.equal(launches, 0)
    const launch = view.press({ label: 'Open web dashboard' })
    await new Promise<void>(resolve => setTimeout(resolve, 0))
    assert.ok(view.find({ label: 'Open web dashboard' })?.disabled)
    finishLaunch({ error: 'Could not start the local dashboard.' })
    await launch
    assert.ok(view.find({ label: 'Web dashboard unavailable' }))
    assert.equal(scans, 1)
    assert.equal(view.find({ text: 'Example' }), null)
    await view.press({ label: 'Open web dashboard' })
    assert.equal(view.find({ label: 'Web dashboard unavailable' }), null)
    assert.equal(launches, 2)
    assert.equal(scans, 1)
    checkPanel(view)
  } finally {
    finishLaunch({ data: null })
    await view.unmount()
  }
})


const waterfall: Trace = {
  ...trace, spanCount: 4, elapsedMs: 43000,
  spans: [
    { id: 1, parentId: null, group: 'Lead', kind: 'turn', label: 'Turn 1', offsetMs: 0, durationMs: 43000 },
    { id: 2, parentId: 1, group: 'Lead', kind: 'tool', label: 'spawn_agent', offsetMs: 13000, durationMs: 3000 },
    { id: 3, parentId: 1, group: 'Subagent 1', kind: 'turn', label: 'Turn 1', offsetMs: 15000, durationMs: 23000 },
    { id: 4, parentId: 3, group: 'Subagent 1', kind: 'model', label: 'model request 1', offsetMs: 16000, durationMs: null,
      input: 6200, output: 150, cached: 0 },
  ],
}

test('opens the waterfall for the selected session, expands groups, and inspects recorded usage', async () => {
  let webLaunches = 0
  const host = mockHost({ requests: {
    'usage.summary': { data: sessions },
    'usage.trace': input => { assert.deepEqual(input, identity); return { data: waterfall } },
    'usage.openWeb': () => { webLaunches++; return { data: null } },
  } })
  const view = await mount(panel, { host })
  try {
    assert.equal(view.find({ text: 'Latest Codex trace' }), null)
    assert.equal(view.find({ text: 'Example' }), null)
    await view.press({ testId: codex.key })
    assert.equal(view.valueOf(breakdown), 'trace')
    assert.ok(view.find({ text: '4 of 4 spans' }))
    assert.ok(view.find({ text: '43s' }))
    assert.ok(view.findAll({ type: 'Box' }).some(box => box.props.width === '34%'))
    await view.select({ label: 'Span order' }, 'time')
    const worker = { type: 'ListItem' as const, label: 'Subagent 1 · Turn 1' }
    await view.press(worker)
    assert.ok(view.find({ text: 'Parent: Lead · Turn 1' }))
    assert.ok(view.find({ text: 'Show children' }))
    assert.equal(rowTitles(view).length, 3)
    await view.press(worker)
    assert.equal(rowTitles(view).length, 4)
    await view.press({ type: 'ListItem', label: 'Subagent 1 · Model 1' })
    assert.ok(view.find({ text: 'Input 6,200 · Output 150' }))
    assert.ok(view.find({ text: 'Cached input 0' }))
    assert.ok(view.find({ text: 'Provider request duration unavailable.' }))
    await view.toggle({ label: 'Agent groups' })
    await view.toggle({ label: 'Subagent 1' })
    assert.equal(rowTitles(view).length, 2)
    assert.equal(webLaunches, 0)
    checkPanel(view)
  } finally { await view.unmount() }
})

test('blocks a mismatched trace and offers retry for an empty waterfall', async () => {
  let current = { ...trace, sessionRef: 'f'.repeat(64) }
  const host = mockHost({ requests: {
    'usage.summary': { data: sessions }, 'usage.trace': () => ({ data: current }),
  } })
  const view = await mount(panel, { host })
  try {
    await view.press({ testId: codex.key })
    assert.ok(view.find({ text: 'The worker returned a different Codex session. Refresh sessions and retry.' }))
    assert.equal(view.find({ label: 'Run spans' }), null)
    current = trace
    await view.press({ text: 'Retry trace' })
    assert.equal(view.valueOf(breakdown), 'trace')
    assert.ok(view.find({ label: 'Waterfall unavailable' }))
    await view.select(breakdown, 'timeline')
    assert.ok(view.find({ text: '+1.25s' }))
    checkPanel(view)
  } finally { await view.unmount() }
})

test('pages a capped waterfall', async () => {
  const capped: Trace = {
    ...waterfall, elapsedMs: 32000, spanCount: 200,
    spans: Array.from({ length: 160 }, (_, id) => ({
      id, parentId: null, kind: 'tool', label: 'file reads', group: 'Lead',
      offsetMs: id * 200, durationMs: 100, added: 0, resent: 0,
    })),
  }
  const host = mockHost({ requests: {
    'usage.summary': { data: sessions }, 'usage.trace': { data: capped },
  } })
  const view = await mount(panel, { host })
  try {
    await view.press({ testId: codex.key })
    assert.ok(view.find({ text: '160 of 200 spans' }))
    assert.ok(view.find({ text: 'Partial trace · recent spans and their ancestors.' }))
    assert.equal(rowTitles(view).length, 24)
    await view.press({ text: 'Show more · 24 of 160' })
    assert.equal(rowTitles(view).length, 48)
    checkPanel(view)
  } finally { await view.unmount() }
})

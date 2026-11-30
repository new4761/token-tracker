import { assert, mountWorker, test } from 'orca/testing'
import * as main from './worker.mjs'

test('reports an invalid dashboard port from the bundled Python launcher', async () => {
  const savedPort = process.env.AGENT_SESSIONS_PORT
  const worker = await mountWorker(main)
  process.env.AGENT_SESSIONS_PORT = 'invalid'
  try {
    assert.deepEqual(await worker.request('usage.openWeb', null), {
      error: 'Set AGENT_SESSIONS_PORT to a port between 1 and 65535.',
    })
    assert.deepEqual(worker.refusals, [])
  } finally {
    if (savedPort === undefined) delete process.env.AGENT_SESSIONS_PORT
    else process.env.AGENT_SESSIONS_PORT = savedPort
    await worker.deactivate()
  }
})

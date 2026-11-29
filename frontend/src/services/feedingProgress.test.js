import test from 'node:test'
import assert from 'node:assert/strict'

import { commandFeedProgress } from './feedingProgress.js'

test('counts a short feed command at the saved feed rate and stops at its target', () => {
  const start = Date.parse('2026-11-29T12:00:00Z')
  const summary = { last_command_at: new Date(start).toISOString(), last_command_grams: 80 }
  const during = commandFeedProgress(summary, 1200, start + 2000)
  assert.equal(during.estimatedGrams, 40)
  assert.equal(during.progressPercent, 50)
  assert.equal(during.secondsRemaining, 2)
  assert.equal(during.active, true)

  const finished = commandFeedProgress(summary, 1200, start + 5000)
  assert.equal(finished.estimatedGrams, 80)
  assert.equal(finished.progressPercent, 100)
  assert.equal(finished.active, false)
  assert.equal(commandFeedProgress(summary, 1200, start + 20_000), null)
})

test('does not show progress without a valid recorded command', () => {
  assert.equal(commandFeedProgress(null, 1200), null)
  assert.equal(commandFeedProgress({ last_command_at: 'invalid', last_command_grams: 80 }, 1200), null)
  assert.equal(commandFeedProgress({ last_command_at: '2026-11-29T12:00:00Z', last_command_grams: 80 }, 0), null)
  assert.equal(commandFeedProgress({ last_at: '2026-11-29T12:00:00Z', last_grams: 80 }, 1200), null)
})

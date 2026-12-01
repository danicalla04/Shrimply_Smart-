import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { buildHistoricalAdvice } from './historicalAdvice.js'

test('builds recommendations from the imported batch records used by Analytics', () => {
  const records = JSON.parse(readFileSync(new URL('../../../backend/api/data/season_records.json', import.meta.url), 'utf8'))
  const batch16 = buildHistoricalAdvice(records['16'])
  assert.ok(batch16.counts.feeding > 0)
  assert.ok(batch16.counts.sampling > 0)
  assert.ok(batch16.cards.some(card => card.title.includes('feeding')))
  assert.ok(batch16.cards.some(card => card.title.includes('sampling')))
  assert.equal(batch16.cards.some(card => card.title.includes('water')), false)

  const batch15 = buildHistoricalAdvice(records['15'])
  assert.ok(batch15.counts.water > 0)
  assert.ok(batch15.cards.some(card => card.title.includes('water')))
})

test('does not turn missing or invalid historical measurements into advice', () => {
  const advice = buildHistoricalAdvice({
    feeding_days: [{ date: '2026-01-01', total_feed_kg: null }],
    sampling_rows: [{ doc: 10, abw_g: 999 }],
    water_days: [],
  })
  assert.deepEqual(advice.counts, { feeding: 0, sampling: 0, water: 0 })
  assert.deepEqual(advice.cards, [])
})

test('shows the last saved sensor values and date without treating them as live', () => {
  const advice = buildHistoricalAdvice({}, {
    timestamp: '2026-11-30T11:30:00+08:00',
    temperature: 28,
    ph: 7.5,
    turbidity: 20,
    tds: 800,
  })
  assert.equal(advice.cards.length, 1)
  assert.match(advice.cards[0].detail, /temperature 28°C/)
  assert.match(advice.cards[0].detail, /pH 7.5/)
  assert.match(advice.cards[0].action, /not necessarily a live measurement/)
})

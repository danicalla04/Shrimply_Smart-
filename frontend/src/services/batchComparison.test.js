import test from 'node:test'
import assert from 'node:assert/strict'
import { alignedByDoc, comparisonInsights, summarizeBatch } from './batchComparison.js'

test('compares dated batch data by DOC and leaves missing measurements blank', () => {
  const thresholds = { ph: { min: 6.5, max: 8.5 } }
  const first = summarizeBatch(
    { name: 'Batch 14', start_date: '2026-01-01', total_harvest_kg: 5000 },
    {
      feeding_days: [{ date: '2026-01-01', total_feed_kg: 10 }, { date: '2026-01-03', total_feed_kg: 14 }],
      water_days: [{ date: '2026-01-01', ph_am: 7.0, ph_pm: 7.2 }, { date: '2026-01-03', ph_am: 9, ph_pm: 9 }],
    }, thresholds,
  )
  const second = summarizeBatch(
    { name: 'Batch 15', start_date: '2026-05-30', total_harvest_kg: 5500 },
    { feeding_days: [{ date: '2026-05-31', total_feed_kg: 12 }], water_days: [] }, thresholds,
  )
  assert.equal(first.averageFeed, 12)
  assert.equal(first.waterStats.ph.outside, 1)
  assert.deepEqual(alignedByDoc(first, second, 'feed'), [
    { doc: 1, first: 10, second: null },
    { doc: 2, first: null, second: 12 },
    { doc: 3, first: 14, second: null },
  ])
  const insights = comparisonInsights(first, second, 'ph').join(' ')
  assert.match(insights, /not enough pH measurements/)
  assert.match(insights, /Batch 14 recorded feed increased from 10.00 to 14.00 kg\/day/)
})

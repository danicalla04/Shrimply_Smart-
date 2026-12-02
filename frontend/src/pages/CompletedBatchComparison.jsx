import { useMemo, useState } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { getSeasonSourceRecords } from '../services/seasonBackend'
import { fetchThresholds } from '../services/settings'
import { alignedByDoc, COMPARISON_METRICS, comparisonInsights, summarizeBatch } from '../services/batchComparison'

const chartStyle = { backgroundColor: '#061b2f', border: '1px solid #24516d', borderRadius: 10, color: '#e2f4ff' }

function ComparisonChart({ title, rows, leftName, rightName, unit }) {
  return <div className="glass-card p-5 min-w-0">
    <h3 className="text-lg font-semibold text-slate-100 mb-3">{title}</h3>
    {rows.length ? <ResponsiveContainer width="100%" height={270}>
      <LineChart data={rows} margin={{ top: 10, right: 18, bottom: 8, left: 0 }}>
        <CartesianGrid stroke="rgba(148,163,184,0.18)" strokeDasharray="3 3" />
        <XAxis dataKey="doc" tickFormatter={value => `DOC ${value}`} tick={{ fill: '#9fb6c9', fontSize: 11 }} minTickGap={28} />
        <YAxis tick={{ fill: '#9fb6c9', fontSize: 11 }} width={58} unit={unit} />
        <Tooltip contentStyle={chartStyle} formatter={(value, name) => [`${Number(value).toFixed(2)} ${unit}`, name]} labelFormatter={value => `Day of culture ${value}`} />
        <Legend />
        <Line type="linear" dataKey="first" name={leftName} stroke="#34d399" strokeWidth={2} dot={false} connectNulls={false} />
        <Line type="linear" dataKey="second" name={rightName} stroke="#38bdf8" strokeWidth={2} dot={false} connectNulls={false} />
      </LineChart>
    </ResponsiveContainer> : <p className="text-sm text-slate-400 py-12 text-center">No dated records for this measure in the selected batches.</p>}
  </div>
}

export default function CompletedBatchComparison({ seasons }) {
  const completed = useMemo(() => seasons.filter(season => !season.is_active && season.end_date), [seasons])
  const [firstId, setFirstId] = useState('')
  const [secondId, setSecondId] = useState('')
  const [metric, setMetric] = useState('ph')
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const compare = async () => {
    if (!firstId || !secondId || firstId === secondId) {
      setError('Choose two different completed batches.')
      return
    }
    const firstSeason = completed.find(season => String(season.id) === firstId)
    const secondSeason = completed.find(season => String(season.id) === secondId)
    if (!firstSeason || !secondSeason) return
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const [firstSource, secondSource, thresholds] = await Promise.all([
        getSeasonSourceRecords(firstId), getSeasonSourceRecords(secondId), fetchThresholds(),
      ])
      setResult({
        first: summarizeBatch(firstSeason, firstSource, thresholds),
        second: summarizeBatch(secondSeason, secondSource, thresholds),
      })
    } catch (err) {
      setError(err.message || 'Could not load batch comparison.')
    } finally {
      setLoading(false)
    }
  }

  const metricInfo = COMPARISON_METRICS.find(item => item.key === metric) || COMPARISON_METRICS[0]
  const first = result?.first
  const second = result?.second

  return <section className="space-y-4" aria-label="Completed batch comparison">
    <div className="glass-card p-5">
      <h2 className="text-xl font-bold text-slate-100">Compare completed batches</h2>
      <p className="text-sm text-cyan-100/70 mt-1">Compare recorded feeding and water measurements by day of culture. Active batches are excluded.</p>
      {completed.length < 2 ? <p className="text-sm text-slate-400 mt-4">At least two completed batches with end dates are needed.</p> : <div className="flex flex-wrap items-end gap-3 mt-4">
        <label className="text-sm text-slate-200">First batch
          <select value={firstId} onChange={event => { setFirstId(event.target.value); setResult(null) }} className="block mt-1 rounded-lg bg-slate-900 border border-cyan-900 p-2 min-w-40">
            <option value="">Select batch</option>
            {completed.map(season => <option key={season.id} value={season.id}>{season.name}</option>)}
          </select>
        </label>
        <label className="text-sm text-slate-200">Second batch
          <select value={secondId} onChange={event => { setSecondId(event.target.value); setResult(null) }} className="block mt-1 rounded-lg bg-slate-900 border border-cyan-900 p-2 min-w-40">
            <option value="">Select batch</option>
            {completed.map(season => <option key={season.id} value={season.id} disabled={String(season.id) === firstId}>{season.name}</option>)}
          </select>
        </label>
        <button type="button" onClick={compare} disabled={loading || !firstId || !secondId || firstId === secondId} className="px-4 py-2 rounded-lg bg-blue-600 text-white font-semibold disabled:opacity-50">{loading ? 'Comparing…' : 'Compare batches'}</button>
      </div>}
      {error && <p role="alert" className="text-sm text-rose-300 mt-3">{error}</p>}
    </div>

    {first && second && <>
      <div className="glass-card p-5 overflow-x-auto">
        <h3 className="text-lg font-semibold text-slate-100 mb-3">Recorded results</h3>
        <table className="w-full text-sm text-left text-slate-200 min-w-[580px]"><thead><tr className="text-cyan-200 border-b border-slate-700"><th className="p-2">Measure</th><th className="p-2">{first.season.name}</th><th className="p-2">{second.season.name}</th></tr></thead><tbody>
          <tr className="border-b border-slate-800"><td className="p-2">Average feed per recorded day</td><td className="p-2">{first.averageFeed === null ? 'No data' : `${first.averageFeed.toFixed(1)} kg (${first.feedDays} days)`}</td><td className="p-2">{second.averageFeed === null ? 'No data' : `${second.averageFeed.toFixed(1)} kg (${second.feedDays} days)`}</td></tr>
          <tr className="border-b border-slate-800"><td className="p-2">Average {metricInfo.label}</td><td className="p-2">{first.waterStats[metric].average === null ? 'No data' : `${first.waterStats[metric].average.toFixed(2)} ${metricInfo.unit} (${first.waterStats[metric].count} days)`}</td><td className="p-2">{second.waterStats[metric].average === null ? 'No data' : `${second.waterStats[metric].average.toFixed(2)} ${metricInfo.unit} (${second.waterStats[metric].count} days)`}</td></tr>
          <tr><td className="p-2">Recorded harvest</td><td className="p-2">{first.harvest === null ? 'No verified total' : `${first.harvest.toLocaleString()} kg`}</td><td className="p-2">{second.harvest === null ? 'No verified total' : `${second.harvest.toLocaleString()} kg`}</td></tr>
        </tbody></table>
      </div>
      <div className="flex items-center gap-2 text-sm text-slate-200">
        <label htmlFor="comparison-water-metric">Water parameter</label>
        <select id="comparison-water-metric" value={metric} onChange={event => setMetric(event.target.value)} className="rounded-lg bg-slate-900 border border-cyan-900 p-2">
          {COMPARISON_METRICS.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <ComparisonChart title="Daily feeding by DOC" rows={alignedByDoc(first, second, 'feed')} leftName={first.season.name} rightName={second.season.name} unit="kg" />
        <ComparisonChart title={`${metricInfo.label} by DOC`} rows={alignedByDoc(first, second, metric)} leftName={first.season.name} rightName={second.season.name} unit={metricInfo.unit} />
      </div>
      <div className="glass-card p-5">
        <h3 className="text-lg font-semibold text-slate-100 mb-3">Patterns and decisions to review</h3>
        <ul className="list-disc pl-5 space-y-2 text-sm text-slate-200">{comparisonInsights(first, second, metric).map((insight, index) => <li key={index}>{insight}</li>)}</ul>
        <p className="text-xs text-cyan-100/60 mt-4">Historical measurements are compared with today's saved sensor ranges. Missing days are not estimated; differences show associations, not causes.</p>
      </div>
    </>}
  </section>
}

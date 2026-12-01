import { useEffect, useMemo, useState } from 'react'
import {
  CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { getSeasonSourceRecords } from '../services/seasonBackend'

const WATER_METRICS = [
  { id: 'ph', label: 'pH', fields: ['ph_am', 'ph_pm'], unit: '' },
  { id: 'temperature', label: 'Temperature', fields: ['temperature_am_c', 'temperature_pm_c'], unit: '°C' },
  { id: 'turbidity', label: 'Turbidity', fields: ['turbidity_am_ntu', 'turbidity_pm_ntu'], unit: 'NTU' },
  { id: 'tds', label: 'TDS / EC', fields: ['tds_am_ppm', 'tds_pm_ppm'], unit: 'ppm' },
  { id: 'salinity', label: 'Salinity', fields: ['salinity_am', 'salinity_pm'], unit: 'ppt' },
  { id: 'ammonia', label: 'Ammonia', fields: ['ammonia'], unit: '' },
  { id: 'oxygen', label: 'Dissolved oxygen', fields: ['dissolved_oxygen'], unit: 'mg/L' },
  { id: 'alkalinity', label: 'Alkalinity', fields: ['alkalinity'], unit: 'mg/L' },
  { id: 'transparency', label: 'Transparency', fields: ['transparency_am_cm', 'transparency_pm_cm'], unit: 'cm' },
  { id: 'depth', label: 'Water depth', fields: ['water_depth_am_cm', 'water_depth_pm_cm'], unit: 'cm' },
]

const numberOrNull = (value) => {
  if (value === null || value === undefined || value === '') return null
  const parsed = Number(String(value).replaceAll(',', ''))
  return Number.isFinite(parsed) ? parsed : null
}

const dateLabel = value => value ? value.slice(5).replace('-', '/') : ''
const chartAxis = { stroke: '#9fb6c9', fontSize: 11 }
const chartGrid = { stroke: 'rgba(148, 163, 184, 0.18)', strokeDasharray: '3 3' }
const tooltipStyle = { backgroundColor: '#061b2f', border: '1px solid #24516d', borderRadius: 10, color: '#e2f4ff' }

function ChartCard({ title, description, children, empty }) {
  return (
    <section className="glass-card rounded-2xl p-5 min-w-0">
      <h3 className="text-lg font-semibold text-slate-100">{title}</h3>
      <p className="text-xs text-cyan-100/70 mt-1 mb-4">{description}</p>
      {empty ? <p className="text-sm text-slate-400 py-10 text-center">{empty}</p> : children}
    </section>
  )
}

export default function HistoricalAnalytics({ seasonId, seasons }) {
  const [source, setSource] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [waterMetricId, setWaterMetricId] = useState('ph')

  useEffect(() => {
    let active = true
    setSource(null)
    setError('')
    if (!seasonId) return () => { active = false }
    setLoading(true)
    getSeasonSourceRecords(seasonId)
      .then(data => { if (active) setSource(data) })
      .catch(() => { if (active) setError('Could not load historical source records.') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [seasonId])

  const feeding = useMemo(() => (source?.feeding_days || [])
    .map(row => ({ date: row.date, kg: numberOrNull(row.total_feed_kg) }))
    .filter(row => row.date && row.kg !== null)
    .sort((a, b) => a.date.localeCompare(b.date)), [source])

  const growth = useMemo(() => (source?.sampling_rows || [])
    .map(row => {
      const abw = numberOrNull(row.abw_g)
      const adg = numberOrNull(row.adg_g_day)
      return {
        date: row.sample_date,
        doc: numberOrNull(row.doc),
        dateStatus: row.date_status,
        abw: abw !== null && abw > 0 && abw <= 50 ? abw : null,
        adg: adg !== null && adg >= 0 && adg <= 2 ? adg : null,
      }
    })
    .filter(row => (row.doc !== null || row.date) && (row.abw !== null || row.adg !== null))
    .sort((a, b) => source?.batch_number === 15 || source?.batch_number === 16
      ? (a.doc ?? Infinity) - (b.doc ?? Infinity) : (a.date || '').localeCompare(b.date || '')), [source])
  const growthByDoc = source?.batch_number === 15 || source?.batch_number === 16

  const waterMetric = WATER_METRICS.find(metric => metric.id === waterMetricId) || WATER_METRICS[0]
  const water = useMemo(() => (source?.water_days || [])
    .map(row => ({
      date: row.date,
      first: numberOrNull(row[waterMetric.fields[0]]),
      second: waterMetric.fields[1] ? numberOrNull(row[waterMetric.fields[1]]) : null,
    }))
    .filter(row => row.date)
    .sort((a, b) => a.date.localeCompare(b.date)), [source, waterMetricId])

  const byBatch = useMemo(() => [...seasons]
    .sort((a, b) => (a.start_date || '').localeCompare(b.start_date || ''))
    .map(season => ({
      batch: season.name,
      harvest: season.harvest_total_source === 'none' ? null : numberOrNull(season.total_harvest_kg),
      sales: numberOrNull(season.financial_summary?.sales_php),
      cost: numberOrNull(season.financial_summary?.cost_php),
      profit: numberOrNull(season.financial_summary?.profit_php),
    })), [seasons])

  const hasHarvest = byBatch.some(row => row.harvest !== null)
  const hasMoney = byBatch.some(row => row.sales !== null || row.cost !== null || row.profit !== null)
  const money = value => value == null ? 'No data' : `₱${Number(value).toLocaleString('en-PH', { maximumFractionDigits: 2 })}`

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-2xl font-bold text-slate-100">Historical batch graphs</h2>
        <p className="text-sm text-cyan-100/70">Feeding, water, and growth follow the selected batch. Harvest and money compare all batches with verified totals.</p>
      </div>
      {error && <p className="text-sm text-rose-300">{error}</p>}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <ChartCard title="Daily feeding" description="Recorded feed per day (kg), not an estimate" empty={loading ? 'Loading feeding records…' : feeding.length ? '' : 'No dated feeding records for this batch.'}>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={feeding} margin={{ top: 12, right: 20, bottom: 8, left: 0 }}>
              <CartesianGrid {...chartGrid} /><XAxis dataKey="date" tickFormatter={dateLabel} minTickGap={28} tick={chartAxis} /><YAxis tick={chartAxis} unit=" kg" width={62} />
              <Tooltip contentStyle={tooltipStyle} formatter={value => [`${Number(value).toLocaleString()} kg`, 'Feed']} />
              <Line type="linear" dataKey="kg" name="Feed (kg)" stroke="#34d399" strokeWidth={2} dot={false} activeDot={{ r: 5 }} connectNulls={false} />
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard title="Water parameters" description={source?.water_source === 'SensorReading' ? 'Water Quality readings averaged by day and AM/PM; missing days stay blank' : 'Recorded measurements; select one parameter to keep its scale readable'} empty={loading ? 'Loading water records…' : source?.water_days?.length ? '' : 'No water readings for this batch.'}>
          <div className="mb-3">
            <label className="text-xs text-slate-300 mr-2" htmlFor="historical-water-metric">Parameter</label>
            <select id="historical-water-metric" value={waterMetricId} onChange={event => setWaterMetricId(event.target.value)} className="rounded-lg bg-slate-900 border border-cyan-900 text-slate-100 px-3 py-1 text-sm">
              {WATER_METRICS.map(metric => <option key={metric.id} value={metric.id}>{metric.label}</option>)}
            </select>
          </div>
          {water.length ? <ResponsiveContainer width="100%" height={240}>
            <LineChart data={water} margin={{ top: 12, right: 20, bottom: 8, left: 0 }}>
              <CartesianGrid {...chartGrid} /><XAxis dataKey="date" tickFormatter={dateLabel} minTickGap={28} tick={chartAxis} /><YAxis tick={chartAxis} width={52} unit={waterMetric.unit ? ` ${waterMetric.unit}` : ''} />
              <Tooltip contentStyle={tooltipStyle} formatter={(value, name) => [`${value}${waterMetric.unit ? ` ${waterMetric.unit}` : ''}`, name]} /><Legend />
              <Line type="linear" dataKey="first" name={waterMetric.fields[1] ? 'AM' : waterMetric.label} stroke="#38bdf8" strokeWidth={2} dot={false} activeDot={{ r: 5 }} connectNulls={false} />
              {waterMetric.fields[1] && <Line type="linear" dataKey="second" name="PM" stroke="#fbbf24" strokeWidth={2} dot={false} activeDot={{ r: 5 }} connectNulls={false} />}
            </LineChart>
          </ResponsiveContainer> : <p className="text-sm text-slate-400 py-10 text-center">No readings for this parameter. Select another parameter above.</p>}
        </ChartCard>

        <ChartCard title="Shrimp growth" description={growthByDoc ? 'Average body weight (ABW) and average daily gain (ADG) from SAMPLINGS.xlsx, ordered by DOC' : 'Average body weight (ABW) and average daily gain (ADG) from sampling dates'} empty={loading ? 'Loading sampling records…' : growth.length ? '' : 'No dated shrimp sampling records for this batch.'}>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={growth} margin={{ top: 12, right: 20, bottom: 8, left: 0 }}>
              <CartesianGrid {...chartGrid} /><XAxis dataKey={growthByDoc ? 'doc' : 'date'} tickFormatter={growthByDoc ? value => `DOC ${value}` : dateLabel} minTickGap={28} tick={chartAxis} />
              <YAxis yAxisId="abw" tick={chartAxis} unit=" g" width={52} /><YAxis yAxisId="adg" orientation="right" tick={chartAxis} unit=" g/day" width={66} />
              <Tooltip contentStyle={tooltipStyle} labelFormatter={growthByDoc ? (_, payload) => {
                const row = payload?.[0]?.payload
                return row ? `DOC ${row.doc} · ${row.date || 'Date unavailable'}${row.dateStatus === 'source_date_conflicts_with_doc' ? ' (date conflicts with DOC)' : ''}` : ''
              } : undefined} /><Legend />
              <Line yAxisId="abw" type="linear" dataKey="abw" name="ABW (g)" stroke="#a78bfa" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
              <Line yAxisId="adg" type="linear" dataKey="adg" name="ADG (g/day)" stroke="#fb7185" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
            </LineChart>
          </ResponsiveContainer>
          <p className="text-xs text-slate-400 mt-2">Flagged values above 50 g ABW or 2 g/day ADG are excluded from the graph; source rows remain in Ponds.{growthByDoc ? ' A missing or conflicting source date is flagged in Ponds; DOC sets the graph order.' : ''}</p>
        </ChartCard>

        <ChartCard title="Total harvest by batch" description="Historical source totals or recorded harvests (kg); gaps mean no verified total" empty={hasHarvest ? '' : 'No verified harvest totals yet.'}>
          <div className="overflow-x-auto"><div style={{ minWidth: Math.max(620, byBatch.length * 54) }}>
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={byBatch} margin={{ top: 12, right: 20, bottom: 8, left: 0 }}>
                <CartesianGrid {...chartGrid} /><XAxis dataKey="batch" tick={chartAxis} interval={0} /><YAxis tick={chartAxis} unit=" kg" width={67} />
                <Tooltip contentStyle={tooltipStyle} formatter={value => [`${Number(value).toLocaleString()} kg`, 'Total harvest']} />
                <Line type="linear" dataKey="harvest" name="Total harvest (kg)" stroke="#22d3ee" strokeWidth={2} dot={{ r: 4 }} connectNulls={false} />
              </LineChart>
            </ResponsiveContainer>
          </div></div>
        </ChartCard>

        <ChartCard title="Money by batch" description="Actual sales, cost, and profit from production workbooks (PHP); missing values are left blank" empty={hasMoney ? '' : 'No source-backed financial totals yet.'}>
          <div className="overflow-x-auto"><div style={{ minWidth: Math.max(620, byBatch.length * 54) }}>
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={byBatch} margin={{ top: 12, right: 20, bottom: 8, left: 0 }}>
                <CartesianGrid {...chartGrid} /><XAxis dataKey="batch" tick={chartAxis} interval={0} /><YAxis tick={chartAxis} width={76} tickFormatter={value => `₱${(value / 1000000).toFixed(1)}m`} />
                <Tooltip contentStyle={tooltipStyle} formatter={(value, name) => [money(value), name]} /><Legend />
                <Line type="linear" dataKey="sales" name="Actual sales" stroke="#34d399" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
                <Line type="linear" dataKey="cost" name="Actual cost" stroke="#fbbf24" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
                <Line type="linear" dataKey="profit" name="Profit" stroke="#a78bfa" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
              </LineChart>
            </ResponsiveContainer>
          </div></div>
        </ChartCard>
      </div>
    </div>
  )
}

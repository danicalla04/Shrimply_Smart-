import { useEffect, useState } from 'react'
import { Line } from 'react-chartjs-2'
import { authService } from '../services/auth'
import { EFFECTIVE_API_BASE } from '../services/apiConfig'

const METRICS = [
  { key: 'temperature', label: 'Temperature', unit: '°C', color: '#fb7185' },
  { key: 'ph', label: 'pH', unit: '', color: '#2dd4bf' },
  { key: 'turbidity', label: 'Turbidity', unit: 'NTU', color: '#38bdf8' },
  { key: 'tds', label: 'TDS', unit: 'ppm', color: '#fbbf24' },
]

export default function WaterForecast() {
  const [forecast, setForecast] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let mounted = true
    const load = async () => {
      try {
        const response = await authService.apiCall(`${EFFECTIVE_API_BASE}/water-quality/forecast/`)
        if (!response.ok) throw new Error(`Forecast request failed (${response.status})`)
        const result = await response.json()
        if (mounted) { setForecast(result); setError('') }
      } catch (err) {
        if (mounted) setError(err.message || 'Forecast unavailable')
      }
    }
    load()
    const interval = setInterval(load, 60_000)
    return () => { mounted = false; clearInterval(interval) }
  }, [])

  const days = forecast?.days || []
  const chartOptions = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: { legend: { display: false } },
    scales: {
      x: { ticks: { color: '#8fb8cc' }, grid: { color: 'rgba(103,232,249,0.08)' } },
      y: { ticks: { color: '#8fb8cc' }, grid: { color: 'rgba(103,232,249,0.08)' } },
    },
  }

  return (
    <section className="card mb-5" aria-label="Seven day water quality forecast">
      <div className="pond-kicker mb-1">Historical batch forecast</div>
      <h2 className="font-semibold text-lg">7-day water quality forecast</h2>
      <p className="aq-sub mb-4">Forecasts for temperature, pH, turbidity, and TDS based on stored pond readings. Historical Batches 1–15 also inform temperature and pH.</p>
      {error && <p className="text-amber-300">{error}</p>}
      {!error && !forecast && <p className="aq-sub">Loading forecast…</p>}
      {forecast && !forecast.available && <p className="aq-sub">{forecast.reason}</p>}
      {forecast?.available && <>
        <p className="aq-sub mb-3">Based on the last stored reading: {new Date(forecast.baseline_at).toLocaleString()}.</p>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {METRICS.filter(metric => days.some(day => day.values?.[metric.key] != null)).map(metric => (
            <div key={metric.key} className="rounded-xl border border-cyan-400/20 p-3">
              <h3 className="font-semibold mb-2">{metric.label} ({metric.unit || 'pH'})</h3>
              <div className="h-48">
                <Line options={chartOptions} data={{
                  labels: days.map(day => new Date(`${day.date}T12:00:00`).toLocaleDateString([], { month: 'short', day: 'numeric' })),
                  datasets: [{ data: days.map(day => day.values?.[metric.key] ?? null), borderColor: metric.color, backgroundColor: `${metric.color}33`, fill: true, tension: 0.2, spanGaps: false }],
                }} />
              </div>
            </div>
          ))}
        </div>
        <div className="overflow-x-auto mt-4">
          <table className="wq-packets-table text-sm">
            <thead><tr><th className="py-2">Forecast date</th>{METRICS.map(metric => <th key={metric.key}>{metric.label}</th>)}</tr></thead>
            <tbody>{days.map(day => <tr key={day.date} className="border-t border-cyan-400/10">
              <td className="py-2">{new Date(`${day.date}T12:00:00`).toLocaleDateString()}</td>
              {METRICS.map(metric => <td key={metric.key}>{day.values?.[metric.key] != null
                ? `${day.values[metric.key]}${metric.unit ? ` ${metric.unit}` : ''}`
                : '—'}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
        {forecast.warnings.length > 0 && <div className="mt-4 rounded-xl border border-amber-400/50 bg-amber-400/10 p-4">
          <h3 className="font-semibold text-amber-300 mb-2">Predicted out-of-range events</h3>
          <ul className="space-y-1 text-sm">
            {forecast.warnings.map((warning, index) => <li key={`${warning.date}-${warning.parameter}-${index}`}>
              {warning.date}: {METRICS.find(metric => metric.key === warning.parameter)?.label || warning.parameter} {warning.value}{warning.unit ? ` ${warning.unit}` : ''} is predicted {warning.direction} the saved {warning.min}–{warning.max}{warning.unit ? ` ${warning.unit}` : ''} range.
            </li>)}
          </ul>
        </div>}
        <p className="aq-sub mt-3">{forecast.method}. {forecast.source_batches.length} historical batches. Forecast warnings appear only for predicted values outside the saved Settings limits. A missing value means there were too few usable readings to estimate that sensor.</p>
      </>}
    </section>
  )
}

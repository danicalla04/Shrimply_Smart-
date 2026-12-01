import { useMemo } from 'react'
import { buildHistoricalAdvice } from '../services/historicalAdvice'

export default function HistoricalRecommendations({ source, lastSensorReading, loading, error, seasonName }) {
  const advice = useMemo(() => buildHistoricalAdvice(source, lastSensorReading), [source, lastSensorReading])

  return (
    <section className="space-y-4" aria-label="Historical recommendations">
      <div className="rounded-xl border border-cyan-300/30 bg-slate-900/70 p-5 text-slate-100">
        <h3 className="text-xl font-bold">Recommendations from previous records</h3>
        <p className="mt-2 text-sm text-cyan-100/80">
          These observations use the imported records for {seasonName || 'the selected batch'} and the latest saved pond sensor reading, when available.
          They show the recorded values and timestamps; they do not set today&apos;s feeder schedule or assume an old reading is live.
        </p>
        {!loading && !error && (
          <p className="mt-3 text-xs text-cyan-200/80">
            Records used: {advice.counts.feeding} feeding days · {advice.counts.sampling} valid shrimp samples · {advice.counts.water} dated water records
          </p>
        )}
      </div>

      {loading && <p className="rounded-xl bg-white p-5 text-slate-600">Loading previous batch records...</p>}
      {error && <p className="rounded-xl border border-red-200 bg-red-50 p-5 text-red-800">{error}</p>}
      {!loading && !error && !advice.cards.length && (
        <p className="rounded-xl bg-white p-5 text-slate-600">
          No usable imported feeding, sampling, or dated water records are linked to this season yet. Select another batch or add verified records to see evidence-based observations.
        </p>
      )}
      {!loading && !error && advice.cards.length > 0 && (
        <div className="grid gap-4 xl:grid-cols-2">
          {advice.cards.map(card => (
            <article key={card.title} className="rounded-xl border border-slate-200 bg-white p-5 text-slate-800 shadow-sm">
              <h4 className="text-base font-bold text-slate-900">{card.title}</h4>
              <p className="mt-2 text-sm leading-6">{card.detail}</p>
              <p className="mt-3 rounded-lg bg-cyan-50 p-3 text-sm leading-6 text-cyan-950">{card.action}</p>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}

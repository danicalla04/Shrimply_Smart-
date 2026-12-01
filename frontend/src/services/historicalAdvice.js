const numberOrNull = (value) => {
  if (value === null || value === undefined || value === '') return null
  const number = Number(String(value).replaceAll(',', ''))
  return Number.isFinite(number) ? number : null
}

const average = (values) => values.reduce((sum, value) => sum + value, 0) / values.length
const formatted = (value, digits = 2) => value.toLocaleString('en-PH', { maximumFractionDigits: digits })

export function buildHistoricalAdvice(source, lastSensorReading = null) {
  const feeding = (source?.feeding_days || [])
    .map(row => ({ date: row.date, kg: numberOrNull(row.total_feed_kg) }))
    .filter(row => row.date && row.kg !== null && row.kg >= 0)
    .sort((a, b) => a.date.localeCompare(b.date))

  const sampling = (source?.sampling_rows || [])
    .map(row => ({
      date: row.sample_date,
      doc: numberOrNull(row.doc),
      abw: numberOrNull(row.abw_g),
      adg: numberOrNull(row.adg_g_day),
      stock: numberOrNull(row.stocked_pcs),
      dateStatus: row.date_status,
    }))
    .filter(row => row.abw !== null && row.abw > 0 && row.abw <= 50)
    .sort((a, b) => (a.doc ?? Infinity) - (b.doc ?? Infinity) || (a.date || '').localeCompare(b.date || ''))

  const water = (source?.water_days || [])
    .filter(row => row.date)
    .sort((a, b) => a.date.localeCompare(b.date))
  const latestWater = water.at(-1)
  const latestSample = sampling.at(-1)
  const previousSample = sampling.at(-2)
  const latestFeed = feeding.at(-1)
  const recentFeed = feeding.slice(-7)
  const earlierFeed = feeding.slice(-14, -7)
  const cards = []

  if (lastSensorReading?.timestamp) {
    const readings = [
      ['temperature', lastSensorReading.temperature, '°C'],
      ['pH', lastSensorReading.ph, ''],
      ['turbidity', lastSensorReading.turbidity, ' NTU'],
      ['TDS', lastSensorReading.tds, ' ppm'],
    ].map(([label, value, unit]) => [label, numberOrNull(value), unit])
      .filter(([, value]) => value !== null)
    if (readings.length) {
      cards.push({
        title: 'Review the latest saved sensor reading',
        detail: `The latest saved pond reading was recorded ${new Date(lastSensorReading.timestamp).toLocaleString('en-PH')}: ${readings.map(([label, value, unit]) => `${label} ${formatted(value)}${unit}`).join(', ')}.`,
        action: 'This is the last stored reading, not necessarily a live measurement. Check its time and compare it with the normal ranges in Water Quality before taking action.',
      })
    }
  }

  if (recentFeed.length) {
    const recentAverage = average(recentFeed.map(row => row.kg))
    const earlierAverage = earlierFeed.length ? average(earlierFeed.map(row => row.kg)) : null
    const comparison = earlierAverage !== null && earlierAverage > 0
      ? ` The preceding ${earlierFeed.length} recorded days averaged ${formatted(earlierAverage)} kg/day.`
      : ''
    cards.push({
      title: 'Review the recorded feeding pattern',
      detail: `The latest ${recentFeed.length} recorded feeding days averaged ${formatted(recentAverage)} kg/day, ending ${latestFeed.date}.${comparison}`,
      action: earlierAverage !== null && Math.abs(recentAverage - earlierAverage) / Math.max(earlierAverage, 0.001) >= 0.2
        ? 'The two recorded periods differ by at least 20%. Check the batch notes, sampling results, and water records before using an old ration as a reference.'
        : 'Use this as a historical comparison only. Check current stock, shrimp weight, and pond conditions before setting a new feeding amount.',
    })
  }

  if (latestSample) {
    const prior = previousSample ? ` The previous valid sample was ${formatted(previousSample.abw)} g${previousSample.doc !== null ? ` at DOC ${formatted(previousSample.doc, 0)}` : ''}.` : ''
    const dateNote = latestSample.dateStatus === 'source_date_conflicts_with_doc'
      ? ' Its source date conflicts with DOC, so use the DOC order and verify the workbook before drawing a timing conclusion.'
      : ''
    cards.push({
      title: 'Compare shrimp sampling results',
      detail: `The latest valid recorded average body weight is ${formatted(latestSample.abw)} g${latestSample.doc !== null ? ` at DOC ${formatted(latestSample.doc, 0)}` : ''}${latestSample.stock !== null ? `, with ${formatted(latestSample.stock, 0)} shrimp in the source record` : ''}.${prior}${dateNote}`,
      action: 'Use the sequence of valid samples to review growth. Take a new measurement before making a decision for the current pond; this historical sample is not a live measurement.',
    })
  }

  if (latestWater) {
    const measures = [
      ['pH AM', latestWater.ph_am], ['pH PM', latestWater.ph_pm],
      ['temperature AM', latestWater.temperature_am_c], ['temperature PM', latestWater.temperature_pm_c],
      ['dissolved oxygen', latestWater.dissolved_oxygen],
    ].map(([label, value]) => [label, numberOrNull(value)]).filter(([, value]) => value !== null)
    cards.push({
      title: 'Check the batch water records',
      detail: measures.length
        ? `The last dated water record is ${latestWater.date}: ${measures.map(([label, value]) => `${label} ${formatted(value)}`).join(', ')}.`
        : `The last dated water record is ${latestWater.date}, but these summary measures are unavailable.`,
      action: 'Compare water readings with the ranges appropriate to the farm and confirm present conditions with current sensors. Historical workbook readings should not be treated as current water quality.',
    })
  }

  return {
    counts: { feeding: feeding.length, sampling: sampling.length, water: water.length },
    cards,
  }
}

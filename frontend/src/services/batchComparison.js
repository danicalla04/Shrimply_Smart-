const numeric = value => {
  if (value === null || value === undefined || value === '') return null
  const parsed = Number(String(value).replaceAll(',', ''))
  return Number.isFinite(parsed) ? parsed : null
}

const docFor = (row, season) => {
  const doc = numeric(row.doc)
  if (doc !== null && doc >= 1 && doc <= 300) return Math.round(doc)
  if (!row.date || !season.start_date) return null
  const start = Date.parse(`${season.start_date}T00:00:00Z`)
  const day = Date.parse(`${row.date}T00:00:00Z`)
  if (!Number.isFinite(start) || !Number.isFinite(day)) return null
  const calculated = Math.round((day - start) / 86400000) + 1
  return calculated >= 1 && calculated <= 300 ? calculated : null
}

const average = values => values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null
const meanOf = (row, fields) => average(fields.map(field => numeric(row[field])).filter(value => value !== null))

export const COMPARISON_METRICS = [
  { key: 'ph', label: 'pH', fields: ['ph_am', 'ph_pm'], unit: '' },
  { key: 'temperature', label: 'Temperature', fields: ['temperature_am_c', 'temperature_pm_c'], unit: '°C' },
  { key: 'turbidity', label: 'Turbidity', fields: ['turbidity_am_ntu', 'turbidity_pm_ntu'], unit: 'NTU' },
  { key: 'tds', label: 'TDS', fields: ['tds_am_ppm', 'tds_pm_ppm'], unit: 'ppm' },
]

export function summarizeBatch(season, source, thresholds) {
  const feed = new Map()
  for (const row of source?.feeding_days || []) {
    const doc = docFor(row, season)
    const kg = numeric(row.total_feed_kg)
    if (doc !== null && kg !== null && kg >= 0 && !row.review) feed.set(doc, kg)
  }
  const water = Object.fromEntries(COMPARISON_METRICS.map(metric => [metric.key, new Map()]))
  for (const row of source?.water_days || []) {
    const doc = docFor(row, season)
    if (doc === null) continue
    for (const metric of COMPARISON_METRICS) {
      const value = meanOf(row, metric.fields)
      if (value !== null) water[metric.key].set(doc, value)
    }
  }
  const waterStats = Object.fromEntries(COMPARISON_METRICS.map(metric => {
    const values = [...water[metric.key].values()]
    const min = numeric(thresholds?.[metric.key]?.min)
    const max = numeric(thresholds?.[metric.key]?.max)
    const outside = min === null || max === null ? null : values.filter(value => value < min || value > max).length
    return [metric.key, { average: average(values), count: values.length, outside, min, max }]
  }))
  return {
    season, feed, water, waterStats,
    feedDays: feed.size,
    averageFeed: average([...feed.values()]),
    totalFeed: [...feed.values()].reduce((sum, kg) => sum + kg, 0),
    harvest: season.harvest_total_source === 'none' ? null : numeric(season.total_harvest_kg),
  }
}

export function alignedByDoc(left, right, metric) {
  const a = metric === 'feed' ? left.feed : left.water[metric]
  const b = metric === 'feed' ? right.feed : right.water[metric]
  const docs = [...new Set([...a.keys(), ...b.keys()])]
  if (!docs.length) return []
  const first = Math.min(...docs)
  const last = Math.max(...docs)
  return Array.from({ length: last - first + 1 }, (_, index) => {
    const doc = first + index
    return { doc, first: a.get(doc) ?? null, second: b.get(doc) ?? null }
  })
}

export function comparisonInsights(left, right, metric) {
  const insights = []
  const trend = (series, name, unit) => {
    const points = [...series.entries()].sort(([a], [b]) => a - b)
    if (points.length < 2) return null
    const [firstDoc, firstValue] = points[0]
    const [lastDoc, lastValue] = points.at(-1)
    const change = lastValue > firstValue ? 'increased' : lastValue < firstValue ? 'decreased' : 'stayed level'
    return `${name} ${change} from ${firstValue.toFixed(2)} to ${lastValue.toFixed(2)} ${unit} between DOC ${firstDoc} and ${lastDoc}.`
  }
  if (left.feedDays && right.feedDays) {
    const higher = left.averageFeed >= right.averageFeed ? left : right
    const lower = higher === left ? right : left
    insights.push(`${higher.season.name} recorded ${higher.averageFeed.toFixed(1)} kg/day across ${higher.feedDays} days; ${lower.season.name} recorded ${lower.averageFeed.toFixed(1)} kg/day across ${lower.feedDays} days. Check shrimp count and body weight before changing a feeding schedule.`)
    if (left.feedDays !== right.feedDays) insights.push('The feeding records cover different numbers of days; compare daily values or matching DOCs rather than total feed alone.')
    for (const batch of [left, right]) {
      const pattern = trend(batch.feed, `${batch.season.name} recorded feed`, 'kg/day')
      if (pattern) insights.push(pattern)
    }
  } else {
    insights.push('One or both batches lack dated feeding records. Add or verify those records before comparing feed patterns.')
  }
  const a = left.waterStats[metric]
  const b = right.waterStats[metric]
  const label = COMPARISON_METRICS.find(item => item.key === metric)?.label || metric
  if (a.count && b.count) {
    insights.push(`${label} averages: ${left.season.name} ${a.average.toFixed(2)} (${a.count} measured days), ${right.season.name} ${b.average.toFixed(2)} (${b.count} measured days).`)
    if (a.outside !== null && b.outside !== null) {
      insights.push(`${label} outside today's saved range (${a.min}–${a.max}): ${left.season.name} ${a.outside}/${a.count} days; ${right.season.name} ${b.outside}/${b.count} days. Review those dates and the pond log before changing water treatment.`)
    }
    for (const batch of [left, right]) {
      const pattern = trend(batch.water[metric], `${batch.season.name} ${label}`, COMPARISON_METRICS.find(item => item.key === metric)?.unit || '')
      if (pattern) insights.push(pattern)
    }
  } else {
    insights.push(`There are not enough ${label} measurements in both batches for a water-quality comparison.`)
  }
  if (left.harvest !== null && right.harvest !== null) {
    insights.push(`Recorded harvest: ${left.season.name} ${left.harvest.toLocaleString()} kg; ${right.season.name} ${right.harvest.toLocaleString()} kg. This comparison does not establish that feeding or water conditions caused the difference.`)
  }
  return insights
}

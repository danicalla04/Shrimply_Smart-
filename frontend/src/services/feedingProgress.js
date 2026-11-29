// The feeder has no load cell. This estimates progress from a recorded feed
// command, its requested amount, and the configured grams-per-minute rate.
export function commandFeedProgress(summary, gramsPerMinute, nowMs = Date.now()) {
  const targetGrams = Number(summary?.last_command_grams)
  const startedAtMs = Date.parse(summary?.last_command_at || '')
  const rate = Number(gramsPerMinute)
  if (!Number.isFinite(targetGrams) || targetGrams <= 0 ||
      !Number.isFinite(startedAtMs) || !Number.isFinite(rate) || rate <= 0) {
    return null
  }

  const durationMs = targetGrams * 60_000 / rate
  const elapsedMs = nowMs - startedAtMs
  // Keep the completed count visible briefly, including for short feed runs.
  if (elapsedMs < 0 || elapsedMs > durationMs + 15_000) return null

  const countedMs = Math.min(elapsedMs, durationMs)
  const estimatedGrams = Math.min(targetGrams, Math.floor(countedMs * rate / 60_000))
  return {
    targetGrams,
    estimatedGrams,
    progressPercent: Math.min(100, Math.round(countedMs / durationMs * 100)),
    secondsRemaining: Math.max(0, Math.ceil((durationMs - elapsedMs) / 1000)),
    active: elapsedMs < durationMs,
  }
}

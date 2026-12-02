import { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { usePrivileges } from '../context/PrivilegesContext'
import { authService } from '../services/auth'
import API_BASE from '../services/apiConfig'
import { wemosApi } from '../services/wemos'
import { DEFAULT_HOPPER_EMPTY_CM, FEEDER_TELEMETRY_STALE_MS, fetchFeederState, hopperPercentFromDistance, updateFeederSettings } from '../services/feeder'
import { fetchLatestSensors } from '../services/sensors'

const OUTPUTS = [
  { target: 'LED1', label: 'Blue LED', pin: 'D9' },
  { target: 'LED2', label: 'Yellow LED', pin: 'D2' },
  { target: 'LED3', label: 'Red LED', pin: 'D8' },
  { target: 'BUZZER', label: 'Buzzer', pin: 'D10' },
]

const LED_MONITOR = [
  { color: 'BLUE', label: 'Blue', pin: 'D9', lit: 'bg-blue-500 shadow-[0_0_20px_#3b82f6]' },
  { color: 'YELLOW', label: 'Yellow', pin: 'D2', lit: 'bg-yellow-400 shadow-[0_0_20px_#facc15]' },
  { color: 'RED', label: 'Red', pin: 'D8', lit: 'bg-red-500 shadow-[0_0_20px_#ef4444]' },
]

export default function HardwareControls() {
  const { isAdmin, username, loaded } = usePrivileges()
  const [telemetry, setTelemetry] = useState(null)
  const [sensorStatus, setSensorStatus] = useState(null)
  const [outputReport, setOutputReport] = useState(null)
  const [recordedSensors, setRecordedSensors] = useState(null)
  const [now, setNow] = useState(Date.now())
  const [busy, setBusy] = useState('')
  const [lastRequest, setLastRequest] = useState({})
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [emptyDistanceCm, setEmptyDistanceCm] = useState(DEFAULT_HOPPER_EMPTY_CM)
  const [emptyDistanceDraft, setEmptyDistanceDraft] = useState(String(DEFAULT_HOPPER_EMPTY_CM))

  useEffect(() => {
    if (!isAdmin || username !== 'admin123') return
    let active = true
    const refresh = async () => {
      try {
        const data = await wemosApi.getLatestTelemetry()
        if (active) setTelemetry(data)
      } catch {
        if (active) setTelemetry(null)
      }
      try {
        const response = await authService.apiCall(`${API_BASE}/hardware/status/?format=json`)
        if (active) setSensorStatus(response.ok ? await response.json() : null)
      } catch {
        if (active) setSensorStatus(null)
      }
      try {
        const response = await authService.apiCall(`${API_BASE}/hardware/outputs/`)
        if (active) setOutputReport(response.ok ? await response.json() : null)
      } catch {
        if (active) setOutputReport(null)
      }
      const latestSensors = await fetchLatestSensors()
      if (active) setRecordedSensors(latestSensors)
      if (active) setNow(Date.now())
    }
    refresh()
    const timer = setInterval(refresh, 5000)
    return () => { active = false; clearInterval(timer) }
  }, [isAdmin, username])

  useEffect(() => {
    if (!isAdmin || username !== 'admin123') return
    fetchFeederState().then((feeder) => {
      setEmptyDistanceCm(feeder.hopperEmptyDistanceCm)
      setEmptyDistanceDraft(String(feeder.hopperEmptyDistanceCm))
    }).catch(() => setError('Could not load feeder calibration.'))
  }, [isAdmin, username])

  if (!loaded) return <p className="p-6" role="status">Checking hardware access...</p>
  if (!isAdmin || username !== 'admin123') return <Navigate to="/dashboard" replace />

  const age = telemetry?.timestamp ? now - new Date(telemetry.timestamp).getTime() : Infinity
  const online = Number.isFinite(age) && age >= -5000 && age <= FEEDER_TELEMETRY_STALE_MS
  const distance = Number(telemetry?.distance_cm)
  const capacity = online && telemetry?.distance_cm != null && Number.isFinite(distance)
    ? hopperPercentFromDistance(distance, emptyDistanceCm) : null
  const reportAge = outputReport?.reported_at ? now - new Date(outputReport.reported_at).getTime() : Infinity
  const reportLive = Number.isFinite(reportAge) && reportAge >= -5000 && reportAge <= 15000
  const outputMismatch = reportLive && outputReport.mode === 'AUTO' && sensorStatus &&
    (outputReport.color !== sensorStatus.color || outputReport.buzzer !== sensorStatus.buzzer)

  const sendOutput = async (target, state) => {
    setBusy(target)
    setError('')
    setMessage('')
    try {
      const response = await authService.apiCall(`${API_BASE}/hardware/commands/`, {
        method: 'POST',
        body: JSON.stringify({ target, state }),
      })
      const data = await response.json()
      if (!response.ok) throw new Error(data.detail || 'Could not queue command.')
      setLastRequest(previous => ({ ...previous, [target]: state ? 'ON' : 'OFF' }))
      setMessage(`${target} ${state ? 'ON' : 'OFF'} queued. Watch the Wemos output to confirm it changed.`)
    } catch (err) {
      setError(err.message || 'Could not queue command.')
    } finally {
      setBusy('')
    }
  }

  const sendServo = async (state) => {
    setBusy('SERVO')
    setError('')
    setMessage('')
    try {
      if (state) await wemosApi.servoOn()
      else await wemosApi.servoOff()
      setMessage(`Servo ${state ? 'ON (L45)' : 'OFF (R45)'} queued. Watch the servo to confirm movement.`)
    } catch (err) {
      setError(err.message || 'Could not send servo command.')
    } finally {
      setBusy('')
    }
  }

  const saveEmptyDistance = async (event) => {
    event.preventDefault()
    const value = Number(emptyDistanceDraft)
    if (!Number.isFinite(value) || value <= 5 || value > 400) {
      setError('Enter a 0% distance greater than 5 cm and at most 400 cm.')
      return
    }
    setBusy('CALIBRATION')
    setError('')
    setMessage('')
    try {
      const feeder = await updateFeederSettings({ hopper_empty_distance_cm: value })
      setEmptyDistanceCm(feeder.hopperEmptyDistanceCm)
      setEmptyDistanceDraft(String(feeder.hopperEmptyDistanceCm))
      setMessage(`Feeder calibration saved: 5 cm = 100%, ${feeder.hopperEmptyDistanceCm} cm = 0%.`)
    } catch (err) {
      setError(err.message || 'Could not save feeder calibration.')
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="p-6 max-w-5xl mx-auto space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Hardware Controls</h1>
        <p className="text-sm text-slate-400 mt-2">Test the connected WeMos outputs. This page is available only to admin123.</p>
      </div>

      {message && <p className="alert-modern alert-success-modern" role="status">{message}</p>}
      {error && <p className="alert-modern alert-critical-modern" role="alert">{error}</p>}

      <section className="card p-5" aria-live="polite">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <h2 className="text-xl font-semibold">LED and buzzer monitor</h2>
          <span className={`text-sm font-semibold ${reportLive ? 'text-emerald-400' : 'text-slate-400'}`}>{reportLive ? 'WeMos reporting' : 'No recent WeMos report'}</span>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {LED_MONITOR.map(({ color, label, pin, lit }) => {
            const isOn = reportLive && outputReport.color === color
            return <div key={color} className="rounded-xl border border-slate-500/30 p-4 text-center">
              <span className={`block mx-auto mb-3 h-10 w-10 rounded-full ${isOn ? lit : 'bg-slate-600'}`} aria-hidden="true" />
              <strong>{label} LED</strong>
              <p className="text-sm text-slate-400">{pin} · {reportLive ? isOn ? 'ON' : 'OFF' : 'Unknown'}</p>
            </div>
          })}
          <div className="rounded-xl border border-slate-500/30 p-4 text-center">
            <span className={`block mx-auto mb-3 h-10 w-10 rounded-full ${reportLive && outputReport.buzzer === 'ON' ? 'bg-orange-400 shadow-[0_0_20px_#fb923c]' : 'bg-slate-600'}`} aria-hidden="true" />
            <strong>Buzzer</strong>
            <p className="text-sm text-slate-400">D10 · {reportLive ? outputReport.buzzer : 'Unknown'}</p>
          </div>
        </div>
        <p className="text-xs text-slate-400 mt-4">{reportLive ? `${outputReport.mode === 'MANUAL' ? 'Manual test' : 'Automatic'} · Last report ${new Date(outputReport.reported_at).toLocaleTimeString()}` : 'Upload the updated WeMos sketch to start reporting.'} The WeMos reports its output pin states; this does not detect a broken LED or wire.</p>
        <div className="mt-4 rounded-xl border border-slate-500/30 p-4">
          <h3 className="font-semibold mb-1">Why this color?</h3>
          <p className="mb-2 text-xs text-slate-400">Blue: all four sensors in range and feed above 15%. Yellow: one or two sensors out of range, buzzer off. Red: three or four sensors out of range, a missing or stale sensor reading, or feed at 15% or less; buzzer on.</p>
          {sensorStatus ? (
            <>
              <p className="text-sm text-slate-300">Automatic status calls for {sensorStatus.color.toLowerCase()} with buzzer {sensorStatus.buzzer.toLowerCase()}: {sensorStatus.reason}</p>
              {sensorStatus.issues?.length > 0 && <ul className="mt-2 list-disc pl-5 text-sm text-slate-400">{sensorStatus.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
              {reportLive && outputReport.mode === 'MANUAL' && <p className="mt-2 text-sm text-amber-200">Manual test is active; the reported LED can differ from the sensor status for up to 30 seconds.</p>}
              {!reportLive && <p className="mt-2 text-sm text-amber-200">The WeMos has not reported recently, so its current LED state is unknown.</p>}
            </>
          ) : <p className="text-sm text-slate-400">Automatic status is unavailable.</p>}
        </div>
        {recordedSensors?.timestamp && (
          <div className="mt-4 rounded-xl border border-slate-500/30 p-4">
            <h3 className="font-semibold mb-1">Last recorded water readings</h3>
            <p className="mb-3 text-xs text-slate-400">Saved {new Date(recordedSensors.timestamp).toLocaleString()}. These values do not confirm that the probes or WeMos are connected now.</p>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm">
              <div>Temperature <strong className="block">{recordedSensors.temperature == null ? 'Unavailable' : `${recordedSensors.temperature} °C`}</strong></div>
              <div>pH <strong className="block">{recordedSensors.ph ?? 'Unavailable'}</strong></div>
              <div>Turbidity <strong className="block">{recordedSensors.turbidity == null ? 'Unavailable' : `${recordedSensors.turbidity} NTU`}</strong></div>
              <div>TDS <strong className="block">{recordedSensors.tds == null ? 'Unavailable' : `${recordedSensors.tds} ppm`}</strong></div>
            </div>
          </div>
        )}
        {!reportLive && (
          <div className="mt-4 rounded-xl border border-amber-400/40 bg-amber-500/10 p-4" role="status">
            <div className="flex items-center gap-3">
              <span className="h-5 w-5 shrink-0 rounded-full bg-yellow-400 shadow-[0_0_16px_#facc15]" aria-hidden="true" />
              <div>
                <h3 className="font-semibold text-amber-200">Yellow connection warning recommended</h3>
                <p className="text-sm text-amber-100/80">No recent WeMos output report. Suggested warning: yellow LED, buzzer off. Check the receiver connection. The LED and buzzer above remain Unknown until the device reports their actual state.</p>
              </div>
            </div>
          </div>
        )}
        {outputMismatch && <p className="mt-3 rounded-lg bg-amber-500/15 p-3 text-sm text-amber-200" role="alert">Automatic status calls for {sensorStatus.color} with buzzer {sensorStatus.buzzer}, but the WeMos reports {outputReport.color} with buzzer {outputReport.buzzer}. Check the WeMos connection.</p>}
      </section>

      <section className="card p-5">
        <h2 className="text-xl font-semibold mb-4">Receiver and feeder</h2>
        <form onSubmit={saveEmptyDistance} className="mb-5 rounded-xl border border-slate-500/30 p-4">
          <h3 className="font-semibold mb-2">Feeder level calibration</h3>
          <p className="text-sm text-slate-400 mb-3">5 cm is always 100%. Enter the ultrasonic distance measured when the feeder should read 0%.</p>
          <label htmlFor="hopper-empty-distance" className="block text-sm mb-2">Distance at 0% (cm)</label>
          <div className="flex flex-wrap gap-3 items-center">
            <input id="hopper-empty-distance" type="number" min="5.1" max="400" step="0.1" required
              value={emptyDistanceDraft} onChange={(event) => setEmptyDistanceDraft(event.target.value)}
              className="w-36 rounded-lg border border-slate-400 bg-slate-950 px-3 py-2 text-white" />
            <button type="submit" className="btn-modern" disabled={Boolean(busy)}>Save calibration</button>
            <span className="text-sm text-slate-400">Current: 5 cm = 100%, {emptyDistanceCm} cm = 0%</span>
          </div>
        </form>
        <div className="grid gap-4 sm:grid-cols-3 mb-5">
          <div><span className="text-sm text-slate-400">Wemos status</span><p className="font-semibold">{online ? 'Online' : 'Offline or stale telemetry'}</p></div>
          <div><span className="text-sm text-slate-400">Ultrasonic distance</span><p className="font-semibold">{capacity == null ? 'Unavailable' : `${distance.toFixed(1)} cm · ${capacity}%`}</p></div>
          <div><span className="text-sm text-slate-400">Last reported motor state</span><p className="font-semibold">{online ? telemetry?.motor_state || 'Unknown' : 'Unknown'}</p></div>
        </div>
        <div className="flex flex-wrap gap-3">
          <button type="button" className="btn-modern" disabled={Boolean(busy)} onClick={() => sendServo(true)}>Servo ON (L45)</button>
          <button type="button" className="btn-secondary" disabled={Boolean(busy)} onClick={() => sendServo(false)}>Servo OFF (R45)</button>
        </div>
      </section>

      <section className="card p-5">
        <h2 className="text-xl font-semibold mb-2">LEDs and buzzer</h2>
        <p className="text-sm text-slate-400 mb-5">Manual commands take priority for 30 seconds, then automatic status resumes. The status below is the last request from this page, not device confirmation.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          {OUTPUTS.map(({ target, label, pin }) => (
            <div key={target} className="rounded-xl border border-slate-500/30 p-4">
              <div className="flex justify-between items-center mb-3"><strong>{label}</strong><span className="text-xs text-slate-400">{pin} · Last request: {lastRequest[target] || 'None'}</span></div>
              <div className="flex gap-3">
                <button type="button" className="btn-modern" disabled={Boolean(busy)} onClick={() => sendOutput(target, true)}>{label} ON</button>
                <button type="button" className="btn-secondary" disabled={Boolean(busy)} onClick={() => sendOutput(target, false)}>{label} OFF</button>
              </div>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-3 mt-5">
          <button type="button" className="btn-secondary" disabled={Boolean(busy)} onClick={() => sendOutput('ALL', false)}>All OFF</button>
        </div>
      </section>
    </div>
  )
}

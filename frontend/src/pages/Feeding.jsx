import { usePrivileges } from '../context/PrivilegesContext'
import { useEffect, useMemo, useRef, useState } from 'react';
import * as XLSX from 'xlsx';
import { useLanguage } from '../context/LanguageContext';
import {
  DEFAULT_FEEDER_STATE,
  DEFAULT_FEED_RATE_GRAMS_PER_MINUTE,
  DEFAULT_HOPPER_EMPTY_CM,
  HOPPER_FULL_CM,
  hopperPercentFromDistance,
  fetchFeederState,
  fetchDispenseSummary,
  createManualFeedingRecord,
  deleteFeedingRecord,
  updateFeederSettings,
  toggleAutoFeeding,
  feedOnce,
  refillFeeder,
  fetchFeedingHistory,
  fetchMlFeedRecommendation,
  applyMlTodayFeed,
  normalizeFeederData
} from '../services/feeder';
import { wemosApi } from '../services/wemos';
import { commandFeedProgress } from '../services/feedingProgress';
import { getChannelsWebSocketUrl } from '../services/apiConfig';
import { alertWebSocket } from '../services/alertWebSocket';
import { getSeasonSourceRecords, listSeasons } from '../services/seasonBackend';

const HISTORICAL_FEED_SLOTS = [
  ['06:00_kg', '6:00 AM'], ['09:30_kg', '9:30 AM'], ['13:00_kg', '1:00 PM'],
  ['16:30_kg', '4:30 PM'], ['19:00_kg', '7:00 PM'],
];

function workbookFeedTime(row) {
  const lastSlot = [...HISTORICAL_FEED_SLOTS].reverse().find(([field]) => Number(row[field]) > 0);
  return new Date(`${row.date}T${lastSlot ? lastSlot[0].slice(0, 5) : '00:00'}:00`).getTime();
}

function formatFeedDuration(grams, rate) {
  const seconds = Number(grams) * 60 / Number(rate || DEFAULT_FEED_RATE_GRAMS_PER_MINUTE);
  if (!Number.isFinite(seconds) || seconds <= 0) return 'Unavailable';
  return seconds < 60 ? `${Math.round(seconds)} sec` : `${(seconds / 60).toFixed(1)} min`;
}

function formatScheduleClock(value) {
  const match = /^(\d{2}):(\d{2})$/.exec(String(value));
  if (!match) return value;
  const hour = Number(match[1]);
  return `${hour % 12 || 12}:${match[2]} ${hour >= 12 ? 'PM' : 'AM'}`;
}

function localDateTimeNow() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function Toggle({ checked, onChange, label, disabled = false }) {
  const privileges = usePrivileges()
  return (
    <button disabled={disabled || !privileges.update}
      type="button"
      onClick={() => onChange(!checked)}
      className="relative inline-flex h-9 w-16 shrink-0 items-center rounded-full transition-all focus:outline-none"
      style={{
        background: checked ? '#22c55e' : '#475569',
        boxShadow: checked
          ? '0 0 0 3px rgba(34,197,94,0.45), 0 0 16px rgba(34,197,94,0.85)'
          : 'inset 0 0 0 1px rgba(255,255,255,0.28)',
      }}
      aria-pressed={checked}
      aria-label={label}
    >
      <span
        className={`inline-block h-7 w-7 transform rounded-full bg-white shadow-lg transition-transform ${checked ? 'translate-x-8' : 'translate-x-1'}`}
      />
    </button>
  );
}

function Stat({ label, value, sub, icon }) {
  return (
    <div className="card p-6 relative overflow-hidden">
      {icon && <div className="absolute top-4 right-4 text-3xl opacity-30">{icon}</div>}
      <div className="text-sm font-medium text-cyan-200/70 uppercase tracking-wide">{label}</div>
      <div className="mt-2 text-3xl font-bold text-cyan-100" style={{ fontFamily: 'Orbitron, sans-serif' }}>
        {value}
      </div>
      {sub && <div className="mt-1 text-xs text-cyan-200/50">{sub}</div>}
    </div>
  );
}

function useInterval(callback, delay) {
  const savedCallback = useRef();
  useEffect(() => { savedCallback.current = callback; }, [callback]);
  useEffect(() => {
    if (delay == null) return;
    const id = setInterval(() => savedCallback.current && savedCallback.current(), delay);
    return () => clearInterval(id);
  }, [delay]);
}

export default function Feeding() {
  const privileges = usePrivileges()
  const { t } = useLanguage();
  const [state, setState] = useState(() => DEFAULT_FEEDER_STATE);
  const [feederLoaded, setFeederLoaded] = useState(false);
  const [autoModeSaving, setAutoModeSaving] = useState(false);
  const autoModeSavingRef = useRef(false);
  const autoModeVersionRef = useRef(0);
  const [now, setNow] = useState(Date.now());
  const [feedingHistory, setFeedingHistory] = useState([]);
  const [historySeasons, setHistorySeasons] = useState([]);
  const [historySeasonId, setHistorySeasonId] = useState('');
  const [historicalFeedingDays, setHistoricalFeedingDays] = useState([]);
  const [historicalLoading, setHistoricalLoading] = useState(false);
  const [historicalError, setHistoricalError] = useState('');
  const historyItems = useMemo(() => [
    ...feedingHistory.map(feed => ({ kind: 'feeder', key: `feeder-${feed.id}`, sortTime: new Date(feed.timestamp).getTime(), feed })),
    ...historicalFeedingDays.map((row, index) => ({
      kind: 'workbook', key: `workbook-${historySeasonId}-${row.date}-${row.doc}-${index}`,
      sortTime: workbookFeedTime(row), row,
    })),
  ].sort((a, b) => b.sortTime - a.sortTime), [feedingHistory, historicalFeedingDays, historySeasonId]);
  const [feedTotal, setFeedTotal] = useState(0);
  const [dispenseSummary, setDispenseSummary] = useState(null);
  const [manualAmountKg, setManualAmountKg] = useState('');
  const [manualRecordedAt, setManualRecordedAt] = useState(localDateTimeNow);
  const [manualNotes, setManualNotes] = useState('');
  const [manualRecordSaving, setManualRecordSaving] = useState(false);
  const [deletingRecordId, setDeletingRecordId] = useState(null);
  const [activeTab, setActiveTab] = useState('controls');
  const [newDailyTime, setNewDailyTime] = useState('08:00');
  const [ultrasonicDistance, setUltrasonicDistance] = useState('NA');
  const [lastTelemetryTimestamp, setLastTelemetryTimestamp] = useState(null);
  const applyFeedingHistory = (history) => {
    const logs = Array.isArray(history) ? history : [];
    setFeedingHistory(logs);
    setFeedTotal(Number.isFinite(logs.total) ? logs.total : logs.length);
  };
  const [servoScheduleOpenTime, setServoScheduleOpenTime] = useState('08:00');
  const [servoScheduleCloseTime, setServoScheduleCloseTime] = useState('18:00');
  const [servoScheduleEnabled, setServoScheduleEnabled] = useState(false);
  const [servoScheduleSaving, setServoScheduleSaving] = useState(false);
  const [toast, setToast] = useState(null);
  const [mlRec, setMlRec] = useState(null);
  const [mlLoading, setMlLoading] = useState(false);
  const [mlError, setMlError] = useState(null);
  const [mlApplying, setMlApplying] = useState(false);
  const [todayPlan, setTodayPlan] = useState(null);
  const [slotEditor, setSlotEditor] = useState(null); // { oldTime, time, kg }
  const [portionDraft, setPortionDraft] = useState('0.05');
  const [rateDraft, setRateDraft] = useState(String(DEFAULT_FEED_RATE_GRAMS_PER_MINUTE));
  const lastTelemetryRef = useRef(null);
  const TELEMETRY_STALE_MS = 150000;

  const isTelemetryFresh = (ts = lastTelemetryRef.current) => {
    if (!ts) return false;
    const age = Date.now() - new Date(ts).getTime();
    return Number.isFinite(age) && age >= -5000 && age <= TELEMETRY_STALE_MS;
  };

  const flash = (msg, type = 'error') => {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 4000);
  };

  const refreshFeedingRecords = async () => {
    const seasonId = activeTab === 'history' ? historySeasonId : '';
    const [history, summary] = await Promise.all([
      fetchFeedingHistory(100, seasonId),
      fetchDispenseSummary(seasonId),
    ]);
    applyFeedingHistory(history);
    setDispenseSummary(summary);
  };

  const addManualRecord = async (event) => {
    event.preventDefault();
    const kg = Number(manualAmountKg);
    const grams = Math.round(kg * 1000);
    const recordedAt = new Date(manualRecordedAt);
    if (!Number.isFinite(kg) || !Number.isInteger(grams) || grams < 1 || grams > 200000) {
      flash('Enter a feed amount from 0.001 to 200 kg.');
      return;
    }
    if (Number.isNaN(recordedAt.getTime())) {
      flash('Choose a valid feeding date and time.');
      return;
    }
    setManualRecordSaving(true);
    try {
      await createManualFeedingRecord({
        portion_grams: grams,
        recorded_at: recordedAt.toISOString(),
        notes: manualNotes,
      });
      await refreshFeedingRecords();
      setManualAmountKg('');
      setManualRecordedAt(localDateTimeNow());
      setManualNotes('');
      flash('Manual feeding record added', 'success');
    } catch (error) {
      flash(error.message || 'Could not add feeding record');
    } finally {
      setManualRecordSaving(false);
    }
  };

  const removeFeedingRecord = async (feed) => {
    if (!window.confirm(`Delete this ${feed.portion_grams} g feeding record? This will not stop or reverse a feeder command.`)) return;
    setDeletingRecordId(feed.id);
    try {
      await deleteFeedingRecord(feed.id);
      await refreshFeedingRecords();
      flash('Feeding record deleted', 'success');
    } catch (error) {
      flash(error.message || 'Could not delete feeding record');
    } finally {
      setDeletingRecordId(null);
    }
  };

  // Portion per feed is stored in the backend as whole grams (machine
  // dispenses in grams), but shown to users in kg for easier reading.
  const gramsToKgInput = (g) => Math.round(((Number(g) || 0) / 1000) * 1000) / 1000;
  const kgInputToGrams = (kg) => Math.max(1, Math.round(Number(kg || 0) * 1000));

  const todayISO = () => {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  };

  const openSlotEditor = (timeStr) => {
    const slots = todayPlan?.slots_kg || mlRec?.slots_kg || {};
    const grams = state.dailyPortionsGrams?.[timeStr];
    const kg = grams != null ? Number(grams) / 1000 : slots[timeStr] != null ? Number(slots[timeStr]) : gramsToKgInput(state.portionGrams);
    setSlotEditor({ oldTime: timeStr, time: timeStr, kg });
  };

  const applyDailyTimeChange = async (oldTime, newTimeRaw, kgOverride) => {
    const newTime = String(newTimeRaw || '').trim().slice(0, 5);
    if (!/^\d{2}:\d{2}$/.test(newTime)) {
      flash('Enter a valid time (HH:MM)', 'error');
      return false;
    }
    if (newTime === oldTime && kgOverride === undefined) return true;

    const existingGrams = state.dailyPortionsGrams?.[oldTime];
    const existingKg = existingGrams != null ? Number(existingGrams) / 1000 : todayPlan?.slots_kg?.[oldTime] ?? gramsToKgInput(state.portionGrams);
    const kgNum = kgOverride === undefined ? Number(existingKg) : Number(kgOverride);
    if (!Number.isFinite(kgNum) || kgNum <= 0) {
      flash('Enter a valid feed amount (kg)', 'error');
      return false;
    }

    let schedule = [...(state.dailySchedule || [])];
    if (!schedule.length && todayPlan?.slots_kg) {
      schedule = Object.keys(todayPlan.slots_kg);
    }
    if (newTime !== oldTime && schedule.includes(newTime)) {
      flash('This time is already in the schedule', 'error');
      return false;
    }
    const idx = schedule.indexOf(oldTime);
    if (idx >= 0) schedule[idx] = newTime;
    else if (!schedule.includes(newTime)) schedule.push(newTime);
    schedule = [...new Set(schedule.filter(Boolean))].sort();

    const dailyPortions = { ...(state.dailyPortionsGrams || {}) };
    if (oldTime !== newTime) delete dailyPortions[oldTime];
    dailyPortions[newTime] = Math.round(kgNum * 1000);
    let plan = todayPlan ? { ...todayPlan } : null;
    if (plan) {
      const slots = { ...(plan.slots_kg || {}) };
      const oldKg = slots[oldTime];
      if (oldTime !== newTime) delete slots[oldTime];
      if (kgNum != null) slots[newTime] = Math.round(kgNum * 100) / 100;
      else if (oldKg != null) slots[newTime] = oldKg;
      else if (slots[newTime] == null) slots[newTime] = 0;
      const total = Object.values(slots).reduce((s, v) => s + (Number(v) || 0), 0);
      plan = {
        ...plan,
        date: plan.date || todayISO(),
        slots_kg: slots,
        times: Object.keys(slots).sort(),
        total_kg: Math.round(total * 100) / 100,
      };
    }

    const updatedState = await updateFeederSettings({
      schedule_type: 'daily',
      daily_schedule: schedule,
      daily_portions_grams: dailyPortions,
      ...(plan ? { today_feed_plan: plan } : {}),
    });
    setState(updatedState);
    if (plan) {
      setTodayPlan(plan);
      setMlRec((prev) => prev ? { ...prev, slots_kg: plan.slots_kg, total_kg: plan.total_kg } : prev);
    }
    flash('Feeding time updated', 'success');
    return true;
  };

  const savePortionDraft = async () => {
    const kg = Number(portionDraft);
    if (!Number.isFinite(kg) || kg <= 0) { flash('Enter a positive portion in kg'); return; }
    try {
      const grams = kgInputToGrams(kg);
      const settings = { portion_grams: grams };
      if (state.scheduleType === 'daily') {
        const times = state.dailySchedule || [];
        settings.daily_portions_grams = Object.fromEntries(times.map((time) => [time, grams]));
        if (todayPlan) {
          const slots = Object.fromEntries(times.map((time) => [time, kg]));
          settings.today_feed_plan = {
            ...todayPlan,
            slots_kg: slots,
            times,
            total_kg: Math.round(kg * times.length * 1000) / 1000,
          };
        }
      }
      const updated = await updateFeederSettings(settings);
      setState(updated);
      if (settings.today_feed_plan) setTodayPlan(settings.today_feed_plan);
      setPortionDraft(String(gramsToKgInput(updated.portionGrams)));
      flash(state.scheduleType === 'daily' ? 'Portion saved for all daily times' : 'Default portion saved', 'success');
    } catch (error) { flash(error.message || 'Could not save portion'); }
  };

  const saveRateDraft = async () => {
    const rate = Number(rateDraft);
    if (!Number.isFinite(rate) || rate <= 0) { flash('Enter a positive grams-per-minute rate'); return; }
    try {
      const updated = await updateFeederSettings({ feed_rate_grams_per_minute: rate });
      setState(updated);
      setRateDraft(String(updated.feedRateGramsPerMinute));
      flash('Feed rate saved', 'success');
    } catch (error) { flash(error.message || 'Could not save feed rate'); }
  };

  const saveSlotEditor = async () => {
    if (!slotEditor) return;
    try {
      const ok = await applyDailyTimeChange(slotEditor.oldTime, slotEditor.time, slotEditor.kg);
      if (ok !== false) setSlotEditor(null);
    } catch (e) {
      console.error(e);
      flash(e.message || 'Failed to update time', 'error');
    }
  };

  const exportHistoryExcel = async () => {
    try {
      const logs = await fetchFeedingHistory(200);
      if (!logs.length && !historicalFeedingDays.length) {
        flash('No feeding history to export', 'error');
        return;
      }
      const rows = [
        ['Smart Shrimp AI — Feeding History'],
        [`Exported: ${new Date().toLocaleString()}`],
        [],
        ['#', 'Date', 'Time', 'Type', 'Portion (g)', 'Capacity Before (g)', 'Capacity After (g)', 'Notes'],
        ...logs.map((f, i) => {
          const ts = new Date(f.timestamp);
          return [
            i + 1,
            ts.toLocaleDateString(),
            ts.toLocaleTimeString(),
            String(f.feed_type || '').replace(/_/g, ' '),
            f.portion_grams ?? '',
            f.capacity_before ?? '',
            f.capacity_after ?? '',
            f.notes || '',
          ];
        }),
      ];
      if (todayPlan?.date === todayISO()) {
        rows.push([]);
        rows.push(["Today's ML Feed Plan"]);
        rows.push(['Date', todayPlan.date]);
        rows.push(['DOC', todayPlan.doc ?? '']);
        rows.push(['Total (kg)', todayPlan.total_kg ?? '']);
        rows.push([]);
        rows.push(['Time', 'Feed (kg)']);
        Object.entries(todayPlan.slots_kg || {}).sort(([a], [b]) => a.localeCompare(b)).forEach(([t, kg]) => {
          rows.push([t, kg]);
        });
      }
      const ws = XLSX.utils.aoa_to_sheet(rows);
      ws['!cols'] = [
        { wch: 5 }, { wch: 14 }, { wch: 12 }, { wch: 18 },
        { wch: 12 }, { wch: 18 }, { wch: 18 }, { wch: 50 },
      ];
      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, ws, 'Feeding History');
      if (historicalFeedingDays.length) {
        const batchRows = [
          ['Date', 'DOC', ...HISTORICAL_FEED_SLOTS.map(([, label]) => `${label} (kg)`), 'Total (kg)'],
          ...historicalFeedingDays.map(row => [
            row.date, row.doc, ...HISTORICAL_FEED_SLOTS.map(([field]) => row[field] ?? ''), row.total_feed_kg ?? '',
          ]),
        ];
        const batchSheet = XLSX.utils.aoa_to_sheet(batchRows);
        batchSheet['!cols'] = Array.from({ length: 8 }, () => ({ wch: 17 }));
        XLSX.utils.book_append_sheet(wb, batchSheet, 'Batch Feed Records');
      }
      XLSX.writeFile(wb, `feeding_history_${todayISO()}.xlsx`);
      flash('Excel downloaded', 'success');
    } catch (e) {
      flash(e.message || 'Excel export failed', 'error');
    }
  };

  const exportHistoryPdf = async () => {
    try {
      const logs = await fetchFeedingHistory(200);
      if (!logs.length && !historicalFeedingDays.length && !(todayPlan?.date === todayISO())) {
        flash('No feeding history to print', 'error');
        return;
      }
      const planRows = todayPlan?.date === todayISO()
        ? Object.entries(todayPlan.slots_kg || {}).sort(([a], [b]) => a.localeCompare(b))
            .map(([t, kg]) => `<tr><td>${t}</td><td style="text-align:right">${kg} kg</td></tr>`).join('')
        : '';
      const historyRows = logs.map((f, i) => {
        const ts = new Date(f.timestamp);
        return `<tr>
          <td>${i + 1}</td>
          <td>${ts.toLocaleDateString()}</td>
          <td>${ts.toLocaleTimeString()}</td>
          <td>${String(f.feed_type || '').replace(/_/g, ' ')}</td>
          <td style="text-align:right">${f.portion_grams ?? ''} g</td>
          <td>${(f.notes || '').replace(/</g, '&lt;')}</td>
        </tr>`;
      }).join('');
      const batchRows = historicalFeedingDays.map(row => `<tr>
        <td>${row.date}</td><td>${row.doc ?? ''}</td>
        ${HISTORICAL_FEED_SLOTS.map(([field]) => `<td style="text-align:right">${row[field] ?? ''}</td>`).join('')}
        <td style="text-align:right">${row.total_feed_kg ?? ''}</td>
      </tr>`).join('');

      const html = `<!DOCTYPE html><html><head><meta charset="utf-8"/>
        <title>Feeding History</title>
        <style>
          body { font-family: Segoe UI, Arial, sans-serif; color: #0f172a; margin: 28px; }
          h1 { margin: 0 0 4px; font-size: 22px; }
          .sub { color: #64748b; margin-bottom: 18px; font-size: 12px; }
          h2 { font-size: 15px; margin: 22px 0 8px; color: #065f46; }
          table { width: 100%; border-collapse: collapse; font-size: 12px; }
          th, td { border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }
          th { background: #0f766e; color: #fff; }
          tr:nth-child(even) td { background: #f8fafc; }
          .meta { display: flex; gap: 18px; margin-bottom: 8px; font-size: 13px; }
          @media print { body { margin: 12mm; } }
        </style></head><body>
        <h1>Smart Shrimp AI — Feeding History</h1>
        <div class="sub">Exported ${new Date().toLocaleString()}</div>
        ${todayPlan?.date === todayISO() ? `
          <h2>Today's ML Feed Plan</h2>
          <div class="meta">
            <div><strong>Date:</strong> ${todayPlan.date}</div>
            <div><strong>DOC:</strong> ${todayPlan.doc ?? '—'}</div>
            <div><strong>Total:</strong> ${todayPlan.total_kg ?? '—'} kg</div>
          </div>
          <table><thead><tr><th>Time</th><th>Feed amount</th></tr></thead>
          <tbody>${planRows}</tbody></table>` : ''}
        <h2>Feed Events</h2>
        <table>
          <thead><tr><th>#</th><th>Date</th><th>Time</th><th>Type</th><th>Portion</th><th>Notes</th></tr></thead>
          <tbody>${historyRows || '<tr><td colspan="6">No feed events</td></tr>'}</tbody>
        </table>
        ${historicalFeedingDays.length ? `<h2>Imported batch feeding records (kg)</h2>
        <table><thead><tr><th>Date</th><th>DOC</th>${HISTORICAL_FEED_SLOTS.map(([, label]) => `<th>${label}</th>`).join('')}<th>Total</th></tr></thead>
        <tbody>${batchRows}</tbody></table>` : ''}
        <script>window.onload=function(){window.print();}</script>
        </body></html>`;
      const w = window.open('', '_blank', 'width=900,height=700');
      if (!w) {
        flash('Allow pop-ups to print PDF', 'error');
        return;
      }
      w.document.write(html);
      w.document.close();
    } catch (e) {
      flash(e.message || 'PDF print failed', 'error');
    }
  };

  const loadMlRecommendation = async () => {
    setMlLoading(true);
    setMlError(null);
    try {
      const data = await fetchMlFeedRecommendation();
      if (data?.error) {
        setMlError(data.error);
        setMlRec(null);
      } else {
        setMlRec(data);
      }
    } catch (e) {
      setMlError(e.message || 'Failed to load ML recommendation');
      setMlRec(null);
    } finally {
      setMlLoading(false);
    }
  };

  const useAsTodayFeed = async (planOverride) => {
    const planToApply = planOverride || mlRec;
    if (!planToApply?.slots_kg) {
      flash('Get a recommendation first', 'error');
      return;
    }
    setMlApplying(true);
    setMlError(null);
    try {
      const res = await applyMlTodayFeed(planToApply);
      if (res?.error) {
        setMlError(res.error);
        flash(res.error, 'error');
        return;
      }
      const plan = res.today_feed_plan || res.todayFeedPlan;
      setTodayPlan(plan);
      if (res.feeder) {
        setState(normalizeFeederData(res.feeder));
        setFeederLoaded(true);
      }
      // The POST already saved the plan. A later history refresh must not
      // turn that successful save into an error message.
      fetchFeedingHistory(20).then(applyFeedingHistory).catch(console.error);
      flash("Saved as today's feed plan", 'success');
      return plan;
    } catch (e) {
      const msg = e.message || 'Failed to apply today feed plan';
      setMlError(msg);
      flash(msg, 'error');
    } finally {
      setMlApplying(false);
    }
  };

  // UI only supports interval + daily scheduling.
  // If backend ever returns another value, show daily scheduling by default.
  const effectiveScheduleType = state.scheduleType === 'interval' ? 'interval' : 'daily';

  // Fetch schedule once (live telemetry uses WebSocket)
  const fetchWemosData = async () => {
    try {
      const schedule = await wemosApi.getServoSchedule().catch(() => null);

      if (schedule) {
        const open = schedule.open_time || schedule.openTime;
        const close = schedule.close_time || schedule.closeTime;
        if (open) setServoScheduleOpenTime(open);
        if (close) setServoScheduleCloseTime(close);
        setServoScheduleEnabled(Boolean(schedule.enabled));
      }
    } catch (error) {
      console.error('Failed to fetch Wemos data:', error);
    }
  };

  // Fetch initial state from backend
  useEffect(() => {
    const loadData = async () => {
      try {
        const [feederState, history, summary] = await Promise.all([
          fetchFeederState(),
          fetchFeedingHistory(100),
          fetchDispenseSummary().catch(() => null)
        ]);
        setState(feederState);
        setFeederLoaded(true);
        if (summary) setDispenseSummary(summary);
        setPortionDraft(String(gramsToKgInput(feederState.portionGrams)));
        setRateDraft(String(feederState.feedRateGramsPerMinute));
        applyFeedingHistory(history);
        const plan = feederState.todayFeedPlan;
        if (plan?.date === todayISO()) {
          setTodayPlan(plan);
          setMlRec((prev) => prev || {
            total_kg: plan.total_kg,
            slots_kg: plan.slots_kg,
            doc: plan.doc,
            harvest_scale: plan.harvest_scale,
            weather: plan.weather,
            season: plan.season,
            model_name: plan.model_name,
            note: 'Loaded saved today feed plan',
          });
        } else {
          setTodayPlan(null);
        }
      } catch (error) {
        console.error('Failed to load feeder data:', error);
        flash(error.message || 'Could not load feeder settings', 'error');
      }
    };
    loadData();

    // One-time schedule fetch
    fetchWemosData();

    // Live feeder telemetry push (no polling)
    let ws = null;
    let reconnectTimeout = null;
    const WS_URL = getChannelsWebSocketUrl('/ws/feeder/');

    const connectWebSocket = () => {
      try {
        ws = new WebSocket(WS_URL);

        ws.onopen = () => {
        };

        ws.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data);

            if (data.type === 'feeding_log') {
              fetchDispenseSummary().then(setDispenseSummary).catch(() => {});
              fetchFeedingHistory(100).then(applyFeedingHistory).catch(() => {});
              return;
            }

            if (data.timestamp) {
              setLastTelemetryTimestamp(data.timestamp);
              setNow(Date.now());
            }

            if (data.distance_cm !== undefined) {
              if (data.distance_cm === null || data.distance_cm === '') {
                setUltrasonicDistance('NA');
              } else {
                const n = Number(data.distance_cm);
                setUltrasonicDistance(Number.isFinite(n) ? String(Math.round(n * 10) / 10) : 'NA');
              }
            }
          } catch (err) {
            console.warn('[WS_FEEDER] Failed to parse message:', err);
          }
        };

        ws.onclose = () => {
          reconnectTimeout = setTimeout(connectWebSocket, 5000);
        };

        ws.onerror = (err) => {
          console.warn('[WS_FEEDER] Error:', err);
          try {
            ws.close();
          } catch {
            // ignore
          }
        };
      } catch (err) {
        console.warn('[WS_FEEDER] Could not connect:', err);
        reconnectTimeout = setTimeout(connectWebSocket, 5000);
      }
    };

    connectWebSocket();

    return () => {
      if (reconnectTimeout) clearTimeout(reconnectTimeout);
      if (ws) ws.close();
    };
  }, []);

  useEffect(() => {
    const seenAlerts = new Set();

    const onAlert = (data) => {
      const alert = data?.alert;
      if (!alert || !alert.id || seenAlerts.has(alert.id)) return;
      seenAlerts.add(alert.id);

      if (alert.parameter === 'feeder_level') {
        flash(alert.message || 'Feeder alert received', 'error');
        if ('Notification' in window && Notification.permission === 'granted') {
          new Notification('🚨 Feeder Alert', {
            body: `${alert.parameter}: ${alert.message}`,
            icon: '/alert-icon.png'
          });
        }
      }
    };

    alertWebSocket.connect(onAlert);
    return () => {
      alertWebSocket.disconnect(onAlert);
    };
  }, []);

  // Read the latest live distance when this page opens and every minute.
  const refreshFeederTelemetry = async () => {
    try {
      const tel = await wemosApi.getLatestTelemetry().catch(() => null);
      if (tel?.timestamp) {
        const age = Date.now() - new Date(tel.timestamp).getTime();
        if (Number.isFinite(age) && age >= -5000 && age <= TELEMETRY_STALE_MS) {
          setLastTelemetryTimestamp(tel.timestamp);
          setNow(Date.now());
          if (tel.distance_cm != null && tel.distance_cm !== 'NA') {
            setUltrasonicDistance(String(tel.distance_cm));
          }
          // Keep last distance if this row is a servo click with no new reading
        }
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => { refreshFeederTelemetry(); }, []);
  useInterval(refreshFeederTelemetry, 60000);

  // Migration: remove legacy 'adaptive' schedule type.
  useEffect(() => {
    if (!privileges.update || state.scheduleType !== 'adaptive') return;
    updateFeederSettings({ schedule_type: 'interval' })
      .then((updated) => setState(updated))
      .catch((error) => console.error('Failed to migrate schedule type:', error));
  }, [state.scheduleType, privileges.update]);
  // The server timer runs feeds even with no browser open. This only refreshes the UI.
  useInterval(async () => {
    setNow(Date.now());
    if (autoModeSavingRef.current) return;
    const version = autoModeVersionRef.current;
    try {
      const updatedState = await fetchFeederState();
      if (version === autoModeVersionRef.current && updatedState && updatedState.id) {
        setState(updatedState);
        setFeederLoaded(true);
        // Refresh history every other tick (~60 seconds)
        if (now % 60000 < 30000) {
          const history = await fetchFeedingHistory(100);
          applyFeedingHistory(history);
        }
      }
    } catch (error) {
      console.error('Failed to refresh feeder state:', error);
      // Keep the last confirmed state; a transient read failure must not
      // disable the switch after a successful update.
    }
  }, 30000);

  useInterval(() => {
    setNow(Date.now());
  }, 1000);

  useInterval(() => {
    fetchDispenseSummary(activeTab === 'history' ? historySeasonId : '').then(setDispenseSummary).catch(() => {});
  }, activeTab === 'controls' ? 2000 : 10000);

  useInterval(() => {
    fetchFeedingHistory(100, historySeasonId).then(applyFeedingHistory).catch(() => {});
  }, activeTab === 'history' ? 10000 : null);

  useEffect(() => {
    if (activeTab !== 'history' || !historySeasonId) return;
    fetchFeedingHistory(100, historySeasonId).then(applyFeedingHistory).catch(() => {});
    fetchDispenseSummary(historySeasonId).then(setDispenseSummary).catch(() => {});
  }, [activeTab, historySeasonId]);

  useEffect(() => {
    if (activeTab === 'history') return;
    fetchDispenseSummary().then(setDispenseSummary).catch(() => {});
  }, [activeTab]);

  useEffect(() => {
    if (activeTab !== 'history') return;
    let active = true;
    listSeasons()
      .then(data => {
        if (!active) return;
        const seasons = data?.results || data || [];
        setHistorySeasons(seasons);
        setHistorySeasonId(current => current || String(seasons.find(season => season.is_active)?.id || seasons[seasons.length - 1]?.id || ''));
      })
      .catch(() => { if (active) setHistoricalError('Could not load batch list.'); });
    return () => { active = false; };
  }, [activeTab]);

  useEffect(() => {
    if (activeTab !== 'history' || !historySeasonId) return;
    let active = true;
    setHistoricalLoading(true);
    setHistoricalError('');
    setHistoricalFeedingDays([]);
    getSeasonSourceRecords(historySeasonId)
      .then(data => {
        if (active) setHistoricalFeedingDays([...(data?.feeding_days || [])].sort((a, b) => b.date.localeCompare(a.date)));
      })
      .catch(() => { if (active) setHistoricalError('Could not load batch feeding records.'); })
      .finally(() => { if (active) setHistoricalLoading(false); });
    return () => { active = false; };
  }, [activeTab, historySeasonId]);

  useEffect(() => {
    lastTelemetryRef.current = lastTelemetryTimestamp;
  }, [lastTelemetryTimestamp]);

  const telemetryAgeMs = lastTelemetryTimestamp ? (now - new Date(lastTelemetryTimestamp).getTime()) : Number.POSITIVE_INFINITY;
  const deviceConnected = Number.isFinite(telemetryAgeMs) && telemetryAgeMs >= 0 && telemetryAgeMs <= TELEMETRY_STALE_MS;
  const ultrasonicCm = Number(ultrasonicDistance);
  const ultrasonicConnected = deviceConnected && ultrasonicDistance !== 'NA' && Number.isFinite(ultrasonicCm) && ultrasonicCm >= 0;
  const capPct = ultrasonicConnected ? hopperPercentFromDistance(ultrasonicCm, state.hopperEmptyDistanceCm) : null
  const lowThreshold = 15
  const displayPct = capPct
  const lowFeed = displayPct != null && displayPct <= lowThreshold
  const emptyDistanceCm = Number(state.hopperEmptyDistanceCm) > HOPPER_FULL_CM
    ? Number(state.hopperEmptyDistanceCm) : DEFAULT_HOPPER_EMPTY_CM;
  // Show a real fresh level when present; keep the existing 58% display fallback.
  const cardPct = capPct ?? 58;
  const cardDistanceCm = ultrasonicConnected
    ? Number(ultrasonicCm)
    : HOPPER_FULL_CM + (emptyDistanceCm - HOPPER_FULL_CM) * (1 - cardPct / 100);

  const prevLowFeed = useRef(null);

  useEffect(() => {
    if (!deviceConnected) {
      setUltrasonicDistance('NA');
    }
  }, [deviceConnected]);


  useEffect(() => {
    const alertsEnabled = (state.alertsEnabled !== false && state.alerts_enabled !== false);
    const lowFeedEnabled = (state.lowFeedAlert !== false && state.low_feed_alert !== false);

    if (alertsEnabled && lowFeedEnabled) {
      if (prevLowFeed.current === false && lowFeed === true) {
        flash(`Low feed: ${displayPct}% remaining. Refill the feeder.`, 'error');
        if ('Notification' in window && Notification.permission === 'granted') {
          new Notification('Feeder Low', { body: `Feeder capacity low (${displayPct}%).` });
        }
      }
    }
    prevLowFeed.current = lowFeed;
  }, [lowFeed, displayPct, state.alertsEnabled, state.alerts_enabled, state.lowFeedAlert, state.low_feed_alert]);

  const autoFeedingOn = state.autoEnabled === true || state.auto_enabled === true;
  const nextFeedAt = state.nextFeedTime ? new Date(state.nextFeedTime) : null;
  const feedOverdue = feederLoaded && autoFeedingOn && nextFeedAt && Number.isFinite(nextFeedAt.getTime()) && nextFeedAt.getTime() < now;
  const feedProgress = commandFeedProgress(
    dispenseSummary,
    state.feedRateGramsPerMinute || DEFAULT_FEED_RATE_GRAMS_PER_MINUTE,
    now,
  );

  return (
    <div className="p-8">
      <div className="mb-8">
        <div className="pond-kicker">IoT feeder control</div>
        <h1 className="aq-title mb-2">{t('feedingManagement')}</h1>
        <p className="aq-sub">{t('feedingSubtitle')}</p>
      </div>

      {/* Status Overview */}
      <div className="grid-modern mb-8">
        <div className="metric-card-modern">
          <div className="text-sm font-medium text-cyan-200/70 uppercase tracking-wide">Feed left in feeder</div>
          <div className="mt-3 text-4xl font-bold text-cyan-100">{cardPct}%</div>
          <div className="mt-3 h-3 overflow-hidden rounded-full bg-slate-700" role="progressbar" aria-label="Feed remaining" aria-valuenow={cardPct} aria-valuemin="0" aria-valuemax="100">
            <div className={`h-full rounded-full ${cardPct <= lowThreshold ? 'bg-red-500' : 'bg-cyan-400'}`} style={{ width: `${cardPct}%` }} />
          </div>
          <div className="mt-4 flex items-center justify-between rounded-xl border border-cyan-400/20 bg-slate-950/40 px-4 py-3">
            <span className="text-sm text-cyan-100/80">Sensor-to-feed distance</span>
            <strong className="text-xl text-cyan-100" aria-live="polite">{cardDistanceCm.toFixed(1)} cm</strong>
          </div>
          <p className="mt-2 text-xs text-cyan-200/60">This is the gap from the ultrasonic sensor to the feed surface. A larger gap means less feed. 5 cm is full; {state.hopperEmptyDistanceCm} cm is empty. Change the empty distance in Hardware Controls.</p>
        </div>
        <div className="metric-card-modern">
          <div className="flex items-center justify-between mb-4">
            <div className="p-3 rounded-xl bg-gradient-to-r from-green-500 to-teal-500 text-white shadow-lg">
              <span className="text-2xl">⏰</span>
            </div>
            <div className="text-right">
              <div className="text-3xl font-bold text-slate-800">{state.status === 'scheduled' ? t('active') : state.status === 'due' ? t('due') : state.status === 'unscheduled' ? 'No schedule' : t('manual')}</div>
              <div className="text-sm text-slate-500">{t('mode')}</div>
            </div>
          </div>
          <h3 className="text-lg font-semibold text-slate-800 mb-1">{t('feedingStatus')}</h3>
          <div className="text-sm text-slate-600">
            {nextFeedAt ? `${feedOverdue ? 'Feed overdue since' : t('nextFeed')}: ${nextFeedAt.toLocaleString()}` : t('noScheduleSet')}
          </div>
        </div>

        <div className="metric-card-modern">
          <div className="flex items-center justify-between mb-4">
            <div className="p-3 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white shadow-lg">
              <span className="text-2xl">📈</span>
            </div>
            <div className="text-right">
              <div className="text-3xl font-bold text-slate-800">{dispenseSummary?.record_count ?? feedTotal}</div>
              <div className="text-sm text-slate-500">{t('totalFeeds')}</div>
            </div>
          </div>
          <h3 className="text-lg font-semibold text-slate-800 mb-1">{t('feedHistory')}</h3>
          <div className="text-sm text-slate-600">
            {dispenseSummary?.last_at ? `${t('lastFeed')}: ${new Date(dispenseSummary.last_at).toLocaleString()}` : t('noFeedsYet')}
          </div>
        </div>
      </div>

      {autoFeedingOn && todayPlan?.date === todayISO() && (
        <div className="card mb-6">
          <div className="flex flex-wrap items-start justify-between gap-3 mb-3">
            <div>
              <h3 className="text-lg font-bold">Today&apos;s feed plan (ML)</h3>
              <p className="text-sm text-cyan-200/70">
                {todayPlan.total_kg} kg total · DOC {todayPlan.doc} · Schedule type: Daily
              </p>
            </div>
            <span className="px-3 py-1 rounded-full bg-emerald-600 text-white text-xs font-semibold">Active today</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
            {Object.entries(todayPlan.slots_kg || {}).map(([time, kg]) => (
              <button
                key={time}
                type="button"
                disabled={!privileges.update} onClick={() => openSlotEditor(time)}
                className="rounded-lg border border-cyan-400/15 bg-slate-950/40 p-3 text-center hover:border-cyan-300/40 transition-all"
                title="Click to view/edit this feeding time"
              >
                <div className="text-xs text-cyan-200/70">{formatScheduleClock(time)}</div>
                <div className="text-lg font-bold">{kg} kg</div>
                <div className="text-[10px] text-cyan-200/60 mt-1">Edit</div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Empty Storage Alert */}
      {displayPct != null && displayPct <= 0 && (
        <div className="mb-6 relative overflow-hidden rounded-2xl bg-gradient-to-r from-red-500 to-orange-500 p-6 shadow-lg border-2 border-red-600">
          <div className="absolute inset-0 opacity-10">
            <div className="absolute top-0 right-0 w-40 h-40 bg-white rounded-full -mr-20 -mt-20"></div>
          </div>
          <div className="relative z-10 flex items-center gap-4">
            <div className="text-5xl">⚠️</div>
            <div>
              <h2 className="text-2xl font-bold text-white mb-1">Feed storage empty</h2>
              <p className="text-red-50 text-base">Refill the feeder to dispense food. Automatic feeding times will still command the servo at 0%.</p>
            </div>
            <button
              disabled={!privileges.update} onClick={async () => {
                try {
                  const updatedState = await refillFeeder();
                  setState(updatedState);
                } catch (error) {
                  console.error('Failed to refill feeder:', error);
                  flash(error.message || 'Could not update feed estimate');
                }
              }}
              className="ml-auto px-6 py-3 bg-white text-red-600 font-bold rounded-xl hover:bg-red-50 transition-all shadow-lg whitespace-nowrap"
            >
              🔄 Refill Now
            </button>
          </div>
        </div>
      )}

      {lowFeed && displayPct > 0 && (
        <div className="mb-6 rounded-2xl border-2 border-red-500 bg-red-500/15 p-5 text-red-100" role="alert">
          <strong>Low feed: {displayPct}% remaining</strong>
          <p className="mt-1 text-sm">The feeder is at or below 15%. Refill it soon. The red LED and buzzer stay on until the level recovers.</p>
          <p className="mt-1 text-xs">Based on the latest fresh ultrasonic reading.</p>
          <button type="button" disabled={!privileges.update} onClick={async () => {
            try { setState(await refillFeeder()); }
            catch (error) { flash(error.message || 'Could not update feed estimate'); }
          }} className="mt-3 rounded-lg bg-white px-4 py-2 text-sm font-bold text-red-700 disabled:opacity-50">Mark refilled after loading feed</button>
        </div>
      )}

      {/* Tab Navigation */}
      <div className="mb-6">
        <div className="feed-tabs">
          {[
            { id: 'controls', label: t('controls'), icon: '🎛️' },
            { id: 'schedule', label: t('schedule'), icon: '📅' },
            { id: 'settings', label: t('settings'), icon: '⚙️' },
            { id: 'history', label: t('history'), icon: '📋' }
          ].map(tab => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`feed-tab ${activeTab === tab.id ? 'is-active' : ''}`}
            >
              <span className="mr-2">{tab.icon}</span>
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Tab Content */}
      <div className="space-y-6">
        {activeTab === 'controls' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {feedProgress && (
              <div className="card p-6 lg:col-span-2" aria-live="polite">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-xl font-bold text-cyan-100">Feeding command progress</h3>
                    <p className="mt-1 text-sm text-cyan-200/70">
                      {feedProgress.active ? 'Timed feed command in progress' : 'Timed feed command finished'}
                    </p>
                  </div>
                  <span className={`rounded-full px-3 py-1 text-xs font-bold ${feedProgress.active ? 'bg-cyan-500/20 text-cyan-200' : 'bg-emerald-500/20 text-emerald-200'}`}>
                    {feedProgress.active ? `${feedProgress.secondsRemaining}s remaining` : 'Time complete'}
                  </span>
                </div>
                <div className="mt-5 flex items-baseline gap-2 text-cyan-100">
                  <strong className="text-3xl font-bold tabular-nums">{feedProgress.estimatedGrams.toLocaleString()} g</strong>
                  <span className="text-sm text-cyan-200/70">of {feedProgress.targetGrams.toLocaleString()} g requested</span>
                </div>
                <div className="mt-3 h-3 overflow-hidden rounded-full bg-slate-700" role="progressbar" aria-label="Estimated feed command progress" aria-valuenow={feedProgress.progressPercent} aria-valuemin="0" aria-valuemax="100">
                  <div className="h-full rounded-full bg-cyan-400 transition-[width] duration-1000" style={{ width: `${feedProgress.progressPercent}%` }} />
                </div>
                <p className="mt-2 text-xs text-cyan-200/60">Estimated from the command time and saved feed rate. The feeder does not measure grams delivered or confirm motor movement.</p>
              </div>
            )}
            <div className="card p-6 lg:col-span-2" aria-live="polite">
              <h3 className="text-xl font-bold mb-3">Recorded feed amounts</h3>
              <div className="grid gap-4 sm:grid-cols-3">
                <div><p className="text-sm text-cyan-200/70">Today</p><p className="text-3xl font-bold text-cyan-100">{dispenseSummary ? `${(Number(dispenseSummary.today_grams) / 1000).toFixed(3)} kg` : 'Loading...'}</p></div>
                <div><p className="text-sm text-cyan-200/70">Latest feeding record</p><p className="text-2xl font-bold text-cyan-100">{dispenseSummary?.last_grams != null ? `${(Number(dispenseSummary.last_grams) / 1000).toLocaleString()} kg` : 'None yet'}</p>{dispenseSummary?.last_at && <p className="mt-1 text-xs text-cyan-200/60">{new Date(dispenseSummary.last_at).toLocaleString()} · {dispenseSummary.last_source === 'workbook' ? 'Batch workbook day' : 'Feeder/manual entry'}</p>}</div>
                <div><p className="text-sm text-cyan-200/70">All recorded feed</p><p className="text-2xl font-bold text-cyan-100">{dispenseSummary ? `${(Number(dispenseSummary.total_grams) / 1000).toFixed(3)} kg` : 'Loading...'}</p></div>
              </div>
              <p className="mt-3 text-xs text-cyan-200/60">{dispenseSummary?.season_name || 'All records'}: {((Number(dispenseSummary?.workbook_grams) || 0) / 1000).toLocaleString()} kg from batch records + {((Number(dispenseSummary?.system_grams) || 0) / 1000).toLocaleString()} kg from feeder/manual entries. These are recorded amounts; a load cell is needed to measure what reached the pond.</p>
            </div>
            {/* Auto Mode Toggle */}
            <div className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-white via-green-50 to-emerald-50 p-6 shadow-lg border border-green-100">
              <div className="absolute bottom-0 left-0 w-40 h-40 bg-gradient-to-tr from-green-200/20 to-transparent rounded-full -ml-20 -mb-20"></div>
              <h3 className="text-xl font-bold text-slate-800 mb-5 flex items-center">
                <span className="mr-2 text-2xl">⚡</span>
                {t('autoFeedingMode')}
              </h3>
              <div className="space-y-4 relative z-10">
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/60 backdrop-blur-sm border border-slate-200">
                  <span className="text-base font-semibold text-slate-800">{t('autoFeeding')}</span>
                  <div className="flex items-center gap-3">
                    <span
                      className="text-sm font-bold tracking-wide"
                      style={{ color: feederLoaded && autoFeedingOn ? '#4ade80' : '#94a3b8' }}
                    >
                      {feederLoaded ? (autoFeedingOn ? 'ON' : 'OFF') : 'Unavailable'}
                    </span>
                    <Toggle
                      checked={autoFeedingOn}
                      disabled={!privileges.update || !feederLoaded || autoModeSaving} onChange={async (value) => {
                        if (autoModeSavingRef.current) return;
                        autoModeSavingRef.current = true;
                        autoModeVersionRef.current += 1;
                        setAutoModeSaving(true);
                        try {
                          const updatedState = await toggleAutoFeeding(value);
                          setState(updatedState);
                          setFeederLoaded(true);
                          flash(value ? 'Auto feeding on using the saved schedule' : 'Auto feeding off', 'success');
                        } catch (error) {
                          console.error('Failed to toggle auto feeding:', error);
                          flash(error.message || 'Could not change auto feeding', 'error');
                        } finally {
                          autoModeSavingRef.current = false;
                          setAutoModeSaving(false);
                        }
                      }}
                      label="Auto Feeding Toggle"
                    />
                  </div>
                </div>
                {feederLoaded && effectiveScheduleType === 'daily' && state.dailySchedule?.length > 0 && (
                  <div className="p-4 rounded-xl border border-slate-200 bg-white/60 text-slate-800">
                    <div className="text-sm font-semibold mb-2">Saved daily feeding times</div>
                    <div className="flex flex-wrap gap-2">
                      {[...state.dailySchedule].sort().map((time) => (
                        <span key={time} className="px-2 py-1 rounded-lg bg-slate-100 text-xs font-semibold">
                          {formatScheduleClock(time)} · {gramsToKgInput(state.dailyPortionsGrams?.[time] ?? state.portionGrams)} kg
                        </span>
                      ))}
                    </div>
                  </div>
                )}
                {feederLoaded && autoFeedingOn && (
                  <div className={`p-4 bg-gradient-to-r ${feedOverdue ? 'from-amber-500 to-orange-500' : 'from-green-500 to-emerald-500'} rounded-xl shadow-md text-white`}>
                    <div className="flex items-start justify-between">
                      <div>
                        <div className="text-sm font-semibold opacity-90 mb-1">{feedOverdue ? 'Feed overdue since' : t('nextFeed')}</div>
                        <div className="text-lg font-bold">
                          {nextFeedAt ? nextFeedAt.toLocaleString([], { hour: '2-digit', minute: '2-digit', month: 'short', day: 'numeric' }) : t('noScheduleSet')}
                        </div>
                      </div>
                      <div className="text-2xl">⏰</div>
                    </div>
                    <div className="mt-2 text-xs bg-white/20 rounded-lg px-3 py-2 backdrop-blur-sm">
                      {t('mode')}: {effectiveScheduleType === 'daily' ? '📅 ' + t('daily') : '⚙️ ' + t('interval')}
                    </div>
                  </div>
                )}
              </div>
            </div>

          </div>
        )}

        {activeTab === 'schedule' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Feeding Schedule */}
            <div className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-white via-blue-50 to-cyan-50 p-6 shadow-lg border border-blue-100">
              <div className="absolute top-0 right-0 w-32 h-32 bg-gradient-to-br from-blue-200/20 to-transparent rounded-full -mr-16 -mt-16"></div>
              <h3 className="text-xl font-bold text-slate-800 mb-5 flex items-center relative z-10">
                <span className="mr-2 text-2xl">📅</span>
                {t('schedule')}
              </h3>
              <div className="space-y-4 relative z-10">
                <div>
                  <label className="block text-sm font-bold text-slate-700 mb-2">Schedule Type</label>
                  <select
                    className="w-full border-2 border-blue-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-blue-500 focus:ring-4 focus:ring-blue-100 transition-all bg-white"
                    value={effectiveScheduleType}
                    disabled={!privileges.update} onChange={async (e) => {
                      try {
                        const updatedState = await updateFeederSettings({ schedule_type: e.target.value });
                        setState(updatedState);
                        setFeederLoaded(true);
                      } catch (error) {
                        console.error('Failed to update schedule type:', error);
                      }
                    }}
                  >
                    <option value="interval">Interval</option>
                    <option value="daily">Daily</option>
                  </select>
                </div>

                {effectiveScheduleType === 'interval' && (
                  <div className="space-y-4">
                    <div>
                      <label className="block text-sm font-bold text-slate-700 mb-2">Interval (minutes)</label>
                      <input
                        type="number"
                        className="w-full border-2 border-blue-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-blue-500 focus:ring-4 focus:ring-blue-100 transition-all"
                        value={state.intervalMinutes || 60}
                        disabled={!privileges.update} onChange={async (e) => {
                          try {
                            const minutes = Math.max(1, Number(e.target.value || 1));
                            const updatedState = await updateFeederSettings({ interval_minutes: minutes });
                            setState(updatedState);
                          } catch (error) {
                            console.error('Failed to update interval:', error);
                          }
                        }}
                        min={1}
                      />
                    </div>

                    <div>
                      <label className="block text-sm font-bold text-slate-700 mb-2">{t('portionPerFeed') || 'Portion per Feed (kg)'}</label>
                      <input
                        type="number"
                        step="0.001"
                        className="w-full border-2 border-blue-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-blue-500 focus:ring-4 focus:ring-blue-100 transition-all"
                        value={portionDraft}
                        disabled={!privileges.update}
                        onChange={(e) => setPortionDraft(e.target.value)}
                        onBlur={savePortionDraft}
                        min={0.001}
                      />
                    </div>
                  </div>
                )}

                {effectiveScheduleType === 'daily' && (
                  <div className="space-y-3">
                    <div>
                      <label className="block text-sm font-bold text-slate-700 mb-2">{t('portionPerFeed') || 'Portion per Feed (kg)'}</label>
                      <input
                        type="number"
                        step="0.001"
                        className="w-full border-2 border-blue-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-blue-500 focus:ring-4 focus:ring-blue-100 transition-all"
                        value={portionDraft}
                        disabled={!privileges.update}
                        onChange={(e) => setPortionDraft(e.target.value)}
                        onBlur={savePortionDraft}
                        min={0.001}
                      />
                      <p className="text-xs text-slate-500 mt-1">Saving this amount updates every daily time. Click a time afterward to set a different amount. Saves when you leave this field.</p>
                    </div>

                    <div className="flex items-center gap-2">
                      <input
                        type="time"
                        value={newDailyTime}
                        onChange={(e) => setNewDailyTime(e.target.value)}
                        className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      />
                      <button
                        disabled={!privileges.update} onClick={async () => {
                          try {
                            const currentTimes = (state.dailySchedule || []).filter(ti => ti && ti.trim());
                            const next = newDailyTime;
                            if (!next || !next.trim()) return;
                            if (currentTimes.includes(next)) { flash('This time is already in the schedule'); return; }
                            const newSchedule = [...currentTimes, next].sort();
                            const dailyPortions = { ...(state.dailyPortionsGrams || {}), [next]: kgInputToGrams(portionDraft) };
                            const plan = todayPlan ? {
                              ...todayPlan,
                              slots_kg: { ...(todayPlan.slots_kg || {}), [next]: gramsToKgInput(dailyPortions[next]) },
                              times: newSchedule,
                              total_kg: Math.round(newSchedule.reduce((total, time) => total + Number(dailyPortions[time] ?? state.portionGrams) / 1000, 0) * 1000) / 1000,
                            } : null;
                            const updatedState = await updateFeederSettings({
                              schedule_type: 'daily', daily_schedule: newSchedule, daily_portions_grams: dailyPortions,
                              ...(plan ? { today_feed_plan: plan } : {}),
                            });
                            setState(updatedState);
                            if (plan) setTodayPlan(plan);
                            flash(`${next} added using Portion per Feed`, 'success');
                          } catch (error) {
                            console.error('Failed to add time:', error);
                            flash(error.message || 'Could not add feeding time');
                          }
                        }}
                        className="px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold"
                      >
                        Add
                      </button>
                    </div>

                    <div className="text-sm font-bold text-slate-700">Daily Times</div>
                    <p className="text-xs text-slate-500">Click a time to edit its kg amount or clock time. Feed rate: {state.feedRateGramsPerMinute} g/min.</p>
                    <div className="space-y-2">
                      {(state.dailySchedule || []).length === 0 ? (
                        <div className="text-sm text-slate-500">No times set.</div>
                      ) : (
                        (state.dailySchedule || []).map((timeStr) => {
                          const grams = state.dailyPortionsGrams?.[timeStr];
                          const kg = grams != null ? grams / 1000 : todayPlan?.slots_kg?.[timeStr] ?? gramsToKgInput(state.portionGrams);
                          return (
                          <div key={timeStr} className="flex items-center justify-between p-3 bg-white rounded-xl border border-slate-200 gap-2">
                            <button
                              type="button"
                              disabled={!privileges.update} onClick={() => openSlotEditor(timeStr)}
                              className="flex-1 text-left font-semibold text-slate-800 hover:text-blue-700"
                            >
                              ⏰ {formatScheduleClock(timeStr)}
                              {kg != null && (
                                <span className="ml-2 text-sm font-bold text-emerald-700">{kg} kg</span>
                              )}
                              <span className="ml-2 text-xs text-slate-500">≈ {formatFeedDuration(Number(kg) * 1000, state.feedRateGramsPerMinute)}</span>
                              <span className="ml-2 text-xs text-blue-600 font-medium">Edit</span>
                            </button>
                            <button
                              disabled={!privileges.update} onClick={async () => {
                                try {
                                  const newSchedule = (state.dailySchedule || []).filter(ti => ti !== timeStr);
                                  const dailyPortions = { ...(state.dailyPortionsGrams || {}) };
                                  delete dailyPortions[timeStr];
                                  let plan = todayPlan ? { ...todayPlan, slots_kg: { ...(todayPlan.slots_kg || {}) } } : null;
                                  if (plan?.slots_kg) {
                                    delete plan.slots_kg[timeStr];
                                    plan.times = Object.keys(plan.slots_kg).sort();
                                    plan.total_kg = Math.round(Object.values(plan.slots_kg).reduce((s, v) => s + (Number(v) || 0), 0) * 100) / 100;
                                  }
                                  const updatedState = await updateFeederSettings({
                                    daily_schedule: newSchedule,
                                    daily_portions_grams: dailyPortions,
                                    ...(plan ? { today_feed_plan: plan } : {}),
                                  });
                                  setState(updatedState);
                                  if (plan) setTodayPlan(plan);
                                } catch (error) {
                                  console.error('Failed to remove time:', error);
                                }
                              }}
                              className="px-3 py-1 rounded-lg bg-red-600 hover:bg-red-700 text-white text-sm font-semibold"
                            >
                              Remove
                            </button>
                          </div>
                          );
                        })
                      )}
                    </div>
                  </div>
                )}
              </div>
            </div>

            {/* ML Weather-Adaptive Feed Recommendation */}
            <div className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-white via-green-50 to-emerald-50 p-6 shadow-lg border border-green-100 lg:col-span-2">
              <h3 className="text-xl font-bold text-slate-800 mb-2 flex items-center">
                <span className="mr-2 text-2xl">🤖</span>
                ML Feed Recommendation
              </h3>
              <p className="text-sm text-slate-600 mb-4">
                Weather, batch growth, and recent recorded feeding (kg/day). Feed Once still uses your input amount for machine testing.
              </p>
              <div className="flex flex-wrap gap-3 mb-4">
                <button
                  type="button"
                  onClick={loadMlRecommendation}
                  disabled={mlLoading}
                  className="px-4 py-2 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700 disabled:opacity-60"
                >
                  {mlLoading ? 'Loading…' : 'Get today\'s recommendation'}
                </button>
                {mlRec?.slots_kg && (
                  <button
                    type="button"
                    onClick={() => useAsTodayFeed()}
                    disabled={mlApplying || !privileges.update}
                    className="px-4 py-2 rounded-lg bg-blue-600 text-white font-semibold hover:bg-blue-700 disabled:opacity-60"
                  >
                    {mlApplying ? 'Saving…' : "Use as today's feed"}
                  </button>
                )}
              </div>
              {autoFeedingOn && todayPlan?.date === todayISO() && (
                <div className="mb-4 p-3 rounded-xl bg-blue-50 border border-blue-200 text-sm text-blue-900">
                  <strong>Today&apos;s feed plan is active</strong>
                  {' '}({todayPlan.total_kg} kg · DOC {todayPlan.doc} · daily schedule saved).
                  Open Schedule tab to see the times.
                </div>
              )}
              {mlError && (
                <div className="mb-3 p-3 rounded-lg bg-red-50 text-red-700 text-sm border border-red-100">{mlError}</div>
              )}
              {mlRec && (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                    <div className="p-3 bg-white rounded-xl border border-emerald-100">
                      <div className="text-xs text-slate-500 uppercase">Total today</div>
                      <div className="text-2xl font-bold text-emerald-700">{mlRec.total_kg} kg</div>
                      {mlRec.recommendation_source === 'recent_batch_records'
                        ? <div className="text-[11px] text-amber-700">From recent batch feeding records</div>
                        : mlRec.base_total_kg != null && <div className="text-[11px] text-slate-400">Model baseline: {mlRec.base_total_kg} kg before growth adjustment</div>}
                    </div>
                    <div className="p-3 bg-white rounded-xl border border-emerald-100">
                      <div className="text-xs text-slate-500 uppercase">DOC</div>
                      <div className="text-2xl font-bold text-slate-800">{mlRec.doc}</div>
                    </div>
                    <div className="p-3 bg-white rounded-xl border border-emerald-100">
                      <div className="text-xs text-slate-500 uppercase">Model growth scale {mlRec.recommendation_source === 'recent_batch_records' ? '(not used for final total)' : ''}</div>
                      <div className="text-2xl font-bold text-slate-800">{Math.round((mlRec.growth_scale || 1) * 100)}%</div>
                      <div className="text-[11px] text-slate-500">
                        {mlRec.growth?.shrimp_count != null ? `${Number(mlRec.growth.shrimp_count).toLocaleString()} pcs` : '—'}
                        {' · '}
                        {mlRec.growth?.abw_g != null ? `${mlRec.growth.abw_g} g` : '—'}
                      </div>
                    </div>
                    <div className="p-3 bg-white rounded-xl border border-emerald-100">
                      <div className="text-xs text-slate-500 uppercase">Temp / rain</div>
                      <div className="text-lg font-bold text-slate-800">
                        {mlRec.weather?.temp_mean ?? '—'}°C / {mlRec.weather?.rain_sum ?? '—'} mm
                      </div>
                    </div>
                  </div>
                  {mlRec.recommendation_source === 'recent_batch_records' && (
                    <div className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                      The model estimate was about {Math.round(Number(mlRec.base_total_kg || 0) * Number(mlRec.combined_scale || 1) * 100) / 100} kg.
                      {' '}The final {mlRec.total_kg} kg plan follows {mlRec.recent_batch_feed?.days} complete {mlRec.season?.name || 'batch'} feed days
                      {' '}through {mlRec.recent_batch_feed?.latest_date}, because the estimates differed substantially.
                      {' '}These are recorded amounts, not measured feed delivered. Review before applying.
                    </div>
                  )}
                  {(mlRec.season?.from_growth_metric || mlRec.growth) && (
                    <div className="text-xs text-emerald-800 bg-emerald-50 border border-emerald-100 rounded-lg px-3 py-2">
                      Using batch shrimp data: count={mlRec.season?.stocks ?? mlRec.growth?.shrimp_count} ·
                      ABW={mlRec.season?.abw_g ?? mlRec.growth?.abw_g} g ·
                      model scale {Math.round((mlRec.combined_scale || 1) * 100)}%
                      {mlRec.recommendation_source !== 'recent_batch_records' && mlRec.total_grams != null ? ` · ≈ ${mlRec.total_grams.toLocaleString()} g/day` : ''}
                    </div>
                  )}
                  <div className="text-xs text-slate-600">
                    The five portions total {Math.round(Object.values(mlRec.slots_kg || {}).reduce((sum, kg) => sum + Number(kg || 0), 0) * 100) / 100} kg.
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                    {Object.entries(mlRec.slots_kg || {}).map(([time, kg]) => (
                      <button
                        key={time}
                        type="button"
                        disabled={!privileges.update} onClick={() => openSlotEditor(time)}
                        className="p-3 rounded-xl bg-gradient-to-br from-emerald-500 to-teal-600 text-white text-center hover:brightness-110"
                        title="Click to edit time / kg"
                      >
                        <div className="text-xs opacity-90">{formatScheduleClock(time)}</div>
                        <div className="text-xl font-bold">{kg} kg</div>
                      </button>
                    ))}
                  </div>
                  {mlRec.season?.name && (
                    <p className="text-xs text-slate-500">
                      Season: {mlRec.season.name} · model: {mlRec.model_name} · {mlRec.note}
                    </p>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === 'settings' && (
          <div className="grid grid-cols-1 gap-6">
            {/* Basic Settings */}
            <div className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-white via-indigo-50 to-purple-50 p-6 shadow-lg border border-indigo-100">
              <div className="absolute top-0 left-0 w-32 h-32 bg-gradient-to-br from-indigo-200/20 to-transparent rounded-full -ml-16 -mt-16"></div>
              <h3 className="text-xl font-bold text-slate-800 mb-5 flex items-center relative z-10">
                <span className="mr-2 text-2xl">⚙️</span>
                {t('basicSettings')}
              </h3>
              <div className="space-y-4 relative z-10">
                <div>
                  <label className="block text-sm font-bold text-slate-700 mb-2">🍤 {t('portionPerFeed')}</label>
                  <input
                    type="number"
                    step="0.001"
                    className="w-full border-2 border-indigo-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100 transition-all"
                    value={portionDraft}
                    disabled={!privileges.update}
                    onChange={(e) => setPortionDraft(e.target.value)}
                    onBlur={savePortionDraft}
                    min={0.001}
                  />
                  <p className="text-xs text-slate-500 mt-1">
                    Used for manual / interval feeding — the ML daily schedule sets its own kg per slot.
                  </p>
                </div>
                <div>
                  <label className="block text-sm font-bold text-slate-700 mb-2">Feeder rate (grams per minute)</label>
                  <input type="number" step="0.01" min="0.01" value={rateDraft}
                    onChange={(e) => setRateDraft(e.target.value)} onBlur={saveRateDraft}
                    disabled={!privileges.update}
                    className="w-full border-2 border-indigo-200 rounded-xl px-4 py-3 text-base font-semibold focus:border-indigo-500" />
                  <p className="text-xs text-slate-500 mt-1">Measured from two 10-second tests: (422 − 226.8) g and (434.1 − 226.8) g, averaging 1,207.5 g/min. Change it when you recalibrate; saves when you leave this field.</p>
                </div>
                <div>
                  <div className="text-sm font-bold text-slate-700 mb-2">Daily times</div>
                  <p className="text-xs text-slate-500 mb-2">Change a clock time here. For example, set 06:00 to 07:00.</p>
                  <div className="space-y-2">
                    {((state.dailySchedule && state.dailySchedule.length)
                      ? state.dailySchedule
                      : Object.keys(todayPlan?.slots_kg || {})
                    ).slice().sort().map((timeStr) => (
                      <label key={timeStr} className="flex items-center gap-3 p-3 bg-white rounded-xl border border-slate-200">
                        <span className="text-sm font-semibold text-slate-600 w-20">{formatScheduleClock(timeStr)}</span>
                        <input
                          type="time"
                          defaultValue={timeStr}
                          disabled={!privileges.update} onBlur={async (e) => {
                            const next = e.target.value;
                            if (!next || next === timeStr) return;
                            try {
                              await applyDailyTimeChange(timeStr, next);
                            } catch (error) {
                              console.error('Failed to update daily time:', error);
                              e.target.value = timeStr;
                            }
                          }}
                          className="flex-1 rounded-lg border-2 border-indigo-200 px-3 py-2 font-semibold"
                        />
                      </label>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}

        {activeTab === 'history' && (
          <div className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-white via-slate-50 to-gray-50 p-6 shadow-lg border border-slate-200">
            <div className="absolute top-0 right-0 w-64 h-64 bg-gradient-to-bl from-blue-200/10 to-transparent rounded-full -mr-32 -mt-32"></div>
            <div className="flex flex-wrap items-center justify-between gap-3 mb-6 relative z-10">
              <h3 className="text-2xl font-bold text-slate-800 flex items-center">
                <span className="mr-3 text-3xl">📊</span>
                {t('feedingHistory')}
              </h3>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={exportHistoryExcel}
                  className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold shadow"
                >
                  Export Excel
                </button>
                <button
                  type="button"
                  onClick={exportHistoryPdf}
                  className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-900 text-white text-sm font-semibold shadow"
                >
                  Print / PDF
                </button>
              </div>
            </div>
            {!autoFeedingOn && privileges.create && (
              <form onSubmit={addManualRecord} className="relative z-10 mb-6 rounded-xl border border-blue-200 bg-blue-50 p-4">
                <h4 className="text-lg font-bold text-slate-800">Add manual feeding record</h4>
                <p className="mt-1 text-sm text-slate-600">Record feed you gave manually. This does not start the feeder or change its saved feed level.</p>
                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  <label className="text-sm font-semibold text-slate-700">
                    Amount (kg)
                    <input type="number" min="0.001" max="200" step="0.001" required value={manualAmountKg}
                      onChange={(event) => setManualAmountKg(event.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2" />
                  </label>
                  <label className="text-sm font-semibold text-slate-700">
                    Date and time fed
                    <input type="datetime-local" required value={manualRecordedAt}
                      onChange={(event) => setManualRecordedAt(event.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2" />
                  </label>
                  <label className="text-sm font-semibold text-slate-700 md:col-span-2">
                    Notes (optional)
                    <input type="text" maxLength={500} value={manualNotes}
                      onChange={(event) => setManualNotes(event.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2" />
                  </label>
                </div>
                <button type="submit" disabled={manualRecordSaving}
                  className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60">
                  {manualRecordSaving ? 'Saving...' : 'Add record'}
                </button>
              </form>
            )}
            <div className="relative z-10 mb-3 flex flex-wrap items-center justify-between gap-3">
              <div>
                <h4 className="text-lg font-bold text-slate-800">Feeder and manual entries</h4>
                <p className="text-xs text-slate-500">Includes dated feed records from the selected batch workbook. Imported amounts are recorded history, not feeder commands.</p>
              </div>
              <label className="text-sm font-medium text-slate-300">
                Batch
                <select value={historySeasonId} onChange={event => setHistorySeasonId(event.target.value)}
                  className="ml-2 rounded-lg border border-cyan-800 bg-slate-900 px-3 py-2 text-slate-100">
                  {historySeasons.map(season => <option key={season.id} value={season.id}>{season.name}</option>)}
                </select>
              </label>
            </div>
            {historicalError && <p className="relative z-10 mb-3 text-sm text-rose-300">{historicalError}</p>}
            <div className="space-y-3 max-h-[600px] overflow-y-auto relative z-10 custom-scrollbar pr-2">
              {historyItems.length === 0 ? (
                <div className="text-center py-16">
                  <div className="text-slate-500 font-medium text-lg">{historicalLoading ? 'Loading feeding records...' : t('noFeedingHistory')}</div>
                  {!historicalLoading && <div className="text-slate-400 text-sm mt-2">Select another batch or add a manual feeding record.</div>}
                </div>
              ) : (
                historyItems.map(item => {
                  if (item.kind === 'workbook') return (
                  <div key={item.key} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-cyan-900/60 bg-slate-950 p-4 text-slate-100">
                    <div className="flex items-center gap-4">
                      <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-cyan-900 text-cyan-200 font-bold">DOC</div>
                      <div>
                        <div className="text-lg font-bold">{item.row.total_feed_kg ?? '—'} kg recorded</div>
                        <div className="text-sm text-cyan-100/70">{historySeasons.find(season => String(season.id) === historySeasonId)?.name || 'Batch'} · DOC {item.row.doc ?? '—'} · Imported workbook</div>
                        <div className="text-xs text-slate-400 mt-1">
                          {HISTORICAL_FEED_SLOTS.filter(([field]) => item.row[field] != null).map(([field, label]) => `${label}: ${item.row[field]} kg`).join(' · ') || 'No individual feeding times recorded'}
                        </div>
                      </div>
                    </div>
                    <div className="text-sm font-bold text-cyan-100">{item.row.date}</div>
                  </div>
                  );
                  const feed = item.feed;
                  return (
                  <div key={item.key} className="group relative overflow-hidden flex items-center justify-between gap-3 p-4 bg-white rounded-xl shadow-sm hover:shadow-md border border-slate-200 hover:border-blue-300 transition-all">
                    <div className="absolute inset-0 bg-gradient-to-r from-blue-500/0 to-cyan-500/0 group-hover:from-blue-500/5 group-hover:to-cyan-500/5 transition-all"></div>
                    <div className="flex items-center relative z-10">
                      <div className={`w-12 h-12 rounded-xl mr-4 flex items-center justify-center shadow-md ${feed.feed_type === 'manual' ? 'bg-gradient-to-br from-blue-500 to-blue-600' :
                        feed.feed_type === 'scheduled' ? 'bg-gradient-to-br from-green-500 to-green-600' :
                          feed.feed_type === 'weather_adjusted' ? 'bg-gradient-to-br from-yellow-500 to-amber-600' : 'bg-gradient-to-br from-purple-500 to-purple-600'
                        }`}>
                        <span className="text-white text-xl">
                          {feed.feed_type === 'manual' ? '🕹️' :
                            feed.feed_type === 'scheduled' ? '⏰' :
                              feed.feed_type === 'weather_adjusted' ? '☁️' : '🤖'}
                        </span>
                      </div>
                      <div>
                        <div className="font-bold text-lg text-slate-800">{feed.portion_grams}{t('gFed')}</div>
                        <div className="text-sm text-slate-500 font-medium">
                          {feed.is_manual_entry ? 'Manual Entry' : feed.feed_type.replace('_', ' ').replace(/\b\w/g, l => l.toUpperCase())}
                        </div>
                        {feed.notes && (
                          <div className="text-xs text-slate-400 mt-1 max-w-md truncate" title={feed.notes}>{feed.notes}</div>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-3 relative z-10">
                      <div className="text-right">
                        <div className="text-sm font-bold text-slate-700">
                          {new Date(feed.timestamp).toLocaleDateString()}
                        </div>
                        <div className="text-xs text-slate-500 font-medium">
                          {new Date(feed.timestamp).toLocaleTimeString()}
                        </div>
                      </div>
                      {privileges.delete && (
                        <button type="button" disabled={deletingRecordId === feed.id}
                          onClick={() => removeFeedingRecord(feed)}
                          className="rounded-lg bg-red-600 px-3 py-2 text-sm font-semibold text-white hover:bg-red-700 disabled:opacity-60">
                          {deletingRecordId === feed.id ? 'Deleting...' : 'Delete'}
                        </button>
                      )}
                    </div>
                  </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {slotEditor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white shadow-2xl border border-slate-200 p-6">
            <h3 className="text-xl font-bold text-slate-800 mb-1">Edit feeding time</h3>
            <p className="text-sm text-slate-500 mb-4">See how much to feed and change the clock if needed.</p>
            <div className="space-y-4">
              <div>
                <label className="block text-sm font-semibold text-slate-700 mb-1">Time</label>
                <input
                  type="time"
                  value={slotEditor.time}
                  onChange={(e) => setSlotEditor((s) => ({ ...s, time: e.target.value }))}
                  className="w-full rounded-xl border-2 border-slate-200 px-4 py-3 font-semibold"
                />
              </div>
              <div>
                <label className="block text-sm font-semibold text-slate-700 mb-1">Feed amount (kg)</label>
                <input
                  type="number"
                  step="0.001"
                  min="0.001"
                  value={slotEditor.kg}
                  onChange={(e) => setSlotEditor((s) => ({ ...s, kg: e.target.value }))}
                  className="w-full rounded-xl border-2 border-slate-200 px-4 py-3 font-semibold"
                />
                {Number(slotEditor.kg) > 0 && <p className="text-sm text-slate-600">Estimated run time: {formatFeedDuration(Number(slotEditor.kg) * 1000, state.feedRateGramsPerMinute)} at {state.feedRateGramsPerMinute} g/min.</p>}
                {Number(slotEditor.kg) * 1000 > Number(state.capacityCurrent ?? 0) && <p className="text-sm text-amber-700">The saved feed amount exceeds the currently recorded feed left ({state.capacityCurrent ?? 0} g). The feeder cannot dispense the full amount until it is refilled.</p>}
              </div>
            </div>
            <div className="mt-6 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setSlotEditor(null)}
                className="px-4 py-2 rounded-lg border border-slate-300 text-slate-700 font-semibold"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!privileges.update} onClick={saveSlotEditor}
                className="px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-semibold"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

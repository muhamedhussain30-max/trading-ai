import { useEffect, useState } from 'react';
import { fetchTrainingPreview, fetchTrainingStatus, getApiError, isRecord, startModelTraining, stopModelTraining } from '../services/api';
import type { TrainingPreview, TrainingStatus } from '../types/api';

export default function TrainingControls() {
  const [symbol, setSymbol] = useState('NIFTY');
  const [timeframe, setTimeframe] = useState('1d');
  const [status, setStatus] = useState<TrainingStatus | null>(null);
  const [error, setError] = useState('');
  const [stale, setStale] = useState<{ reason: string; rounds_done?: number } | null>(null);
  const [thresholdMode, setThresholdMode] = useState<'fixed' | 'atr'>('atr');
  const [thresholdValue, setThresholdValue] = useState(0.5);
  const [preview, setPreview] = useState<TrainingPreview | null>(null);
  const busy = ['PREPARING_DATA', 'RUNNING', 'STOPPING', 'TRAINING'].includes(status?.status ?? '');

  useEffect(() => {
    let active = true;
    const refresh = () => fetchTrainingStatus(symbol, timeframe)
      .then(data => { if (active) { setStatus(data); setError(''); } })
      .catch(reason => { if (active) setError(reason.message || 'Could not load training status.'); });
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => { active = false; window.clearInterval(timer); };
  }, [symbol, timeframe]);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => fetchTrainingPreview(symbol, timeframe, thresholdMode,
      thresholdValue, thresholdValue).then(data => { if (active) setPreview(data); })
      .catch(() => { if (active) setPreview(null); }), 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [symbol, timeframe, thresholdMode, thresholdValue]);

  const start = async (options: Record<string, unknown> = {}) => {
    setError('');
    setStale(null);
    try { await startModelTraining(symbol, timeframe, { threshold_mode: thresholdMode,
      threshold_pct: thresholdValue, atr_k: thresholdValue, ...options }); }
    catch (reason) {
      const { detail, message } = getApiError(reason);
      if (isRecord(detail) && detail.checkpoint_stale === true) {
        setStale({ reason: String(detail.reason ?? ''), rounds_done: typeof detail.rounds_done === 'number' ? detail.rounds_done : undefined });
      } else setError(typeof detail === 'string' ? detail : isRecord(detail) && typeof detail.message === 'string' ? detail.message : message || 'Could not start training.');
    }
  };
  const stop = async () => {
    setError('');
    try { await stopModelTraining(); }
    catch (reason) { const { detail, message } = getApiError(reason); setError(typeof detail === 'string' ? detail : message || 'Could not stop training.'); }
  };

  return <section className="rounded-xl border border-cyan-900/70 bg-slate-800 p-4" aria-label="Model training controls">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-48">
        <div className="text-[10px] font-bold tracking-[.18em] text-cyan-400">MODEL TRAINING</div>
        <div className="mt-1 text-sm text-slate-300">{status?.detail || 'Train from locally stored market data.'}</div>
        {status?.stage && <div className="mt-1 text-xs text-blue-300">Stage: {String(status.stage).replace(/_/g, ' ')}</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Training symbol" value={symbol} onChange={e => setSymbol(e.target.value)} disabled={busy} className="rounded-lg border border-slate-600 bg-slate-700 px-3 py-2 text-sm text-slate-100">
          {['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'].map(item => <option key={item}>{item}</option>)}
        </select>
        <select aria-label="Training timeframe" value={timeframe} onChange={e => setTimeframe(e.target.value)} disabled={busy} className="rounded-lg border border-slate-600 bg-slate-700 px-3 py-2 text-sm text-slate-100">
          {['5m', '15m', '1h', '1d'].map(item => <option key={item}>{item}</option>)}
        </select>
        <label className="text-xs text-slate-400">Label
          <select value={thresholdMode} onChange={e => setThresholdMode(e.target.value as 'fixed' | 'atr')} disabled={busy} className="ml-2 rounded-lg border border-slate-600 bg-slate-700 px-2 py-2 text-sm text-slate-100"><option value="atr">k × rolling ATR%</option><option value="fixed">Fixed %</option></select>
        </label>
        <label className="text-xs text-slate-400">{thresholdMode === 'atr' ? 'k' : '%'}
          <input type="number" min="0.01" step="0.1" value={thresholdValue} onChange={e => setThresholdValue(Number(e.target.value))} disabled={busy} className="ml-2 w-16 rounded-lg border border-slate-600 bg-slate-700 px-2 py-2 text-sm text-slate-100" />
        </label>
        <button onClick={() => start()} disabled={busy} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-500 disabled:opacity-40">Start Training</button>
        <button onClick={stop} disabled={!busy || status?.status === 'STOPPING'} className="rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white hover:bg-red-600 disabled:opacity-40">Stop</button>
      </div>
      {preview && <div className="w-full rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2 text-xs text-slate-400"><span className="font-semibold text-slate-200">Pre-training labels ({Number(preview.rows).toLocaleString()} rows): </span>{Object.entries(preview.class_balance || {}).map(([name, item]) => `${name} ${item.count} (${item.percent.toFixed(1)}%)`).join(' · ')} · NEUTRAL target 30–40%</div>}
      <div className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900/70 px-3 py-2" title="Distinct dataset and training configuration records">
        <span className="text-[10px] uppercase tracking-wide text-slate-500">Data trained · promoted</span>
        <strong className="text-lg tabular-nums text-cyan-300">{status?.trained_dataset_count ?? 0}</strong>
        <span className="text-[10px] text-slate-500">runs · {Number(status?.trained_rows_total || 0).toLocaleString()} rows</span>
      </div>
    </div>
    {!!status?.trained_records?.length && <details className="mt-2 text-xs text-slate-400">
      <summary className="w-fit cursor-pointer hover:text-slate-200">View trained data record</summary>
      <div className="mt-2 max-h-28 space-y-1 overflow-y-auto">
        {[...status.trained_records].reverse().map((record) => <div key={record.identity} className="flex flex-wrap gap-x-3">
          <span>{new Date(record.trained_at).toLocaleString()}</span><span>{Number(record.rows).toLocaleString()} rows</span><span className="font-mono text-slate-500">{String(record.data_hash).slice(0, 12)}…</span>
        </div>)}
      </div>
    </details>}
    {!!status?.training_attempts?.length && <details className="mt-2 text-xs text-slate-400">
      <summary className="w-fit cursor-pointer hover:text-slate-200">Rejected attempts ({status.training_attempts.length})</summary>
      <div className="mt-2 max-h-28 space-y-1 overflow-y-auto">{[...status.training_attempts].reverse().map((attempt, index: number) => <div key={`${attempt.identity}-${index}`}><span>{new Date(attempt.trained_at).toLocaleString()} · {attempt.test_rows ?? attempt.metrics?.test_rows ?? 0} test rows · </span>{attempt.reasons?.join('; ')}</div>)}</div>
    </details>}
    {busy && (status?.total_rounds || 0) > 0 && <div className="mt-3 h-1.5 overflow-hidden rounded bg-slate-700"><div className="h-full bg-cyan-500 transition-all" style={{ width: `${Math.min(100, ((status?.completed_rounds || 0) / (status?.total_rounds || 1)) * 100)}%` }} /></div>}
    {stale && <div className="mt-3 rounded border border-amber-700/60 bg-amber-950/30 p-3 text-xs text-amber-200">Saved checkpoint needs a choice: {stale.reason}<div className="mt-2 flex gap-2"><button onClick={() => start({ resume_anyway: true })} className="rounded bg-amber-700 px-3 py-1.5 font-semibold">Resume anyway (round {stale.rounds_done ?? '?'})</button><button onClick={() => start({ start_fresh: true })} className="rounded bg-slate-700 px-3 py-1.5 font-semibold">Start fresh</button></div></div>}
    {error && <div className="mt-2 text-xs text-amber-300">{error}</div>}
  </section>;
}

import { useEffect, useState } from 'react';
import { fetchChainRecorderStatus, fetchGeminiKeyStatus, fetchTrainingPreview, fetchTrainingStatus, getApiError, isRecord, resetModelTraining, saveGeminiApiKey, startChainRecorder, startModelTraining, stopChainRecorder, stopModelTraining } from '../services/api';
import OptionsModelPanel from '../components/OptionsModelPanel';
import type { TrainingPreview, TrainingStatus } from '../types/api';
import type { ChainRecorderStatus } from '../services/api';

interface Setting { label: string; key: string; type: 'number' | 'boolean' | 'select'; options?: string[] }

const SETTINGS: Setting[] = [
  { label: 'Min Signal Confidence (%)', key: 'min_confidence', type: 'number' },
  { label: 'Min Opportunity Score', key: 'min_score', type: 'number' },
  { label: 'Min Risk/Reward Ratio', key: 'min_rr', type: 'number' },
  { label: 'Max Opportunities Shown', key: 'max_opps', type: 'select', options: ['3', '5', '10'] },
  { label: 'Default Timeframe', key: 'default_tf', type: 'select', options: ['5m', '15m', '1h', '1d'] },
  { label: 'AI Analysis on Load', key: 'auto_ai', type: 'boolean' },
];

const DEFAULTS: Record<string, string | number | boolean> = {
  min_confidence: 70,
  min_score: 75,
  min_rr: 1.5,
  max_opps: '5',
  default_tf: '1d',
  auto_ai: false,
};

export default function Settings() {
  const [values, setValues] = useState(DEFAULTS);
  const [saved, setSaved] = useState(false);
  const [trainSymbol, setTrainSymbol] = useState('NIFTY');
  const [trainTimeframe, setTrainTimeframe] = useState('1d');
  const [training, setTraining] = useState<TrainingStatus | null>(null);
  const [trainingError, setTrainingError] = useState('');
  const [staleCheckpoint, setStaleCheckpoint] = useState<{ message: string; reason?: string; rounds_done?: number } | null>(null);
  const [thresholdMode, setThresholdMode] = useState<'fixed' | 'atr'>('atr');
  const [thresholdValue, setThresholdValue] = useState(0.5);
  const [labelPreview, setLabelPreview] = useState<TrainingPreview | null>(null);
  const [labelPreviewError, setLabelPreviewError] = useState('');
  const [recorder, setRecorder] = useState<ChainRecorderStatus | null>(null);
  const [recorderInterval, setRecorderInterval] = useState(5);
  const [recorderBusy, setRecorderBusy] = useState(false);
  const [recorderError, setRecorderError] = useState('');
  const [geminiConfigured, setGeminiConfigured] = useState<boolean | null>(null);
  const [geminiKey, setGeminiKey] = useState('');
  const [geminiBusy, setGeminiBusy] = useState(false);
  const [geminiMessage, setGeminiMessage] = useState('');

  useEffect(() => {
    fetchGeminiKeyStatus().then(status => setGeminiConfigured(status.configured))
      .catch(() => setGeminiMessage('Could not check Gemini key status.'));
  }, []);

  useEffect(() => {
    let live = true;
    const refresh = () => fetchTrainingStatus(trainSymbol, trainTimeframe)
      .then(data => { if (live) { setTraining(data); setTrainingError(''); } })
      .catch(error => { if (live) setTrainingError(error.message || 'Could not load training status.'); });
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => { live = false; window.clearInterval(timer); };
  }, [trainSymbol, trainTimeframe]);

  useEffect(() => {
    let live = true;
    const timer = window.setTimeout(() => fetchTrainingPreview(trainSymbol, trainTimeframe, thresholdMode,
      thresholdValue, thresholdValue).then(data => {
        if (live) { setLabelPreview(data); setLabelPreviewError(''); }
      }).catch(error => {
        if (live) { setLabelPreview(null); setLabelPreviewError(error.message || 'Could not preview labels.'); }
      }), 250);
    return () => { live = false; window.clearTimeout(timer); };
  }, [trainSymbol, trainTimeframe, thresholdMode, thresholdValue]);

  useEffect(() => {
    let live = true;
    const refresh = () => fetchChainRecorderStatus().then(status => {
      if (live) {
        setRecorder(status);
        setRecorderError('');
        setRecorderInterval(current => current === 5 && status.interval_minutes ? status.interval_minutes : current);
      }
    }).catch(error => {
      if (live) setRecorderError(error.message || 'Could not load recorder status.');
    });
    refresh();
    const timer = window.setInterval(refresh, 5000);
    return () => { live = false; window.clearInterval(timer); };
  }, []);

  const toggleRecorder = async () => {
    setRecorderBusy(true);
    setRecorderError('');
    try {
      const status = recorder?.running
        ? await stopChainRecorder()
        : await startChainRecorder(recorderInterval);
      setRecorder(status);
    } catch (error: unknown) {
      const { detail, message } = getApiError(error);
      setRecorderError(typeof detail === 'string' ? detail : message || 'Could not update recorder.');
    } finally {
      setRecorderBusy(false);
    }
  };

  const isTraining = ['PREPARING_DATA', 'RUNNING', 'STOPPING'].includes(training?.status ?? '');
  const startTraining = async (options: Record<string, unknown> = {}) => {
    setTrainingError('');
    setStaleCheckpoint(null);
    try { await startModelTraining(trainSymbol, trainTimeframe, { threshold_mode: thresholdMode, threshold_pct: thresholdValue, atr_k: thresholdValue, ...options }); }
    catch (error: unknown) {
      const { detail, message } = getApiError(error);
      if (isRecord(detail) && detail.checkpoint_stale === true) setStaleCheckpoint({ message: String(detail.message ?? ''), reason: typeof detail.reason === 'string' ? detail.reason : undefined, rounds_done: typeof detail.rounds_done === 'number' ? detail.rounds_done : undefined });
      else setTrainingError(typeof detail === 'string' ? detail : isRecord(detail) && typeof detail.message === 'string' ? detail.message : message || 'Could not start training.');
    }
  };
  const stopTraining = async () => {
    setTrainingError('');
    try { await stopModelTraining(); }
    catch (error: unknown) { const { detail, message } = getApiError(error); setTrainingError(typeof detail === 'string' ? detail : message || 'Could not stop training.'); }
  };
  const resetTraining = async () => {
    if (!window.confirm(`Delete the saved training checkpoint for ${trainSymbol} ${trainTimeframe}?`)) return;
    setTrainingError('');
    try { await resetModelTraining(trainSymbol, trainTimeframe); setStaleCheckpoint(null); }
    catch (error: unknown) { const { detail, message } = getApiError(error); setTrainingError(typeof detail === 'string' ? detail : message || 'Could not reset training checkpoint.'); }
  };
  const saveGeminiKey = async () => {
    setGeminiBusy(true);
    setGeminiMessage('');
    try {
      await saveGeminiApiKey(geminiKey.trim());
      setGeminiKey('');
      setGeminiConfigured(true);
      setGeminiMessage('Gemini API key saved. Gemini will be used for AI explanations.');
    } catch (error: unknown) {
      const { detail, message } = getApiError(error);
      setGeminiMessage(typeof detail === 'string' ? detail : message || 'Could not save Gemini API key.');
    } finally {
      setGeminiBusy(false);
    }
  };

  const lossHistory = training?.loss_history || [];
  const chartPath = (key: 'train' | 'valid') => {
    const rows = lossHistory.filter((row) => typeof row[key] === 'number');
    if (!rows.length) return '';
    const values = rows.map(row => row[key] as number);
    const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
    return values.map((value: number, i: number) => `${i ? 'L' : 'M'} ${i * 300 / Math.max(1, values.length - 1)} ${38 - ((value - min) / span) * 32}`).join(' ');
  };

  const handleSave = () => {
    localStorage.setItem('trader_settings', JSON.stringify(values));
    setSaved(true);
    setTimeout(() => setSaved(false), 2000);
  };

  return (
    <div className="space-y-6 max-w-2xl">
      <h1 className="text-xl font-bold text-slate-100">Settings</h1>

      <div className="bg-slate-800 border border-slate-700 rounded-xl p-5 space-y-5">
        <h3 className="text-sm font-semibold text-slate-300">Signal Filters</h3>
        {SETTINGS.map(s => (
          <div key={s.key} className="flex items-center justify-between">
            <label className="text-sm text-slate-400" htmlFor={s.key}>{s.label}</label>
            {s.type === 'number' && (
              <input
                id={s.key}
                type="number"
                value={String(values[s.key])}
                onChange={e => setValues(v => ({ ...v, [s.key]: Number(e.target.value) }))}
                className="w-28 bg-slate-700 border border-slate-600 rounded-lg px-3 py-1.5 text-sm text-slate-100 text-right focus:outline-none focus:border-blue-500"
              />
            )}
            {s.type === 'select' && s.options && (
              <select
                id={s.key}
                value={String(values[s.key])}
                onChange={e => setValues(v => ({ ...v, [s.key]: e.target.value }))}
                className="bg-slate-700 border border-slate-600 rounded-lg px-3 py-1.5 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
              >
                {s.options.map(o => <option key={o} value={o}>{o}</option>)}
              </select>
            )}
            {s.type === 'boolean' && (
              <button
                id={s.key}
                onClick={() => setValues(v => ({ ...v, [s.key]: !v[s.key] }))}
                role="switch"
                aria-checked={Boolean(values[s.key])}
                className={`w-12 h-6 rounded-full transition-colors ${values[s.key] ? 'bg-blue-600' : 'bg-slate-600'}`}
              >
                <span className={`block w-5 h-5 bg-white rounded-full transition-transform mx-0.5 ${values[s.key] ? 'translate-x-6' : ''}`} />
              </button>
            )}
          </div>
        ))}
      </div>

      <section className="bg-slate-800 border border-slate-700 rounded-xl p-5 space-y-3" aria-labelledby="gemini-key-heading">
        <div>
          <h3 id="gemini-key-heading" className="text-sm font-semibold text-slate-200">Gemini AI</h3>
          <p className="mt-1 text-xs text-slate-500">Paste a Google AI Studio API key. It is saved on the backend and never sent back to the browser. When AI analysis runs, its structured market snapshot is sent to Google Gemini. Gemini is preferred; Groq remains the fallback.</p>
        </div>
        <label htmlFor="gemini-api-key" className="block text-xs text-slate-400">Gemini API key</label>
        <div className="flex flex-wrap gap-2">
          <input id="gemini-api-key" type="password" autoComplete="new-password" autoCapitalize="none" spellCheck={false}
            value={geminiKey} onChange={event => setGeminiKey(event.target.value)}
            placeholder={geminiConfigured ? 'Key saved — paste to replace' : 'Paste Gemini API key'}
            className="min-w-0 flex-1 rounded-lg border border-slate-600 bg-slate-700 px-3 py-2 text-sm text-slate-100" />
          <button onClick={() => void saveGeminiKey()} disabled={geminiBusy || !geminiKey.trim()}
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40">
            {geminiBusy ? 'Saving…' : 'Save key'}
          </button>
        </div>
        <p className={`text-xs ${geminiMessage.includes('saved') ? 'text-emerald-300' : 'text-red-300'}`} role="status" aria-live="polite">
          {geminiMessage || (geminiConfigured === null ? 'Checking Gemini key…' : geminiConfigured ? 'Gemini key configured.' : 'No Gemini key configured.')}
        </p>
      </section>

      <section className="bg-slate-800 border border-slate-700 rounded-xl p-5 space-y-4" aria-labelledby="chain-recorder-heading">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 id="chain-recorder-heading" className="text-sm font-semibold text-slate-200">NIFTY Option Chain Recorder</h3>
            <p className="mt-1 text-xs text-slate-500">Captures the nearest weekly and monthly chains during NSE hours. Data is saved locally by date.</p>
          </div>
          <span className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${recorder?.running ? 'bg-emerald-500/15 text-emerald-300' : recorder?.status === 'STARTING' || recorder?.status === 'STOPPING' ? 'bg-amber-500/15 text-amber-300' : 'bg-slate-700 text-slate-300'}`} role="status">
            {recorder?.status || 'LOADING'}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg bg-slate-900/60 p-3"><div className="text-[11px] text-slate-500">Last snapshot</div><div className="mt-1 text-xs font-medium text-slate-200">{recorder?.last_snapshot_at ? new Date(recorder.last_snapshot_at).toLocaleString() : '—'}</div></div>
          <div className="rounded-lg bg-slate-900/60 p-3"><div className="text-[11px] text-slate-500">Snapshots today</div><div className="mt-1 text-sm font-semibold text-slate-100">{recorder?.snapshots_today ?? '—'}</div></div>
          <div className="rounded-lg bg-slate-900/60 p-3"><div className="text-[11px] text-slate-500">Days recorded</div><div className="mt-1 text-sm font-semibold text-slate-100">{recorder?.total_days_recorded ?? '—'}</div></div>
          <div className="rounded-lg bg-slate-900/60 p-3"><div className="text-[11px] text-slate-500">Average spread</div><div className="mt-1 text-sm font-semibold text-slate-100">{recorder?.average_spread_pct == null ? '—' : `${recorder.average_spread_pct.toFixed(2)}%`}</div></div>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs text-slate-400" htmlFor="recorder-interval">Snapshot interval
            <div className="mt-1 flex items-center gap-2"><input id="recorder-interval" type="number" min={1} max={60} step={1} value={recorderInterval} onChange={event => setRecorderInterval(Math.max(1, Math.min(60, Number(event.target.value) || 1)))} disabled={recorderBusy || recorder?.running} className="w-20 rounded-lg border border-slate-600 bg-slate-700 px-3 py-2 text-sm text-slate-100" /><span>minutes</span></div>
          </label>
          <button onClick={toggleRecorder} disabled={recorderBusy || (!recorder?.running && recorder?.status === 'STARTING') || (recorder?.status === 'STOPPING')} className={`rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-40 ${recorder?.running ? 'bg-red-700 hover:bg-red-600' : 'bg-blue-600 hover:bg-blue-500'}`}>
            {recorderBusy ? 'Please wait…' : recorder?.running ? 'Stop recorder' : 'Start recorder'}
          </button>
          <span className="text-xs text-slate-500">{recorder?.rows_per_snapshot ? `${Math.round(recorder.rows_per_snapshot)} rows per snapshot` : 'No snapshots yet'}{recorder?.missed_intervals_today ? ` · ${recorder.missed_intervals_today} missed intervals today` : ''}</span>
        </div>
        {recorderError && <div className="text-xs text-red-300" role="alert">{recorderError}</div>}
      </section>

      <section className="bg-slate-800 border border-slate-700 rounded-xl p-5 space-y-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 className="text-sm font-semibold text-slate-200">Model Training</h3>
            <p className="mt-1 text-xs text-slate-500">Train XGBoost from locally saved historical candles. A candidate replaces the current model only when it passes validation.</p>
          </div>
          <span className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${isTraining ? 'bg-blue-500/15 text-blue-300' : training?.status === 'DONE' ? 'bg-emerald-500/15 text-emerald-300' : training?.status === 'FAILED' ? 'bg-red-500/15 text-red-300' : 'bg-slate-700 text-slate-300'}`}>
            {training?.status || 'IDLE'}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="text-xs text-slate-400">Symbol
            <select value={trainSymbol} onChange={e => setTrainSymbol(e.target.value)} disabled={isTraining} className="ml-2 bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100">
              {['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'].map(symbol => <option key={symbol}>{symbol}</option>)}
            </select>
          </label>
          <label className="text-xs text-slate-400">Timeframe
            <select value={trainTimeframe} onChange={e => setTrainTimeframe(e.target.value)} disabled={isTraining} className="ml-2 bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100">
              {['5m', '15m', '1h', '1d'].map(tf => <option key={tf}>{tf}</option>)}
            </select>
          </label>
          <label className="text-xs text-slate-400">Label threshold
            <select value={thresholdMode} onChange={e => setThresholdMode(e.target.value as 'fixed' | 'atr')} disabled={isTraining} className="ml-2 bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100">
              <option value="fixed">Fixed %</option><option value="atr">k × rolling ATR%</option>
            </select>
          </label>
          <label className="text-xs text-slate-400">{thresholdMode === 'fixed' ? 'Percent' : 'k'}
            <input type="number" min="0.01" step="0.1" value={thresholdValue} onChange={e => setThresholdValue(Number(e.target.value))} disabled={isTraining} className="ml-2 w-20 bg-slate-700 border border-slate-600 rounded-lg px-2 py-2 text-sm text-slate-100" />
          </label>
          <div className="w-full rounded-lg border border-slate-700 bg-slate-900/70 px-3 py-2 text-xs text-slate-300">
            <span className="font-semibold text-slate-200">Label preview before training</span>
            {labelPreview ? <span className="ml-2">{labelPreview.rows?.toLocaleString()} eligible rows · {Object.entries(labelPreview.class_balance || {}).map(([name, item]) => `${name} ${item.count} (${item.percent.toFixed(1)}%)`).join(' · ')} · NEUTRAL target: 30–40%</span>
              : <span className="ml-2 text-slate-500">{labelPreviewError || 'Loading saved candles…'}</span>}
          </div>
          <button onClick={() => startTraining()} disabled={isTraining} className="px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 rounded-lg text-sm font-semibold text-white">Start Training</button>
          <button onClick={stopTraining} disabled={!isTraining || training?.status === 'STOPPING'} className="px-4 py-2 bg-red-700 hover:bg-red-600 disabled:opacity-40 rounded-lg text-sm font-semibold text-white">Stop</button>
          <button onClick={resetTraining} disabled={isTraining} className="px-4 py-2 bg-slate-700 hover:bg-slate-600 disabled:opacity-40 rounded-lg text-sm font-semibold text-slate-200">Reset checkpoint</button>
        </div>
        <div className="rounded-lg bg-slate-900/60 p-3 text-sm text-slate-300">
          <div>{training?.detail || training?.message || 'Ready. Start uses the saved dataset for the selected symbol and timeframe.'}</div>
          {training?.stage && <div className="mt-2 text-xs font-semibold text-blue-300">Stage: {training.stage.replace(/_/g, ' ')}</div>}
          {training?.stage_complete && <div className="mt-1 text-xs text-emerald-300">Stage {training.stage_complete.replace(/_/g, ' ')} complete ✓</div>}
          {training?.next_step && <div className="mt-1 text-xs text-slate-400">Next: {training.next_step}</div>}
          {training?.data_fetched && <div className="mt-3 grid gap-1 text-xs text-slate-400 sm:grid-cols-2"><div>Data: {training.data_fetched.symbol} · {trainTimeframe} · {training.data_fetched.candle_count?.toLocaleString()} candles</div><div>Range: {training.data_fetched.first_timestamp} → {training.data_fetched.last_timestamp}</div><div>Rows dropped (warmup/NaN): {training.data_fetched.rows_dropped}</div><div>Class balance: {Object.entries(training.data_fetched.class_balance || {}).map(([name, item]) => `${name} ${item.count} (${item.percent.toFixed(1)}%)`).join(' · ')}</div></div>}
          {training?.split_sizes && <div className="mt-3 grid gap-1 text-xs text-slate-400 sm:grid-cols-2">{(['train', 'val', 'test'] as const).map(name => <div key={name}>{name.toUpperCase()}: {training.split_sizes?.[`${name}_rows`]} rows · {training.split_sizes?.[`${name}_dates`]?.first} → {training.split_sizes?.[`${name}_dates`]?.last}</div>)}<div>Embargo: {training.split_sizes?.embargo_rows} rows · untouched holdout: {training.split_sizes?.untouched_holdout_rows}</div></div>}
          {isTraining && (training?.total_rounds ?? 0) > 0 && <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-700"><div className="h-full bg-blue-500 transition-all" style={{ width: `${Math.min(100, ((training?.completed_rounds || 0) / (training?.total_rounds || 1)) * 100)}%` }} /></div>}
          {training?.stage === 'TRAINING' && <div className="mt-2 flex flex-wrap gap-x-4 text-xs text-slate-400"><span>Round {training.completed_rounds} / {training.total_rounds}</span><span>Train mlogloss: {training.train_mlogloss?.toFixed(4) ?? '—'}</span><span>Valid mlogloss: {training.valid_mlogloss?.toFixed(4) ?? '—'}</span><span>Elapsed: {training.elapsed_seconds ? `${Math.round(training.elapsed_seconds)}s` : '—'}</span><span>ETA: {training.eta_seconds ? `${Math.round(training.eta_seconds)}s` : '—'}</span><span>Checkpoint: {training.last_checkpoint_at || '—'}</span></div>}
          {training?.stage === 'TRAINING' && lossHistory.length > 1 && <div className="mt-2"><svg viewBox="0 0 300 42" className="h-24 w-full rounded bg-slate-950/60" preserveAspectRatio="none"><path d={chartPath('train')} fill="none" stroke="#60a5fa" strokeWidth="1.5"/><path d={chartPath('valid')} fill="none" stroke="#34d399" strokeWidth="1.5"/></svg><div className="flex gap-4 text-[10px] text-slate-500"><span className="text-blue-300">Train</span><span className="text-emerald-300">Validation</span></div></div>}
          {(training?.walk_forward || []).length > 0 && <div className="mt-4 overflow-x-auto"><div className="mb-1 text-xs font-semibold text-slate-300">Walk-forward folds</div><table className="w-full text-left text-[11px] text-slate-400"><thead><tr><th className="p-1">Fold</th><th>F1 / baseline</th><th>Log loss / baseline</th><th>Accuracy / baseline</th></tr></thead><tbody>{(training?.walk_forward || []).map((fold) => <tr key={fold.fold} className="border-t border-slate-800"><td className="p-1">{fold.fold}</td><td>{fold.weighted_f1.toFixed(3)} / {fold.baseline_weighted_f1.toFixed(3)}</td><td>{fold.log_loss.toFixed(3)} / {fold.baseline_log_loss.toFixed(3)}</td><td>{fold.accuracy.toFixed(3)} / {fold.baseline_accuracy.toFixed(3)}</td></tr>)}</tbody></table></div>}
          {training?.metrics?.untouched_holdout && <div className="mt-2 text-xs text-slate-400">Untouched holdout: {training.metrics.untouched_holdout.rows} rows · F1 {training.metrics.untouched_holdout.weighted_f1.toFixed(3)} · log loss {training.metrics.untouched_holdout.log_loss.toFixed(3)}</div>}
          {staleCheckpoint && <div className="mt-3 rounded border border-amber-700/60 bg-amber-950/30 p-3 text-xs text-amber-200"><b>Checkpoint is stale.</b> {staleCheckpoint.reason} Choose whether to continue the saved booster against the current data or discard it.<div className="mt-2 flex gap-2"><button onClick={() => startTraining({ resume_anyway: true })} className="rounded bg-amber-700 px-3 py-1.5 font-semibold">Resume anyway (round {staleCheckpoint.rounds_done ?? '?'})</button><button onClick={() => startTraining({ start_fresh: true })} className="rounded bg-slate-700 px-3 py-1.5 font-semibold">Start fresh</button></div></div>}
          {training?.metrics && <div className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
            <div>Test accuracy <b className="text-slate-100">{(training.metrics.accuracy * 100).toFixed(1)}%</b></div>
            <div>F1 <b className="text-slate-100">{training.metrics.f1.toFixed(3)}</b></div>
            <div>Baseline F1 <b className="text-slate-100">{training.metrics.baseline_f1.toFixed(3)}</b></div>
            <div>Log loss / train-prior baseline <b className="text-slate-100">{training.metrics.log_loss.toFixed(3)} / {training.metrics.prior_baseline_log_loss?.toFixed(3)}</b></div>
            <div>Uniform baseline ln(3) <b className="text-slate-100">{training.metrics.uniform_log_loss?.toFixed(4)}</b></div>
            <div>Best iteration <b className="text-slate-100">{training.metrics.best_iteration ?? '—'}</b></div>
            <div>Accepted <b className={training.metrics.accepted ? 'text-emerald-300' : 'text-amber-300'}>{training.metrics.accepted ? 'Yes' : 'No'}</b></div>
          </div>}
          {(training?.metrics?.gate_reasons?.length ?? 0) > 0 && <div className="mt-2 space-y-1 text-xs text-amber-300">{training?.metrics?.gate_reasons?.map((reason: string) => <div key={reason}>• {reason}</div>)}</div>}
          {(training?.error || trainingError) && <div className="mt-2 text-xs text-red-300">{trainingError || training?.error}</div>}
          {training?.status === 'STOPPED' && <div className="mt-2 text-xs text-amber-300">Stopped at round {training.completed_rounds ?? training.checkpoint?.rounds_done ?? 0} - Start will resume from round {training.completed_rounds ?? training.checkpoint?.rounds_done ?? 0}.</div>}
        </div>
      </section>

      <OptionsModelPanel />

      <div className="bg-slate-800 border border-slate-700 rounded-xl p-5 space-y-3">
        <h3 className="text-sm font-semibold text-slate-300">About</h3>
        <div className="text-xs text-slate-500 space-y-2">
          <p>AI Trading Analyzer v1.0.0 — Indian Markets</p>
          <p className="text-amber-400 font-medium">⚠️ ANALYSIS ONLY — NO AUTOMATED TRADING</p>
          <p>This platform provides market analysis signals for educational and informational purposes only.
            It does not place, modify, or cancel any trades. All signals are analytical only.
            No signal guarantees profit. The final decision is always made manually by the user.</p>
        </div>
      </div>

      <button
        onClick={handleSave}
        className="px-6 py-2.5 bg-blue-600 hover:bg-blue-500 rounded-xl text-sm font-semibold text-white transition-colors"
      >
        {saved ? '✓ Saved!' : 'Save Settings'}
      </button>
    </div>
  );
}

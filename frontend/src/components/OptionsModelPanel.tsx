import { useEffect, useMemo, useState } from 'react';
import { fetchOptionsModelStatus, resetOptionsModelTraining, startOptionsModelTraining, stopOptionsModelTraining } from '../services/api';
import { getApiError } from '../services/api';
import type { OptionsTrainingStatus } from '../types/api';

const UNDERLYINGS = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'];
const STEPS = ['FETCHING_OPTIONS', 'VALIDATING', 'BUILDING_CONTRACT_FEATURES', 'BUILDING_TARGETS', 'SPLITTING', 'TRAINING', 'EVALUATING', 'PROMOTION', 'BACKTEST', 'DONE'];
const pretty = (value: string) => value.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, letter => letter.toUpperCase());

export default function OptionsModelPanel() {
  const [timeframe, setTimeframe] = useState('1d');
  const [underlyings, setUnderlyings] = useState(UNDERLYINGS);
  const [status, setStatus] = useState<OptionsTrainingStatus | null>(null);
  const [error, setError] = useState('');
  const busy = ['FETCHING_OPTIONS', 'VALIDATING', 'BUILDING_CONTRACT_FEATURES', 'BUILDING_TARGETS', 'SPLITTING', 'TRAINING', 'EVALUATING', 'PROMOTION', 'BACKTEST', 'STOPPING'].includes(status?.status ?? '');
  useEffect(() => {
    let active = true;
    const refresh = () => fetchOptionsModelStatus(timeframe).then(value => { if (active) setStatus(value); }).catch(reason => { if (active) setError(reason.message || 'Could not load options model status.'); });
    refresh();
    const timer = window.setInterval(refresh, 1000);
    return () => { active = false; window.clearInterval(timer); };
  }, [timeframe]);

  const start = async (options: Record<string, unknown> = {}) => {
    setError('');
    try { await startOptionsModelTraining(timeframe, underlyings, options); }
    catch (reason: unknown) { const { detail, message } = getApiError(reason); setError(typeof detail === 'string' ? detail : message || 'Could not start options model training.'); }
  };
  const stop = async () => {
    setError('');
    try { await stopOptionsModelTraining(); } catch (reason: unknown) { const { detail, message } = getApiError(reason); setError(typeof detail === 'string' ? detail : message || 'Could not stop training.'); }
  };
  const reset = async () => {
    if (!window.confirm(`Delete the saved options model checkpoint for ${timeframe}?`)) return;
    try { await resetOptionsModelTraining(timeframe); } catch (reason: unknown) { const { detail, message } = getApiError(reason); setError(typeof detail === 'string' ? detail : message || 'Could not reset checkpoint.'); }
  };
  const lossPath = useMemo(() => {
    const rows = (status?.loss_history || []).filter((row): row is { train_loss: number; valid_loss: number } => typeof row.train_loss === 'number' && typeof row.valid_loss === 'number');
    if (rows.length < 2) return { train: '', valid: '' };
    const all = rows.flatMap((row) => [row.train_loss, row.valid_loss]);
    const min = Math.min(...all), span = Math.max(...all) - min || 1;
    const path = (key: 'train_loss' | 'valid_loss') => rows.map((row, index: number) => `${index ? 'L' : 'M'} ${index * 300 / (rows.length - 1)} ${38 - ((row[key] - min) / span) * 32}`).join(' ');
    return { train: path('train_loss'), valid: path('valid_loss') };
  }, [status?.loss_history]);

  return <section className="space-y-4 rounded-xl border border-violet-900/60 bg-slate-800 p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div><h3 className="text-sm font-semibold text-slate-200">Options model</h3><p className="mt-1 text-xs text-slate-500">Pooled, analysis-only options model. Data trained counts promoted runs only.</p></div>
      <div className="flex items-center gap-2"><span className="rounded-full bg-slate-700 px-2.5 py-1 text-[11px] font-semibold text-slate-300">{status?.status || 'IDLE'}</span><span className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300">DATA TRAINED <b className="ml-1 text-violet-300">{status?.trained_count ?? 0}</b></span></div>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-slate-400">Underlyings</span>
      {UNDERLYINGS.map(symbol => <label key={symbol} className="flex cursor-pointer items-center gap-1.5 rounded border border-slate-700 px-2 py-1.5 text-xs text-slate-300"><input type="checkbox" checked={underlyings.includes(symbol)} disabled={busy} onChange={e => setUnderlyings(list => e.target.checked ? [...list, symbol] : list.filter(item => item !== symbol))} />{symbol}</label>)}
      <label className="ml-auto text-xs text-slate-400">Timeframe <select value={timeframe} disabled={busy} onChange={e => setTimeframe(e.target.value)} className="ml-2 rounded-lg border border-slate-600 bg-slate-700 px-3 py-2 text-sm text-slate-100">{['5m', '15m', '1h', '1d'].map(tf => <option key={tf}>{tf}</option>)}</select></label>
      <button onClick={() => start()} disabled={busy || !underlyings.length} className="rounded-lg bg-violet-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">Start / Resume</button>
      <button onClick={stop} disabled={!busy || status?.status === 'STOPPING'} className="rounded-lg bg-red-700 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">Stop</button>
      <button onClick={reset} disabled={busy} className="rounded-lg bg-slate-700 px-3 py-2 text-xs font-semibold text-slate-200 disabled:opacity-40">Reset checkpoint</button>
    </div>
    {status?.status === 'DUPLICATE_DATA' && <div className="rounded-lg border border-amber-800 bg-amber-950/30 p-3 text-xs text-amber-200">Same data as last run, retrain anyway? <button onClick={() => start({ force_retrain: true })} className="ml-2 rounded bg-amber-700 px-3 py-1.5 font-semibold">Force retrain</button></div>}
    {status?.status === 'CHECKPOINT_STALE' && <div className="rounded-lg border border-amber-800 bg-amber-950/30 p-3 text-xs text-amber-200">Checkpoint is stale: {status.stale_reason}<div className="mt-2 flex gap-2"><button onClick={() => start({ resume_anyway: true })} className="rounded bg-amber-700 px-3 py-1.5 font-semibold">Resume anyway</button><button onClick={() => start({ start_fresh: true })} className="rounded bg-slate-700 px-3 py-1.5 font-semibold">Start fresh</button></div></div>}
    <div className="rounded-lg bg-slate-900/60 p-3 text-xs text-slate-300"><b>Currently doing:</b> {status?.detail || 'Ready. Select underlyings and start training.'}{status?.stage_complete && <span className="ml-3 text-emerald-300">Stage {pretty(status.stage_complete)} complete</span>}{status?.next_step && <div className="mt-1 text-slate-400">Next: {status.next_step}</div>}{status?.elapsed_seconds != null && <div className="mt-1 text-slate-500">Elapsed {Math.round(status.elapsed_seconds)}s{status.eta_seconds != null ? ` · ETA ${Math.round(status.eta_seconds)}s` : ''} · checkpoint {status.last_checkpoint_at || '—'}</div>}</div>
    <div className="grid grid-cols-2 gap-1 sm:grid-cols-5">{STEPS.map((step, index) => { const at = STEPS.indexOf(status?.stage ?? ''); const complete = status?.stage === 'DONE' || (at >= 0 && index < at); const active = status?.stage === step; return <div key={step} className={`rounded px-2 py-1.5 text-[10px] ${active ? 'bg-violet-900 text-violet-200' : complete ? 'bg-emerald-950/50 text-emerald-300' : 'bg-slate-900 text-slate-600'}`}>{complete ? '✓ ' : ''}{pretty(step)}</div>; })}</div>
    {status?.stage === 'TRAINING' && <><div className="h-1.5 overflow-hidden rounded bg-slate-700"><div className="h-full bg-violet-500" style={{ width: `${Math.min(100, (status?.completed_rounds || 0) / (status?.total_rounds || 300) * 100)}%` }} /></div><div className="text-xs text-slate-400">Round {status?.completed_rounds || 0}/{status?.total_rounds || 300} · train {status?.train_loss?.toFixed?.(5) ?? '—'} · valid {status?.valid_loss?.toFixed?.(5) ?? '—'}</div>{lossPath.train && <svg viewBox="0 0 300 42" className="h-20 w-full rounded bg-slate-950/60" preserveAspectRatio="none"><path d={lossPath.train} fill="none" stroke="#a78bfa" strokeWidth="1.5"/><path d={lossPath.valid} fill="none" stroke="#34d399" strokeWidth="1.5"/></svg>}</>}
    {status?.data_table && <div className="overflow-x-auto"><table className="w-full min-w-[700px] text-left text-[11px] text-slate-400"><thead><tr>{['Underlying', 'Date range', 'Days', 'Rows', 'Expiries', 'Strikes', 'CE', 'PE', 'Bad rows'].map(label => <th key={label} className="px-2 py-1">{label}</th>)}</tr></thead><tbody>{Object.entries(status.data_table).map(([symbol, info]) => <tr key={symbol} className="border-t border-slate-700"><td className="px-2 py-1.5 text-slate-200">{symbol}</td><td>{info.days?.[0] || '—'} → {info.days?.length ? info.days[info.days.length - 1] : '—'}</td><td>{info.days?.length || 0}</td><td>{info.rows?.toLocaleString()}</td><td>{info.expiries?.length || 0}</td><td>{info.strikes}</td><td>{info.CE}</td><td>{info.PE}</td><td>{info.bad_rows_skipped}</td></tr>)}</tbody></table></div>}
    {status?.split_sizes && <div className="rounded border border-slate-700 p-2 text-xs text-slate-400">Splits by timestamp: {['train', 'val', 'test', 'holdout'].map(key => `${pretty(key)} ${status?.split_sizes?.[`${key}_timestamps`]} timestamps / ${status?.split_sizes?.[`${key}_rows`]} rows`).join(' · ')}<div className="mt-1">{['train', 'val', 'test', 'holdout'].map(key => `${pretty(key)} ${status?.split_sizes?.ranges?.[key]?.first || '—'} → ${status?.split_sizes?.ranges?.[key]?.last || '—'}`).join(' · ')}</div>{status?.split_sizes?.test_warning && <div className="mt-1 text-amber-300">Warning: {status?.split_sizes?.test_warning}</div>}</div>}
    {status?.metrics && <div className="space-y-2 rounded border border-slate-700 p-3 text-xs"><div className="font-semibold text-slate-200">Gate {status.metrics.accepted ? 'passed' : 'rejected'} · RMSE {status.metrics.rmse?.toFixed(5)} / train-mean prior {status.metrics.prior_baseline_rmse?.toFixed(5)} · Spearman IC {status.metrics.spearman_ic?.toFixed(4)} / baseline {status.metrics.baseline_spearman_ic?.toFixed(4)} · best iteration {status.metrics.best_iteration ?? '—'}</div>{status.metrics.eod_data_label && <div className="text-amber-300">{status.metrics.eod_data_label} · {status.metrics.eod_slippage_pct}% · {status.metrics.eod_slippage_rows?.toLocaleString()} rows</div>}{status.metrics.reasons?.map((reason: string) => <div key={reason} className="text-amber-300">• {reason}</div>)}<div className="grid gap-2 sm:grid-cols-2"><div>Per underlying: {Object.entries(status.metrics.by_underlying || {}).map(([key, value]) => `${key} RMSE ${value.rmse.toFixed(4)} / IC ${value.spearman_ic.toFixed(3)}`).join(' · ')}</div><div>Per option side: {Object.entries(status.metrics.by_option_type || {}).map(([key, value]) => `${key} RMSE ${value.rmse.toFixed(4)} / IC ${value.spearman_ic.toFixed(3)}`).join(' · ')}</div></div><div>Untouched holdout: {status.metrics.untouched_holdout?.timestamps} timestamps, RMSE {status.metrics.untouched_holdout?.rmse?.toFixed(5)} · walk-forward folds: {status.metrics.walk_forward?.length || 0}</div><div>Cost-aware OOS backtest: {status.metrics.backtest?.trades} trades · gross {status.metrics.backtest?.gross_pnl?.toFixed(2)} · net {status.metrics.backtest?.net_pnl?.toFixed(2)} · win {((status.metrics.backtest?.win_rate || 0) * 100).toFixed(1)}% · max drawdown {status.metrics.backtest?.max_drawdown?.toFixed(2)} · Sharpe {status.metrics.backtest?.sharpe?.toFixed(2)}</div><div>By DTE: {Object.entries(status.metrics.backtest?.by_dte || {}).map(([key, value]) => `${key}: ${Number(value).toFixed(2)}`).join(' · ')} · By expiry: {Object.entries(status.metrics.backtest?.by_expiry_type || {}).map(([key, value]) => `${key}: ${Number(value).toFixed(2)}`).join(' · ')}</div><div className="text-slate-500">Analysis only; historical results do not imply future performance.</div></div>}
    {status?.metrics?.baselines && <div className="rounded border border-slate-700 p-3 text-xs text-slate-300">
      <div>Walk-forward pooled OOS: {status.metrics.oos_timestamps} timestamps · effective independent timestamps: {status.metrics.effective_sample_size?.toFixed(1)}</div>
      <div className="mt-1">RMSE: XGBoost {status.metrics.rmse?.toFixed(5)} · train mean {status.metrics.baselines.train_mean?.rmse?.toFixed(5)} · zero change {status.metrics.baselines.zero_change?.rmse?.toFixed(5)} · Ridge {status.metrics.baselines.ridge?.rmse?.toFixed(5)}</div>
      <div className="mt-1">Mean cross-sectional IC {status.metrics.ic_statistics?.all?.mean_ic?.toFixed(4)} · std {status.metrics.ic_statistics?.all?.std_ic?.toFixed(4)} · HAC t-stat {status.metrics.ic_statistics?.all?.t_stat?.toFixed(3)} · positive {status.metrics.ic_statistics?.all?.positive_pct?.toFixed(1)}%</div>
      <div className="mt-1">CE / PE IC: {['CE', 'PE'].map(kind => { const side = status.metrics?.ic_statistics?.by_option_type?.[kind]; return `${kind} ${side?.mean_ic?.toFixed(4) ?? '—'} (t ${side?.t_stat?.toFixed(3) ?? '—'}, +${side?.positive_pct?.toFixed(1) ?? '—'}%)`; }).join(' · ')}</div>
      <div className="mt-1">Fold RMSE: {(status.metrics?.walk_forward || []).map((fold) => `F${fold.fold} ${fold.rmse?.toFixed(5)} (${fold.oos_timestamps} timestamps)`).join(' · ')}</div>
      <div className="mt-1 text-slate-400">Zero importance features removed: {status.metrics.zero_importance_features_dropped_and_rerun?.join(', ') || 'none'}</div>
    </div>}
    {status?.attempts?.length && <details className="text-xs text-slate-400"><summary className="cursor-pointer">Rejected attempts ({status.attempts?.length})</summary>{status.attempts.slice(-10).reverse().map((item, i: number) => <div key={`${item.trained_at}-${i}`} className="mt-1">{new Date(item.trained_at).toLocaleString()} · {item.reasons?.join('; ')}</div>)}</details>}
    {status?.logs?.length && <details className="text-xs text-slate-400"><summary className="cursor-pointer">Training log ({status.logs?.length})</summary><pre className="mt-1 max-h-36 overflow-auto whitespace-pre-wrap">{status.logs.slice(-200).map((line) => `${line.at} ${line.stage}: ${line.detail}`).join('\n')}</pre></details>}
    {(status?.error || error) && <div className="text-xs text-red-300">{status?.error || error}</div>}
  </section>;
}

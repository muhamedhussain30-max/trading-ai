import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import SignalBadge from '../components/SignalBadge';
import { useApi } from '../hooks/useApi';
import { closePaperTrade, createPaperTrade, fetchPaperSession, fetchPaperTrades, startPaperSession, stopPaperSession, suggestPaperOptions } from '../services/api';
import type { PaperSuggestion } from '../types/api';
import { formatDateTime, formatPrice, pnlColor } from '../utils/format';
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

const DISCLAIMER = '⚠️ HYPOTHETICAL / PAPER — NO REAL TRADE EXECUTED';

export default function Paper() {
  const [searchParams] = useSearchParams();
  const [capital, setCapital] = useState(searchParams.get('capital') ?? '50000.00');
  const [researchMode, setResearchMode] = useState(false);
  const [suggestion, setSuggestion] = useState<PaperSuggestion | null>(null);
  const [suggestionLoading, setSuggestionLoading] = useState(false);
  const [suggestionError, setSuggestionError] = useState('');
  const [sessionError, setSessionError] = useState('');
  const [showForm, setShowForm] = useState(false);
  const [formData, setFormData] = useState({
    symbol: '', instrument_type: 'STOCK', direction: 'BUY',
    entry_price: '', stop_loss: '', target1: '', target2: '',
    risk_reward: '', notes: '', expiry: '', strike: '', option_type: '',
  });

  const { data, loading, error, refetch } = useApi(
    () => fetchPaperTrades(),
    [],
    { interval: 30000 },
  );
  const session = useApi(() => fetchPaperSession(), [], { interval: 5000 });

  const findOptions = async () => {
    setSuggestionLoading(true);
    setSuggestionError('');
    try { setSuggestion(await suggestPaperOptions(capital.replace(/,/g, ''), researchMode)); }
    catch (e) { setSuggestionError(e instanceof Error ? e.message : 'Could not load option suggestions.'); }
    finally { setSuggestionLoading(false); }
  };

  const handleSessionStart = async () => {
    setSessionError('');
    try { await startPaperSession(capital.replace(/,/g, ''), researchMode ? 'research' : 'validated'); await session.refetch(); }
    catch (e) { setSessionError(e instanceof Error ? e.message : 'Could not start paper session.'); }
  };

  useEffect(() => {
    if (searchParams.has('capital')) void findOptions();
    // Initial dashboard navigation requests one shortlist for this capital.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleCreate = async () => {
    try {
      await createPaperTrade({
        ...formData,
        entry_price: Number(formData.entry_price),
        stop_loss: Number(formData.stop_loss),
        target1: Number(formData.target1),
        target2: formData.target2 ? Number(formData.target2) : undefined,
        risk_reward: Number(formData.risk_reward),
        strike: formData.strike ? Number(formData.strike) : undefined,
      });
      setShowForm(false);
      refetch();
    } catch (e) {
      console.error(e);
    }
  };

  return (
    <div className="space-y-4">
      <div role="note" className="sticky top-0 z-20 rounded-lg border border-red-500/70 bg-red-950 px-4 py-3 text-center text-sm font-extrabold tracking-wide text-red-100">PAPER TRADING - SIMULATION ONLY - NO REAL ORDERS</div>
      <div className="rounded-lg border border-amber-700/50 bg-amber-950/30 px-4 py-3 text-xs text-amber-200">Paper results use assumed fills and cannot capture real-market queueing, liquidity gaps or slippage on fast moves. Real results are usually worse.</div>
      <section className="rounded-xl border border-slate-700 bg-slate-800 p-4 space-y-3" aria-label="Find best option">
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs text-slate-400">Capital (INR)
            <input inputMode="decimal" value={capital} onChange={e => setCapital(e.target.value.replace(/,/g, ''))} className="mt-1 block rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100" />
          </label>
          <label className="flex items-center gap-2 pb-2 text-xs text-slate-300"><input type="checkbox" checked={researchMode} onChange={e => setResearchMode(e.target.checked)} />Research mode (UNVALIDATED)</label>
          <button onClick={() => void findOptions()} disabled={suggestionLoading} className="rounded-lg bg-cyan-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">{suggestionLoading ? 'Scanning…' : 'Find Best Option'}</button>
        </div>
        {suggestionError && <p role="alert" className="text-xs text-red-300">{suggestionError}</p>}
        {suggestion && <>
          <div className="flex flex-wrap justify-between gap-2 text-xs text-slate-400"><span>{suggestion.status}: {suggestion.message}</span><span>{suggestion.contract_count} contracts · filters: {Object.entries(suggestion.rejected ?? {}).map(([k, v]) => `${k} ${v}`).join(' · ')}</span></div>
          {suggestion.capital_needed_one_lot && <p className="text-xs text-amber-300">Estimated capital needed for the nearest unaffordable lot: {formatPrice(suggestion.capital_needed_one_lot)}</p>}
          {!!suggestion.gate?.failed_conditions?.length && <p className="text-xs text-slate-400">Gate conditions: {suggestion.gate.failed_conditions.join('; ')}</p>}
          <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">{suggestion.candidates.map((candidate, index: number) => <article key={candidate.instrument_key} className="rounded-lg border border-slate-700 bg-slate-900 p-3 text-xs">
            <div className="flex justify-between gap-2"><strong className="text-slate-100">{index + 1}. {candidate.underlying} {candidate.strike} {candidate.option_type} · {candidate.expiry} · DTE {candidate.dte}</strong>{candidate.status === 'UNVALIDATED' && <span className="rounded bg-red-900 px-2 py-0.5 font-bold text-red-200">UNVALIDATED</span>}</div>
            <div className="mt-2 grid grid-cols-2 gap-y-1 text-slate-400"><span>Bid / Ask</span><span>{formatPrice(candidate.bid)} / {formatPrice(candidate.ask)}</span><span>Spread</span><span>{candidate.spread_pct.toFixed(2)}%</span><span>Lot / OI</span><span>{candidate.lot_size} / {candidate.oi.toLocaleString('en-IN')}</span><span>Break-even exit</span><span>{formatPrice(candidate.break_even_exit)}</span><span>Delta / Theta</span><span>{candidate.delta ?? '—'} / {candidate.theta ?? '—'}</span><span>IV</span><span>{candidate.iv ?? '—'}</span><span>Quote age</span><span>{candidate.quote_age_seconds}s</span><span>Est. charges / lot</span><span>{formatPrice(candidate.estimated_charges_one_lot)}</span></div>
            {candidate.unverified_rates && candidate.unverified_rates.length > 0 && <p className="mt-1 font-bold text-red-300">UNVERIFIED RATE: {candidate.unverified_rates.join(', ')}</p>}
            <ul className="mt-2 list-inside list-disc text-[11px] text-slate-500">{candidate.reasons.map((reason: string) => <li key={reason}>{reason}</li>)}</ul>
            <p className="mt-2 text-[11px] text-slate-400">Target scenario: {formatPrice(candidate.target_scenario.price)} · gross {formatPrice(candidate.target_scenario.gross)} · charges {formatPrice(candidate.target_scenario.charges)} · net {formatPrice(candidate.target_scenario.net)}</p>
            <p className="text-[11px] text-slate-400">Stop scenario: {formatPrice(candidate.stop_scenario.price)} · gross {formatPrice(candidate.stop_scenario.gross)} · charges {formatPrice(candidate.stop_scenario.charges)} · net {formatPrice(candidate.stop_scenario.net)}</p>
            <p className="mt-2 text-[11px] text-slate-500">Expected net result: unavailable until a validated return model passes the existing signal gate.</p>
          </article>)}</div>
        </>}
      </section>
      <section className="space-y-3 rounded-xl border border-slate-700 bg-slate-800 p-4" aria-label="Paper session">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><h2 className="font-semibold text-slate-100">Virtual session</h2><p className="text-xs text-slate-500">Status: {session.data?.status ?? 'Idle'} · Market {session.data?.market_status ?? '—'} · As of {session.data?.data_as_of ? formatDateTime(session.data.data_as_of) : '—'} · Token expiry {session.data?.token_expires_in_seconds == null ? 'unknown' : `${session.data.token_expires_in_seconds}s`}{session.data?.halt_reason ? ` · ${session.data.halt_reason}` : ''} · Cash {formatPrice(Number(session.data?.cash ?? capital.replace(/,/g, '')))}</p></div>
          <div className="flex gap-2"><button onClick={() => void handleSessionStart()} disabled={['Running', 'Stopping'].includes(session.data?.status ?? '') || session.data?.market_status !== 'OPEN'} className="rounded-lg bg-green-700 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">Start</button><button onClick={() => stopPaperSession().then(session.refetch)} disabled={!['Running', 'Stopping'].includes(session.data?.status ?? '')} className="rounded-lg bg-red-800 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">Stop</button></div>
        </div>
        {sessionError && <p role="alert" className="text-xs text-red-300">{sessionError}</p>}
        {!!session.data?.equity_curve?.length && <div className="h-40 rounded-lg bg-slate-900 p-2"><ResponsiveContainer width="100%" height="100%"><AreaChart data={session.data.equity_curve}><XAxis dataKey="created_at" hide /><YAxis width={72} tick={{ fill: '#94a3b8', fontSize: 10 }} /><Tooltip formatter={(value: number) => formatPrice(value)} /><Area type="monotone" dataKey="equity" stroke="#22d3ee" fill="#0891b2" fillOpacity={0.18} /></AreaChart></ResponsiveContainer></div>}
        {session.data?.active_position && <div className="rounded-lg border border-cyan-900 bg-slate-900 p-3 text-xs text-slate-300">Open virtual position: {session.data.active_position.contract} · {session.data.active_position.quantity} units · Entry {formatPrice(Number(session.data.active_position.entry_price))}{session.data.active_position.assumed_fill && <b className="ml-2 text-amber-300">assumed</b>} · Exit-side bid {session.data.live_position ? formatPrice(Number(session.data.live_position.exit_side_price)) : '—'} · Live net P&amp;L <b className={pnlColor(session.data.live_position ? Number(session.data.live_position.net_pnl) : null)}>{session.data.live_position ? formatPrice(Number(session.data.live_position.net_pnl)) : '—'}</b> · target {formatPrice(Number(session.data.active_position.target_price))} · stop {formatPrice(Number(session.data.active_position.stop_price))} · to target {session.data.live_position ? formatPrice(Number(session.data.live_position.distance_to_target)) : '—'} · to stop {session.data.live_position ? formatPrice(Number(session.data.live_position.distance_to_stop)) : '—'}</div>}
        {session.data?.stats && <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-900 p-3 text-xs text-slate-400 md:grid-cols-4 xl:grid-cols-7">{[['Trades', session.data.stats.trades], ['Win rate', `${Number(session.data.stats.win_rate_pct).toFixed(1)}%`], ['Net P&L', formatPrice(Number(session.data.stats.net_pnl))], ['Max drawdown', `${Number(session.data.stats.max_drawdown_pct).toFixed(2)}%`], ['Worst trade', formatPrice(Number(session.data.stats.worst_trade))], ['Charges', formatPrice(Number(session.data.stats.total_charges))], ['Return', `${Number(session.data.stats.return_on_starting_capital_pct).toFixed(2)}%`]].map(([label, value]) => <div key={label}><div>{label}</div><strong className="text-slate-200">{value}</strong></div>)}</div>}
        {!!session.data?.trades?.length && <div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="text-slate-500"><tr>{['Entry time','Exit time','Contract','Qty','Entry','Exit','Gross','Charges','Net','Exit reason','Capital'].map(x => <th key={x} className="px-2 py-2">{x}</th>)}</tr></thead><tbody>{session.data.trades.map((trade, i: number) => <tr key={`${trade.contract}-${i}`} className="border-t border-slate-700"><td className="px-2 py-2">{formatDateTime(trade.opened_at)}</td><td className="px-2 py-2">{formatDateTime(trade.exit_time)}</td><td className="px-2 py-2">{trade.contract}</td><td className="px-2 py-2">{trade.quantity}</td><td className="px-2 py-2">{formatPrice(Number(trade.entry_price))}{trade.assumed_fill && <span className="ml-1 text-amber-300">assumed</span>}</td><td className="px-2 py-2">{formatPrice(Number(trade.exit_price))}{trade.assumed_exit && <span className="ml-1 text-amber-300">assumed</span>}</td><td className={`px-2 py-2 ${pnlColor(Number(trade.gross_pnl))}`}>{formatPrice(Number(trade.gross_pnl))}</td><td className="px-2 py-2">{formatPrice(Number(trade.charges))}</td><td className={`px-2 py-2 ${pnlColor(Number(trade.net_pnl))}`}>{formatPrice(Number(trade.net_pnl))}</td><td className="px-2 py-2">{trade.reason_for_exit}</td><td className="px-2 py-2">{formatPrice(Number(trade.running_capital))}</td></tr>)}</tbody></table></div>}
        <div className="max-h-28 overflow-y-auto rounded-lg bg-slate-950 p-2 text-[11px] text-slate-400">{(session.data?.events ?? []).map((event, i: number) => <div key={`${event.created_at}-${i}`}>{event.created_at ? `${formatDateTime(event.created_at)} · ` : ''}{event.message}</div>)}</div>
      </section>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-slate-100">Paper Analysis</h1>
          <p className="text-xs text-amber-400 mt-0.5">{DISCLAIMER}</p>
        </div>
        <button
          onClick={() => setShowForm(v => !v)}
          className="px-4 py-2 bg-blue-600 hover:bg-blue-500 rounded-xl text-sm font-semibold text-white transition-colors"
        >
          + New Paper Trade
        </button>
      </div>

      {/* Create form */}
      {showForm && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-4 space-y-4">
          <h3 className="text-sm font-semibold text-slate-300">Add Paper Trade</h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {[
              { key: 'symbol', label: 'Symbol' },
              { key: 'direction', label: 'Direction' },
              { key: 'entry_price', label: 'Entry Price' },
              { key: 'stop_loss', label: 'Stop Loss' },
              { key: 'target1', label: 'Target 1' },
              { key: 'target2', label: 'Target 2 (opt)' },
              { key: 'risk_reward', label: 'Risk/Reward' },
              { key: 'notes', label: 'Notes (opt)' },
            ].map(({ key, label }) => (
              <div key={key}>
                <label className="text-xs text-slate-500 mb-1 block">{label}</label>
                <input
                  type="text"
                  value={formData[key as keyof typeof formData]}
                  onChange={e => setFormData(p => ({ ...p, [key]: e.target.value }))}
                  className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
                  aria-label={label}
                />
              </div>
            ))}
          </div>
          <div className="flex gap-2">
            <button onClick={handleCreate}
              className="px-4 py-2 bg-green-700 hover:bg-green-600 rounded-lg text-sm font-semibold text-white transition-colors">
              Add (Hypothetical)
            </button>
            <button onClick={() => setShowForm(false)}
              className="px-4 py-2 bg-slate-700 hover:bg-slate-600 rounded-lg text-sm font-semibold text-slate-300 transition-colors">
              Cancel
            </button>
          </div>
        </div>
      )}

      {loading && <div className="text-slate-500 text-sm">Loading paper trades…</div>}
      {error && <div className="text-red-400 text-sm">{error}</div>}

      {data && (
        <div className="space-y-3">
          <p className="text-xs text-slate-600">Total: {data.total} | {DISCLAIMER}</p>
          {data.trades.map((t: import('../types').PaperTrade) => (
            <div key={t.id} className="bg-slate-800 border border-slate-700 rounded-xl p-4">
              <div className="flex items-start justify-between flex-wrap gap-2 mb-3">
                <div>
                  <h3 className="font-bold text-slate-100">{t.symbol}</h3>
                  <p className="text-xs text-slate-500">{formatDateTime(t.created_at)}</p>
                </div>
                <div className="flex items-center gap-2">
                  <SignalBadge signal={t.direction} size="sm" />
                  <span className={`text-xs font-bold px-2 py-0.5 rounded ${
                    t.status.includes('TARGET') ? 'bg-green-900/30 text-green-400' :
                    t.status.includes('SL') ? 'bg-red-900/30 text-red-400' :
                    'bg-blue-900/30 text-blue-400'
                  }`}>{t.status_label}</span>
                </div>
              </div>

              <div className="grid grid-cols-3 md:grid-cols-6 gap-3 text-xs">
                <div className="text-center">
                  <div className="text-slate-500">Entry</div>
                  <div className="font-mono text-slate-200">{formatPrice(t.entry_price)}</div>
                </div>
                <div className="text-center">
                  <div className="text-slate-500">Target</div>
                  <div className="font-mono text-green-400">{formatPrice(t.target1)}</div>
                </div>
                <div className="text-center">
                  <div className="text-slate-500">Stop</div>
                  <div className="font-mono text-red-400">{formatPrice(t.stop_loss)}</div>
                </div>
                <div className="text-center">
                  <div className="text-slate-500">Current</div>
                  <div className="font-mono text-slate-300">{t.current_price ? formatPrice(t.current_price) : '—'}</div>
                </div>
                <div className="text-center">
                  <div className="text-slate-500">P&L</div>
                  <div className={`font-mono font-bold ${pnlColor(t.pnl)}`}>
                    {t.pnl != null ? formatPrice(t.pnl) : '—'}
                  </div>
                </div>
                <div className="text-center">
                  <div className="text-slate-500">P&L %</div>
                  <div className={`font-mono font-bold ${pnlColor(t.pnl_pct)}`}>
                    {t.pnl_pct != null ? `${t.pnl_pct > 0 ? '+' : ''}${t.pnl_pct.toFixed(2)}%` : '—'}
                  </div>
                </div>
              </div>

              {t.status === 'OPEN' && (
                <div className="mt-3 flex items-center gap-2">
                  <CloseForm tradeId={t.id} onClose={() => refetch()} />
                </div>
              )}
            </div>
          ))}
          {data.trades.length === 0 && (
            <div className="text-center text-slate-500 py-8">No paper trades yet. Add one above.</div>
          )}
        </div>
      )}
    </div>
  );
}

function CloseForm({ tradeId, onClose }: { tradeId: string; onClose: () => void }) {
  const [price, setPrice] = useState('');
  return (
    <div className="flex items-center gap-2 text-xs">
      <input
        type="number"
        value={price}
        onChange={e => setPrice(e.target.value)}
        placeholder="Close price"
        className="bg-slate-700 border border-slate-600 rounded px-2 py-1 text-slate-100 w-28 focus:outline-none focus:border-blue-500"
        aria-label="Close price"
      />
      <button
        onClick={() => closePaperTrade(tradeId, Number(price)).then(onClose)}
        disabled={!price}
        className="px-3 py-1 bg-slate-600 hover:bg-slate-500 disabled:opacity-40 rounded text-slate-200 transition-colors"
      >
        Close (Paper)
      </button>
    </div>
  );
}

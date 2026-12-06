import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import DataUnavailable from '../components/DataUnavailable';
import MarketOverview from '../components/MarketOverview';
import OpportunityCard from '../components/OpportunityCard';
import TrainingControls from '../components/TrainingControls';
import { useApi } from '../hooks/useApi';
import { fetchHealth, fetchOpportunities, fetchOptionsScan, fetchPaperSettings } from '../services/api';
import { Pause, Play, RefreshCw, Sparkles } from 'lucide-react';

const TOP_N_OPTIONS = [3, 5, 10];
const SIGNAL_FILTERS = ['All', 'BUY', 'SELL'];
const OPTION_UNDERLYINGS = ['NIFTY', 'BANKNIFTY', 'SENSEX', 'RELIANCE', 'TCS', 'HDFCBANK', 'ICICIBANK', 'INFY', 'SBIN', 'ITC', 'BAJFINANCE', 'AXISBANK', 'KOTAKBANK', 'WIPRO', 'MARUTI', 'SUNPHARMA', 'TATAMOTORS', 'TATASTEEL'];

export default function Dashboard() {
  const [topN, setTopN] = useState(5);
  const [sigFilter, setSigFilter] = useState('All');
  const [scannerEnabled, setScannerEnabled] = useState(false);
  const [scannerSymbols, setScannerSymbols] = useState<string[]>(['NIFTY', 'BANKNIFTY', 'SENSEX']);
  const [capital, setCapital] = useState('50000.00');
  const navigate = useNavigate();
  const paperSettings = useApi(() => fetchPaperSettings(), [], { interval: 60000 });
  const health = useApi(() => fetchHealth(), [], { interval: 30000 });
  const readiness = useApi(() => fetchOptionsScan('NIFTY', 1), [], { interval: 30000 });
  const capitalValue = Number(capital.replace(/,/g, ''));
  const capitalValid = /^\d+(\.\d{1,2})?$/.test(capital.replace(/,/g, ''))
    && capitalValue >= Number(paperSettings.data?.capital_min_inr ?? Infinity)
    && capitalValue <= Number(paperSettings.data?.capital_max_inr ?? 0);
  const feedsReady = health.data?.upstox_configured && health.data?.market_status === 'OPEN'
    && readiness.data?.status === 'scanned' && !readiness.loading;

  const { data, loading, error, refetch } = useApi(
    () => fetchOpportunities({
      top_n: topN,
      signal_filter: sigFilter !== 'All' ? sigFilter : undefined,
    }),
    [topN, sigFilter],
    { interval: 60000 },
  );
  const scanParams = scannerSymbols.join(',');
  const scan = useApi(
    () => fetchOptionsScan(scanParams),
    [scannerEnabled, scanParams],
    { autoFetch: scannerEnabled, interval: scannerEnabled ? 60000 : undefined },
  );

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <div className="text-[10px] tracking-[.18em] font-bold text-cyan-500 mb-2">MARKET INTELLIGENCE / OVERVIEW</div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-100">Trading workspace</h1>
          <p className="text-xs text-slate-500 mt-1">Market context and ranked analytical setups</p>
        </div>
      </div>
      <TrainingControls />
      <section className="flex flex-wrap items-end gap-3 rounded-xl border border-cyan-900/70 bg-slate-800 p-4" aria-label="Find a paper option">
        <div className="min-w-[220px] flex-1">
          <label htmlFor="paper-capital" className="mb-1 block text-xs text-slate-400">Paper capital (INR)</label>
          <input id="paper-capital" inputMode="decimal" value={capital}
            onChange={e => setCapital(e.target.value.replace(/,/g, ''))}
            onBlur={() => { if (capitalValid) setCapital(capitalValue.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })); }}
            aria-invalid={!capitalValid}
            className="w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100" />
          {!capitalValid && <p className="mt-1 text-[11px] text-amber-300">Enter an amount within configured capital limits, with up to 2 decimals.</p>}
        </div>
        <button disabled={!capitalValid || !feedsReady}
          onClick={() => navigate(`/paper?capital=${encodeURIComponent(String(capitalValue.toFixed(2)))}`)}
          className="rounded-lg bg-cyan-700 px-4 py-2 text-sm font-semibold text-white hover:bg-cyan-600 disabled:cursor-not-allowed disabled:opacity-40">Find Best Option</button>
        <span className="text-[11px] text-slate-500">{!health.data?.upstox_configured ? 'Live feed unavailable' : !feedsReady ? 'Waiting for fresh NIFTY option quotes' : 'Live option quotes are fresh'}</span>
      </section>
      {/* Market overview */}
      <MarketOverview />

      <section className="bg-slate-800 border border-slate-700 rounded-xl p-4 space-y-4" aria-labelledby="best-options-title">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div>
            <div className="flex items-center gap-2"><Sparkles size={16} className="text-cyan-400" /><h2 id="best-options-title" className="text-base font-semibold">Best options right now</h2></div>
            <p className="text-xs text-slate-500 mt-1">Nearest confirmed expiry · live chain data · rule based ranking proxy</p>
          </div>
          <div className="flex gap-2">
            <button onClick={() => setScannerEnabled(v => !v)} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-600 bg-slate-700 text-xs text-slate-200">
              {scannerEnabled ? <><Pause size={13} /> Pause auto scan</> : <><Play size={13} /> Enable auto scan</>}
            </button>
            <button onClick={scan.refetch} disabled={!scanParams || scan.loading} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-600 bg-slate-700 text-xs text-slate-200 disabled:opacity-50"><RefreshCw size={13} /> Scan now</button>
          </div>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-[10px] uppercase tracking-wider text-slate-500">Underlyings</span>
          {OPTION_UNDERLYINGS.map(symbol => <button key={symbol} aria-pressed={scannerSymbols.includes(symbol)} onClick={() => setScannerSymbols(current => current.includes(symbol) ? current.filter(s => s !== symbol) : [...current, symbol])} className={`rounded-md border px-2.5 py-1.5 text-[11px] ${scannerSymbols.includes(symbol) ? 'border-cyan-800 bg-cyan-950/40 text-cyan-200' : 'border-slate-700 text-slate-500'}`}>{symbol}</button>)}
          <span className="text-[10px] text-slate-600">Refreshes every minute while this dashboard is open</span>
        </div>
        {scan.error && <div className="text-xs text-amber-300">{scan.error}</div>}
        {!scannerSymbols.length && <div className="rounded-lg border border-slate-700 p-5 text-center text-xs text-slate-500">Select at least one underlying to scan.</div>}
        {scan.loading && <div className="text-xs text-slate-500">Checking live expiries and option chains…</div>}
        {scan.data?.status === 'market_closed' && <div className="rounded-lg border border-slate-700 p-5 text-center text-xs text-slate-500">Market closed. Live scanning is paused; no current candidates are shown.</div>}
        {scan.data?.status === 'no_trade' && !scan.loading && <div className="rounded-lg border border-slate-700 p-6 text-center"><div className="text-sm font-semibold text-slate-300">NO TRADE</div><p className="mt-1 text-xs text-slate-500">No contracts passed timestamped quote and liquidity checks, or live market data is unavailable.</p></div>}
        {!!scan.data?.candidates?.length && <div className="overflow-x-auto rounded-lg border border-slate-700"><table className="w-full min-w-[820px] text-xs"><thead className="bg-slate-900/70"><tr>{['#','Underlying','Contract','Premium','Direction','Rank score','Spread','Volume','Last trade age','Expiry'].map(label => <th key={label} className="px-3 py-2.5 text-left">{label}</th>)}</tr></thead><tbody>{scan.data.candidates.map((item, index) => <tr key={`${item.instrument_key}-${item.expiry}`} className="border-t border-slate-700/70 hover:bg-slate-700/30 cursor-pointer" onClick={() => navigate(`/options/${item.underlying}?expiry=${item.expiry}&strike=${item.strike}&type=${item.option_type}`)}><td className="px-3 py-2.5 text-slate-500">{index + 1}</td><td className="px-3 py-2.5 font-medium">{item.underlying}</td><td className="px-3 py-2.5 font-mono">{item.strike} {item.option_type}</td><td className="px-3 py-2.5 font-mono">{item.ltp ? `₹${Number(item.ltp).toFixed(2)}` : '—'}</td><td className="px-3 py-2.5">{item.signal}</td><td className="px-3 py-2.5 font-mono">{Number(item.opportunity_score).toFixed(1)} <span className="text-slate-600">proxy</span></td><td className="px-3 py-2.5 font-mono">{item.spread_pct}%</td><td className="px-3 py-2.5 font-mono">{item.volume ?? '—'}</td><td className="px-3 py-2.5 font-mono">{item.quote_age_seconds}s</td><td className="px-3 py-2.5">{item.expiry}</td></tr>)}</tbody></table></div>}
        {scan.data?.timestamp && <div className="flex justify-between gap-3 text-[10px] text-slate-600"><span>{scan.data.message}</span><span>Scan fetched {new Date(scan.data.timestamp).toLocaleTimeString()}</span></div>}
      </section>

      {/* Top opportunities */}
      <div className="space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <Sparkles size={16} className="text-cyan-400" /> Ranked opportunities
            {data && (
              <span className="text-xs text-slate-500 font-normal">
                ({data.qualified} qualified / {data.total_scanned} scanned)
              </span>
            )}
          </h2>

          <div className="flex items-center gap-2 flex-wrap">
            {/* Signal filter */}
            <div className="flex rounded-lg overflow-hidden border border-slate-700">
              {SIGNAL_FILTERS.map(f => (
                <button
                  key={f}
                  onClick={() => setSigFilter(f)}
                  className={`px-3 py-1 text-xs font-medium transition-colors ${
                    sigFilter === f ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-400 hover:bg-slate-700'
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>

            {/* Top N selector */}
            <div className="flex rounded-lg overflow-hidden border border-slate-700">
              {TOP_N_OPTIONS.map(n => (
                <button
                  key={n}
                  onClick={() => setTopN(n)}
                  className={`px-3 py-1 text-xs font-medium transition-colors ${
                    topN === n ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-400 hover:bg-slate-700'
                  }`}
                >
                  Top {n}
                </button>
              ))}
            </div>

            <button
              onClick={refetch}
              className="px-3 py-1 text-xs bg-slate-800 border border-slate-700 rounded-lg text-slate-400 hover:text-slate-200 hover:border-slate-500 transition-colors"
              aria-label="Refresh opportunities"
            >
              <span className="inline-flex items-center gap-1.5"><RefreshCw size={12} /> Refresh</span>
            </button>
          </div>
        </div>

        {loading && (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {Array.from({ length: topN }).map((_, i) => (
              <div key={i} className="bg-slate-800 border border-slate-700 rounded-xl p-4 animate-pulse h-48" />
            ))}
          </div>
        )}

        {error && (
          <div className="bg-slate-800 border border-amber-700/40 rounded-xl p-4">
            <DataUnavailable message={error} />
          </div>
        )}

        {!loading && data?.no_quality_setup && (
          <div className="bg-slate-800 border border-slate-700 rounded-xl p-8 text-center space-y-2">
            <div className="text-4xl">⚪</div>
            <h3 className="text-lg font-semibold text-slate-300">No High-Quality Setup</h3>
            <p className="text-sm text-slate-500 max-w-md mx-auto">
              {data.message ?? 'No opportunity currently meets the configured confidence, trend, liquidity and risk/reward requirements.'}
            </p>
            <p className="text-sm font-semibold text-slate-400">Recommendation: WAIT</p>
          </div>
        )}

        {!loading && data && data.opportunities.length > 0 && (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {data.opportunities.map(opp => (
              <OpportunityCard key={`${opp.symbol}-${opp.rank}`} item={opp} />
            ))}
          </div>
        )}
      </div>

      {/* Disclaimer */}
      <div className="text-xs text-slate-600 text-center py-2 border-t border-slate-800">
        No signal can guarantee profit. Opportunity scores and confidence are analytical ranking metrics only.
        This platform does not place, modify, or cancel trades.
      </div>
    </div>
  );
}

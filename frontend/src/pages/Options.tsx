import { useEffect, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import DataFreshnessBar from '../components/DataFreshnessBar';
import IndicatorSummaryPanel from '../components/IndicatorSummaryPanel';
import RiskLevelsCard from '../components/RiskLevelsCard';
import ScoreBar from '../components/ScoreBar';
import SignalBadge from '../components/SignalBadge';
import LiveCandlestickChart from '../charts/LiveCandlestickChart';
import { useApi } from '../hooks/useApi';
import { useLivePrice } from '../hooks/useLivePrice';
import {
  analyzeOption,
  fetchBestOptions,
  fetchCandles,
  fetchExpiries,
  fetchOptionChain,
  fetchSignal,
} from '../services/api';
import type { BestOptionSetup, OptionChainRow } from '../types';
import { formatPrice, formatVolume } from '../utils/format';

export default function Options() {
  const { symbol = '' } = useParams<{ symbol: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const sym = symbol.toUpperCase();

  const [expiry, setExpiry] = useState(searchParams.get('expiry') ?? '');
  const [strike, setStrike] = useState<number | ''>(Number(searchParams.get('strike')) || '');
  const [optType, setOptType] = useState<'CE' | 'PE'>(
    (searchParams.get('type') as 'CE' | 'PE') ?? 'CE'
  );
  const [view, setView] = useState<'chain' | 'analyze' | 'best'>('chain');
  const [chartTab, setChartTab] = useState<'underlying' | 'option'>('underlying');
  const [timeframe, setTimeframe] = useState('1d');

  // ── Live price for underlying
  const { ltp: underlyingLTP, sseStatus, isStale, lastTickIST, lastTickAgeSeconds } = useLivePrice(sym, timeframe);

  // ── Historical candles for underlying chart
  const { data: underlyingCandles, error: candlesError, loading: candlesLoading } = useApi(
    () => fetchCandles(sym, timeframe, timeframe === '1d' ? 365 : 30),
    [sym, timeframe],
  );

  // ── Underlying signal for context
  const { data: underlyingSignal, error: signalError } = useApi(
    () => fetchSignal(sym, timeframe, false),
    [sym, timeframe],
  );

  const { data: expiries, error: expiriesError } = useApi(() => fetchExpiries(sym), [sym]);

  // Set default expiry once loaded — always use first real expiry
  useEffect(() => {
    if (expiries?.expiries?.length) {
      // If current expiry isn't in the new list, reset to first
      const list = expiries.expiries as string[];
      if (!expiry || !list.includes(expiry)) {
        setExpiry(list[0]);
      }
    }
  }, [expiries, expiry]);

  const { data: chain, loading: chainLoading, error: chainError } = useApi(
    () => fetchOptionChain(sym, expiry),
    [sym, expiry],
    { autoFetch: !!expiry && view === 'chain' },
  );

  const { data: analysis, loading: analysisLoading, error: analysisError, refetch: runAnalysis } = useApi(
    () => analyzeOption(sym, expiry, Number(strike), optType),
    [sym, expiry, strike, optType],
    { autoFetch: false },
  );

  const { data: bestOptions, loading: bestLoading, error: bestError } = useApi(
    () => fetchBestOptions(sym, expiry),
    [sym, expiry],
    { autoFetch: !!expiry && view === 'best' },
  );

  const handleAnalyze = () => {
    if (!expiry || !strike) return;
    setView('analyze');
    runAnalysis();
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <button onClick={() => navigate(`/analysis/${sym}`)} className="text-xs text-slate-500 hover:text-slate-300 mb-1 flex items-center gap-1">
            ← {sym} Analysis
          </button>
          <h1 className="text-2xl font-bold text-slate-100">{sym} — Options</h1>
        </div>
      </div>

      {/* Selection controls */}
      <div className="bg-slate-800 border border-slate-700 rounded-xl p-4 space-y-4">
        <h3 className="text-sm font-semibold text-slate-300">Select Option Contract</h3>
        {expiriesError && <p role="alert" className="text-sm text-amber-400">Could not load option expiries: {expiriesError}</p>}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {/* Expiry */}
          <div>
            <label className="text-xs text-slate-500 mb-1 block">
              Expiry
              {expiries?.source === 'live' && (
                <span className="ml-1 text-green-500">● Live</span>
              )}
              {expiries?.source === 'computed' && (
                <span className="ml-1 text-amber-500">⚠ Estimated</span>
              )}
            </label>
            <select
              value={expiry}
              onChange={e => setExpiry(e.target.value)}
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
              aria-label="Select expiry date"
            >
              {!expiry && <option value="">— Select expiry —</option>}
              {expiries?.expiries?.map((e: string) => {
                // Format: "2026-10-15" → "15 Oct 2026"
                const d = new Date(e + 'T00:00:00');
                const label = d.toLocaleDateString('en-IN', {
                  day: '2-digit', month: 'short', year: 'numeric'
                });
                return <option key={e} value={e}>{label}</option>;
              })}
            </select>
          </div>

          {/* Strike */}
          <div>
            <label className="text-xs text-slate-500 mb-1 block">Strike</label>
            <input
              type="number"
              value={strike}
              onChange={e => setStrike(e.target.value ? Number(e.target.value) : '')}
              placeholder="e.g. 25400"
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
              aria-label="Strike price"
            />
          </div>

          {/* Type */}
          <div>
            <label className="text-xs text-slate-500 mb-1 block">Type</label>
            <div className="flex rounded-lg overflow-hidden border border-slate-600">
              <button onClick={() => setOptType('CE')}
                className={`flex-1 py-2 text-sm font-semibold transition-colors ${optType === 'CE' ? 'bg-green-700 text-white' : 'bg-slate-700 text-slate-400'}`}>
                CE
              </button>
              <button onClick={() => setOptType('PE')}
                className={`flex-1 py-2 text-sm font-semibold transition-colors ${optType === 'PE' ? 'bg-red-700 text-white' : 'bg-slate-700 text-slate-400'}`}>
                PE
              </button>
            </div>
          </div>

          {/* Actions */}
          <div className="flex flex-col gap-2 justify-end">
            <button
              onClick={handleAnalyze}
              disabled={!expiry || !strike}
              className="py-2 px-4 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 rounded-lg text-sm font-semibold text-white transition-colors"
            >
              Analyze Option
            </button>
          </div>
        </div>
      </div>

      {/* Live chart section */}
      <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
        {/* Data freshness bar */}
        <div className="px-4 pt-3">
          <DataFreshnessBar
            status={isStale ? 'STALE' : sseStatus === 'LIVE' ? 'LIVE' : 'CONNECTING'}
            symbol={sym} timeframe={timeframe} lastTickIST={lastTickIST} lastUpdateAgeSeconds={lastTickAgeSeconds} isStale={isStale}
          />
        </div>

        {/* Chart tab toggle */}
        <div className="flex items-center justify-between px-4 pt-3 pb-2">
          <div className="flex rounded-lg overflow-hidden border border-slate-700">
            <button onClick={() => setChartTab('underlying')}
              className={`px-3 py-1.5 text-xs font-medium transition-colors ${chartTab === 'underlying' ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-400'}`}>
              {sym} (Underlying)
            </button>
            {strike && expiry && (
              <button onClick={() => setChartTab('option')}
                className={`px-3 py-1.5 text-xs font-medium transition-colors ${chartTab === 'option' ? 'bg-purple-600 text-white' : 'bg-slate-800 text-slate-400'}`}>
                {sym} {strike} {optType}
              </button>
            )}
          </div>
          <div className="flex rounded-lg overflow-hidden border border-slate-700">
            {['5m','15m','1h','1d'].map(tf => (
              <button key={tf} onClick={() => setTimeframe(tf)}
                className={`px-2.5 py-1 text-xs font-medium transition-colors ${timeframe === tf ? 'bg-slate-600 text-white' : 'bg-slate-800 text-slate-400 hover:bg-slate-700'}`}>
                {tf}
              </button>
            ))}
          </div>
        </div>

        {/* Chart */}
        <div className="px-3 pb-3">
          {chartTab === 'underlying' && (
            <div>
              <div className="text-xs text-slate-500 mb-1 px-1">
                Underlying chart — {sym} · Indicators calculated from this series
              </div>
              {candlesError && <p role="alert" className="px-1 py-2 text-sm text-amber-400">Could not load chart candles: {candlesError}</p>}
              {signalError && <p role="alert" className="px-1 py-2 text-sm text-amber-400">Could not load indicators: {signalError}</p>}
              {candlesLoading && <p className="px-1 py-2 text-sm text-slate-500">Loading market candles…</p>}
              <LiveCandlestickChart
                candles={underlyingCandles?.candles ?? []}
                indicators={underlyingSignal?.indicators}
                riskLevels={underlyingSignal?.risk_levels}
                symbol={sym} timeframe={timeframe} height={300}
                isStale={isStale}
                overlays={{ ema9: true, ema21: true }}
              />
            </div>
          )}
          {chartTab === 'option' && (
            <div>
              <div className="text-xs text-amber-400 mb-1 px-1 font-medium">
                ⚠ Option premium chart — indicators calculated from option price series, NOT the underlying
              </div>
              <div className="text-center text-slate-500 py-8 text-sm">
                {analysis?.option_data ? <>
                  Option premium chart requires intraday option candle data.<br />
                  <span className="text-xs">Live option LTP: {formatPrice(analysis.option_data.ltp)}</span>
                </> : 'Run Analysis below to load the selected contract’s live price.'}
              </div>
            </div>
          )}
        </div>

        {/* Underlying indicator summary */}
        {underlyingSignal?.indicators && chartTab === 'underlying' && (
          <div className="border-t border-slate-700 px-4 py-3">
            <IndicatorSummaryPanel
              symbol={sym} timeframe={timeframe}
              ltp={underlyingLTP ?? underlyingSignal.indicators.ltp}
              indicators={underlyingSignal.indicators}
              expanded={false}
            />
          </div>
        )}
      </div>

      {/* View tabs */}
      <div className="flex gap-2">
        {(['chain', 'best', 'analyze'] as const).map(v => (
          <button key={v} onClick={() => setView(v)}
            className={`px-4 py-2 text-sm font-medium rounded-lg transition-colors ${view === v ? 'bg-blue-600 text-white' : 'bg-slate-800 border border-slate-700 text-slate-400 hover:text-slate-200'}`}>
            {v === 'chain' ? '📋 Option Chain' : v === 'best' ? '🏆 Best Setups' : '🔍 Analysis'}
          </button>
        ))}
      </div>

      {/* Option chain */}
      {view === 'chain' && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-300">Option Chain — {sym} | {expiry}</h3>
            {chain?.underlying_ltp && (
              <span className="text-sm font-bold font-mono text-blue-400">{formatPrice(chain.underlying_ltp)}</span>
            )}
          </div>

          {chainLoading && <div className="p-8 text-center text-slate-500 animate-pulse">Loading chain…</div>}
          {chainError && <div role="alert" className="p-6 text-center text-amber-400">Could not load option chain: {chainError}</div>}

          {chain && !chainLoading && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs" role="table" aria-label="Option chain">
                <thead>
                  <tr className="border-b border-slate-700">
                    <th colSpan={4} className="text-center py-2 text-green-400 font-semibold border-r border-slate-700">CALLS</th>
                    <th className="text-center py-2 text-slate-400 font-bold px-4">STRIKE</th>
                    <th colSpan={4} className="text-center py-2 text-red-400 font-semibold border-l border-slate-700">PUTS</th>
                  </tr>
                  <tr className="border-b border-slate-700 text-slate-500">
                    <th className="py-1.5 px-2 text-right">OI</th>
                    <th className="py-1.5 px-2 text-right">Volume</th>
                    <th className="py-1.5 px-2 text-right">IV%</th>
                    <th className="py-1.5 px-2 text-right border-r border-slate-700">LTP</th>
                    <th className="py-1.5 px-4 text-center font-bold text-slate-400">Strike</th>
                    <th className="py-1.5 px-2 text-left border-l border-slate-700">LTP</th>
                    <th className="py-1.5 px-2 text-left">IV%</th>
                    <th className="py-1.5 px-2 text-left">Volume</th>
                    <th className="py-1.5 px-2 text-left">OI</th>
                  </tr>
                </thead>
                <tbody>
                  {chain.chain.map((row: OptionChainRow) => {
                    const atm = chain.underlying_ltp && Math.abs(row.strike - chain.underlying_ltp) < 50;
                    return (
                      <tr key={row.strike}
                        className={`border-b border-slate-700/50 hover:bg-slate-700/30 cursor-pointer transition-colors ${atm ? 'bg-blue-900/20' : ''}`}
                        onClick={() => { setStrike(row.strike); }}
                        role="row"
                        tabIndex={0}
                        onKeyDown={e => e.key === 'Enter' && setStrike(row.strike)}
                        aria-label={`Strike ${row.strike} — click to select`}
                        title="Click to select this strike"
                      >
                        <td className="py-1.5 px-2 text-right text-slate-400">{formatVolume(row.call?.oi)}</td>
                        <td className="py-1.5 px-2 text-right text-slate-400">{formatVolume(row.call?.volume)}</td>
                        <td className="py-1.5 px-2 text-right text-slate-400">{row.call?.iv?.toFixed(1) ?? '—'}</td>
                        <td className="py-1.5 px-2 text-right font-mono text-green-300 border-r border-slate-700">
                          {row.call?.ltp?.toFixed(2) ?? '—'}
                        </td>
                        <td className={`py-1.5 px-4 text-center font-bold ${atm ? 'text-blue-300' : 'text-slate-300'}`}>
                          {row.strike.toLocaleString('en-IN')}
                        </td>
                        <td className="py-1.5 px-2 font-mono text-red-300 border-l border-slate-700">
                          {row.put?.ltp?.toFixed(2) ?? '—'}
                        </td>
                        <td className="py-1.5 px-2 text-slate-400">{row.put?.iv?.toFixed(1) ?? '—'}</td>
                        <td className="py-1.5 px-2 text-slate-400">{formatVolume(row.put?.volume)}</td>
                        <td className="py-1.5 px-2 text-slate-400">{formatVolume(row.put?.oi)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Best setups */}
      {view === 'best' && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {/* Best Calls */}
          <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
            <h3 className="text-sm font-semibold text-green-400 mb-3">🟢 Best CALL Setups</h3>
            {bestLoading && <div className="animate-pulse text-slate-500 text-sm">Loading…</div>}
            {bestError && <p role="alert" className="text-sm text-amber-400">Could not load setups: {bestError}</p>}
            {bestOptions?.best_calls?.map((setup: BestOptionSetup, i: number) => (
              <div key={i} className="border border-slate-700 rounded-lg p-3 mb-2 hover:border-green-500/40 cursor-pointer transition-colors"
                onClick={() => { setStrike(setup.strike); setOptType('CE'); setView('analyze'); runAnalysis(); }}>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-bold text-slate-200">#{setup.rank} Strike {setup.strike}</span>
                  <SignalBadge signal={setup.signal} size="sm" />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <ScoreBar label="Score" value={setup.opportunity_score} suffix="/100" />
                  <ScoreBar label="Evidence score" value={setup.confidence} suffix="/100" />
                </div>
                <div className="text-xs text-slate-500 mt-2">LTP: {formatPrice(setup.ltp)}</div>
              </div>
            ))}
            {!bestLoading && bestOptions?.best_calls?.length === 0 && (
              <p className="text-sm text-slate-500">No strong CALL setups found.</p>
            )}
          </div>

          {/* Best Puts */}
          <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
            <h3 className="text-sm font-semibold text-red-400 mb-3">🔴 Best PUT Setups</h3>
            {bestLoading && <div className="animate-pulse text-slate-500 text-sm">Loading…</div>}
            {bestError && <p role="alert" className="text-sm text-amber-400">Could not load setups: {bestError}</p>}
            {bestOptions?.best_puts?.map((setup: BestOptionSetup, i: number) => (
              <div key={i} className="border border-slate-700 rounded-lg p-3 mb-2 hover:border-red-500/40 cursor-pointer transition-colors"
                onClick={() => { setStrike(setup.strike); setOptType('PE'); setView('analyze'); runAnalysis(); }}>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-bold text-slate-200">#{setup.rank} Strike {setup.strike}</span>
                  <SignalBadge signal={setup.signal} size="sm" />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <ScoreBar label="Score" value={setup.opportunity_score} suffix="/100" />
                  <ScoreBar label="Evidence score" value={setup.confidence} suffix="/100" />
                </div>
                <div className="text-xs text-slate-500 mt-2">LTP: {formatPrice(setup.ltp)}</div>
              </div>
            ))}
            {!bestLoading && bestOptions?.best_puts?.length === 0 && (
              <p className="text-sm text-slate-500">No strong PUT setups found.</p>
            )}
          </div>
        </div>
      )}

      {/* Option analysis */}
      {view === 'analyze' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-4">
            {analysisLoading && <div className="bg-slate-800 border border-slate-700 rounded-xl h-48 animate-pulse" />}
            {analysisError && <p role="alert" className="bg-slate-800 border border-amber-700/40 rounded-xl p-4 text-sm text-amber-400">Could not analyze this option: {analysisError}</p>}

            {analysis && !analysisLoading && (
              <>
                {/* Header */}
                <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
                  <div className="flex items-start justify-between flex-wrap gap-4">
                    <div>
                      <h2 className="text-xl font-bold text-slate-100">
                        {sym} {analysis.strike} {analysis.option_type}
                      </h2>
                      <div className="text-sm text-slate-500 mt-1">
                        Expiry: {analysis.expiry} | DTE: {analysis.dte} days | {analysis.moneyness}
                      </div>
                    </div>
                    <SignalBadge signal={analysis.signal} size="lg" />
                  </div>

                  <div className="mt-4 grid grid-cols-2 gap-4">
                    <ScoreBar label="Opportunity Score" value={analysis.opportunity_score} suffix="/100" />
                    <ScoreBar label="Rule score" value={analysis.confidence} suffix="/100" />
                  </div>

                  {/* Option data */}
                  {analysis.option_data && (
                    <div className="mt-4 grid grid-cols-4 gap-3 text-xs">
                      <div className="bg-slate-700/50 rounded-lg p-2 text-center">
                        <div className="text-slate-500">LTP</div>
                        <div className="font-bold font-mono text-slate-100">{formatPrice(analysis.option_data.ltp)}</div>
                      </div>
                      <div className="bg-slate-700/50 rounded-lg p-2 text-center">
                        <div className="text-slate-500">Volume</div>
                        <div className="font-bold font-mono text-slate-100">{formatVolume(analysis.option_data.volume)}</div>
                      </div>
                      <div className="bg-slate-700/50 rounded-lg p-2 text-center">
                        <div className="text-slate-500">OI</div>
                        <div className="font-bold font-mono text-slate-100">{formatVolume(analysis.option_data.oi)}</div>
                      </div>
                      <div className="bg-slate-700/50 rounded-lg p-2 text-center">
                        <div className="text-slate-500">IV</div>
                        <div className="font-bold font-mono text-slate-100">{analysis.option_data.iv?.toFixed(1) ?? '—'}%</div>
                      </div>
                    </div>
                  )}
                </div>

                {/* Underlying context */}
                <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
                  <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-3">Underlying Context</h3>
                  <div className="grid grid-cols-3 gap-3 text-xs">
                    <div className="flex justify-between">
                      <span className="text-slate-500">LTP</span>
                      <span className="font-mono">{formatPrice(analysis.underlying_ltp)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-500">Trend</span>
                      <span className="text-slate-300">{analysis.underlying_trend?.replace('_', ' ')}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-500">Signal</span>
                      <SignalBadge signal={analysis.underlying_signal} size="sm" />
                    </div>
                  </div>
                </div>

                {/* Reasons / Risks */}
                <div className="bg-slate-800 border border-slate-700 rounded-xl p-4 space-y-3">
                  {analysis.reasons.length > 0 && (
                    <div>
                      <h4 className="text-xs font-semibold text-green-400 uppercase tracking-wider mb-2">Why this setup?</h4>
                      <ul className="space-y-1">
                        {analysis.reasons.map((r, i) => (
                          <li key={i} className="text-xs text-slate-400 flex items-start gap-2">
                            <span className="text-green-500 mt-0.5">✓</span>{r}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {analysis.risks.length > 0 && (
                    <div>
                      <h4 className="text-xs font-semibold text-amber-400 uppercase tracking-wider mb-2">Key Risks</h4>
                      <ul className="space-y-1">
                        {analysis.risks.map((r, i) => (
                          <li key={i} className="text-xs text-slate-400 flex items-start gap-2">
                            <span className="text-amber-500 mt-0.5">⚠</span>{r}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>

          <div className="space-y-4">
            {analysis?.risk_levels && (
              <RiskLevelsCard levels={analysis.risk_levels} isOption />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * Analysis page — full live market analysis for one stock or index.
 *
 * Layout
 * ──────
 * DataFreshnessBar   (always visible)
 * Header + timeframe selector + action buttons
 * ┌──────────────────────────┬────────────────────┐
 * │ LiveCandlestickChart     │ Signal Card        │
 * │   + Indicator overlays   │ Risk Levels Card   │
 * │   + Entry/SL/T lines     │ ML prediction      │
 * │   + Signal markers       │                    │
 * ├──────────────────────────┤                    │
 * │ IndicatorPanels          │                    │
 * │  RSI / MACD / ADX /      │                    │
 * │  Volume / ATR            │                    │
 * └──────────────────────────┴────────────────────┘
 * IndicatorSummaryPanel (table of all indicator values)
 * AI Analysis Panel
 * Tab panel: Overview | Indicators | Multi-Timeframe
 *
 * ANALYSIS ONLY — no order execution.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import AIAnalysisPanel from '../components/AIAnalysisPanel';
import DataFreshnessBar from '../components/DataFreshnessBar';
import DataUnavailable from '../components/DataUnavailable';
import IndicatorPanels from '../components/IndicatorPanels';
import IndicatorSummaryPanel from '../components/IndicatorSummaryPanel';
import RiskLevelsCard from '../components/RiskLevelsCard';
import ScoreBar from '../components/ScoreBar';
import SignalBadge from '../components/SignalBadge';
import LiveCandlestickChart from '../charts/LiveCandlestickChart';
import { useApi } from '../hooks/useApi';
import { useLivePrice } from '../hooks/useLivePrice';
import { fetchCandles, fetchMTF, fetchSignal, fetchModelStatus } from '../services/api';
import type { CandleData } from '../types';
import { formatPrice, regimeColor, signalColor } from '../utils/format';

// ── Constants ─────────────────────────────────────────────────────────────────

const TIMEFRAMES = [
  { value: '1m',  label: '1m' },
  { value: '5m',  label: '5m' },
  { value: '15m', label: '15m' },
  { value: '30m', label: '30m' },
  { value: '1h',  label: '1h' },
  { value: '4h',  label: '4h' },
  { value: '1d',  label: '1D' },
];

const OVERLAY_OPTIONS = [
  { key: 'ema9',           label: 'EMA9',   color: '#f59e0b' },
  { key: 'ema21',          label: 'EMA21',  color: '#8b5cf6' },
  { key: 'sma50',          label: 'SMA50',  color: '#06b6d4' },
  { key: 'sma200',         label: 'SMA200', color: '#f97316' },
  { key: 'bollingerBands', label: 'BB',     color: '#64748b' },
] as const;

// ── Component ─────────────────────────────────────────────────────────────────

export default function Analysis() {
  const { symbol = '' } = useParams<{ symbol: string }>();
  const navigate = useNavigate();
  const sym = symbol.toUpperCase();

  // ── UI state
  const [timeframe,  setTimeframe]  = useState('1d');
  const [activeTab,  setActiveTab]  = useState<'overview' | 'indicators' | 'mtf'>('overview');
  const [overlays,   setOverlays]   = useState({ ema9: true, ema21: true, sma50: false, sma200: false, bollingerBands: false });
  const [expanded,   setExpanded]   = useState(false);
  const [aiRequested, setAiRequested] = useState(false);

  // ── Fetch historical data
  const { data: candleData, loading: candleLoading, error: candleError } = useApi(
    () => fetchCandles(sym, timeframe, timeframe === '1d' ? 365 : 30),
    [sym, timeframe],
  );

  const { data: signal, loading: sigLoading, error: sigError, refetch: refetchSignal } = useApi(
    () => fetchSignal(sym, timeframe, false),
    [sym, timeframe],
  );

  const { data: modelStatus } = useApi(
    () => fetchModelStatus(sym, timeframe),
    [sym, timeframe],
    { interval: 10000 },
  );

  const { data: signalWithAI, loading: aiLoading } = useApi(
    () => fetchSignal(sym, timeframe, true),
    [sym, timeframe, aiRequested],
    { autoFetch: aiRequested },
  );

  const { data: mtf } = useApi(
    () => fetchMTF(sym),
    [sym],
    { autoFetch: activeTab === 'mtf' },
  );

  // ── Live price via SSE
  const marketIsOpen = true; // SSE endpoint itself checks market state
  const { ltp, changePct, liveCandle, closedCandles, lastTickIST, lastTickAgeSeconds, isStale, sseStatus } = useLivePrice(sym, timeframe, marketIsOpen);

  // ── Build display candles: historical + live updates
  const displayCandles = useMemo<CandleData[]>(() => {
    const base = candleData?.candles ?? [];
    // Append any closed candles from SSE that aren't already in historical
    const merged = [...base];
    for (const cc of closedCandles) {
      const exists = merged.some(c => {
        const ct = new Date(c.timestamp).getTime();
        const lt = new Date(cc.timestamp).getTime();
        return Math.abs(ct - lt) < 60_000;
      });
      if (!exists) merged.push(cc);
    }
    // Sort oldest first
    merged.sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime());
    return merged;
  }, [candleData, closedCandles]);

  // ── Signal markers (from current signal result)
  const signalMarkers = useMemo(() => {
    if (!signal || signal.signal === 'NO_TRADE') return [];
    const ts = signal.timestamp ? new Date(signal.timestamp).getTime() / 1000 : Date.now() / 1000;
    return [{
      time: Math.floor(ts),
      signal: signal.signal,
      price: signal.indicators?.ltp ?? 0,
      confidence: signal.confidence,
      opportunity_score: signal.opportunity_score,
    }];
  }, [signal]);

  // ── Data freshness status
  const dataFreshnessStatus = useMemo<'LIVE' | 'CONNECTING' | 'STALE' | 'DISCONNECTED' | 'CLOSED' | 'NO_DATA'>(() => {
    if (candleError?.startsWith('DATA_UNAVAILABLE')) return 'NO_DATA';
    if (isStale) return 'STALE';
    if (sseStatus === 'LIVE' && ltp != null) return 'LIVE';
    if (sseStatus === 'CONNECTING') return 'CONNECTING';
    if (sseStatus === 'DISCONNECTED') return 'DISCONNECTED';
    return 'NO_DATA';
  }, [sseStatus, ltp, isStale, candleError]);

  // ── Effective LTP: live > signal engine > null
  const effectiveLTP = ltp ?? signal?.indicators?.ltp;
  const effectiveChange = changePct;

  // ── Toggle overlay
  const toggleOverlay = (key: keyof typeof overlays) => {
    setOverlays(prev => ({ ...prev, [key]: !prev[key] }));
  };

  // ── Reload signal when candle closes (live candle finalised)
  const lastClosedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!closedCandles.length) return;
    const latest = closedCandles[closedCandles.length - 1].timestamp;
    if (latest !== lastClosedRef.current && !isStale) {
      lastClosedRef.current = latest;
      // Re-run signal on completed candle (not intrabar to avoid repainting history)
      refetchSignal();
    }
  }, [closedCandles, isStale, refetchSignal]);

  const displaySignal = signalWithAI ?? signal;
  const loading = candleLoading || sigLoading;
  const error   = candleError ?? sigError;

  return (
    <div className="space-y-3">
      {/* ── Data freshness bar ─────────────────────────────────────────── */}
      <DataFreshnessBar
        status={dataFreshnessStatus}
        symbol={sym}
        timeframe={timeframe}
        lastTickIST={lastTickIST}
        lastUpdateAgeSeconds={lastTickAgeSeconds}
        marketStatus={signal ? undefined : undefined}
        isStale={isStale}
      />

      <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-700 bg-slate-800/60 px-3 py-2 text-[11px]">
        <span className="text-slate-500">Model lifecycle</span>
        <span className={modelStatus?.model_available ? 'text-emerald-400' : 'text-amber-300'}>
          {modelStatus?.model_available ? 'VALIDATED MODEL AVAILABLE' : (modelStatus?.status ?? 'CHECKING')}
        </span>
        {modelStatus?.error && <span className="text-slate-500">{modelStatus.error}</span>}
      </div>

      {/* ── Page header ───────────────────────────────────────────────── */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <button onClick={() => navigate(-1)} className="text-xs text-slate-500 hover:text-slate-300 mb-1 flex items-center gap-1">
            ← Back
          </button>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-slate-100">{sym}</h1>
            {effectiveLTP != null && (
              <span className="text-xl font-bold font-mono text-slate-100">{formatPrice(effectiveLTP)}</span>
            )}
            {effectiveChange != null && (
              <span className={`text-sm font-semibold ${effectiveChange >= 0 ? 'text-green-400' : 'text-red-400'}`}>
                {effectiveChange >= 0 ? '+' : ''}{effectiveChange.toFixed(2)}%
              </span>
            )}
            {ltp != null && sseStatus === 'LIVE' && (
              <span className="text-xs bg-green-500/20 text-green-400 px-1.5 py-0.5 rounded font-semibold">● LIVE</span>
            )}
          </div>
          {displaySignal?.regime && (
            <p className={`text-sm mt-0.5 ${regimeColor(displaySignal.regime)}`}>
              {displaySignal.regime.replace(/_/g, ' ')} · {displaySignal.trend?.replace(/_/g, ' ')}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {/* Timeframe */}
          <div className="flex rounded-lg overflow-hidden border border-slate-700">
            {TIMEFRAMES.map(tf => (
              <button key={tf.value} onClick={() => setTimeframe(tf.value)}
                className={`px-2.5 py-1.5 text-xs font-medium transition-colors ${timeframe === tf.value ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-400 hover:bg-slate-700'}`}>
                {tf.label}
              </button>
            ))}
          </div>

          {/* AI analysis */}
          <button
            onClick={() => { setAiRequested(true); }}
            disabled={aiLoading}
            className="px-3 py-1.5 text-xs bg-blue-600/20 border border-blue-500/40 rounded-lg text-blue-400 hover:bg-blue-600/30 disabled:opacity-50 transition-colors">
            {aiLoading ? '⏳ Analysing…' : '🤖 AI Analysis'}
          </button>

          {/* Refresh signal */}
          <button onClick={refetchSignal} disabled={isStale}
            className="px-3 py-1.5 text-xs bg-slate-800 border border-slate-700 rounded-lg text-slate-400 hover:text-slate-200 disabled:opacity-40 transition-colors">
            ↻ Refresh
          </button>

          {/* Options */}
          <button onClick={() => navigate(`/options/${sym}`)}
            className="px-3 py-1.5 text-xs bg-purple-600/20 border border-purple-500/40 rounded-lg text-purple-400 hover:bg-purple-600/30 transition-colors">
            📊 Options
          </button>
        </div>
      </div>

      {/* ── Error state ───────────────────────────────────────────────── */}
      {error && <DataUnavailable message={error} />}

      {/* ── Main content ─────────────────────────────────────────────── */}
      {!error && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">

          {/* ── Left: Chart + Indicator panels ─────────────────────── */}
          <div className="lg:col-span-2 space-y-0">

            {/* Overlay toggles */}
            <div className="flex items-center gap-1 flex-wrap mb-2">
              <span className="text-xs text-slate-500 mr-1">Overlays:</span>
              {OVERLAY_OPTIONS.map(o => (
                <button key={o.key} onClick={() => toggleOverlay(o.key as keyof typeof overlays)}
                  className={`px-2 py-0.5 text-xs rounded transition-colors border ${overlays[o.key as keyof typeof overlays] ? 'border-transparent text-white' : 'border-slate-700 text-slate-500 bg-slate-800'}`}
                  style={overlays[o.key as keyof typeof overlays] ? { background: o.color + '33', borderColor: o.color, color: o.color } : {}}>
                  {o.label}
                </button>
              ))}
            </div>

            {/* Candlestick chart */}
            <div className="bg-slate-800 border border-slate-700 rounded-t-xl overflow-hidden p-3">
              {loading && !displayCandles.length ? (
                <div className="flex items-center justify-center h-96 text-slate-500 animate-pulse">Loading chart…</div>
              ) : (
                <LiveCandlestickChart
                  candles={displayCandles}
                  indicators={displaySignal?.indicators}
                  riskLevels={displaySignal?.risk_levels}
                  signalMarkers={signalMarkers}
                  liveCandle={liveCandle}
                  overlays={overlays}
                  symbol={sym}
                  timeframe={timeframe}
                  height={380}
                  isStale={isStale}
                />
              )}
            </div>

            {/* Indicator sub-panels */}
            <IndicatorPanels
              indicators={displaySignal?.indicators}
              visiblePanels={{ rsi: true, macd: true, adx: true, volume: true, atr: true }}
            />

            {/* Indicator summary table */}
            <div className="mt-3">
              <IndicatorSummaryPanel
                symbol={sym}
                timeframe={timeframe}
                ltp={effectiveLTP}
                indicators={displaySignal?.indicators}
                xgboost={displaySignal?.ml_prediction}
                expanded={expanded}
                onToggleExpand={() => setExpanded(e => !e)}
              />
            </div>

            {/* Tab panel */}
            <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden mt-3">
              <div className="flex border-b border-slate-700">
                {(['overview', 'indicators', 'mtf'] as const).map(tab => (
                  <button key={tab} onClick={() => setActiveTab(tab)}
                    className={`px-4 py-2.5 text-xs font-medium capitalize transition-colors ${activeTab === tab ? 'bg-slate-700 text-slate-100' : 'text-slate-500 hover:text-slate-300'}`}>
                    {tab === 'mtf' ? 'Multi-Timeframe' : tab}
                  </button>
                ))}
              </div>
              <div className="p-4">
                {activeTab === 'overview' && displaySignal && (
                  <div className="space-y-4">
                    {displaySignal.reasons.length > 0 && (
                      <div>
                        <h4 className="text-xs font-semibold text-green-400 uppercase tracking-wider mb-2">Supporting Evidence</h4>
                        <ul className="space-y-1">
                          {displaySignal.reasons.map((r, i) => <li key={i} className="text-xs text-slate-400 flex items-start gap-2"><span className="text-green-500">✓</span>{r}</li>)}
                        </ul>
                      </div>
                    )}
                    {displaySignal.risks.length > 0 && (
                      <div>
                        <h4 className="text-xs font-semibold text-amber-400 uppercase tracking-wider mb-2">Key Risks</h4>
                        <ul className="space-y-1">
                          {displaySignal.risks.map((r, i) => <li key={i} className="text-xs text-slate-400 flex items-start gap-2"><span className="text-amber-500">⚠</span>{r}</li>)}
                        </ul>
                      </div>
                    )}
                    {displaySignal.invalidation && (
                      <div className="bg-red-900/20 border border-red-700/30 rounded-lg p-3">
                        <h4 className="text-xs font-semibold text-red-400 mb-1">Invalidation</h4>
                        <p className="text-xs text-slate-400">{displaySignal.invalidation}</p>
                      </div>
                    )}
                    {displaySignal.no_trade_reason && (
                      <div className="bg-slate-700 rounded-lg p-3">
                        <p className="text-xs text-slate-400">NO TRADE: {displaySignal.no_trade_reason}</p>
                      </div>
                    )}
                  </div>
                )}

                {activeTab === 'indicators' && (
                  <IndicatorSummaryPanel
                    symbol={sym} timeframe={timeframe} ltp={effectiveLTP}
                    indicators={displaySignal?.indicators} xgboost={displaySignal?.ml_prediction}
                    expanded={true}
                  />
                )}

                {activeTab === 'mtf' && (
                  <div>
                    {!mtf ? <div className="text-sm text-slate-500 py-4 text-center">Loading multi-timeframe analysis…</div> : (
                      <div className="space-y-3">
                        <div className="flex items-center justify-between">
                          <span className="text-xs text-slate-500">Overall Confirmation</span>
                          <span className={`text-sm font-bold ${mtf.overall_confirmation === 'STRONG' ? 'text-green-400' : mtf.overall_confirmation === 'MODERATE' ? 'text-amber-400' : mtf.overall_confirmation === 'CONFLICTING' ? 'text-red-400' : 'text-slate-400'}`}>
                            {mtf.overall_confirmation}
                          </span>
                        </div>
                        {mtf.timeframes.map(tf => (
                          <div key={tf.timeframe} className="flex items-center justify-between py-2 border-b border-slate-700/50">
                            <span className="text-xs font-mono text-slate-400 w-10">{tf.timeframe}</span>
                            <span className={`text-xs ${signalColor(tf.signal)}`}>{tf.trend?.replace(/_/g, ' ')}</span>
                            <SignalBadge signal={tf.signal} size="sm" />
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* AI explanation */}
            {displaySignal?.ai_analysis && (
              <div className="mt-3">
                <AIAnalysisPanel analysis={displaySignal.ai_analysis} loading={aiLoading} />
              </div>
            )}
          </div>

          {/* ── Right sidebar ──────────────────────────────────────── */}
          <div className="space-y-4">

            {/* Signal card */}
            {displaySignal && (
              <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
                <div className="flex items-center justify-between mb-3">
                  <div>
                    <div className="text-xs text-slate-500 mb-0.5">Signal</div>
                    <SignalBadge signal={displaySignal.signal} size="lg" />
                    {displaySignal.signal !== displaySignal.original_signal && (
                      <div className="text-xs text-slate-500 mt-1">
                        Engine: <span className={signalColor(displaySignal.original_signal)}>{displaySignal.original_signal}</span>
                        <span className="ml-1 text-slate-600">(filtered by threshold)</span>
                      </div>
                    )}
                  </div>
                  <div className="text-right">
                    <div className="text-2xl font-bold font-mono text-slate-100">{formatPrice(effectiveLTP)}</div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      {ltp && sseStatus === 'LIVE' ? '● Live price' : 'Last known price'}
                    </div>
                  </div>
                </div>
                <div className="space-y-2">
                  <ScoreBar label="Opportunity Score" value={displaySignal.opportunity_score} suffix="/100" />
                  <ScoreBar label="Confidence" value={displaySignal.confidence} suffix="%" />
                </div>
                <div className="mt-3 text-xs text-amber-300">{displaySignal.validation_status || 'UNVALIDATED - research only'}</div>
                <div className="mt-1 text-xs text-slate-400">Data as of: {displaySignal.data_as_of || 'unknown'} · Freshness: {displaySignal.freshness_status || 'unknown'}</div>
                {displaySignal.signal === 'NO_TRADE' && (displaySignal.failed_conditions || displaySignal.reasons || []).length > 0 &&
                  <ul className="mt-2 list-disc pl-4 text-xs text-amber-200">{(displaySignal.failed_conditions || displaySignal.reasons || []).map((reason: string, i: number) => <li key={`${i}-${reason}`}>{reason}</li>)}</ul>}
                <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                  <div className="flex justify-between">
                    <span className="text-slate-500">Regime</span>
                    <span className={`font-semibold ${regimeColor(displaySignal.regime)}`}>{displaySignal.regime?.replace(/_/g, ' ')}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Data</span>
                    <span className={`font-semibold ${displaySignal.data_quality === 'OK' ? 'text-green-400' : 'text-amber-400'}`}>{displaySignal.data_quality}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">ADX</span>
                    <span className="font-mono text-slate-300">{displaySignal.indicators?.adx?.toFixed(1) ?? '—'}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">RSI</span>
                    <span className="font-mono text-slate-300">{displaySignal.indicators?.rsi?.toFixed(1) ?? '—'}</span>
                  </div>
                </div>
                {isStale && (
                  <div className="mt-2 text-xs text-amber-400 bg-amber-900/20 rounded p-2">
                    ⚠ Signal paused — market data is stale
                  </div>
                )}
              </div>
            )}

            {/* Risk levels */}
            {displaySignal?.risk_levels && <RiskLevelsCard levels={displaySignal.risk_levels} />}

            {/* ML probabilities */}
            {displaySignal?.ml_prediction?.model_available && (
              <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
                <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-3">XGBoost Model</h3>
                {[
                  { label: 'UP',      val: displaySignal.ml_prediction.up_probability,      color: 'bg-green-500' },
                  { label: 'DOWN',    val: displaySignal.ml_prediction.down_probability,    color: 'bg-red-500' },
                  { label: 'NEUTRAL', val: displaySignal.ml_prediction.neutral_probability, color: 'bg-slate-500' },
                ].map(({ label, val, color }) => (
                  <div key={label} className="space-y-1 mb-2">
                    <div className="flex justify-between text-xs">
                      <span className="text-slate-400">{label}</span>
                      <span className="font-mono text-slate-300">{val != null ? `${(val * 100).toFixed(1)}%` : '—'}</span>
                    </div>
                    <div className="h-1.5 bg-slate-700 rounded-full">
                      <div className={`h-full rounded-full ${color}`} style={{ width: `${(val ?? 0) * 100}%` }} />
                    </div>
                  </div>
                ))}
                <p className="text-xs text-slate-600 italic mt-2">Model confidence ≠ probability of profit.</p>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Legal disclaimer */}
      <div className="text-xs text-slate-600 text-center py-2 border-t border-slate-800">
        Analysis only — this platform does not place, modify, or cancel trades. No signal guarantees profit.
      </div>
    </div>
  );
}

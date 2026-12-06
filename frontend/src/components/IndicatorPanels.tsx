/**
 * Indicator sub-panels rendered below the main candlestick chart.
 * Uses Recharts for simple line/bar charts for RSI, MACD, ADX, Volume.
 *
 * Each panel shows the indicator that the signal engine actually uses.
 * Values are sourced from the same indicator dict returned by the backend
 * signal endpoint — guaranteeing consistency between chart and signal.
 */
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { TechnicalIndicators } from '../types';
import { formatNumber } from '../utils/format';

interface CandlePoint {
  time: string;
  rsi?: number;
  macd?: number;
  macd_signal?: number;
  macd_histogram?: number;
  adx?: number;
  plus_di?: number;
  minus_di?: number;
  volume?: number;
  volume_ma?: number;
  atr?: number;
}

interface Props {
  /** Per-candle series from historical data. At minimum pass an array of {time} points. */
  series?: CandlePoint[];
  /** Latest snapshot from the signal engine (terminal values). */
  indicators?: Partial<TechnicalIndicators>;
  visiblePanels?: {
    rsi?: boolean;
    macd?: boolean;
    adx?: boolean;
    volume?: boolean;
    atr?: boolean;
  };
}

const PANEL_HEIGHT = 100;

const miniTooltip = {
  contentStyle: {
    background: '#1e293b', border: '1px solid #334155',
    borderRadius: '6px', fontSize: '10px', color: '#cbd5e1',
  },
};

// ── RSI Panel ─────────────────────────────────────────────────────────────────
function RSIPanel({ series, current }: { series: CandlePoint[]; current?: number | null }) {
  return (
    <div className="bg-slate-800/60 border-t border-slate-700/50 pt-1">
      <div className="flex items-center gap-2 px-2 pb-0.5">
        <span className="text-xs font-semibold text-slate-400">RSI (14)</span>
        {current != null && (
          <span className={`text-xs font-mono font-bold ${current > 70 ? 'text-red-400' : current < 30 ? 'text-green-400' : 'text-slate-200'}`}>
            {current.toFixed(1)}
            <span className="text-slate-500 font-normal ml-1">
              {current > 70 ? 'Overbought' : current < 30 ? 'Oversold' : 'Neutral'}
            </span>
          </span>
        )}
      </div>
      <ResponsiveContainer width="100%" height={PANEL_HEIGHT}>
        <ComposedChart data={series} margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="2 2" stroke="#1e293b" />
          <XAxis dataKey="time" hide />
          <YAxis domain={[0, 100]} tick={{ fontSize: 9, fill: '#64748b' }} tickLine={false} width={28}
            ticks={[30, 50, 70]} />
          <Tooltip {...miniTooltip} formatter={(v: number) => [v.toFixed(1), 'RSI']} />
          <ReferenceLine y={70} stroke="#ef4444" strokeDasharray="3 3" strokeWidth={0.8} />
          <ReferenceLine y={50} stroke="#475569" strokeDasharray="3 3" strokeWidth={0.8} />
          <ReferenceLine y={30} stroke="#22c55e" strokeDasharray="3 3" strokeWidth={0.8} />
          <Line type="monotone" dataKey="rsi" stroke="#a78bfa" dot={false} strokeWidth={1.5} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── MACD Panel ────────────────────────────────────────────────────────────────
function MACDPanel({ series, indicators }: { series: CandlePoint[]; indicators?: Partial<TechnicalIndicators> }) {
  const hist = indicators?.macd_histogram;
  const macdVal = indicators?.macd;
  const sigVal  = indicators?.macd_signal;
  return (
    <div className="bg-slate-800/60 border-t border-slate-700/50 pt-1">
      <div className="flex items-center gap-3 px-2 pb-0.5">
        <span className="text-xs font-semibold text-slate-400">MACD (12,26,9)</span>
        {macdVal != null && <span className="text-xs font-mono text-blue-300">MACD {macdVal.toFixed(2)}</span>}
        {sigVal  != null && <span className="text-xs font-mono text-orange-300">Sig {sigVal.toFixed(2)}</span>}
        {hist    != null && (
          <span className={`text-xs font-mono font-bold ${hist >= 0 ? 'text-green-400' : 'text-red-400'}`}>
            Hist {hist.toFixed(2)}
          </span>
        )}
      </div>
      <ResponsiveContainer width="100%" height={PANEL_HEIGHT}>
        <ComposedChart data={series} margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="2 2" stroke="#1e293b" />
          <XAxis dataKey="time" hide />
          <YAxis tick={{ fontSize: 9, fill: '#64748b' }} tickLine={false} width={36} tickFormatter={v => v.toFixed(0)} />
          <Tooltip {...miniTooltip} formatter={(v: number) => [v.toFixed(2), '']} />
          <ReferenceLine y={0} stroke="#475569" strokeWidth={0.8} />
          <Bar dataKey="macd_histogram" isAnimationActive={false}
            shape={(props: unknown) => {
              const p = props as { x: number; y: number; width: number; height: number; value: number };
              const { x, y, width, height, value } = p;
              return <rect x={x} y={y} width={Math.max(width, 1)} height={Math.abs(height)} fill={value >= 0 ? '#22c55e' : '#ef4444'} opacity={0.7} />;
            }} />
          <Line type="monotone" dataKey="macd"        stroke="#3b82f6" dot={false} strokeWidth={1.2} isAnimationActive={false} />
          <Line type="monotone" dataKey="macd_signal" stroke="#f97316" dot={false} strokeWidth={1.2} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── ADX Panel ─────────────────────────────────────────────────────────────────
function ADXPanel({ series, indicators }: { series: CandlePoint[]; indicators?: Partial<TechnicalIndicators> }) {
  const adx = indicators?.adx;
  const strength = adx == null ? '' : adx > 30 ? 'Strong' : adx > 20 ? 'Moderate' : 'Weak';
  return (
    <div className="bg-slate-800/60 border-t border-slate-700/50 pt-1">
      <div className="flex items-center gap-3 px-2 pb-0.5">
        <span className="text-xs font-semibold text-slate-400">ADX (14)</span>
        {adx != null && (
          <span className={`text-xs font-mono font-bold ${adx > 30 ? 'text-green-400' : adx > 20 ? 'text-amber-400' : 'text-slate-400'}`}>
            {adx.toFixed(1)} <span className="font-normal text-slate-500">{strength} trend</span>
          </span>
        )}
        {indicators?.plus_di != null && <span className="text-xs font-mono text-green-400">+DI {indicators.plus_di.toFixed(1)}</span>}
        {indicators?.minus_di != null && <span className="text-xs font-mono text-red-400">-DI {indicators.minus_di.toFixed(1)}</span>}
      </div>
      <ResponsiveContainer width="100%" height={PANEL_HEIGHT}>
        <ComposedChart data={series} margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="2 2" stroke="#1e293b" />
          <XAxis dataKey="time" hide />
          <YAxis domain={[0, 'auto']} tick={{ fontSize: 9, fill: '#64748b' }} tickLine={false} width={28} />
          <Tooltip {...miniTooltip} formatter={(v: number) => [v.toFixed(1), '']} />
          <ReferenceLine y={20} stroke="#475569" strokeDasharray="3 3" strokeWidth={0.8} />
          <ReferenceLine y={30} stroke="#64748b" strokeDasharray="3 3" strokeWidth={0.8} />
          <Line type="monotone" dataKey="adx"      stroke="#a78bfa" dot={false} strokeWidth={1.5} isAnimationActive={false} />
          <Line type="monotone" dataKey="plus_di"  stroke="#22c55e" dot={false} strokeWidth={1}   isAnimationActive={false} />
          <Line type="monotone" dataKey="minus_di" stroke="#ef4444" dot={false} strokeWidth={1}   isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── Volume Panel ──────────────────────────────────────────────────────────────
function VolumePanel({ series, indicators }: { series: CandlePoint[]; indicators?: Partial<TechnicalIndicators> }) {
  const vr = indicators?.volume_ratio;
  return (
    <div className="bg-slate-800/60 border-t border-slate-700/50 pt-1">
      <div className="flex items-center gap-3 px-2 pb-0.5">
        <span className="text-xs font-semibold text-slate-400">Volume</span>
        {vr != null && (
          <span className={`text-xs font-mono font-bold ${vr >= 1.3 ? 'text-blue-400' : vr < 0.7 ? 'text-slate-500' : 'text-slate-300'}`}>
            Ratio {vr.toFixed(2)}x <span className="font-normal text-slate-500">{vr >= 1.3 ? 'Above avg' : vr < 0.7 ? 'Below avg' : 'Average'}</span>
          </span>
        )}
      </div>
      <ResponsiveContainer width="100%" height={PANEL_HEIGHT}>
        <ComposedChart data={series} margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="2 2" stroke="#1e293b" />
          <XAxis dataKey="time" hide />
          <YAxis tick={{ fontSize: 9, fill: '#64748b' }} tickLine={false} width={44}
            tickFormatter={v => v >= 1e6 ? `${(v/1e6).toFixed(1)}M` : v >= 1e3 ? `${(v/1e3).toFixed(0)}K` : String(v)} />
          <Tooltip {...miniTooltip} formatter={(v: number) => [v.toLocaleString('en-IN'), '']} />
          <Bar dataKey="volume" fill="#3b82f6" opacity={0.5} isAnimationActive={false} />
          <Line type="monotone" dataKey="volume_ma" stroke="#f59e0b" dot={false} strokeWidth={1.2} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── ATR compact strip ─────────────────────────────────────────────────────────
function ATRStrip({ indicators }: { indicators?: Partial<TechnicalIndicators> }) {
  const atr = indicators?.atr;
  const vol = indicators?.volatility;
  if (atr == null && vol == null) return null;
  return (
    <div className="bg-slate-800/60 border-t border-slate-700/50 px-3 py-1.5 flex items-center gap-4 text-xs">
      <span className="text-slate-400 font-semibold">ATR (14)</span>
      {atr != null && <span className="font-mono text-slate-200">{formatNumber(atr, 2)} <span className="text-slate-500">pts volatility</span></span>}
      {vol != null && <span className="font-mono text-slate-400">Annualised vol {(vol * 100).toFixed(1)}%</span>}
      <span className="text-slate-600 italic text-xs">ATR measures volatility, not direction</span>
    </div>
  );
}

// ── Master export ─────────────────────────────────────────────────────────────
export default function IndicatorPanels({ series = [], indicators, visiblePanels = { rsi: true, macd: true, adx: true, volume: true, atr: true } }: Props) {
  return (
    <div className="rounded-b-xl overflow-hidden border-x border-b border-slate-700">
      {visiblePanels.rsi    && <RSIPanel    series={series} current={indicators?.rsi} />}
      {visiblePanels.macd   && <MACDPanel   series={series} indicators={indicators} />}
      {visiblePanels.adx    && <ADXPanel    series={series} indicators={indicators} />}
      {visiblePanels.volume && <VolumePanel series={series} indicators={indicators} />}
      {visiblePanels.atr    && <ATRStrip    indicators={indicators} />}
    </div>
  );
}

export { RSIPanel, MACDPanel, ADXPanel, VolumePanel, ATRStrip };

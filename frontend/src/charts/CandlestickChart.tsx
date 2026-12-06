/**
 * Legacy Recharts chart — kept for fallback use.
 * The main analysis page now uses LiveCandlestickChart (TradingView Lightweight Charts).
 * This component renders a close-price line with EMA/S&R reference lines.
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
import type { CandleData, TechnicalIndicators } from '../types';
import { formatPrice } from '../utils/format';

interface Props {
  candles: CandleData[];
  indicators?: Partial<TechnicalIndicators>;
  height?: number;
}

const CustomTooltip = ({ active, payload }: { active?: boolean; payload?: Array<{ payload: CandleData }> }) => {
  if (!active || !payload?.[0]) return null;
  const d = payload[0].payload;
  return (
    <div className="bg-slate-800 border border-slate-600 rounded-lg p-3 text-xs shadow-xl">
      <div className="text-slate-400 mb-1">{new Date(d.timestamp).toLocaleDateString('en-IN')}</div>
      <div className="grid grid-cols-2 gap-x-4 gap-y-0.5">
        <span className="text-slate-500">Open</span><span className="text-slate-200 font-mono">{formatPrice(d.open)}</span>
        <span className="text-slate-500">High</span><span className="text-green-400 font-mono">{formatPrice(d.high)}</span>
        <span className="text-slate-500">Low</span><span className="text-red-400 font-mono">{formatPrice(d.low)}</span>
        <span className="text-slate-500">Close</span><span className="text-slate-200 font-mono">{formatPrice(d.close)}</span>
        <span className="text-slate-500">Vol</span><span className="text-blue-400 font-mono">{d.volume?.toLocaleString()}</span>
      </div>
    </div>
  );
};

export default function CandlestickChart({ candles, indicators, height = 400 }: Props) {
  if (!candles?.length) {
    return (
      <div className="flex items-center justify-center h-48 text-slate-500 text-sm">
        No chart data available
      </div>
    );
  }

  const display = candles.slice(-120).map(c => ({
    ...c,
    date: new Date(c.timestamp).toLocaleDateString('en-IN', { day: '2-digit', month: 'short' }),
  }));

  return (
    <div className="space-y-1">
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={display} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} interval="preserveStartEnd" />
          <YAxis domain={['auto', 'auto']} tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false}
            tickFormatter={v => `₹${v.toLocaleString('en-IN')}`} width={70} />
          <Tooltip content={<CustomTooltip />} />
          <Bar dataKey="close" fill="#3b82f6" opacity={0} barSize={8} />
          {indicators?.ema9 && (
            <ReferenceLine y={indicators.ema9} stroke="#f59e0b" strokeDasharray="4 4" strokeWidth={1.5}
              label={{ value: 'EMA9', position: 'right', fontSize: 9, fill: '#f59e0b' }} />
          )}
          {indicators?.ema21 && (
            <ReferenceLine y={indicators.ema21} stroke="#8b5cf6" strokeDasharray="4 4" strokeWidth={1.5}
              label={{ value: 'EMA21', position: 'right', fontSize: 9, fill: '#8b5cf6' }} />
          )}
          {indicators?.support && (
            <ReferenceLine y={indicators.support} stroke="#22c55e" strokeDasharray="6 3" strokeWidth={1}
              label={{ value: 'S', position: 'right', fontSize: 9, fill: '#22c55e' }} />
          )}
          {indicators?.resistance && (
            <ReferenceLine y={indicators.resistance} stroke="#ef4444" strokeDasharray="6 3" strokeWidth={1}
              label={{ value: 'R', position: 'right', fontSize: 9, fill: '#ef4444' }} />
          )}
          <Line type="monotone" dataKey="close" stroke="#3b82f6" dot={false} strokeWidth={1.5} name="Price" />
        </ComposedChart>
      </ResponsiveContainer>
      <ResponsiveContainer width="100%" height={80}>
        <ComposedChart data={display} margin={{ top: 0, right: 10, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis dataKey="date" hide />
          <YAxis tick={{ fontSize: 9, fill: '#64748b' }} tickLine={false} width={70}
            tickFormatter={v => v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : `${(v / 1e3).toFixed(0)}K`} />
          <Bar dataKey="volume" fill="#3b82f6" opacity={0.5} barSize={3} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

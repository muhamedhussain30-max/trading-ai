/**
 * Compact indicator summary panel.
 * Shows every indicator used by the signal engine in a table.
 * Values come from the same calculation the signal engine used — no separate
 * chart-side calculation.
 */
import type { TechnicalIndicators, XGBoostPrediction } from '../types';
import { formatNumber, formatPrice } from '../utils/format';

interface Props {
  symbol?: string;
  timeframe?: string;
  ltp?: number | null;
  indicators?: Partial<TechnicalIndicators>;
  xgboost?: XGBoostPrediction | null;
  expanded?: boolean;
  onToggleExpand?: () => void;
}

interface Row {
  indicator: string;
  value: string | null;
  interpretation: string;
  highlight?: 'bullish' | 'bearish' | 'neutral' | 'warning';
}

function buildRows(ind: Partial<TechnicalIndicators>, ltp?: number | null): Row[] {
  const rows: Row[] = [];

  // EMA9
  if (ind.ema9 != null) {
    const above = ltp != null && ltp > ind.ema9;
    rows.push({ indicator: 'EMA 9', value: formatPrice(ind.ema9), interpretation: above ? 'Price above EMA9' : 'Price below EMA9', highlight: above ? 'bullish' : 'bearish' });
  }
  // EMA21
  if (ind.ema21 != null) {
    const above = ltp != null && ltp > ind.ema21;
    rows.push({ indicator: 'EMA 21', value: formatPrice(ind.ema21), interpretation: above ? 'Price above EMA21' : 'Price below EMA21', highlight: above ? 'bullish' : 'bearish' });
  }
  // SMA50
  if (ind.sma50 != null) {
    const above = ltp != null && ltp > ind.sma50;
    rows.push({ indicator: 'SMA 50', value: formatPrice(ind.sma50), interpretation: above ? 'Medium-term bullish' : 'Medium-term bearish', highlight: above ? 'bullish' : 'bearish' });
  }
  // SMA200
  if (ind.sma200 != null) {
    const above = ltp != null && ltp > ind.sma200;
    rows.push({ indicator: 'SMA 200', value: formatPrice(ind.sma200), interpretation: above ? 'Long-term uptrend' : 'Long-term downtrend', highlight: above ? 'bullish' : 'bearish' });
  }
  // RSI
  if (ind.rsi != null) {
    const h: Row['highlight'] = ind.rsi > 70 ? 'warning' : ind.rsi > 55 ? 'bullish' : ind.rsi < 30 ? 'warning' : ind.rsi < 45 ? 'bearish' : 'neutral';
    const interp = ind.rsi > 70 ? 'Overbought' : ind.rsi > 55 ? 'Bullish momentum' : ind.rsi < 30 ? 'Oversold' : ind.rsi < 45 ? 'Bearish momentum' : 'Neutral';
    rows.push({ indicator: 'RSI (14)', value: formatNumber(ind.rsi, 1), interpretation: interp, highlight: h });
  }
  // MACD histogram
  if (ind.macd_histogram != null) {
    const bull = ind.macd_histogram > 0;
    rows.push({ indicator: 'MACD Hist', value: formatNumber(ind.macd_histogram, 2), interpretation: bull ? 'Bullish momentum' : 'Bearish momentum', highlight: bull ? 'bullish' : 'bearish' });
  }
  // ADX
  if (ind.adx != null) {
    const h: Row['highlight'] = ind.adx > 30 ? 'bullish' : ind.adx > 20 ? 'neutral' : 'warning';
    const interp = ind.adx > 30 ? 'Strong trend' : ind.adx > 20 ? 'Moderate trend' : 'Weak / no trend';
    rows.push({ indicator: 'ADX (14)', value: formatNumber(ind.adx, 1), interpretation: interp, highlight: h });
  }
  // ATR
  if (ind.atr != null) {
    rows.push({ indicator: 'ATR (14)', value: formatNumber(ind.atr, 2), interpretation: 'Volatility (pts)', highlight: 'neutral' });
  }
  // Volume ratio
  if (ind.volume_ratio != null) {
    const h: Row['highlight'] = ind.volume_ratio >= 1.3 ? 'bullish' : ind.volume_ratio < 0.7 ? 'bearish' : 'neutral';
    rows.push({ indicator: 'Vol ratio', value: `${ind.volume_ratio.toFixed(2)}x`, interpretation: ind.volume_ratio >= 1.3 ? 'Above average' : ind.volume_ratio < 0.7 ? 'Below average' : 'Average', highlight: h });
  }
  // BB position
  if (ind.bb_position != null) {
    const pct = (ind.bb_position * 100).toFixed(0);
    const h: Row['highlight'] = ind.bb_position > 0.8 ? 'warning' : ind.bb_position < 0.2 ? 'warning' : 'neutral';
    rows.push({ indicator: 'BB position', value: `${pct}%`, interpretation: ind.bb_position > 0.8 ? 'Near upper band' : ind.bb_position < 0.2 ? 'Near lower band' : 'Mid-band', highlight: h });
  }
  return rows;
}

const highlightClass: Record<string, string> = {
  bullish: 'text-green-400',
  bearish: 'text-red-400',
  warning: 'text-amber-400',
  neutral: 'text-slate-400',
};

export default function IndicatorSummaryPanel({ symbol, timeframe, ltp, indicators, xgboost, expanded, onToggleExpand }: Props) {
  if (!indicators) return null;
  const rows = buildRows(indicators, ltp);
  const visible = expanded ? rows : rows.slice(0, 7);

  return (
    <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-slate-700">
        <div>
          <span className="text-xs font-semibold text-slate-300">Live Indicator Values</span>
          {symbol && timeframe && (
            <span className="ml-2 text-xs text-slate-500">{symbol} · {timeframe}</span>
          )}
        </div>
        {onToggleExpand && (
          <button onClick={onToggleExpand} className="text-xs text-slate-500 hover:text-slate-300 transition-colors">
            {expanded ? 'Show less ▲' : 'Show more ▼'}
          </button>
        )}
      </div>

      {/* LTP strip */}
      {ltp != null && (
        <div className="flex items-center gap-2 px-4 py-1.5 bg-slate-700/30 border-b border-slate-700/50">
          <span className="text-xs text-slate-500">LTP</span>
          <span className="text-sm font-bold font-mono text-slate-100">{formatPrice(ltp)}</span>
        </div>
      )}

      {/* Table */}
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-slate-700/50 text-slate-500">
            <th className="text-left py-1.5 px-4 font-medium">Indicator</th>
            <th className="text-right py-1.5 px-2 font-medium">Value</th>
            <th className="text-left py-1.5 px-3 font-medium">Interpretation</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((row, i) => (
            <tr key={i} className="border-b border-slate-700/30 hover:bg-slate-700/20 transition-colors">
              <td className="py-1.5 px-4 text-slate-400">{row.indicator}</td>
              <td className="py-1.5 px-2 text-right font-mono font-semibold text-slate-200">{row.value ?? '—'}</td>
              <td className={`py-1.5 px-3 ${highlightClass[row.highlight ?? 'neutral']}`}>{row.interpretation}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* XGBoost probabilities */}
      {xgboost?.model_available && (
        <div className="border-t border-slate-700/50 px-4 py-2">
          <div className="text-xs font-semibold text-slate-400 mb-1.5">XGBoost Direction Probabilities</div>
          <div className="flex gap-4">
            {[
              { label: 'UP', val: xgboost.up_probability,      color: 'bg-green-500' },
              { label: 'DOWN', val: xgboost.down_probability,  color: 'bg-red-500' },
              { label: 'NEUTRAL', val: xgboost.neutral_probability, color: 'bg-slate-500' },
            ].map(({ label, val, color }) => (
              <div key={label} className="flex-1 text-center">
                <div className="text-xs text-slate-500 mb-0.5">{label}</div>
                <div className="text-xs font-bold font-mono text-slate-200">{val != null ? `${(val * 100).toFixed(1)}%` : '—'}</div>
                <div className="h-1 rounded-full bg-slate-700 mt-1">
                  <div className={`h-full rounded-full ${color}`} style={{ width: `${(val ?? 0) * 100}%` }} />
                </div>
              </div>
            ))}
          </div>
          <p className="text-xs text-slate-600 italic mt-2">Model confidence ≠ probability of profit.</p>
        </div>
      )}
    </div>
  );
}

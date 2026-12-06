import type { TechnicalIndicators, XGBoostPrediction } from '../types';
import { formatNumber, formatPrice } from '../utils/format';

interface Props {
  indicators?: Partial<TechnicalIndicators>;
  xgboost?: XGBoostPrediction | null;
}

const Row = ({ label, value, color = 'text-slate-200' }: { label: string; value?: string; color?: string }) => (
  <div className="flex items-center justify-between py-1 border-b border-slate-700/50 last:border-0">
    <span className="text-xs text-slate-500">{label}</span>
    <span className={`text-xs font-mono font-semibold ${color}`}>{value ?? '—'}</span>
  </div>
);

export default function IndicatorPanel({ indicators: ind, xgboost }: Props) {
  if (!ind) return <div className="text-slate-500 text-sm p-4">No indicator data.</div>;

  const rsiColor = (ind.rsi ?? 50) > 70 ? 'text-red-400' : (ind.rsi ?? 50) < 30 ? 'text-green-400' : 'text-slate-200';
  const macdColor = (ind.macd_histogram ?? 0) > 0 ? 'text-green-400' : 'text-red-400';

  return (
    <div className="space-y-4">
      {/* Price levels */}
      <div>
        <h4 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Moving Averages</h4>
        <div className="bg-slate-800 rounded-lg p-3">
          <Row label="EMA 9" value={formatPrice(ind.ema9)} />
          <Row label="EMA 21" value={formatPrice(ind.ema21)} />
          <Row label="SMA 20" value={formatPrice(ind.sma20)} />
          <Row label="SMA 50" value={formatPrice(ind.sma50)} />
          <Row label="SMA 200" value={formatPrice(ind.sma200)} />
          {ind.vwap && <Row label="VWAP" value={formatPrice(ind.vwap)} color="text-blue-400" />}
        </div>
      </div>

      {/* Momentum */}
      <div>
        <h4 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Momentum</h4>
        <div className="bg-slate-800 rounded-lg p-3">
          <Row label="RSI (14)" value={formatNumber(ind.rsi, 1)} color={rsiColor} />
          <Row label="MACD" value={formatNumber(ind.macd, 2)} color={macdColor} />
          <Row label="MACD Signal" value={formatNumber(ind.macd_signal, 2)} />
          <Row label="MACD Histogram" value={formatNumber(ind.macd_histogram, 2)} color={macdColor} />
          <Row label="ADX" value={formatNumber(ind.adx, 1)} />
          <Row label="Momentum" value={formatNumber(ind.momentum, 2)} />
        </div>
      </div>

      {/* Volatility / Volume */}
      <div>
        <h4 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Volatility & Volume</h4>
        <div className="bg-slate-800 rounded-lg p-3">
          <Row label="ATR" value={formatNumber(ind.atr, 2)} />
          <Row label="BB Upper" value={formatPrice(ind.bb_upper)} />
          <Row label="BB Lower" value={formatPrice(ind.bb_lower)} />
          <Row label="BB Position" value={ind.bb_position != null ? `${(ind.bb_position * 100).toFixed(0)}%` : '—'} />
          <Row label="Volume Ratio" value={formatNumber(ind.volume_ratio, 2)} color={(ind.volume_ratio ?? 1) >= 1.2 ? 'text-blue-400' : 'text-slate-200'} />
          <Row label="Volatility" value={ind.volatility != null ? `${(ind.volatility * 100).toFixed(1)}%` : '—'} />
        </div>
      </div>

      {/* Support / Resistance */}
      <div>
        <h4 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Levels</h4>
        <div className="bg-slate-800 rounded-lg p-3">
          <Row label="Support" value={formatPrice(ind.support)} color="text-green-400" />
          <Row label="Resistance" value={formatPrice(ind.resistance)} color="text-red-400" />
          <Row label="Swing High" value={formatPrice(ind.swing_high)} />
          <Row label="Swing Low" value={formatPrice(ind.swing_low)} />
        </div>
      </div>

      {/* XGBoost */}
      {xgboost && (
        <div>
          <h4 className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">XGBoost Model</h4>
          <div className="bg-slate-800 rounded-lg p-3">
            {!xgboost.model_available ? (
              <p className="text-xs text-amber-400">Model unavailable — technical analysis only.</p>
            ) : (
              <>
                <Row label="Direction" value={xgboost.predicted_direction}
                  color={xgboost.predicted_direction === 'UP' ? 'text-green-400' : xgboost.predicted_direction === 'DOWN' ? 'text-red-400' : 'text-slate-400'} />
                <Row label="UP probability" value={xgboost.up_probability != null ? `${(xgboost.up_probability * 100).toFixed(1)}%` : '—'} color="text-green-400" />
                <Row label="DOWN probability" value={xgboost.down_probability != null ? `${(xgboost.down_probability * 100).toFixed(1)}%` : '—'} color="text-red-400" />
                <Row label="NEUTRAL probability" value={xgboost.neutral_probability != null ? `${(xgboost.neutral_probability * 100).toFixed(1)}%` : '—'} />
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

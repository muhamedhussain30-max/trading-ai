import type { RiskLevels } from '../types';
import { formatPrice, formatRR } from '../utils/format';

interface Props {
  levels?: RiskLevels | null;
  isOption?: boolean;
}

export default function RiskLevelsCard({ levels, isOption }: Props) {
  if (!levels?.entry) return null;

  return (
    <div className="bg-slate-800 rounded-xl p-4 border border-slate-700">
      <h3 className="text-sm font-semibold text-slate-300 mb-3">
        Risk / Reward Levels
        {isOption && <span className="ml-2 text-xs text-slate-500">(Option Premium)</span>}
      </h3>

      <div className="space-y-2">
        <div className="flex items-center justify-between bg-blue-900/20 rounded-lg px-3 py-2">
          <span className="text-xs text-blue-400 font-semibold">ENTRY</span>
          <span className="text-sm font-bold text-blue-300 font-mono">{formatPrice(levels.entry)}</span>
        </div>
        <div className="flex items-center justify-between bg-green-900/20 rounded-lg px-3 py-2">
          <span className="text-xs text-green-400 font-semibold">TARGET 1</span>
          <span className="text-sm font-bold text-green-300 font-mono">{formatPrice(levels.target1)}</span>
        </div>
        {levels.target2 && (
          <div className="flex items-center justify-between bg-green-900/10 rounded-lg px-3 py-2">
            <span className="text-xs text-green-500 font-semibold">TARGET 2</span>
            <span className="text-sm font-bold text-green-400 font-mono">{formatPrice(levels.target2)}</span>
          </div>
        )}
        <div className="flex items-center justify-between bg-red-900/20 rounded-lg px-3 py-2">
          <span className="text-xs text-red-400 font-semibold">STOP LOSS</span>
          <span className="text-sm font-bold text-red-300 font-mono">{formatPrice(levels.stop_loss)}</span>
        </div>
      </div>

      <div className="mt-3 pt-3 border-t border-slate-700 flex items-center justify-between">
        <div className="text-center">
          <div className="text-xs text-slate-500">Risk</div>
          <div className="text-sm font-mono text-red-400">{formatPrice(levels.risk_amount)}</div>
        </div>
        <div className="text-center">
          <div className="text-xs text-slate-500">Reward</div>
          <div className="text-sm font-mono text-green-400">{formatPrice(levels.reward_amount)}</div>
        </div>
        <div className="text-center">
          <div className="text-xs text-slate-500">R/R</div>
          <div className="text-lg font-bold text-blue-400 font-mono">{formatRR(levels.risk_reward_ratio)}</div>
        </div>
      </div>

      {levels.atr_used && (
        <p className="text-xs text-slate-600 mt-2">ATR used: {formatPrice(levels.atr_used)}</p>
      )}

      <p className="text-xs text-slate-600 italic mt-2 border-t border-slate-700/50 pt-2">
        Levels are calculated by the analytics engine. No signal guarantees profit.
      </p>
    </div>
  );
}

import { useNavigate } from 'react-router-dom';
import type { OpportunityItem } from '../types';
import { formatPrice, formatRR, regimeColor, signalBg, signalIcon } from '../utils/format';
import ScoreBar from './ScoreBar';

interface Props {
  item: OpportunityItem;
}

export default function OpportunityCard({ item }: Props) {
  const navigate = useNavigate();

  const handleClick = () => {
    if (item.option_type && item.strike && item.expiry) {
      navigate(`/options/${item.symbol}?expiry=${item.expiry}&strike=${item.strike}&type=${item.option_type}`);
    } else {
      navigate(`/analysis/${item.symbol}`);
    }
  };

  const displayName = item.option_type
    ? `${item.symbol} ${item.strike} ${item.option_type}`
    : item.symbol;

  return (
    <div
      onClick={handleClick}
      role="button"
      tabIndex={0}
      onKeyDown={e => e.key === 'Enter' && handleClick()}
      className="motion-card opportunity-card bg-slate-800 border border-slate-700 rounded-xl p-4 hover:border-blue-500/50 hover:bg-slate-750 transition-all cursor-pointer group"
      aria-label={`Opportunity #${item.rank}: ${displayName}`}
    >
      {/* Header */}
      <div className="flex items-start justify-between mb-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs text-slate-500 font-mono">#{item.rank}</span>
            <h3 className="font-bold text-slate-100 group-hover:text-blue-300 transition-colors">
              {displayName}
            </h3>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">{item.display_name}</p>
        </div>
        <span className={`text-sm font-bold px-2.5 py-1 rounded-full ${signalBg(item.signal)}`}>
          {signalIcon(item.signal)} {item.signal.replace('_', ' ')}
        </span>
      </div>

      {/* Scores */}
      <div className="space-y-2 mb-3">
        <ScoreBar label="Opportunity Score" value={item.opportunity_score} suffix="/100" />
        <ScoreBar label="Confidence" value={item.confidence} suffix="%" />
      </div>

      {/* Info grid */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
        {item.ltp && (
          <div className="flex justify-between">
            <span className="text-slate-500">LTP</span>
            <span className="text-slate-300 font-mono">{formatPrice(item.ltp)}</span>
          </div>
        )}
        {item.risk_reward && (
          <div className="flex justify-between">
            <span className="text-slate-500">R/R</span>
            <span className="text-slate-300 font-mono">{formatRR(item.risk_reward)}</span>
          </div>
        )}
        {item.entry && (
          <div className="flex justify-between">
            <span className="text-slate-500">Entry</span>
            <span className="text-green-400 font-mono">{formatPrice(item.entry)}</span>
          </div>
        )}
        {item.stop_loss && (
          <div className="flex justify-between">
            <span className="text-slate-500">Stop</span>
            <span className="text-red-400 font-mono">{formatPrice(item.stop_loss)}</span>
          </div>
        )}
      </div>

      {/* Trend & regime */}
      <div className="mt-3 flex items-center gap-2 flex-wrap">
        <span className="text-xs px-2 py-0.5 bg-slate-700 rounded text-slate-400">
          {item.trend?.replace('_', ' ')}
        </span>
        <span className={`text-xs ${regimeColor(item.regime)}`}>
          {item.regime?.replace('_', ' ')}
        </span>
      </div>

      {/* Top reason */}
      {item.reasons[0] && (
        <p className="mt-2 text-xs text-slate-500 italic border-t border-slate-700/50 pt-2 line-clamp-2">
          {item.reasons[0]}
        </p>
      )}
    </div>
  );
}

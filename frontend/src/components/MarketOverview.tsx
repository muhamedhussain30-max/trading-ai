import { useEffect, useState } from 'react';
import { fetchMarketOverview } from '../services/api';
import { formatPrice, regimeColor } from '../utils/format';

interface IndexItem {
  symbol: string;
  name: string;
  ltp?: number;
  change_pct?: number;
  trend?: string;
  regime?: string;
}

export default function MarketOverview() {
  const [data, setData] = useState<{ indices: IndexItem[]; market_status: string } | null>(null);

  useEffect(() => {
    fetchMarketOverview().then(setData).catch(() => {});
    const id = setInterval(() => fetchMarketOverview().then(setData).catch(() => {}), 30000);
    return () => clearInterval(id);
  }, []);

  if (!data) return (
    <div className="grid grid-cols-3 gap-3">
      {['NIFTY', 'BANK NIFTY', 'FINNIFTY'].map(s => (
        <div key={s} className="bg-slate-800 border border-slate-700 rounded-xl p-4 animate-pulse">
          <div className="h-4 bg-slate-700 rounded w-20 mb-2" />
          <div className="h-6 bg-slate-700 rounded w-28" />
        </div>
      ))}
    </div>
  );

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-400 uppercase tracking-wider">Market Overview</h2>
        <span className={`text-xs px-2 py-0.5 rounded-full font-semibold ${
          data.market_status === 'OPEN'
            ? 'bg-green-500/20 text-green-400'
            : data.market_status === 'PRE_MARKET'
            ? 'bg-amber-500/20 text-amber-400'
            : 'bg-slate-700 text-slate-400'
        }`}>
          {data.market_status === 'OPEN' ? '● MARKET OPEN' :
           data.market_status === 'PRE_MARKET' ? '◐ PRE-MARKET' : '○ MARKET CLOSED'}
        </span>
      </div>

      <div className="grid grid-cols-3 gap-3">
        {data.indices.map((idx) => (
          <div key={idx.symbol} className="motion-card bg-slate-800 border border-slate-700 rounded-xl p-4">
            <div className="text-xs text-slate-500 mb-1">{idx.symbol}</div>
            <div className="font-bold text-slate-100 font-mono">
              {idx.ltp ? formatPrice(idx.ltp) : '—'}
            </div>
            {idx.regime && (
              <div className={`text-xs mt-1 font-medium ${regimeColor(idx.regime)}`}>
                {idx.regime.replace('_', ' ')}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

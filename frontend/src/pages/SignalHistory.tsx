import { useState } from 'react';
import SignalBadge from '../components/SignalBadge';
import { useApi } from '../hooks/useApi';
import { fetchSignalHistory } from '../services/api';
import { formatDateTime, formatPrice, formatRR } from '../utils/format';

export default function SignalHistory() {
  const [page, setPage] = useState(1);
  const [symbolFilter, setSymbolFilter] = useState('');

  const { data, loading, error } = useApi(
    () => fetchSignalHistory({ page, page_size: 20, symbol: symbolFilter || undefined }),
    [page, symbolFilter],
  );

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <h1 className="text-xl font-bold text-slate-100">Signal History</h1>
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={symbolFilter}
            onChange={e => { setSymbolFilter(e.target.value.toUpperCase()); setPage(1); }}
            placeholder="Filter by symbol…"
            className="bg-slate-800 border border-slate-600 rounded-lg px-3 py-1.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-blue-500"
            aria-label="Filter signals by symbol"
          />
        </div>
      </div>

      {loading && <div className="text-slate-500 text-sm">Loading signal history…</div>}
      {error && <div className="text-red-400 text-sm">{error}</div>}

      {data && (
        <>
          <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs" role="table" aria-label="Signal history">
                <thead>
                  <tr className="border-b border-slate-700 text-slate-500">
                    <th className="py-2 px-3 text-left">Time</th>
                    <th className="py-2 px-3 text-left">Symbol</th>
                    <th className="py-2 px-3 text-left">Type</th>
                    <th className="py-2 px-3 text-left">TF</th>
                    <th className="py-2 px-3 text-right">Price</th>
                    <th className="py-2 px-3 text-center">Signal</th>
                    <th className="py-2 px-3 text-right">Score</th>
                    <th className="py-2 px-3 text-right">Conf</th>
                    <th className="py-2 px-3 text-right">Entry</th>
                    <th className="py-2 px-3 text-right">Target</th>
                    <th className="py-2 px-3 text-right">Stop</th>
                    <th className="py-2 px-3 text-center">R/R</th>
                    <th className="py-2 px-3 text-left">Regime</th>
                    <th className="py-2 px-3 text-center">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.signals.map((sig: import('../types').SignalHistoryItem) => (
                    <tr key={sig.id} className="border-b border-slate-700/50 hover:bg-slate-700/30 transition-colors">
                      <td className="py-2 px-3 text-slate-500 whitespace-nowrap">{formatDateTime(sig.timestamp)}</td>
                      <td className="py-2 px-3 font-semibold text-slate-200">{sig.symbol}</td>
                      <td className="py-2 px-3 text-slate-400">{sig.instrument_type}</td>
                      <td className="py-2 px-3 text-slate-400">{sig.timeframe}</td>
                      <td className="py-2 px-3 text-right font-mono text-slate-300">{formatPrice(sig.price)}</td>
                      <td className="py-2 px-3 text-center"><SignalBadge signal={sig.signal} size="sm" /></td>
                      <td className="py-2 px-3 text-right font-mono text-slate-300">{sig.opportunity_score?.toFixed(0)}</td>
                      <td className="py-2 px-3 text-right font-mono text-slate-300">{sig.confidence?.toFixed(0)}%</td>
                      <td className="py-2 px-3 text-right font-mono text-slate-400">{formatPrice(sig.entry)}</td>
                      <td className="py-2 px-3 text-right font-mono text-green-400">{formatPrice(sig.target1)}</td>
                      <td className="py-2 px-3 text-right font-mono text-red-400">{formatPrice(sig.stop_loss)}</td>
                      <td className="py-2 px-3 text-center font-mono text-slate-300">{formatRR(sig.risk_reward)}</td>
                      <td className="py-2 px-3 text-slate-400">{sig.market_regime?.replace('_', ' ')}</td>
                      <td className="py-2 px-3 text-center">
                        <span className={`px-1.5 py-0.5 rounded text-xs font-semibold ${
                          sig.status === 'OPEN' ? 'bg-blue-900/30 text-blue-400' :
                          sig.status === 'TARGET_HIT' ? 'bg-green-900/30 text-green-400' :
                          sig.status === 'SL_HIT' ? 'bg-red-900/30 text-red-400' : 'bg-slate-700 text-slate-400'
                        }`}>{sig.status}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between text-sm text-slate-500">
            <span>Total: {data.total} signals</span>
            <div className="flex gap-2">
              <button onClick={() => setPage(p => Math.max(1, p - 1))} disabled={page === 1}
                className="px-3 py-1 bg-slate-800 border border-slate-700 rounded disabled:opacity-40 hover:border-slate-500 transition-colors">
                ←
              </button>
              <span className="px-3 py-1">Page {page}</span>
              <button onClick={() => setPage(p => p + 1)} disabled={page * 20 >= data.total}
                className="px-3 py-1 bg-slate-800 border border-slate-700 rounded disabled:opacity-40 hover:border-slate-500 transition-colors">
                →
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

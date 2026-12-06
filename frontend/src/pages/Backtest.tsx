import { useState } from 'react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { runBacktest } from '../services/api';
import type { BacktestResult } from '../types';

const DEFAULT_PARAMS = {
  symbol: 'NIFTY',
  instrument_type: 'INDEX',
  timeframe: '1d',
  start_date: '2023-01-01',
  end_date: '2024-12-31',
  initial_capital: 100000,
  risk_per_trade: 1,
  min_confidence: 70,
  min_score: 75,
  min_rr: 1.5,
};

const MetricCard = ({ label, value, sub, positive }: { label: string; value: string; sub?: string; positive?: boolean }) => (
  <div className="bg-slate-700/50 rounded-xl p-3 text-center">
    <div className="text-xs text-slate-500 mb-1">{label}</div>
    <div className={`text-lg font-bold font-mono ${positive === true ? 'text-green-400' : positive === false ? 'text-red-400' : 'text-slate-200'}`}>
      {value}
    </div>
    {sub && <div className="text-xs text-slate-600 mt-0.5">{sub}</div>}
  </div>
);

export default function Backtest() {
  const [params, setParams] = useState(DEFAULT_PARAMS);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const r = await runBacktest(params);
      setResult(r);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Backtest failed');
    } finally {
      setRunning(false);
    }
  };

  const update = (key: string, value: string | number) =>
    setParams(p => ({ ...p, [key]: value }));

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold text-slate-100">Backtesting</h1>

      {/* Config */}
      <div className="bg-slate-800 border border-slate-700 rounded-xl p-5">
        <h3 className="text-sm font-semibold text-slate-300 mb-4">Backtest Parameters</h3>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
          {[
            { key: 'symbol', label: 'Symbol', type: 'text' },
            { key: 'timeframe', label: 'Timeframe', type: 'text' },
            { key: 'start_date', label: 'Start Date', type: 'date' },
            { key: 'end_date', label: 'End Date', type: 'date' },
            { key: 'initial_capital', label: 'Initial Capital (₹)', type: 'number' },
            { key: 'risk_per_trade', label: 'Risk Per Trade (%)', type: 'number' },
            { key: 'min_confidence', label: 'Min Confidence (%)', type: 'number' },
            { key: 'min_score', label: 'Min Score', type: 'number' },
            { key: 'min_rr', label: 'Min Risk/Reward', type: 'number' },
          ].map(({ key, label, type }) => (
            <div key={key}>
              <label className="text-xs text-slate-500 mb-1 block">{label}</label>
              <input
                type={type}
                value={String(params[key as keyof typeof params])}
                onChange={e => update(key, type === 'number' ? Number(e.target.value) : e.target.value)}
                className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
                aria-label={label}
              />
            </div>
          ))}
        </div>

        <button
          onClick={handleRun}
          disabled={running}
          className="mt-4 px-6 py-2.5 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 rounded-xl text-sm font-semibold text-white transition-colors"
        >
          {running ? '⏳ Running backtest…' : '▶ Run Backtest'}
        </button>

        {error && <p className="mt-3 text-red-400 text-sm">{error}</p>}
      </div>

      {/* Results */}
      {result && (
        <div className="space-y-5">
          {/* Disclaimer */}
          <div className="bg-amber-900/20 border border-amber-700/40 rounded-xl p-3 text-xs text-amber-400">
            ⚠️ {result.disclaimer}
          </div>

          {/* Metrics grid */}
          <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-5 gap-3">
            <MetricCard label="Total Setups" value={String(result.metrics.total_setups)} />
            <MetricCard label="Win Rate" value={`${result.metrics.win_rate.toFixed(1)}%`}
              positive={result.metrics.win_rate > 50} />
            <MetricCard label="Profit Factor" value={result.metrics.profit_factor.toFixed(2)}
              positive={result.metrics.profit_factor > 1.5} />
            <MetricCard label="Sharpe Ratio" value={result.metrics.sharpe_ratio.toFixed(2)}
              positive={result.metrics.sharpe_ratio > 1} />
            <MetricCard label="Max Drawdown" value={`${result.metrics.max_drawdown.toFixed(1)}%`}
              positive={result.metrics.max_drawdown < 15} />
            <MetricCard label="Total Return" value={`${result.metrics.total_return_pct.toFixed(1)}%`}
              positive={result.metrics.total_return_pct > 0} />
            <MetricCard label="Winners" value={String(result.metrics.winning_setups)} positive />
            <MetricCard label="Losers" value={String(result.metrics.losing_setups)} positive={false} />
            <MetricCard label="Avg R/R" value={result.metrics.avg_risk_reward.toFixed(2)} />
            <MetricCard label="Final Capital"
              value={`₹${result.metrics.final_capital.toLocaleString('en-IN')}`}
              positive={result.metrics.final_capital > result.metrics.initial_capital} />
          </div>

          {/* Equity curve */}
          {result.equity_curve.length > 0 && (
            <div className="bg-slate-800 border border-slate-700 rounded-xl p-4">
              <h3 className="text-sm font-semibold text-slate-300 mb-3">Equity Curve</h3>
              <ResponsiveContainer width="100%" height={250}>
                <LineChart data={result.equity_curve}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} interval="preserveStartEnd" />
                  <YAxis tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} width={80}
                    tickFormatter={v => `₹${(v / 1000).toFixed(0)}K`} />
                  <Tooltip
                    contentStyle={{ background: '#1e293b', border: '1px solid #334155', borderRadius: '8px', fontSize: '11px' }}
                    formatter={(v: number) => [`₹${v.toLocaleString('en-IN')}`, 'Capital']}
                  />
                  <Line type="monotone" dataKey="capital" stroke="#3b82f6" dot={false} strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

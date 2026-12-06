/**
 * Shown when a 503 is returned — Upstox token not configured or expired.
 * Never shows demo/synthetic data.
 */
interface Props {
  message?: string;
  compact?: boolean;
}

export default function DataUnavailable({ message, compact = false }: Props) {
  const detail = message?.replace('DATA_UNAVAILABLE: ', '') ??
    'Live market data is currently unavailable. Configure your Upstox access token to enable live data.';

  if (compact) {
    return (
      <div className="flex items-center gap-2 text-xs text-amber-400 bg-amber-900/20 border border-amber-700/30 rounded-lg px-3 py-2">
        <span>⚠️</span>
        <span>Live data unavailable</span>
      </div>
    );
  }

  return (
    <div className="bg-slate-800 border border-amber-700/40 rounded-xl p-6 text-center space-y-3">
      <div className="text-3xl">📡</div>
      <h3 className="text-base font-semibold text-amber-400">Live Market Data Unavailable</h3>
      <p className="text-sm text-slate-400 max-w-md mx-auto">{detail}</p>
      <div className="text-xs text-slate-500 bg-slate-700/50 rounded-lg p-3 text-left max-w-md mx-auto font-mono">
        <div className="text-slate-400 mb-1">Add to backend/.env :</div>
        <div className="text-green-400">UPSTOX_ACCESS_TOKEN=your_token_here</div>
      </div>
      <p className="text-xs text-slate-600">
        This platform only shows real, live market data. No simulated or demo data is used.
      </p>
    </div>
  );
}

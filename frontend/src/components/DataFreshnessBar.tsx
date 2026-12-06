/**
 * DataFreshnessBar — always-visible live/stale/disconnected status strip.
 *
 * Shows:
 *  - Connection status: LIVE | CONNECTING | STALE | DISCONNECTED | CLOSED
 *  - Selected instrument and timeframe
 *  - Last tick time in IST
 *  - Market open/closed state
 *  - Data provider label
 *
 * When stale data is detected:
 *  1. Shows a prominent amber warning
 *  2. The parent page should disable new signal generation
 */

interface Props {
  status: 'LIVE' | 'CONNECTING' | 'STALE' | 'DISCONNECTED' | 'CLOSED' | 'NO_DATA';
  symbol?: string;
  timeframe?: string;
  lastTickIST?: string | null;
  lastUpdateAgeSeconds?: number | null;
  pollIntervalSeconds?: number;
  marketStatus?: 'OPEN' | 'CLOSED' | 'PRE_MARKET';
  dataProvider?: string;
  isStale?: boolean;
}

const STATUS_CONFIG = {
  LIVE:         { dot: 'bg-green-400 animate-pulse', label: 'LIVE', bar: 'bg-green-500/10 border-green-500/30', text: 'text-green-400' },
  CONNECTING:   { dot: 'bg-amber-400 animate-pulse', label: 'CONNECTING', bar: 'bg-amber-500/10 border-amber-500/30', text: 'text-amber-400' },
  STALE:        { dot: 'bg-amber-500',               label: 'STALE DATA', bar: 'bg-amber-900/20 border-amber-600/40', text: 'text-amber-400' },
  DISCONNECTED: { dot: 'bg-red-500',                 label: 'DISCONNECTED', bar: 'bg-red-900/20 border-red-600/40', text: 'text-red-400' },
  CLOSED:       { dot: 'bg-slate-500',               label: 'MARKET CLOSED', bar: 'bg-slate-700/30 border-slate-600/30', text: 'text-slate-400' },
  NO_DATA:      { dot: 'bg-slate-600',               label: 'NO DATA', bar: 'bg-slate-800 border-slate-700', text: 'text-slate-500' },
};

export default function DataFreshnessBar({ status, symbol, timeframe, lastTickIST, lastUpdateAgeSeconds, pollIntervalSeconds = 1, marketStatus, dataProvider = 'Upstox REST polling', isStale }: Props) {
  const cfg = STATUS_CONFIG[status] || STATUS_CONFIG.NO_DATA;
  const effectiveStatus = isStale && status === 'LIVE' ? 'STALE' : status;
  const eff = STATUS_CONFIG[effectiveStatus] || cfg;

  return (
    <div className={`flex items-center gap-3 px-3 py-1.5 rounded-lg border text-xs ${eff.bar}`}>
      {/* Status dot + label */}
      <div className="flex items-center gap-1.5 shrink-0">
        <span className={`w-2 h-2 rounded-full ${eff.dot}`} />
        <span className={`font-semibold ${eff.text}`}>{eff.label}</span>
      </div>

      <span className="text-slate-700">|</span>

      {/* Instrument */}
      {symbol && (
        <span className="text-slate-300 font-medium">{symbol}</span>
      )}

      {/* Timeframe */}
      {timeframe && (
        <span className="text-slate-500">{timeframe}</span>
      )}

      {/* Last tick */}
      {lastTickIST && (
        <>
          <span className="text-slate-700">|</span>
          <span className="text-slate-500">
            Updated {lastUpdateAgeSeconds ?? '—'}s ago <span className="text-slate-300 font-mono">({lastTickIST})</span>
          </span>
        </>
      )}

      {/* Market status */}
      {marketStatus && (
        <>
          <span className="text-slate-700">|</span>
          <span className={`font-medium ${marketStatus === 'OPEN' ? 'text-green-400' : marketStatus === 'PRE_MARKET' ? 'text-amber-400' : 'text-slate-500'}`}>
            {marketStatus === 'OPEN' ? 'Market Open' : marketStatus === 'PRE_MARKET' ? 'Pre-Market' : 'Market Closed'}
          </span>
        </>
      )}

      {/* Provider */}
      <span className="text-slate-700 ml-auto">|</span>
      <span className="text-slate-600 shrink-0">{dataProvider} · updated every {pollIntervalSeconds}s</span>

      {/* Stale warning */}
      {(effectiveStatus === 'STALE' || isStale) && (
        <span className="ml-1 text-amber-400 font-semibold animate-pulse">
          ⚠ Prices may be outdated — signals paused
        </span>
      )}
    </div>
  );
}

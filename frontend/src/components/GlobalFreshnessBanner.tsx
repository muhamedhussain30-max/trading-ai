import { useApi } from '../hooks/useApi';
import { fetchGlobalMarketStatus } from '../services/api';

export default function GlobalFreshnessBanner() {
  const { data } = useApi(fetchGlobalMarketStatus, [], { interval: 5000 });
  if (!data) return null;
  const feeds = (data.stale_feeds || []).map((feed: { symbol: string; age_seconds: number | null }) =>
    `${feed.symbol} (${feed.age_seconds == null ? 'no data' : `${Math.floor(feed.age_seconds)}s old`})`).join(', ');
  return <>
    {data.market_status === 'CLOSED' && <div className="mb-3 rounded-lg border border-slate-700 bg-slate-800/70 px-4 py-2 text-sm text-slate-300" role="status">
      Market closed. Live prices and scans will refresh when the market opens.
    </div>}
    {data.feed_stale && <div role="alert" className="mb-3 rounded-lg border border-red-600 bg-red-950/80 px-4 py-2 text-sm font-semibold text-red-200">
      Required market feed stale — signals are forced to NO_TRADE. {feeds}
    </div>}
    <div className="mb-3 text-right text-[11px] text-slate-500" aria-live="polite">
      Upstox token expires in {data.token_expires_in_seconds == null ? 'unknown (opaque token)' : `${Math.floor(data.token_expires_in_seconds / 60)}m ${data.token_expires_in_seconds % 60}s`}
    </div>
  </>;
}

/**
 * useLivePrice — tracks the latest LTP and live candle for one instrument.
 *
 * Subscribes to the SSE stream when the market is open (or always when enabled).
 * Falls back gracefully when the backend broadcaster has no data yet.
 *
 * Returns:
 *  - ltp           latest price (null until first tick)
 *  - changePct     % change vs. previous close
 *  - liveCandle    current open candle (updates each tick)
 *  - lastTickIST   human-readable "HH:MM:SS" string for data-freshness display
 *  - isStale       true if >30 s since last tick and market was open
 *  - sseStatus     LIVE | CONNECTING | DISCONNECTED
 *
 * The hook is read-only. It never sends order data to the backend.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { SSEEvent } from './useSSE';
import { useSSE } from './useSSE';

const STALE_THRESHOLD_MS = 30_000;

interface LiveCandle {
  timestamp: string;
  open: number; high: number; low: number; close: number; volume: number;
  is_closed?: boolean;
}

interface UseLivePriceResult {
  ltp: number | null;
  changePct: number | null;
  liveCandle: LiveCandle | null;
  closedCandles: LiveCandle[];
  lastTickIST: string | null;
  lastTickAgeSeconds: number | null;
  isStale: boolean;
  sseStatus: 'LIVE' | 'CONNECTING' | 'DISCONNECTED';
}

export function useLivePrice(
  symbol: string,
  timeframe: string,
  enabled = true,
): UseLivePriceResult {
  const [ltp,         setLtp]         = useState<number | null>(null);
  const [changePct,   setChangePct]   = useState<number | null>(null);
  const [liveCandle,  setLiveCandle]  = useState<LiveCandle | null>(null);
  const [closedCandles, setClosedCandles] = useState<LiveCandle[]>([]);
  const [lastTickIST, setLastTickIST] = useState<string | null>(null);
  const [lastTickAgeSeconds, setLastTickAgeSeconds] = useState<number | null>(null);
  const [isStale,     setIsStale]     = useState(false);
  const lastTickMs = useRef<number>(0);

  // Stale check — runs every 10 s
  useEffect(() => {
    const id = setInterval(() => {
      if (lastTickMs.current > 0) {
        const age = Date.now() - lastTickMs.current;
        setIsStale(age > STALE_THRESHOLD_MS);
        setLastTickAgeSeconds(Math.floor(age / 1000));
      }
    }, 1000);
    return () => clearInterval(id);
  }, []);

  const handleEvent = useCallback((evt: SSEEvent) => {
    setLtp(evt.ltp);
    if (evt.change_pct != null) setChangePct(evt.change_pct);
    if (evt.candle) setLiveCandle(evt.candle);
    if (evt.closed_candle) {
      setClosedCandles(prev => {
        // Avoid duplicates
        const alreadyHave = prev.some(c => c.timestamp === evt.closed_candle!.timestamp);
        if (alreadyHave) return prev;
        const next = [...prev, evt.closed_candle!];
        return next.slice(-200); // cap memory
      });
    }
    setLastTickIST(evt.ist_ts);
    lastTickMs.current = Date.parse(evt.utc_ts) || Date.now();
    setLastTickAgeSeconds(Math.max(0, Math.floor((Date.now() - lastTickMs.current) / 1000)));
    setIsStale(false);
  }, []);

  const { status: sseStatus } = useSSE(symbol, timeframe, {
    onEvent: handleEvent,
    enabled,
  });

  return { ltp, changePct, liveCandle, closedCandles, lastTickIST, lastTickAgeSeconds, isStale, sseStatus };
}

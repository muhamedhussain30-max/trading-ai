/**
 * useSSE — React hook for Server-Sent Events.
 *
 * Connects to the backend /api/stream/{symbol}?timeframe= SSE endpoint.
 * Dispatches received events to the provided handler.
 *
 * Handles:
 *  - Automatic reconnection with exponential backoff
 *  - Cleanup on unmount or dependency change
 *  - Connection status tracking (LIVE | CONNECTING | DISCONNECTED)
 */
import { useCallback, useEffect, useRef, useState } from 'react';

export type SSEStatus = 'CONNECTING' | 'LIVE' | 'DISCONNECTED';

export interface SSEEvent {
  event: 'tick' | 'update' | 'new_candle' | 'status';
  symbol: string;
  timeframe: string;
  ltp: number;
  change_pct?: number;
  candle: {
    timestamp: string;
    open: number; high: number; low: number; close: number; volume: number;
    is_closed?: boolean;
    tick_count?: number;
  };
  closed_candle?: {
    timestamp: string;
    open: number; high: number; low: number; close: number; volume: number;
    is_closed: true;
  } | null;
  utc_ts: string;
  ist_ts: string;
  is_stale: boolean;
  market_status: 'OPEN' | 'CLOSED' | 'PRE_MARKET';
}

interface Options {
  onEvent: (e: SSEEvent) => void;
  enabled?: boolean;
}

const BASE_DELAY_MS = 2000;
const MAX_DELAY_MS  = 30000;

export function useSSE(symbol: string, timeframe: string, { onEvent, enabled = true }: Options) {
  const [status, setStatus] = useState<SSEStatus>('CONNECTING');
  const esRef        = useRef<EventSource | null>(null);
  const retryCountRef = useRef(0);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onEventRef   = useRef(onEvent);
  onEventRef.current = onEvent;

  const connect = useCallback(() => {
    if (!enabled || !symbol) return;

    setStatus('CONNECTING');
    const url = `/api/stream/${encodeURIComponent(symbol)}?timeframe=${encodeURIComponent(timeframe)}`;
    const es = new EventSource(url);
    esRef.current = es;

    es.onopen = () => {
      setStatus('LIVE');
      retryCountRef.current = 0;
    };

    // Generic message handler for named events
    const handler = (evt: MessageEvent) => {
      try {
        const payload = JSON.parse(evt.data) as SSEEvent;
        onEventRef.current(payload);
      } catch {
        // silently skip malformed frames
      }
    };

    ['tick', 'update', 'new_candle', 'status'].forEach(evType => {
      es.addEventListener(evType, handler);
    });
    es.onmessage = handler;  // unnamed messages

    es.onerror = () => {
      setStatus('DISCONNECTED');
      es.close();
      esRef.current = null;
      // Exponential backoff
      const delay = Math.min(BASE_DELAY_MS * 2 ** retryCountRef.current, MAX_DELAY_MS);
      retryCountRef.current += 1;
      retryTimerRef.current = setTimeout(connect, delay);
    };
  }, [symbol, timeframe, enabled]);

  useEffect(() => {
    connect();
    return () => {
      esRef.current?.close();
      esRef.current = null;
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
    };
  }, [connect]);

  const disconnect = useCallback(() => {
    esRef.current?.close();
    esRef.current = null;
    if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
    setStatus('DISCONNECTED');
  }, []);

  return { status, disconnect };
}

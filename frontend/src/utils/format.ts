/**
 * Formatting utilities for prices, percentages, numbers, etc.
 */

export const formatPrice = (value?: number | null): string => {
  if (value === undefined || value === null) return '—';
  return `₹${value.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};

export const formatNumber = (value?: number | null, decimals = 2): string => {
  if (value === undefined || value === null) return '—';
  return value.toLocaleString('en-IN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
};

export const formatPct = (value?: number | null, decimals = 1): string => {
  if (value === undefined || value === null) return '—';
  const sign = value >= 0 ? '+' : '';
  return `${sign}${value.toFixed(decimals)}%`;
};

export const formatVolume = (value?: number | null): string => {
  if (value === undefined || value === null) return '—';
  if (value >= 10_000_000) return `${(value / 10_000_000).toFixed(2)}Cr`;
  if (value >= 100_000) return `${(value / 100_000).toFixed(2)}L`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`;
  return value.toString();
};

export const formatRR = (value?: number | null): string => {
  if (value === undefined || value === null) return '—';
  return `1:${value.toFixed(1)}`;
};

export const formatDate = (isoString?: string): string => {
  if (!isoString) return '—';
  return new Date(isoString).toLocaleDateString('en-IN', {
    day: '2-digit', month: 'short', year: 'numeric',
  });
};

export const formatTime = (isoString?: string): string => {
  if (!isoString) return '—';
  return new Date(isoString).toLocaleTimeString('en-IN', {
    hour: '2-digit', minute: '2-digit',
  });
};

export const formatDateTime = (isoString?: string): string => {
  if (!isoString) return '—';
  const d = new Date(isoString);
  return `${d.toLocaleDateString('en-IN')} ${d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}`;
};

export const signalColor = (signal?: string): string => {
  switch (signal) {
    case 'BUY': return 'text-green-400';
    case 'SELL': return 'text-red-400';
    case 'HOLD': return 'text-amber-400';
    default: return 'text-slate-400';
  }
};

export const signalBg = (signal?: string): string => {
  switch (signal) {
    case 'BUY': return 'bg-green-500/20 text-green-300 border border-green-500/40';
    case 'SELL': return 'bg-red-500/20 text-red-300 border border-red-500/40';
    case 'HOLD': return 'bg-amber-500/20 text-amber-300 border border-amber-500/40';
    default: return 'bg-slate-700/50 text-slate-400 border border-slate-600';
  }
};

export const signalIcon = (signal?: string): string => {
  switch (signal) {
    case 'BUY': return '🟢';
    case 'SELL': return '🔴';
    case 'HOLD': return '🟡';
    default: return '⚪';
  }
};

export const regimeColor = (regime?: string): string => {
  if (!regime) return 'text-slate-400';
  if (regime.includes('BULLISH')) return 'text-green-400';
  if (regime.includes('BEARISH')) return 'text-red-400';
  if (regime === 'HIGH_VOLATILITY') return 'text-orange-400';
  return 'text-slate-400';
};

export const scoreColor = (score?: number): string => {
  if (score === undefined || score === null) return 'text-slate-400';
  if (score >= 80) return 'text-green-400';
  if (score >= 65) return 'text-amber-400';
  if (score >= 50) return 'text-orange-400';
  return 'text-red-400';
};

export const pnlColor = (pnl?: number | null): string => {
  if (pnl === undefined || pnl === null) return 'text-slate-400';
  if (pnl > 0) return 'text-green-400';
  if (pnl < 0) return 'text-red-400';
  return 'text-slate-400';
};

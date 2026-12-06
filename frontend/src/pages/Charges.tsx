import { useState } from 'react';
import { estimateTradingCharges } from '../services/api';
import { formatPrice } from '../utils/format';

const STORE = 'paper-charge-estimates-v1';
const instruments = ['NIFTY', 'BANKNIFTY', 'SENSEX', 'FINNIFTY'];
const segments = ['NSE_OPTIONS', 'BSE_OPTIONS', 'NSE_EQUITY_INTRADAY', 'NSE_EQUITY_DELIVERY', 'NSE_FUTURES', 'BSE_EQUITY_INTRADAY', 'BSE_EQUITY_DELIVERY', 'BSE_FUTURES'];
type Estimate = { gross_pnl: number; total_charges: number; net_pnl: number; buy_value: number; sell_value: number; break_even_exit_price: number; charges: Record<string, number>; effective_from: string; verified: boolean; unverified_rates: string[]; label: string };
type Saved = { input: { segment: string; instrument?: string; buy_price: string; sell_price: string; quantity: string; executed_orders: string }; result: Estimate; actual?: string; saved_at: string };

export default function Charges() {
  const [form, setForm] = useState({ segment: 'NSE_OPTIONS', instrument: 'NIFTY', buy_price: '100', sell_price: '120', quantity: '75', executed_orders: '2' });
  const [result, setResult] = useState<Estimate | null>(null);
  const [history, setHistory] = useState<Saved[]>(() => { try { return JSON.parse(localStorage.getItem(STORE) ?? '[]'); } catch { return []; } });
  const [actual, setActual] = useState('');
  const [error, setError] = useState('');
  const [comparison, setComparison] = useState<Array<{ exit: number; net: number }>>([]);

  const calculate = async () => {
    setError('');
    const input = { ...form, buy_price: Number(form.buy_price), sell_price: Number(form.sell_price), quantity: Number(form.quantity), executed_orders: Number(form.executed_orders) };
    try {
      const estimate = await estimateTradingCharges(input) as Estimate;
      setResult(estimate);
      const exits = [Number(form.buy_price) * 0.9, Number(form.buy_price), Number(form.buy_price) * 1.1];
      const rows = await Promise.all(exits.map(async exit => {
        const item = await estimateTradingCharges({ ...input, sell_price: Number(exit.toFixed(2)) }) as Estimate;
        return { exit: Number(exit.toFixed(2)), net: item.net_pnl };
      }));
      setComparison(rows);
      const saved = [...history, { input: form, result: estimate, actual: actual || undefined, saved_at: new Date().toISOString() }].slice(-100);
      setHistory(saved); localStorage.setItem(STORE, JSON.stringify(saved));
    } catch (e) { setError(e instanceof Error ? e.message : 'Calculation failed.'); }
  };

  const load = (item: Saved) => { setForm({ ...item.input, instrument: item.input.instrument ?? 'NIFTY' }); setActual(item.actual ?? ''); setResult(item.result); };
  const remove = (index: number) => { const next = history.filter((_, i) => i !== index); setHistory(next); localStorage.setItem(STORE, JSON.stringify(next)); };
  const exportCsv = () => {
    const lines = ['saved_at,segment,buy_price,sell_price,quantity,gross,charges,net,actual_charges'];
    history.forEach(x => lines.push([x.saved_at, x.input.segment, x.input.buy_price, x.input.sell_price, x.input.quantity, x.result.gross_pnl, x.result.total_charges, x.result.net_pnl, x.actual ?? ''].join(',')));
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' })); a.download = 'charge-estimates.csv'; a.click(); URL.revokeObjectURL(a.href);
  };

  return <div className="space-y-4">
    <h1 className="text-xl font-bold text-slate-100">Trading Charges & Net Profit Calculator</h1>
    <p className="text-xs text-slate-500">Estimated - actual contract-note charges may differ · Active rates effective {result?.effective_from ?? 'shown after calculation'}</p>
    {result && !result.verified && <div role="alert" className="rounded-lg border border-red-700 bg-red-950 px-3 py-2 text-xs font-bold text-red-200">UNVERIFIED RATE used: {result.unverified_rates.join(', ')}</div>}
    <section className="grid gap-3 rounded-xl border border-slate-700 bg-slate-800 p-4 sm:grid-cols-2 lg:grid-cols-3">
      <label className="text-xs text-slate-400">Segment<select value={form.segment} onChange={e => setForm({ ...form, segment: e.target.value })} className="mt-1 block w-full rounded bg-slate-900 p-2 text-slate-100">{segments.map(s => <option key={s}>{s}</option>)}</select></label>
      <label className="text-xs text-slate-400">Option underlying<select value={form.instrument} onChange={e => setForm({ ...form, instrument: e.target.value })} className="mt-1 block w-full rounded bg-slate-900 p-2 text-slate-100">{instruments.map(s => <option key={s}>{s}</option>)}</select></label>
      {(['buy_price', 'sell_price', 'quantity', 'executed_orders'] as const).map(k => <label key={k} className="text-xs text-slate-400">{k.replace(/_/g, ' ')}<input type="number" min="0" step={k.includes('price') ? '0.01' : '1'} value={form[k]} onChange={e => setForm({ ...form, [k]: e.target.value })} className="mt-1 block w-full rounded border border-slate-600 bg-slate-900 p-2 text-slate-100" /></label>)}
      <label className="text-xs text-slate-400">Actual contract-note charges<input type="number" min="0" step="0.01" value={actual} onChange={e => setActual(e.target.value)} className="mt-1 block w-full rounded border border-slate-600 bg-slate-900 p-2 text-slate-100" /></label>
      <button onClick={() => void calculate()} className="self-end rounded-lg bg-cyan-700 px-4 py-2 text-sm font-semibold text-white">Calculate</button>
      {error && <p role="alert" className="text-xs text-red-300">{error}</p>}
    </section>
    {result && <div className="grid gap-4 lg:grid-cols-2">
      <section className="rounded-xl border border-slate-700 bg-slate-800 p-4"><h2 className="mb-3 font-semibold">Estimated result</h2><div className="grid grid-cols-2 gap-2 text-sm"><span>Gross P&amp;L</span><b>{formatPrice(result.gross_pnl)}</b><span>Total charges</span><b>{formatPrice(result.total_charges)}</b><span>Net P&amp;L</span><b className={result.net_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>{formatPrice(result.net_pnl)}</b><span>Break-even exit</span><b>{formatPrice(result.break_even_exit_price)}</b><span>Buy / sell value</span><b>{formatPrice(result.buy_value)} / {formatPrice(result.sell_value)}</b><span>Actual vs estimate</span><b>{actual ? formatPrice(Number(actual) - result.total_charges) : 'Not entered'}</b></div><div className="mt-3 border-t border-slate-700 pt-2 text-xs text-slate-400">{Object.entries(result.charges).map(([k, v]) => <div key={k} className="flex justify-between py-0.5"><span>{k.replace(/_/g, ' ')}</span><span>{formatPrice(v)}</span></div>)}</div></section>
      <section className="rounded-xl border border-slate-700 bg-slate-800 p-4"><h2 className="mb-3 font-semibold">Exit-price comparison</h2><div className="grid grid-cols-3 gap-2 text-xs text-slate-300"><b>Exit price</b><b>Net P&amp;L</b><b>vs break-even</b>{comparison.map(x => <div key={x.exit} className="contents"><span>{formatPrice(x.exit)}</span><span className={x.net >= 0 ? 'text-green-400' : 'text-red-400'}>{formatPrice(x.net)}</span><span>{x.exit >= result.break_even_exit_price ? 'above' : 'below'}</span></div>)}</div></section>
    </div>}
      <section className="rounded-xl border border-slate-700 bg-slate-800 p-4"><div className="mb-3 flex justify-between"><h2 className="font-semibold">Calculator history</h2><button onClick={exportCsv} className="text-xs text-cyan-300">Export CSV</button></div>{history.map((item, i) => <div key={`${item.saved_at}-${i}`} className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-700 py-2 text-xs"><span>{new Date(item.saved_at).toLocaleString()} · {item.input.segment} · Net {formatPrice(item.result.net_pnl)}</span><div className="flex gap-3"><button onClick={() => load(item)} className="text-cyan-300">View / edit</button><button onClick={() => remove(i)} className="text-red-300">Delete</button></div></div>)}</section>
  </div>;
}

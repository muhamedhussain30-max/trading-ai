import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { searchInstruments } from '../services/api';
import type { SearchResult } from '../types';

export default function SearchBar() {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResult[]>([]);
  const [open, setOpen] = useState(false);
  const [idx, setIdx] = useState(-1);
  const navigate = useNavigate();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (query.trim().length < 1) { setResults([]); return; }
    const timer = setTimeout(async () => {
      try {
        const data = await searchInstruments(query.trim());
        setResults(data.results ?? []);
        setOpen(true);
        setIdx(-1);
      } catch { setResults([]); }
    }, 200);
    return () => clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  const select = (r: SearchResult) => {
    setQuery('');
    setOpen(false);
    navigate(`/analysis/${r.symbol}`);
  };

  const handleKey = (e: React.KeyboardEvent) => {
    if (!open) return;
    if (e.key === 'ArrowDown') setIdx(i => Math.min(i + 1, results.length - 1));
    else if (e.key === 'ArrowUp') setIdx(i => Math.max(i - 1, -1));
    else if (e.key === 'Enter' && idx >= 0) select(results[idx]);
    else if (e.key === 'Escape') setOpen(false);
  };

  return (
    <div ref={ref} className="relative w-full max-w-lg">
      <div className="relative">
        <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">🔍</span>
        <input
          type="text"
          value={query}
          onChange={e => setQuery(e.target.value)}
          onKeyDown={handleKey}
          onFocus={() => results.length > 0 && setOpen(true)}
          placeholder="Search stocks, indices or instruments…"
          className="w-full pl-10 pr-4 py-2.5 bg-slate-800 border border-slate-600 rounded-xl text-slate-100 placeholder-slate-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500/50 transition-all"
          aria-label="Search instruments"
          aria-expanded={open}
          aria-autocomplete="list"
          role="combobox"
        />
      </div>

      {open && results.length > 0 && (
        <ul
          role="listbox"
          className="absolute z-50 w-full mt-1 bg-slate-800 border border-slate-600 rounded-xl shadow-2xl overflow-hidden"
        >
          {results.map((r, i) => (
            <li
              key={r.symbol}
              role="option"
              aria-selected={i === idx}
              onClick={() => select(r)}
              className={`px-4 py-3 cursor-pointer flex items-center justify-between transition-colors ${
                i === idx ? 'bg-blue-600/20' : 'hover:bg-slate-700'
              }`}
            >
              <div>
                <span className="font-semibold text-slate-100">{r.symbol}</span>
                <span className="ml-2 text-sm text-slate-400">{r.name}</span>
              </div>
              <span className="text-xs px-2 py-0.5 bg-slate-700 rounded text-slate-400">
                {r.exchange}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

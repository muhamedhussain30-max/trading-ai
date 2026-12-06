import { scoreColor } from '../utils/format';

interface Props {
  label: string;
  value?: number | null;
  max?: number;
  suffix?: string;
}

export default function ScoreBar({ label, value, max = 100, suffix = '' }: Props) {
  const pct = value != null ? Math.min(100, (value / max) * 100) : 0;
  const barColor =
    pct >= 80 ? 'bg-green-500' : pct >= 60 ? 'bg-amber-500' : pct >= 40 ? 'bg-orange-500' : 'bg-red-500';

  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs">
        <span className="text-slate-400">{label}</span>
        <span className={`font-mono font-semibold ${scoreColor(value ?? undefined)}`}>
          {value != null ? `${value.toFixed(1)}${suffix}` : '—'}
        </span>
      </div>
      <div className="h-1.5 bg-slate-700 rounded-full overflow-hidden">
        <div
          className={`h-full rounded-full transition-all duration-500 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

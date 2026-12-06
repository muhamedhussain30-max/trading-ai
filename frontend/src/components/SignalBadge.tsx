import { signalBg, signalIcon } from '../utils/format';

interface Props {
  signal?: string;
  size?: 'sm' | 'md' | 'lg';
}

export default function SignalBadge({ signal, size = 'md' }: Props) {
  const sizeClass = size === 'sm' ? 'text-xs px-2 py-0.5' : size === 'lg' ? 'text-lg px-4 py-1.5 font-bold' : 'text-sm px-3 py-1';
  return (
    <span className={`inline-flex items-center gap-1 rounded-full font-semibold ${sizeClass} ${signalBg(signal)}`}>
      {signalIcon(signal)} {signal?.replace('_', ' ') ?? '—'}
    </span>
  );
}

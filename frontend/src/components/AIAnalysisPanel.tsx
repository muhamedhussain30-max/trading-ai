import type { AIAnalysis } from '../types';

interface Props {
  analysis?: AIAnalysis | null;
  loading?: boolean;
}

export default function AIAnalysisPanel({ analysis, loading }: Props) {
  if (loading) {
    return (
      <div className="bg-slate-800 rounded-xl p-4 border border-slate-700 space-y-3 animate-pulse">
        <div className="h-4 bg-slate-700 rounded w-32" />
        <div className="h-3 bg-slate-700 rounded w-full" />
        <div className="h-3 bg-slate-700 rounded w-5/6" />
        <div className="h-3 bg-slate-700 rounded w-4/6" />
      </div>
    );
  }

  if (!analysis) return null;

  if (!analysis.ai_available) {
    return (
      <div className="bg-slate-800 rounded-xl p-4 border border-amber-700/30">
        <div className="flex items-center gap-2 mb-2">
          <span className="text-amber-400">⚠️</span>
          <h3 className="text-sm font-semibold text-amber-400">AI Explanation Unavailable</h3>
        </div>
        <p className="text-xs text-slate-400">{analysis.fallback_message}</p>
      </div>
    );
  }

  return (
    <div className="bg-slate-800 rounded-xl p-4 border border-blue-700/30 space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-blue-400 flex items-center gap-2">
          <span>🤖</span> AI Analysis
        </h3>
        <span className="text-xs text-slate-500">{analysis.ai_provider || 'AI'} LLM</span>
      </div>

      <p className="text-sm text-slate-300 leading-relaxed">{analysis.summary}</p>

      {analysis.reasons.length > 0 && (
        <div>
          <h4 className="text-xs font-semibold text-green-400 uppercase tracking-wider mb-2">Supporting Evidence</h4>
          <ul className="space-y-1">
            {analysis.reasons.map((r, i) => (
              <li key={i} className="text-xs text-slate-400 flex items-start gap-2">
                <span className="text-green-500 mt-0.5 flex-shrink-0">✓</span>
                {r}
              </li>
            ))}
          </ul>
        </div>
      )}

      {analysis.risks.length > 0 && (
        <div>
          <h4 className="text-xs font-semibold text-amber-400 uppercase tracking-wider mb-2">Key Risks</h4>
          <ul className="space-y-1">
            {analysis.risks.map((r, i) => (
              <li key={i} className="text-xs text-slate-400 flex items-start gap-2">
                <span className="text-amber-500 mt-0.5 flex-shrink-0">⚠</span>
                {r}
              </li>
            ))}
          </ul>
        </div>
      )}

      {analysis.invalidation && (
        <div className="bg-red-900/20 border border-red-700/30 rounded-lg p-3">
          <h4 className="text-xs font-semibold text-red-400 mb-1">Invalidation</h4>
          <p className="text-xs text-slate-400">{analysis.invalidation}</p>
        </div>
      )}

      <p className="text-xs text-slate-600 italic border-t border-slate-700 pt-3">
        No signal can guarantee profit. Opportunity scores and model confidence are ranking/analysis metrics, not guarantees of future returns.
      </p>
    </div>
  );
}

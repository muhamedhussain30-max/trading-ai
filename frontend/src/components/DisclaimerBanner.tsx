/**
 * Prominent disclaimer banner — always visible.
 * This application is ANALYSIS ONLY. No automated trading.
 */
export default function DisclaimerBanner() {
  return (
    <div className="bg-amber-900/30 border border-amber-700/50 rounded-lg px-4 py-2 flex items-center gap-2 text-sm text-amber-300">
      <span className="text-lg">⚠️</span>
      <span className="font-semibold">ANALYSIS ONLY — NO AUTOMATED TRADING</span>
      <span className="text-amber-400/80 hidden sm:inline">
        — This application generates market analysis signals only. It does not place, modify, or cancel trades. The final decision is always made manually by the user.
      </span>
    </div>
  );
}

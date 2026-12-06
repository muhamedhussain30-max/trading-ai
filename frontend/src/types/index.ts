// ============================================================
// Shared TypeScript types matching backend Pydantic schemas
// ============================================================

export type Signal = 'BUY' | 'SELL' | 'HOLD' | 'NO_TRADE';
export type Regime =
  | 'STRONG_BULLISH' | 'BULLISH' | 'SIDEWAYS'
  | 'BEARISH' | 'STRONG_BEARISH'
  | 'HIGH_VOLATILITY' | 'LOW_VOLATILITY';
export type Trend = 'STRONG_BULLISH' | 'BULLISH' | 'NEUTRAL' | 'BEARISH' | 'STRONG_BEARISH';
export type MarketStatus = 'OPEN' | 'CLOSED' | 'PRE_MARKET';

export interface HealthResponse {
  status: string;
  timestamp: string;
  upstox_configured: boolean;
  groq_configured: boolean;
  gemini_configured?: boolean;
  market_status: MarketStatus;
  version: string;
  disclaimer: string;
}

export interface SearchResult {
  symbol: string;
  name: string;
  exchange: string;
  instrument_type: string;
  instrument_key?: string;
}

export interface TechnicalIndicators {
  ltp?: number;
  rsi?: number;
  ema9?: number;
  ema21?: number;
  sma20?: number;
  sma50?: number;
  sma200?: number;
  macd?: number;
  macd_signal?: number;
  macd_histogram?: number;
  bb_upper?: number;
  bb_middle?: number;
  bb_lower?: number;
  bb_position?: number;
  atr?: number;
  adx?: number;
  plus_di?: number;
  minus_di?: number;
  vwap?: number;
  volume_ma?: number;
  volume_ratio?: number;
  momentum?: number;
  volatility?: number;
  support?: number;
  resistance?: number;
  swing_high?: number;
  swing_low?: number;
}

export interface XGBoostPrediction {
  up_probability?: number;
  down_probability?: number;
  neutral_probability?: number;
  predicted_direction: string;
  model_available: boolean;
  model_name?: string;
}

export interface RiskLevels {
  entry?: number;
  stop_loss?: number;
  target1?: number;
  target2?: number;
  risk_amount?: number;
  reward_amount?: number;
  risk_reward_ratio?: number;
  atr_used?: number;
  is_option?: boolean;
}

export interface SignalResult {
  symbol: string;
  instrument_type: string;
  timeframe: string;
  signal: Signal;
  original_signal?: Signal;
  confidence: number;
  opportunity_score: number;
  trend: Trend;
  regime: Regime;
  indicators?: TechnicalIndicators;
  ml_prediction?: XGBoostPrediction;
  risk_levels?: RiskLevels;
  reasons: string[];
  risks: string[];
  invalidation?: string;
  data_quality: string;
  model_available: boolean;
  model_id?: string | null;
  model_version?: string | null;
  training_date_range?: string | null;
  oos_metrics?: Record<string, unknown> | null;
  calibration_summary?: Record<string, unknown> | null;
  validation_status?: string;
  data_as_of?: string | null;
  freshness_status?: string;
  timeframe_votes?: Record<string, string>;
  sample_size?: number;
  failed_conditions?: string[];
  no_trade_reason?: string;
  timestamp?: string;
  // Option fields
  expiry?: string;
  strike?: number;
  option_type?: string;
  underlying_signal?: string;
  ai_analysis?: AIAnalysis;
}

export interface AIAnalysis {
  signal: string;
  summary: string;
  reasons: string[];
  risks: string[];
  invalidation: string;
  ai_available: boolean;
  ai_provider?: 'Gemini' | 'Groq';
  fallback_message?: string;
}

export interface OpportunityItem {
  rank: number;
  symbol: string;
  display_name: string;
  instrument_type: string;
  signal: Signal;
  opportunity_score: number;
  confidence: number;
  trend: Trend;
  regime: Regime;
  risk_reward?: number;
  entry?: number;
  stop_loss?: number;
  target1?: number;
  ltp?: number;
  reasons: string[];
  risks: string[];
  expiry?: string;
  strike?: number;
  option_type?: string;
}

export interface OpportunitiesResponse {
  opportunities: OpportunityItem[];
  total_scanned: number;
  qualified: number;
  filtered_out: number;
  no_quality_setup: boolean;
  message?: string;
  timestamp: string;
}

export interface MarketOverviewItem {
  symbol: string;
  name: string;
  ltp?: number;
  change?: number;
  change_pct?: number;
  trend?: string;
  regime?: string;
}

export interface OptionContract {
  instrument_key: string;
  symbol: string;
  underlying: string;
  expiry: string;
  strike: number;
  option_type: string;
  ltp?: number;
  bid?: number;
  ask?: number;
  volume?: number;
  oi?: number;
  oi_change?: number;
  iv?: number;
  delta?: number;
  gamma?: number;
  theta?: number;
  vega?: number;
  quote_timestamp?: string;
  quote_age_seconds?: number;
  intrinsic_value?: number;
  time_value?: number;
  is_synthetic?: boolean;
}

export interface OptionChainRow {
  strike: number;
  call?: OptionContract;
  put?: OptionContract;
}

export interface OptionChainResponse {
  underlying: string;
  underlying_ltp?: number;
  expiry: string;
  chain: OptionChainRow[];
  timestamp: string;
  is_synthetic?: boolean;
}

export interface OptionAnalysisResult {
  underlying: string;
  underlying_ltp?: number;
  underlying_trend: string;
  underlying_regime: string;
  underlying_signal: Signal;
  expiry: string;
  strike: number;
  option_type: string;
  dte: number;
  moneyness: string;
  option_data?: OptionContract;
  signal: Signal;
  confidence: number;
  opportunity_score: number;
  score_basis?: string;
  model_available?: boolean;
  reasons: string[];
  risks: string[];
  risk_levels?: RiskLevels;
  invalidation?: string;
  timestamp: string;
}

export interface BestOptionSetup {
  rank: number;
  instrument_key: string;
  strike: number;
  option_type: string;
  expiry: string;
  ltp?: number;
  opportunity_score: number;
  confidence: number;
  risk_reward?: number;
  signal: Signal;
  reasons: string[];
}

export interface OptionsScanCandidate {
  instrument_key: string;
  underlying: string;
  expiry: string;
  strike: number;
  option_type: string;
  ltp?: number;
  signal: string;
  opportunity_score: number;
  spread_pct: number;
  volume?: number | null;
  quote_age_seconds: number;
}

export interface OptionsScanResponse {
  status: 'market_closed' | 'no_trade' | 'scanned';
  market_status?: string;
  timestamp?: string;
  message?: string;
  candidates: OptionsScanCandidate[];
}

export interface CandleData {
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface PaperTrade {
  id: string;
  created_at: string;
  symbol: string;
  instrument_type: string;
  expiry?: string;
  strike?: number;
  option_type?: string;
  direction: string;
  entry_price: number;
  stop_loss: number;
  target1: number;
  target2?: number;
  risk_reward: number;
  current_price?: number;
  pnl?: number;
  pnl_pct?: number;
  status: string;
  status_label: string;
  closed_at?: string;
  close_price?: number;
  notes?: string;
}

export interface BacktestMetrics {
  total_setups: number;
  buy_setups: number;
  sell_setups: number;
  no_trade_setups: number;
  winning_setups: number;
  losing_setups: number;
  win_rate: number;
  avg_return: number;
  profit_factor: number;
  max_drawdown: number;
  sharpe_ratio: number;
  avg_risk_reward: number;
  initial_capital: number;
  final_capital: number;
  total_return_pct: number;
  consecutive_wins: number;
  consecutive_losses: number;
}

export interface BacktestResult {
  id: string;
  symbol: string;
  timeframe: string;
  start_date: string;
  end_date: string;
  metrics: BacktestMetrics;
  equity_curve: Array<{ date: string; capital: number }>;
  trade_log: Array<Record<string, unknown>>;
  disclaimer: string;
}

export interface TimeframeAnalysis {
  timeframe: string;
  trend: string;
  signal: string;
  confidence?: number;
  indicators: Partial<TechnicalIndicators>;
}

export interface MTFAnalysis {
  symbol: string;
  timeframes: TimeframeAnalysis[];
  overall_confirmation: string;
}

export interface SignalHistoryItem {
  id: string;
  timestamp: string;
  symbol: string;
  instrument_type: string;
  expiry?: string;
  strike?: number;
  option_type?: string;
  timeframe: string;
  price: number;
  signal: string;
  confidence: number;
  opportunity_score: number;
  entry?: number;
  stop_loss?: number;
  target1?: number;
  target2?: number;
  risk_reward?: number;
  market_regime?: string;
  reason?: string;
  status: string;
}

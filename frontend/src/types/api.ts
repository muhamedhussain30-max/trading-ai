export interface ErrorDetail {
  checkpoint_stale?: boolean;
  reason?: string;
  rounds_done?: number;
  message?: string;
}

export interface LossPoint {
  train_loss?: number;
  valid_loss?: number;
  train?: number;
  valid?: number;
}

export interface TrainingRecord {
  identity: string;
  trained_at: string;
  rows: number;
  data_hash: string;
  test_rows?: number;
  reasons?: string[];
  metrics?: { test_rows?: number };
}

export interface TrainingStatus {
  status?: string;
  stage?: string;
  stage_complete?: string;
  next_step?: string;
  detail?: string;
  error?: string;
  trained_dataset_count?: number;
  trained_rows_total?: number;
  trained_records?: TrainingRecord[];
  training_attempts?: TrainingRecord[];
  total_rounds?: number;
  completed_rounds?: number;
  loss_history?: LossPoint[];
  message?: string;
  data_fetched?: {
    symbol?: string; candle_count?: number; first_timestamp?: string; last_timestamp?: string;
    rows_dropped?: number; class_balance?: Record<string, { count: number; percent: number }>;
  };
  split_sizes?: {
    train_rows?: number; val_rows?: number; test_rows?: number;
    train_dates?: { first?: string; last?: string }; val_dates?: { first?: string; last?: string };
    test_dates?: { first?: string; last?: string }; embargo_rows?: number; untouched_holdout_rows?: number;
  };
  metrics?: {
    accuracy: number; f1: number; baseline_f1: number; log_loss: number;
    prior_baseline_log_loss?: number; uniform_log_loss?: number; best_iteration?: number;
    accepted: boolean; gate_reasons?: string[];
    untouched_holdout?: { rows: number; weighted_f1: number; log_loss: number };
  };
  walk_forward?: Array<{ fold: number; weighted_f1: number; baseline_weighted_f1: number; log_loss: number; baseline_log_loss: number; accuracy: number; baseline_accuracy: number }>;
  train_mlogloss?: number; valid_mlogloss?: number; elapsed_seconds?: number; eta_seconds?: number;
  last_checkpoint_at?: string;
  checkpoint?: { rounds_done?: number };
  [key: string]: unknown;
}

export interface TrainingPreview {
  rows?: number;
  class_balance?: Record<string, { count: number; percent: number }>;
}

export interface ChainRecorderStatus {
  status: string; running: boolean; desired_running: boolean; interval_minutes: number;
  last_snapshot_at?: string | null; snapshots_today: number; missed_intervals_today: number;
  total_days_recorded: number; average_spread_pct?: number | null; rows_per_snapshot?: number;
}

export interface OptionsTrainingStatus {
  status?: string;
  stage?: string;
  detail?: string;
  error?: string;
  trained_count?: number;
  stale_reason?: string;
  next_step?: string;
  stage_complete?: string;
  elapsed_seconds?: number;
  eta_seconds?: number;
  last_checkpoint_at?: string;
  completed_rounds?: number;
  total_rounds?: number;
  train_loss?: number;
  valid_loss?: number;
  loss_history?: LossPoint[];
  data_table?: Record<string, {
    days?: string[]; rows?: number; expiries?: string[]; strikes?: number;
    CE?: number; PE?: number; bad_rows_skipped?: number;
  }>;
  split_sizes?: {
    test_warning?: string;
    ranges?: Record<string, { first?: string; last?: string }>;
    [key: string]: number | string | { first?: string; last?: string } | undefined;
  };
  metrics?: OptionsModelMetrics;
  attempts?: Array<{ trained_at: string; reasons?: string[] }>;
  logs?: Array<{ at: string; stage: string; detail: string }>;
}

export interface OptionsMetricValue {
  rmse: number; spearman_ic: number;
}
export interface OptionsModelMetrics {
  accepted: boolean; rmse?: number; prior_baseline_rmse?: number;
  spearman_ic?: number; baseline_spearman_ic?: number; best_iteration?: number;
  eod_data_label?: string; eod_slippage_pct?: number; eod_slippage_rows?: number;
  reasons?: string[]; by_underlying?: Record<string, OptionsMetricValue>;
  by_option_type?: Record<string, OptionsMetricValue>;
  untouched_holdout?: { timestamps?: number; rmse?: number };
  backtest?: { trades?: number; gross_pnl?: number; net_pnl?: number; win_rate?: number; max_drawdown?: number; sharpe?: number; by_dte?: Record<string, number>; by_expiry_type?: Record<string, number> };
  baselines?: { train_mean?: { rmse?: number }; zero_change?: { rmse?: number }; ridge?: { rmse?: number } };
  oos_timestamps?: number; effective_sample_size?: number;
  ic_statistics?: { all?: { mean_ic?: number; std_ic?: number; t_stat?: number; positive_pct?: number }; by_option_type?: Record<string, { mean_ic?: number; t_stat?: number; positive_pct?: number }> };
  walk_forward?: Array<{ fold: number; rmse?: number; oos_timestamps?: number }>;
  zero_importance_features_dropped_and_rerun?: string[];
}

export interface PaperOptionCandidate {
  instrument_key: string; underlying: string; strike: number; option_type: string;
  expiry: string; dte: number; status?: string; bid: number; ask: number;
  spread_pct: number; lot_size: number; oi: number; break_even_exit: number;
  delta?: number; theta?: number; iv?: number; quote_age_seconds: number;
  estimated_charges_one_lot: number; unverified_rates?: string[]; reasons: string[];
  target_scenario: { price: number; gross: number; charges: number; net: number };
  stop_scenario: { price: number; gross: number; charges: number; net: number };
}

export interface PaperSuggestion {
  status: string; message?: string; contract_count: number;
  rejected?: Record<string, number>; capital_needed_one_lot?: number;
  gate?: { failed_conditions?: string[] }; candidates: PaperOptionCandidate[];
}

export interface PaperSessionTrade {
  opened_at: string; exit_time?: string; contract: string; quantity: number;
  entry_price: number; exit_price?: number; assumed_fill?: boolean; assumed_exit?: boolean;
  gross_pnl: number; charges: number; net_pnl: number; reason_for_exit?: string;
  running_capital: number;
}

export interface PaperSessionEvent { created_at?: string; message: string }
export interface PaperSession {
  status?: string; market_status?: string; data_as_of?: string; token_expires_in_seconds?: number;
  halt_reason?: string; cash?: number;
  equity_curve?: Array<{ created_at: string; equity: number }>;
  active_position?: Record<string, string | number | boolean | null>;
  live_position?: Record<string, string | number | boolean | null>;
  stats?: Record<string, number>;
  trades?: PaperSessionTrade[]; events?: PaperSessionEvent[];
}

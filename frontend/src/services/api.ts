/**
 * API service layer.
 * All calls go to the FastAPI backend — never directly to broker APIs.
 */
import axios from 'axios';
import type { AxiosError } from 'axios';
import type {
  BacktestResult,
  CandleData,
  HealthResponse,
  MTFAnalysis,
  OptionAnalysisResult,
  OptionChainResponse,
  OptionsScanResponse,
  OpportunitiesResponse,
  PaperTrade,
  SearchResult,
  SignalResult,
} from '../types';
import type { OptionsTrainingStatus, PaperSession, PaperSuggestion, TrainingPreview, TrainingStatus } from '../types/api';

const api = axios.create({
  baseURL: '/api',
  timeout: 30000,
});

export const getApiError = (error: unknown): { message?: string; detail?: unknown } => {
  if (axios.isAxiosError<{ detail?: unknown }>(error)) {
    return { message: error.message, detail: error.response?.data?.detail };
  }
  return { message: error instanceof Error ? error.message : undefined };
};

export const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

// Surface actionable messages for unavailable and rate-limited APIs.
api.interceptors.response.use(
  r => r,
  (error: AxiosError<{ detail?: string }>) => {
    if (error.response?.status === 503) {
      const detail = error.response.data?.detail ?? 'Live market data unavailable.';
      return Promise.reject(new Error('DATA_UNAVAILABLE: ' + detail));
    }
    if (error.response?.status === 429) {
      return Promise.reject(new Error(error.response.data?.detail ?? 'API rate limit reached. Try again shortly.'));
    }
    return Promise.reject(error);
  }
);

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------

export const fetchHealth = (): Promise<HealthResponse> =>
  api.get('/health').then(r => r.data);

export const fetchGeminiKeyStatus = (): Promise<{ configured: boolean }> =>
  api.get('/settings/gemini-key').then(r => r.data);
export const saveGeminiApiKey = (key: string): Promise<{ configured: boolean }> =>
  api.put('/settings/gemini-key', { key }).then(r => r.data);

export const fetchGlobalMarketStatus = () => api.get('/market/status').then(r => r.data);

export const fetchModelStatus = (symbol: string, timeframe = '1d') =>
  api.get(`/models/status/${symbol}`, { params: { timeframe } }).then(r => r.data);

export const fetchTrainingStatus = (symbol: string, timeframe: string): Promise<TrainingStatus> =>
  api.get<TrainingStatus>('/training/status', { params: { symbol, timeframe } }).then(r => r.data);

export const fetchTrainingPreview = (symbol: string, timeframe: string, threshold_mode: string,
                                     threshold_pct: number, atr_k: number): Promise<TrainingPreview> =>
  api.get<TrainingPreview>('/training/preview', { params: { symbol, timeframe, threshold_mode, threshold_pct, atr_k } }).then(r => r.data);

export const startModelTraining = (symbol: string, timeframe: string, options?: Record<string, unknown>) =>
  api.post('/training/start', { symbol, timeframe, ...options }).then(r => r.data);

export const stopModelTraining = () => api.post('/training/stop').then(r => r.data);

export const resetModelTraining = (symbol: string, timeframe: string) =>
  api.post('/training/reset', { symbol, timeframe, confirm: true }).then(r => r.data);

export const fetchOptionsModelStatus = (timeframe: string): Promise<OptionsTrainingStatus> =>
  api.get<OptionsTrainingStatus>('/options-model/status', { params: { timeframe } }).then(r => r.data);
export const startOptionsModelTraining = (timeframe: string, underlyings: string[], options: Record<string, unknown> = {}) =>
  api.post('/options-model/start', { timeframe, underlyings, ...options }).then(r => r.data);
export const stopOptionsModelTraining = () => api.post('/options-model/stop').then(r => r.data);
export const resetOptionsModelTraining = (timeframe: string) =>
  api.post('/options-model/reset', { timeframe, confirm: true }).then(r => r.data);

export interface ChainRecorderStatus {
  status: string;
  running: boolean;
  desired_running: boolean;
  interval_minutes: number;
  last_snapshot_at?: string | null;
  snapshots_today: number;
  missed_intervals_today: number;
  total_days_recorded: number;
  average_spread_pct?: number | null;
  rows_per_snapshot?: number;
}

export const fetchChainRecorderStatus = (): Promise<ChainRecorderStatus> =>
  api.get('/recorder/status').then(r => r.data);
export const startChainRecorder = (interval_minutes = 5): Promise<ChainRecorderStatus> =>
  api.post('/recorder/start', { interval_minutes }).then(r => r.data);
export const stopChainRecorder = (): Promise<ChainRecorderStatus> =>
  api.post('/recorder/stop').then(r => r.data);

// ---------------------------------------------------------------------------
// Market
// ---------------------------------------------------------------------------

export const fetchMarketOverview = () =>
  api.get('/market/overview').then(r => r.data);

export const searchInstruments = (query: string): Promise<{ results: SearchResult[] }> =>
  api.get('/search', { params: { q: query } }).then(r => r.data);

export const fetchCandles = (
  symbol: string,
  timeframe = '1d',
  days = 365,
): Promise<{ candles: CandleData[]; data_source?: string }> =>
  api.get(`/candles/${symbol}`, { params: { timeframe, days } }).then(r => r.data);

export const fetchIndicators = (symbol: string, timeframe = '1d') =>
  api.get(`/indicators/${symbol}`, { params: { timeframe } }).then(r => r.data);

export const fetchRegime = (symbol: string) =>
  api.get(`/regime/${symbol}`).then(r => r.data);

export const fetchSignal = (
  symbol: string,
  timeframe = '1d',
  includeAI = false,
): Promise<SignalResult> =>
  api.get(`/signal/${symbol}`, { params: { timeframe, include_ai: includeAI } }).then(r => r.data);

export const fetchOpportunities = (params?: {
  top_n?: number;
  timeframe?: string;
  signal_filter?: string;
  trend_filter?: string;
  instrument_type?: string;
  min_confidence?: number;
  min_score?: number;
}): Promise<OpportunitiesResponse> =>
  api.get('/opportunities', { params }).then(r => r.data);

export const fetchMTF = (symbol: string): Promise<MTFAnalysis> =>
  api.get(`/mtf/${symbol}`).then(r => r.data);

export const fetchSignalHistory = (params?: {
  page?: number;
  page_size?: number;
  symbol?: string;
}) => api.get('/signals/history', { params }).then(r => r.data);

// ---------------------------------------------------------------------------
// Options
// ---------------------------------------------------------------------------

export const fetchExpiries = (symbol: string): Promise<{ expiries: string[]; source: string }> =>
  api.get(`/options/${symbol}/expiries`).then(r => r.data);

export const fetchOptionChain = (
  symbol: string,
  expiry: string,
): Promise<OptionChainResponse> =>
  api.get(`/options/${symbol}/chain`, { params: { expiry } }).then(r => r.data);

export const fetchBestOptions = (symbol: string, expiry: string, top_n = 3) =>
  api.get(`/options/${symbol}/best`, { params: { expiry, top_n } }).then(r => r.data);

export const fetchOptionsScan = (underlyings: string, top_n = 10) =>
  api.get<OptionsScanResponse>('/options/scan', { params: { underlyings, top_n }, timeout: 90000 }).then(r => r.data);

export const analyzeOption = (
  underlying: string,
  expiry: string,
  strike: number,
  option_type: string,
): Promise<OptionAnalysisResult> =>
  api.get('/options/analyze', { params: { underlying, expiry, strike, option_type } }).then(r => r.data);

// ---------------------------------------------------------------------------
// Paper analysis
// ---------------------------------------------------------------------------

export const createPaperTrade = (data: Record<string, unknown>): Promise<{ trade: PaperTrade }> =>
  api.post('/paper', data).then(r => r.data);

export const fetchPaperTrades = (page = 1, page_size = 20) =>
  api.get('/paper', { params: { page, page_size } }).then(r => r.data);

export const updatePaperPrice = (tradeId: string, current_price: number) =>
  api.patch(`/paper/${tradeId}/price`, null, { params: { current_price } }).then(r => r.data);

export const closePaperTrade = (tradeId: string, close_price: number) =>
  api.patch(`/paper/${tradeId}/close`, null, { params: { close_price } }).then(r => r.data);

export const fetchPaperSettings = () => api.get('/paper/settings').then(r => r.data);
export const suggestPaperOptions = (capital: string | number, research_mode = false): Promise<PaperSuggestion> =>
  api.post<PaperSuggestion>('/paper/suggest', { capital, underlying: 'NIFTY', research_mode }, { timeout: 90000 }).then(r => r.data);
export const estimateTradingCharges = (data: Record<string, unknown>) =>
  api.post('/paper/charges', data).then(r => r.data);
export const fetchPaperSession = (): Promise<PaperSession> => api.get<PaperSession>('/paper/status').then(r => r.data);
export const startPaperSession = (capital: string | number, mode: 'validated' | 'research') =>
  api.post('/paper/start', { capital, mode }).then(r => r.data);
export const stopPaperSession = () => api.post('/paper/stop').then(r => r.data);

// ---------------------------------------------------------------------------
// Backtest
// ---------------------------------------------------------------------------

export const runBacktest = (params: {
  symbol: string;
  instrument_type?: string;
  timeframe?: string;
  start_date: string;
  end_date: string;
  initial_capital?: number;
  risk_per_trade?: number;
  min_confidence?: number;
  min_score?: number;
  min_rr?: number;
}): Promise<BacktestResult> =>
  api.post('/backtest', params, { timeout: 90000 }).then(r => r.data);

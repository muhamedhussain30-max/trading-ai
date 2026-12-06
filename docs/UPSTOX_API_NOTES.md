# Upstox API Notes - Verified Facts and Requirements

## Verified from Existing Implementation

### 1. Authentication
- Uses Upstox Analytics/Data token as Bearer token in Authorization header
- Analytics token works for all REST market data without OAuth flow
- WebSocket streaming requires OAuth access token (Analytics token returns HTTP 410)

### 2. Base URLs
- V2: `https://api.upstox.com/v2`
- V3: `https://api.upstox.com/v3` (tried first for historical candles)

### 3. Historical Candles Endpoint
- **V3 Path**: `/historical-candle/{instrument_key}/{timeframe}/{to_date}/{from_date}`
- **V2 Path**: `/historical-candle/{instrument_key}/{timeframe}/{to_date}/{from_date}`
- For intraday timeframes: `/historical-candle/intraday/{instrument_key}/{timeframe}` (no date params)
- Response format: `[timestamp, open, high, low, close, volume, open_interest?]`

### 4. Timeframe Mapping
```javascript
TF_MAP = {
  "1m":  "1minute",
  "3m":  "3minute", 
  "5m":  "5minute",
  "15m": "15minute",
  "30m": "30minute",
  "1h":  "60minute",
  "4h":  "240minute",
  "1d":  "day",
  "1w":  "week",
  "1M":  "month"
}
```

### 5. Intraday Data Limits (from code comments)
- 1minute: 1 day max
- 3minute: 3 days max
- 5minute: 7 days max
- 15minute: 14 days max
- 30minute: 14 days max
- 60minute: 30 days max
- 240minute: 30 days max

### 6. Market Data Endpoints
- LTP: `/market-quote/ltp`
- OHLC: `/market-quote/ohlc`
- Quote: `/market-quote/quotes`
- Option Chain: `/option/chain`
- Option Expiry Dates: `/option/contract`

### 7. Rate Limiting & Behavior
- Current implementation uses tenacity for retry (3 attempts, exponential backoff)
- No explicit rate limiting observed in current code
- Analytics token does NOT support WebSocket streaming (returns HTTP 410)

## Requirements to Verify from Official Docs

### 1. Historical Data Access Limits
- [ ] Confirm exact date range limits per timeframe interval
- [ ] Verify if limits differ between V2 and V3 endpoints
- [ ] Check if there are per-day or per-minute request limits
- [ ] Verify token expiration behavior and refresh requirements

### 2. Option Chain Specifics
- [ ] Confirm format of option chain response
- [ ] Verify availability of Greeks data (delta, gamma, theta, vega)
- [ ] Check if implied volatility is provided in API response
- [ ] Confirm lot size information in contract details
- [ ] Verify expiry date format and holiday adjustments

### 3. Instrument Master & Search
- [ ] Verify instrument key format for stocks vs indices vs options
- [ ] Check search endpoint capabilities and limits
- [ ] Confirm availability of sector/classification data
- [ ] Verify lot size and tick size information in instrument master

### 4. WebSocket Streaming (if OAuth token available)
- [ ] Verify current WebSocket endpoint URL and version
- [ ] Check message format and frequency
- [ ] Confirm subscription/instrument limits
- [ ] Verify reconnection behavior and heartbeat requirements

### 5. Rate Limits & Quotas
- [ ] Confirm requests per second/minute/hour limits
- [ ] Verify different limits for different endpoint types
- [ ] Check if limits vary by token type (Analytics vs OAuth)
- [ ] Verify burst rate limits and error codes (429 vs others)

### 6. Data Quality & Reliability
- [ ] Confirm timestamp format and timezone (IST/UTC)
- [ ] Verify data completeness guarantees
- [ ] Check for known data gaps or issues per instrument type
- [ ] Verify corporate action adjustments (splits, bonuses, dividends)

### 7. Error Handling
- [ ] Document all possible HTTP error codes and meanings
- [ ] Verify rate limit error responses and retry-after headers
- [ ] Check authentication error codes and token expiry signals
- [ ] Verify maintenance/downtime indicators

## Implementation Notes for Data Collection

### Historical Collection Strategy
1. Determine maximum accessible history per timeframe from API limits
2. Calculate required chunks based on per-request date range limits
3. Fetch chronologically from oldest to newest to enable resumability
4. Implement gap detection and reporting for unavailable ranges
5. Store actual coverage metadata per instrument/timeframe

### Rate Limiting Approach
1. Implement token bucket or leaky bucket rate limiter
2. Honor documented limits with configurable safety margins
3. Implement exponential backoff with jitter on 429 responses
4. Queue requests during rate limit periods rather than dropping

### Error Recovery
1. Distinguish between transient errors (network, 5xx) and permanent errors (4xx except 429)
2. Implement circuit breaker pattern for persistent failures
3. Cache failed requests for retry during next cycle
4. Provide clear status reporting for data collection health

## Verification Checklist for Live Implementation

Before enabling live data collection with real credentials:
- [ ] Verify all endpoints return expected data formats
- [ ] Confirm authentication works with real Analytics token
- [ ] Test historical data collection for multiple timeframes
- [ ] Validate rate limiting behavior under load
- [ ] Test error recovery scenarios (network issues, token expiry)
- [ ] Confirm data quality and completeness for trading hours
- [ ] Verify timezone handling and market holiday adjustments

## Security & Compliance Notes

1. **Read-Only Only**: Analytics token provides read-only market data access
2. **No Order Execution**: This system will never place, modify, or cancel orders
3. **Credential Security**: All tokens stored backend-only, never in logs or frontend
4. **Data Usage**: Market data used strictly for analysis and signal generation
5. **Terms of Service**: Implementation will comply with Upstox API terms of use

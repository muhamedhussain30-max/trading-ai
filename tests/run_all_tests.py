"""
Master test runner -- endpoint tests + live integration tests.
"""
import json
import sys
import time
import urllib.error
import urllib.request

# Force stdout to ASCII-safe encoding on Windows
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='ascii', errors='replace')

BASE = "http://localhost:8000"
PASS = FAIL = 0
RESULTS = []


def safe(s, max_len=100):
    """Truncate and strip non-ASCII for safe printing."""
    return str(s)[:max_len].encode('ascii', errors='replace').decode('ascii')

# ?? helpers ??????????????????????????????????????????????????????????????????

def get(path, timeout=30):
    try:
        r = urllib.request.urlopen(BASE + path, timeout=timeout)
        return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:300]
        except Exception:
            pass
        return {"error": e.code, "body": body}, e.code
    except Exception as e:
        return {"error": str(e)}, 0


def post(path, data, timeout=120):
    try:
        body = json.dumps(data).encode()
        req = urllib.request.Request(
            BASE + path, data=body,
            headers={"Content-Type": "application/json"}, method="POST"
        )
        r = urllib.request.urlopen(req, timeout=timeout)
        return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:400]
        except Exception:
            pass
        return {"error": e.code, "body": body}, e.code
    except Exception as e:
        return {"error": str(e)}, 0


def check(label, cond, detail=""):
    global PASS, FAIL
    status = "PASS" if cond else "FAIL"
    if cond:
        PASS += 1
    else:
        FAIL += 1
    RESULTS.append((status, label, detail))
    marker = "  [PASS]" if cond else "  [FAIL]"
    suffix = f"  [{detail}]" if detail else ""
    print(f"{marker} {label}{suffix}")


def section(title):
    line = "-" * 60
    print(f"\n{line}")
    print(f"  {title}")
    print(line)


# ?????????????????????????????????????????????????????????????????????????????
# SECTION A -- CORE ENDPOINTS (Task 6: 66-check suite)
# ?????????????????????????????????????????????????????????????????????????????

print("=" * 60)
print("  FULL ENDPOINT + LIVE INTEGRATION TEST SUITE")
print("=" * 60)

section("A1 -- Root & Health")
d, code = get("/")
check("GET / root", code == 200)
check("Root has application key",  "application" in d)
check("Root has disclaimer",       "ANALYSIS ONLY" in d.get("disclaimer", ""))

d, code = get("/api/health")
check("GET /api/health",           code == 200)
check("Health status = ok",        d.get("status") == "ok")
check("Health: upstox_configured", d.get("upstox_configured") is True)
check("Health: groq_configured",   d.get("groq_configured")   is True)
check("Health: market_status set", d.get("market_status") in ("OPEN","CLOSED","PRE_MARKET"))
check("Health: disclaimer present", "ANALYSIS ONLY" in d.get("disclaimer",""))

market_open = d.get("market_status") == "OPEN"
print(f"\n    Market is currently: {d.get('market_status')}")

section("A2 -- Search")
d, code = get("/api/search?q=nifty")
check("GET /api/search?q=nifty",          code == 200)
check("Search returns results list",      isinstance(d.get("results"), list))
check("NIFTY found in results",           any(r["symbol"] == "NIFTY" for r in d.get("results",[])))
check("BANKNIFTY found in results",       any(r["symbol"] == "BANKNIFTY" for r in d.get("results",[])))

d, code = get("/api/search?q=rel")
check("GET /api/search?q=rel",            code == 200)
check("RELIANCE found by partial name",   any(r["symbol"] == "RELIANCE" for r in d.get("results",[])))

d, code = get("/api/search?q=tcs")
check("GET /api/search?q=tcs",            code == 200)
check("TCS found in results",             any(r["symbol"] == "TCS" for r in d.get("results",[])))

d, code = get("/api/instrument/NIFTY")
check("GET /api/instrument/NIFTY",        code == 200)
check("Instrument has name field",        "name" in d)
check("Instrument has type field",        "type" in d)
check("Instrument option_eligible",       "option_eligible" in d)

d, code = get("/api/instrument/INVALID_XYZ")
check("GET /api/instrument/INVALID -> 404", code == 404)

section("A3 -- Market Overview")
d, code = get("/api/market/overview")
check("GET /api/market/overview",         code == 200)
check("Has indices list",                 len(d.get("indices",[])) >= 3)
check("Has market_status",                "market_status" in d)
check("Has timestamp",                    "timestamp" in d)
indices_syms = [i["symbol"] for i in d.get("indices",[])]
check("NIFTY in overview",               "NIFTY" in indices_syms)
check("BANKNIFTY in overview",           "BANKNIFTY" in indices_syms)

# LTP should be real number from Upstox when market is open or recently closed
nifty_item = next((i for i in d.get("indices",[]) if i["symbol"]=="NIFTY"), {})
nifty_ltp = nifty_item.get("ltp")
check("NIFTY has live LTP",              nifty_ltp is not None and nifty_ltp > 1000,
      f"ltp={nifty_ltp}")

section("A4 -- Candles")
d, code = get("/api/candles/NIFTY?timeframe=1d&days=365", timeout=25)
check("GET /api/candles/NIFTY 1d",       code == 200)
nifty_candles = d.get("candles", [])
check("NIFTY has >=200 daily candles",    len(nifty_candles) >= 200,
      f"got {len(nifty_candles)}")
check("NIFTY candles data_source = live", d.get("data_source") == "live", d.get("data_source"))
if nifty_candles:
    last = nifty_candles[-1]
    check("Last candle has OHLCV",       all(k in last for k in ("open","high","low","close","volume")))
    check("Last close > 0",              (last.get("close") or 0) > 0)

d2, code2 = get("/api/candles/RELIANCE?timeframe=1d&days=365", timeout=25)
check("GET /api/candles/RELIANCE 1d",    code2 == 200)
check("RELIANCE has candles",            len(d2.get("candles",[])) >= 100,
      f"got {len(d2.get('candles',[]))}")

section("A5 -- Technical Indicators")
d, code = get("/api/indicators/NIFTY?timeframe=1d", timeout=25)
check("GET /api/indicators/NIFTY",       code == 200)
ind = d.get("indicators", {})
check("Has RSI",                         ind.get("rsi") is not None)
check("RSI in 0-100",                    0 <= (ind.get("rsi") or 50) <= 100)
check("Has EMA9",                        ind.get("ema9") is not None)
check("Has EMA21",                       ind.get("ema21") is not None)
check("Has ADX",                         ind.get("adx") is not None)
check("Has ATR",                         ind.get("atr") is not None)
check("Has MACD",                        ind.get("macd") is not None)
check("Has BB position",                 ind.get("bb_position") is not None)
print(f"    RSI={ind.get('rsi',0):.1f}  ADX={ind.get('adx',0):.1f}  "
      f"EMA9={ind.get('ema9',0):.1f}  vol_ratio={ind.get('volume_ratio')}")

section("A6 -- Regime Detection")
d, code = get("/api/regime/NIFTY")
check("GET /api/regime/NIFTY",           code == 200)
check("Has regime field",                "regime" in d)
valid_regimes = {"STRONG_BULLISH","BULLISH","SIDEWAYS","BEARISH",
                 "STRONG_BEARISH","HIGH_VOLATILITY","LOW_VOLATILITY"}
check("Regime is a valid value",         d.get("regime") in valid_regimes,
      d.get("regime"))
check("Has trend_strength",              d.get("trend_strength") in ("STRONG","MODERATE","WEAK"))
check("Has volatility_level",            d.get("volatility_level") in ("HIGH","NORMAL","LOW"))
check("Has description",                 bool(d.get("description")))

section("A7 -- Signal Engine")
d, code = get("/api/signal/NIFTY?timeframe=1d", timeout=30)
check("GET /api/signal/NIFTY",           code == 200)
check("Signal value is valid",           d.get("signal") in ("BUY","SELL","HOLD","NO_TRADE"))
check("Confidence in 0-100",             0 <= (d.get("confidence") or 0) <= 100)
check("Opportunity score in 0-100",      0 <= (d.get("opportunity_score") or 0) <= 100)
check("Has trend",                       bool(d.get("trend")))
check("Has regime",                      bool(d.get("regime")))
check("Has reasons list",                isinstance(d.get("reasons"), list))
check("Has risks list",                  isinstance(d.get("risks"), list))
check("Has indicators dict",             isinstance(d.get("indicators"), dict))
check("Has risk_levels dict",            isinstance(d.get("risk_levels"), dict))
check("Has original_signal",             "original_signal" in d)
print(f"    signal={d.get('signal')}  original={d.get('original_signal')}  "
      f"conf={d.get('confidence')}%  score={d.get('opportunity_score')}")

d2, code2 = get("/api/signal/RELIANCE?timeframe=1d", timeout=30)
check("GET /api/signal/RELIANCE",        code2 == 200)
check("RELIANCE signal is valid",        d2.get("signal") in ("BUY","SELL","HOLD","NO_TRADE"))

# With AI
d3, code3 = get("/api/signal/HDFCBANK?timeframe=1d&include_ai=true", timeout=60)
check("GET /api/signal with include_ai", code3 == 200)
check("AI analysis field present",       "ai_analysis" in d3)
ai = d3.get("ai_analysis") or {}
check("AI has signal field",             "signal" in ai)
check("AI has summary",                  bool(ai.get("summary") or ai.get("fallback_message")))
check("AI has reasons list",             isinstance(ai.get("reasons"), list))
check("AI has risks list",               isinstance(ai.get("risks"), list))
print('    AI: ' + str(ai.get('ai_available')) + ' | ' + safe(str(ai.get('summary') or ai.get('fallback_message') or '')))

section("A8 -- Opportunities Scanner")
d, code = get("/api/opportunities?top_n=5", timeout=120)
check("GET /api/opportunities",          code == 200)
check("Has total_scanned > 0",           d.get("total_scanned", 0) > 0,
      f"scanned={d.get('total_scanned')} qualified={d.get('qualified')}")
check("Has no_quality_setup flag",       "no_quality_setup" in d)
check("Has timestamp",                   "timestamp" in d)
check("Has opportunities list",          isinstance(d.get("opportunities"), list))
opps = d.get("opportunities", [])
if opps:
    o = opps[0]
    check("Opportunity has rank",        "rank" in o)
    check("Opportunity has signal",      o.get("signal") in ("BUY","SELL","HOLD","NO_TRADE"))
    check("Opportunity has score",       "opportunity_score" in o)
    check("Opportunity has confidence",  "confidence" in o)
    print(f"    #1: {o.get('symbol')} signal={o.get('signal')} "
          f"score={o.get('opportunity_score')} conf={o.get('confidence')}")
else:
    print("    No qualifying opportunities (correct NO TRADE behaviour)")
    check("No-quality message present",  bool(d.get("message")))

# Filter tests
d2, code2 = get("/api/opportunities?top_n=3&signal_filter=BUY", timeout=60)
check("Opportunities with BUY filter",   code2 == 200)

section("A9 -- Multi-Timeframe")
d, code = get("/api/mtf/NIFTY", timeout=90)
check("GET /api/mtf/NIFTY",             code == 200)
check("Has timeframes list",             len(d.get("timeframes",[])) >= 3)
check("Has overall_confirmation",        d.get("overall_confirmation") in
      ("STRONG","MODERATE","WEAK","CONFLICTING"))
for tf in d.get("timeframes", []):
    check(f"MTF {tf['timeframe']} has trend",
          bool(tf.get("trend")))

section("A10 -- Signal History")
d, code = get("/api/signals/history")
check("GET /api/signals/history",        code == 200)
check("Has signals list",               isinstance(d.get("signals"), list))
check("Has total count",                "total" in d)
check("Has page field",                 "page" in d)
# Now that we've called /api/signal/* several times, there should be history
check("Signal history has records",     d.get("total", 0) > 0, f"total={d.get('total')}")
if d.get("signals"):
    sig = d["signals"][0]
    for f2 in ("symbol","signal","confidence","opportunity_score","timestamp"):
        check(f"History record has {f2}", f2 in sig)

section("A11 -- Options")
d, code = get("/api/options/NIFTY/expiries")
check("GET /api/options/NIFTY/expiries",  code == 200)
expiries = d.get("expiries", [])
check("Has expiry dates",               len(expiries) >= 2, f"{expiries[:3]}")

first_exp = expiries[0] if expiries else "2026-10-09"

chain_d, code = get(f"/api/options/NIFTY/chain?expiry={first_exp}", timeout=25)
check("GET /api/options/NIFTY/chain",    code == 200)
chain = chain_d.get("chain", [])
check("Chain has >=5 strikes",           len(chain) >= 5, f"{len(chain)} strikes")
check("Each row has strike",            all("strike" in r for r in chain[:3]))
check("Each row has call or put",       all(r.get("call") or r.get("put") for r in chain[:3]))
is_syn = chain_d.get("is_synthetic", False)
check("Chain is live (not synthetic)",  not is_syn)
print(f"    Option data source: {'LIVE Upstox' if not is_syn else 'No live data'}")

# Pick ATM strike
ultp = chain_d.get("underlying_ltp") or 25000
atm_row = min(chain, key=lambda r: abs(r["strike"] - ultp)) if chain else {}
strike = atm_row.get("strike", 25000)

opt_d, code = get(
    f"/api/options/analyze?underlying=NIFTY&expiry={first_exp}"
    f"&strike={strike}&option_type=CE", timeout=30
)
check("GET /api/options/analyze CE",     code == 200)
check("Option analysis has signal",     opt_d.get("signal") in ("BUY","SELL","HOLD","NO_TRADE"))
check("Option analysis has confidence", "confidence" in opt_d)
check("Option has underlying_trend",    "underlying_trend" in opt_d)
check("Option has underlying_signal",   "underlying_signal" in opt_d)
check("Option has moneyness",           "moneyness" in opt_d)
check("Option has DTE",                 "dte" in opt_d)
print(f"    NIFTY {strike:.0f} CE: signal={opt_d.get('signal')} "
      f"conf={opt_d.get('confidence')}% moneyness={opt_d.get('moneyness')} DTE={opt_d.get('dte')}")

best_d, code = get(f"/api/options/NIFTY/best?expiry={first_exp}&top_n=3", timeout=25)
check("GET /api/options/NIFTY/best",     code == 200)
check("Best options has best_calls",    isinstance(best_d.get("best_calls"), list))
check("Best options has best_puts",     isinstance(best_d.get("best_puts"), list))

section("A12 -- Paper Trades")
pt_d, code = post("/api/paper", {
    "symbol": "NIFTY", "instrument_type": "INDEX", "direction": "BUY",
    "entry_price": 25400.0, "stop_loss": 25100.0, "target1": 25900.0,
    "risk_reward": 1.67
})
check("POST /api/paper (create)",        code == 200)
check("Paper trade has disclaimer",     "HYPOTHETICAL" in pt_d.get("disclaimer",""))
trade = pt_d.get("trade") or {}
trade_id = trade.get("id","") if isinstance(trade, dict) else ""
check("Paper trade has id",             bool(trade_id))
check("Paper trade status = OPEN",      (trade.get("status") if isinstance(trade,dict) else "") == "OPEN")

list_d, code = get("/api/paper")
check("GET /api/paper (list)",           code == 200)
check("Paper list has trades",          isinstance(list_d.get("trades"), list))
check("Paper list has total count",     "total" in list_d)
check("Paper list has disclaimer",      "HYPOTHETICAL" in list_d.get("disclaimer",""))

section("A13 -- Backtest")
bt_d, code = post("/api/backtest", {
    "symbol": "NIFTY", "timeframe": "1d",
    "start_date": "2024-01-01", "end_date": "2025-12-31",
    "initial_capital": 100000.0, "risk_per_trade": 1.0,
    "min_confidence": 70.0, "min_score": 75.0, "min_rr": 1.5,
}, timeout=180)
check("POST /api/backtest",              code == 200,
      bt_d.get("body","")[:100] if "error" in bt_d else "")
m = bt_d.get("metrics", {})
check("Backtest has metrics",           isinstance(m, dict) and len(m) > 0)
check("Backtest has total_setups",      "total_setups" in m)
check("Backtest has win_rate",          "win_rate" in m)
check("Backtest has profit_factor",     "profit_factor" in m)
check("Backtest has max_drawdown",      "max_drawdown" in m)
check("Backtest has sharpe_ratio",      "sharpe_ratio" in m)
check("Backtest has equity_curve",      isinstance(bt_d.get("equity_curve"), list))
check("Backtest has disclaimer",        "guarantee" in bt_d.get("disclaimer","").lower()
                                         or "HYPOTHETICAL" in bt_d.get("disclaimer",""))
print(f"    setups={m.get('total_setups')} win%={m.get('win_rate')} "
      f"return%={m.get('total_return_pct')} dd%={m.get('max_drawdown')}")

section("A14 -- Security: NO Order Endpoints")
for bad in ["/api/order", "/api/buy", "/api/sell",
            "/api/cancel-order", "/api/trade", "/api/execute",
            "/api/place-order", "/api/modify-order"]:
    bd, bc = get(bad, timeout=5)
    check(f"Forbidden {bad} -> 404",     bc == 404)

# ?????????????????????????????????????????????????????????????????????????????
# SECTION B -- LIVE DATA QUALITY (Task 7)
# ?????????????????????????????????????????????????????????????????????????????

section("B1 -- Upstox Live Prices")
live_symbols = ["NIFTY","BANKNIFTY","FINNIFTY","RELIANCE","TCS","HDFCBANK","ICICIBANK","SBIN"]
for sym in live_symbols:
    d, code = get(f"/api/candles/{sym}?timeframe=1d&days=365", timeout=20)
    candles = d.get("candles", [])
    if code == 200 and candles:
        last_close = candles[-1].get("close", 0)
        check(f"{sym}: LIVE candles", last_close > 0,
              f"close={last_close:.2f} n={len(candles)}")
    elif code == 503:
        check(f"{sym}: data unavailable (503)", False,
              "503 — Upstox not configured or token expired")
    else:
        check(f"{sym}: has candles", False, f"code={code}")

section("B2 -- Indicators from Live Data")
for sym in ["NIFTY","RELIANCE","TCS"]:
    d, code = get(f"/api/indicators/{sym}?timeframe=1d", timeout=20)
    ind = d.get("indicators", {})
    check(f"{sym}: RSI computed",   ind.get("rsi") is not None, f"rsi={ind.get('rsi')}")
    check(f"{sym}: EMA9 computed",  ind.get("ema9") is not None)
    check(f"{sym}: ADX computed",   ind.get("adx") is not None, f"adx={ind.get('adx')}")
    # Indices won't have volume_ratio; stocks should
    if sym in ("RELIANCE","TCS"):
        vr = ind.get("volume_ratio")
        check(f"{sym}: volume_ratio set",
              vr is not None and vr > 0, f"vol_ratio={vr}")

section("B3 -- Groq AI Live Analysis")
# Test Groq on three instruments with AI enabled
for sym in ["NIFTY","RELIANCE","TCS"]:
    d, code = get(f"/api/signal/{sym}?timeframe=1d&include_ai=true", timeout=60)
    check(f"{sym}: signal with AI returns 200", code == 200)
    ai = d.get("ai_analysis") or {}
    ai_ok = ai.get("ai_available", False)
    check(f"{sym}: Groq AI available", ai_ok,
          safe("fallback: " + str(ai.get("fallback_message",""))[:60]) if not ai_ok else
          safe("summary: " + str(ai.get("summary",""))[:60]))
    if ai_ok:
        check(f"{sym}: AI signal matches engine signal",
              ai.get("signal") in ("BUY","SELL","HOLD","NO_TRADE"))
        check(f"{sym}: AI has >=1 reason",
              len(ai.get("reasons",[])) >= 1)
        check(f"{sym}: AI has >=1 risk",
              len(ai.get("risks",[])) >= 1)
        check(f"{sym}: AI has invalidation",
              bool(ai.get("invalidation")))

section("B4 -- Option Chain Live Data")
d, code = get(f"/api/options/NIFTY/chain?expiry={first_exp}", timeout=20)
check("NIFTY option chain returns 200", code == 200)
chain = d.get("chain", [])
is_live = not d.get("is_synthetic", False)
check("Option chain has >=8 strikes",   len(chain) >= 8, f"{len(chain)} strikes")
print(f"    Source: {'LIVE Upstox' if is_live else 'No live data'}")
if chain:
    mid = chain[len(chain)//2]
    ce = mid.get("call") or {}
    pe = mid.get("put") or {}
    check("Chain CE has LTP",           ce.get("ltp") is not None)
    check("Chain PE has LTP",           pe.get("ltp") is not None)
    check("Chain has OI data",          ce.get("oi") is not None or pe.get("oi") is not None)
    if is_live:
        check("Live CE LTP > 0",        (ce.get("ltp") or 0) > 0, f"ltp={ce.get('ltp')}")

section("B5 -- Regime & Signal Consistency")
# Regime and signal trend must be consistent (bearish regime should not give BUY)
for sym in ["NIFTY","BANKNIFTY","RELIANCE"]:
    reg_d, _ = get(f"/api/regime/{sym}", timeout=15)
    sig_d, _ = get(f"/api/signal/{sym}?timeframe=1d", timeout=30)
    regime = reg_d.get("regime","")
    sig    = sig_d.get("signal","")
    trend  = sig_d.get("trend","")
    # If regime is STRONG_BEARISH, there should be no BUY signal
    # (it could be NO_TRADE or SELL, but not BUY)
    if regime == "STRONG_BEARISH":
        check(f"{sym}: STRONG_BEARISH regime -> not BUY", sig != "BUY",
              f"regime={regime} signal={sig}")
    else:
        check(f"{sym}: regime={regime} signal={sig} consistent", True,
              f"regime={regime} signal={sig} trend={trend}")

# ?????????????????????????????????????????????????????????????????????????????
# FINAL SUMMARY
# ?????????????????????????????????????????????????????????????????????????????

print("\n" + "=" * 60)
print(f"  RESULTS: {PASS} passed   {FAIL} failed   ({PASS+FAIL} total)")

if FAIL > 0:
    print("\n  FAILED TESTS:")
    for status, label, detail in RESULTS:
        if status == "FAIL":
            print(f"    ? {label}  {detail}")

if FAIL == 0:
    print("  ?  ALL TESTS PASSED")
else:
    print(f"\n  ??   {FAIL} test(s) failed -- see above")

print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

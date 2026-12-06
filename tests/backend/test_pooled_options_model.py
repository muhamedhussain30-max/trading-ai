from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import threading

from app.options import pooled_training as pooled


class EmptyCollector:
    def get_stored_dataframe(self, symbol: str, timeframe: str) -> pd.DataFrame:
        return pd.DataFrame()


def option_rows(days: int = 12) -> pd.DataFrame:
    rows = []
    start = pd.Timestamp("2024-01-02 10:00")
    for day in range(days):
        stamp = start + pd.Timedelta(days=day)
        for expiry in (pd.Timestamp("2024-02-29"), pd.Timestamp("2024-03-28")):
            for strike, side in ((100, "CE"), (100, "PE"), (110, "CE"), (90, "PE")):
                mid = max(2.0, 8.0 - abs(strike - 100) * .2 + day * .02)
                rows.append({"timestamp": stamp, "underlying": "NIFTY", "expiry": expiry, "strike": strike, "option_type": side,
                    "open": mid, "high": mid + .2, "low": mid - .2, "close": mid, "volume": 1000,
                    "open_interest": 5000 + day, "bid": mid - .1, "ask": mid + .1, "spot": 100 + day * .05, "india_vix": 15.0})
    return pd.DataFrame(rows)


def test_black_scholes_iv_and_greeks_known_values():
    price = pooled._bs_price(100, 100, 1, .05, .2, True)
    assert price == pytest.approx(10.45058, abs=1e-4)
    assert pooled._implied_vol(price, 100, 100, 1, .05, True) == pytest.approx(.2, abs=1e-5)
    delta, gamma, theta, vega = pooled._greeks(100, 100, 1, .05, .2, True)
    assert delta == pytest.approx(.63683, abs=1e-4)
    assert gamma == pytest.approx(.01876, abs=1e-4)
    assert theta == pytest.approx(-.01757, abs=1e-4)
    assert vega == pytest.approx(.37524, abs=1e-4)


def test_timestamp_split_has_no_overlap_and_keeps_timestamp_groups_together():
    times = pd.date_range("2024-01-01", periods=1000, freq="D")
    frame = pd.DataFrame({"timestamp": np.repeat(times, 4), "underlying": ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"] * len(times)})
    split = pooled.time_split_by_timestamp(frame, embargo=5)
    sets = [set(split[f"{name}_timestamps"]) for name in ("train", "val", "test", "holdout")]
    assert all(not (sets[i] & sets[j]) for i in range(4) for j in range(i + 1, 4))
    ordered = list(map(str, times))
    for left, right in (("train", "val"), ("val", "test"), ("test", "holdout")):
        assert ordered.index(split[f"{right}_timestamps"][0]) - ordered.index(split[f"{left}_timestamps"][-1]) > 5
    for name in ("train", "val", "test", "holdout"):
        rows = frame.loc[split[name]]
        assert rows.groupby("timestamp").underlying.nunique().eq(4).all()


def test_labels_do_not_cross_expiry_boundaries():
    frame = pd.DataFrame({"underlying": ["NIFTY"] * 4, "expiry": ["2024-01-25"] * 2 + ["2024-02-29"] * 2,
        "strike": [100] * 4, "option_type": ["CE"] * 4, "iv": [.1, .2, .8, .9], "bid": [1, 2, 8, 9], "ask": [2, 3, 9, 10]})
    labeled = pooled.option_targets_by_contract(frame, 1)
    assert labeled.loc[0, "target_iv_change"] == pytest.approx(.1)
    assert labeled.loc[0, "target_option_return"] == pytest.approx(0)
    assert np.isnan(labeled.loc[1, "target_iv_change"])
    assert labeled.loc[2, "target_iv_change"] == pytest.approx(.1)
    assert np.isnan(labeled.loc[3, "target_option_return"])


def test_execution_aligned_iv_target_starts_at_entry_session():
    frame = pd.DataFrame({"underlying": ["NIFTY"] * 4, "expiry": ["2024-02-29"] * 4,
        "strike": [100] * 4, "option_type": ["CE"] * 4, "iv": [.1, .2, .35, .6],
        "bid": [1, 2, 3, 4], "ask": [1, 2, 3, 4]})
    labeled = pooled.option_targets_by_contract(frame, forward=1)
    assert labeled.loc[0, "target_iv_change_exec"] == pytest.approx(.15)
    assert labeled.loc[1, "target_iv_change_exec"] == pytest.approx(.25)
    assert np.isnan(labeled.loc[2, "target_iv_change_exec"])


def test_missing_quotes_use_configured_eod_slippage_for_option_return():
    frame = pd.DataFrame({"underlying": ["NIFTY", "NIFTY"], "expiry": ["2024-02-29"] * 2,
        "strike": [100, 100], "option_type": ["CE", "CE"], "close": [10.0, 12.0],
        "iv": [.2, .25]})
    labeled = pooled.option_targets_by_contract(frame, 1, slippage_pct=0.5)
    assert labeled.loc[0, "ask"] == pytest.approx(10.05)
    assert labeled.loc[1, "bid"] == pytest.approx(11.94)
    assert labeled.loc[0, "target_option_return"] == pytest.approx(11.94 / 10.05 - 1)
    assert labeled["_eod_slippage_assumption"].all()


def test_udiff_bhavcopy_mapping_keeps_missing_quotes_as_slippage_rows(monkeypatch):
    from scripts.download_bhavcopy import standardize_bhavcopy

    monkeypatch.setattr("scripts.download_bhavcopy._spot_lookup", lambda _: {"2024-01-02": 21500.0})
    source = pd.DataFrame({"BizDt": ["2024-01-02", "2024-01-02"], "TckrSymb": ["NIFTY", "NIFTY"],
        "XpryDt": ["2024-01-25", "2024-01-25"], "StrkPric": [21500, 21500], "OptnTp": ["CE", "PE"],
        "OpnPric": [100, 101], "HghPric": [110, 111], "LwPric": [90, 91], "ClsPric": [100, 101],
        "TtlTradgVol": [1000, 1200], "OpnIntrst": [5000, 6000]})
    result, counts = standardize_bhavcopy(source, "NIFTY")
    assert result.option_type.tolist() == ["CE", "PE"]
    assert result["_eod_slippage_assumption"].all()
    assert counts["input_rows"] == 2


def test_bhavcopy_standardization_preserves_settlement_and_underlying_prices(monkeypatch):
    from scripts.download_bhavcopy import standardize_bhavcopy

    monkeypatch.setattr("scripts.download_bhavcopy._spot_lookup", lambda _: {})
    source = pd.DataFrame({"BizDt": ["2024-01-02"], "TckrSymb": ["NIFTY"],
        "XpryDt": ["2024-01-25"], "StrkPric": [21500], "OptnTp": ["CE"],
        "OpnPric": [100], "HghPric": [110], "LwPric": [90], "ClsPric": [100],
        "TtlTradgVol": [1000], "OpnIntrst": [5000], "UndrlygPric": [21510], "SttlmPric": [103]})
    result, _ = standardize_bhavcopy(source, "NIFTY")
    assert result.loc[0, "settlement_price"] == 103
    assert result.loc[0, "underlying_price"] == 21510
    assert result.loc[0, "spot"] == 21510


def test_legacy_bhavcopy_keeps_settle_pr_and_uses_spot_fallback(monkeypatch):
    from scripts.download_bhavcopy import standardize_bhavcopy

    monkeypatch.setattr("scripts.download_bhavcopy._spot_lookup", lambda _: {"2024-01-02": 21510})
    source = pd.DataFrame({"TIMESTAMP": ["02-JAN-2024"], "SYMBOL": ["NIFTY"],
        "EXPIRY_DT": ["25-JAN-2024"], "STRIKE_PR": [21500], "OPTION_TYP": ["PE"],
        "OPEN": [100], "HIGH": [110], "LOW": [90], "CLOSE": [100], "SETTLE_PR": [104],
        "CONTRACTS": [1000], "OPEN_INT": [5000]})
    result, _ = standardize_bhavcopy(source, "NIFTY")
    assert result.loc[0, "settlement_price"] == 104
    assert result.loc[0, "underlying_price"] != result.loc[0, "underlying_price"]
    assert result.loc[0, "spot"] == 21510


def test_feature_builder_can_use_settlement_price_for_iv(monkeypatch):
    monkeypatch.setattr(pooled, "get_collector", lambda: EmptyCollector())
    rows = option_rows(9)
    rows["settlement_price"] = rows.close * 1.25
    close_frame = pooled.build_options_features(rows, "1d", forward=1, iv_source="close")
    settle_frame = pooled.build_options_features(rows, "1d", forward=1, iv_source="settlement_price")
    assert close_frame.iv.notna().any()
    assert settle_frame.iv.notna().any()
    assert not np.allclose(close_frame.iv.to_numpy(), settle_frame.iv.to_numpy(), equal_nan=True)


def test_decile_selection_is_separate_for_each_timestamp_and_option_type():
    rows = []
    for ts in pd.date_range("2024-01-01", periods=2):
        for side in ("CE", "PE"):
            for score in range(10):
                rows.append({"timestamp": ts, "option_type": side, "prediction": score,
                             "row_id": f"{side}-{score}"})
    selected = pooled._decile_rows(pd.DataFrame(rows), "prediction", top=True)
    assert len(selected) == 4
    assert set(selected.groupby(["timestamp", "option_type"]).size()) == {1}
    assert all(selected.groupby("option_type").row_id.apply(lambda s: s.str.endswith("9").all()))


def test_non_overlapping_summary_excludes_missing_timestamps():
    spread = pd.Series([.1, np.nan, -.2, .3, -.1, .2],
                       index=pd.date_range("2024-01-01", periods=6))
    stats = pooled._non_overlapping_t_stats(spread, horizon=2)
    assert stats["sample_size"] == 5
    assert stats["excluded_missing_timestamps"] == 1
    assert sum(x["n"] for x in stats["offsets"]) == 5


def test_archive_rebuild_reparses_zip_and_reports_missing_settlement(tmp_path, monkeypatch):
    import zipfile
    from scripts import download_bhavcopy

    archive_root = tmp_path / "archive"
    (archive_root / "NSE").mkdir(parents=True)
    csv = pd.DataFrame({"BizDt": ["2024-01-02"] * 2, "TckrSymb": ["NIFTY"] * 2,
        "XpryDt": ["2024-01-25"] * 2, "StrkPric": [21500, 21500], "OptnTp": ["CE", "PE"],
        "OpnPric": [100, 101], "HghPric": [110, 111], "LwPric": [90, 91], "ClsPric": [100, 101],
        "TtlTradgVol": [1000, 1200], "OpnIntrst": [5000, 6000], "UndrlygPric": [21510, 21510],
        "SttlmPric": [103, np.nan]})
    payload = csv.to_csv(index=False).encode()
    with zipfile.ZipFile(archive_root / "NSE" / "2024-01-02.zip", "w") as zf:
        zf.writestr("BhavCopy.csv", payload)
    config = {"underlyings": ["NIFTY"], "pooled_underlyings": ["NIFTY", "SENSEX"],
        "expiry_weekdays": {"NIFTY": 3}, "strike_steps": {"NIFTY": 50}, "strike_window": 10,
        "default_india_vix": 15, "eod_slippage_pct": .5, "holidays": []}
    monkeypatch.setattr(download_bhavcopy, "load_config", lambda: config)
    monkeypatch.setattr(download_bhavcopy, "RAW_ROOT", tmp_path / "raw")
    monkeypatch.setattr(download_bhavcopy, "_spot_lookup", lambda _: {})
    report = download_bhavcopy.rebuild_from_archives(archive_root, report_path=tmp_path / "report.json")
    rebuilt = pd.read_parquet(tmp_path / "raw" / "NIFTY" / "1d" / "2024-01-02.parquet")
    assert "SENSEX" not in report["underlyings"]
    assert rebuilt.settlement_price.notna().sum() == 1
    assert rebuilt.underlying_price.eq(21510).all()
    assert report["per_underlying"]["NIFTY"]["rows_missing_settle"] == 1


def test_settlement_iv_audit_uses_file_underlying_price_and_matches_ce_pe():
    rows = []
    prior_settle = {}
    for day in pd.date_range("2024-01-02", periods=2):
        years = (pd.Timestamp("2024-02-01") - day).days / 365
        for side, close_vol, settle_vol in (("CE", .20, .30), ("PE", .25, .20)):
            settle_price = prior_settle.get(side, pooled._bs_price(100, 100, years, .06, settle_vol, side == "CE"))
            rows.append({"timestamp": day, "underlying": "NIFTY", "expiry": pd.Timestamp("2024-02-01"),
                "strike": 100, "option_type": side, "spot": 90,
                "underlying_price": 100,
                "close": pooled._bs_price(100, 100, years, .06, close_vol, side == "CE"),
                "settlement_price": settle_price})
            prior_settle[side] = settle_price
    audit = pooled.settlement_iv_audit(pd.DataFrame(rows))
    assert audit["stale_settle_rows"] == 2
    assert audit["matched_moneyness"]["close_iv_CE_minus_PE_vol_points"] == pytest.approx(-5, abs=.02)
    assert audit["matched_moneyness"]["settlement_iv_CE_minus_PE_vol_points"] == pytest.approx(10, abs=.2)


def test_bse_udiff_bhavcopy_mapping_loads_sensex_contracts():
    from scripts.download_bhavcopy import standardize_bhavcopy

    source = pd.DataFrame({"TradDt": ["2024-01-02"], "TckrSymb": ["SENSEX"],
        "XpryDt": ["2024-01-25"], "StrkPric": [72000], "OptnTp": ["CE"],
        "OpnPric": [100], "HghPric": [110], "LwPric": [90], "ClsPric": [100],
        "TtlTradgVol": [1000], "OpnIntrst": [5000], "UndrlygPric": [72000]})
    result, _ = standardize_bhavcopy(source, "SENSEX")
    assert len(result) == 1
    assert result.iloc[0].underlying == "SENSEX"
    assert result.iloc[0].option_type == "CE"


def test_feature_lookahead_audit_detects_no_future_mutation(monkeypatch):
    monkeypatch.setattr(pooled, "get_collector", lambda: EmptyCollector())
    pooled.assert_no_lookahead(option_rows(), "1d", forward=2)


def test_timezone_aware_index_features_join_the_same_bhavcopy_session_date(monkeypatch):
    raw = option_rows(70)
    raw["timestamp"] = pd.to_datetime(raw.timestamp).dt.normalize()
    dates = pd.date_range("2024-01-02", periods=70, freq="D", tz="Asia/Kolkata")
    close = 100 + np.sin(np.arange(len(dates)) * .7) * 5 + np.arange(len(dates)) * .05
    candles = pd.DataFrame({"timestamp": dates, "open": close - .2, "high": close + 1,
        "low": close - 1, "close": close, "volume": np.full(len(dates), 1000)})

    class CandleCollector:
        def get_stored_dataframe(self, symbol: str, timeframe: str) -> pd.DataFrame:
            return candles

    monkeypatch.setattr(pooled, "get_collector", lambda: CandleCollector())
    features = pooled.build_options_features(raw, "1d", forward=2)
    assert features["rsi"].notna().any()
    assert features["atr_pct"].notna().any()


def test_feature_lookahead_audit_fails_for_future_dependent_feature(monkeypatch):
    def leaking_features(raw, timeframe, forward):
        frame = raw.copy()
        for column in pooled.OPTION_FEATURES:
            if column not in frame:
                frame[column] = 0.0
        frame["moneyness"] = float(frame.close.max())
        return frame

    monkeypatch.setattr(pooled, "build_options_features", leaking_features)
    with pytest.raises(ValueError, match="Lookahead audit failed"):
        pooled.assert_no_lookahead(option_rows(), "1d", forward=2)


def test_resume_uses_exact_saved_round_and_rejects_stale_hashes():
    metadata = {"rounds_done": 250, "data_hash": "data-a", "params_hash": "params-a"}
    assert pooled.checkpoint_resume_round(metadata, "data-a", "params-a") == 250
    with pytest.raises(ValueError, match="stale"):
        pooled.checkpoint_resume_round(metadata, "data-b", "params-a")
    assert pooled.checkpoint_resume_round(metadata, "data-b", "params-a", resume_anyway=True) == 250


def test_stopped_partial_training_cannot_pass_promotion_gate():
    reasons = pooled.options_gate_reasons(.1, .5, .2, 0, None, None, 800, stopped=True)
    assert reasons and "stopped" in reasons[0]


def test_options_gate_keeps_timestamp_and_ridge_requirements():
    reasons = pooled.options_gate_reasons(.12, .5, .2, 0, None, None, 499, ridge_rmse=.11)
    assert any("at least 500" in reason for reason in reasons)
    assert any("no gain over a linear baseline" in reason for reason in reasons)


def test_cross_sectional_ic_statistics_are_per_timestamp_and_by_side():
    rows = []
    for timestamp in pd.date_range("2024-01-01", periods=4):
        for side in ("CE", "PE"):
            for rank in range(3):
                rows.append({"timestamp": timestamp, "option_type": side,
                             "target_iv_change": rank, "prediction": rank + .01})
    frame = pd.DataFrame(rows)
    stats = pooled._timestamp_ic_metrics(frame, frame.prediction.to_numpy(), horizon=2)
    assert stats["all"]["timestamp_count"] == 4
    assert stats["all"]["mean_ic"] == pytest.approx(1.0)
    assert stats["all"]["positive_pct"] == 100
    assert stats["all"]["effective_sample_size"] == 2
    assert set(stats["by_option_type"]) == {"CE", "PE"}
    assert "newey_west_t_stat_lag_2h" in stats["all"]
    assert len(stats["all"]["non_overlapping"]["offsets"]) == 2


def test_zero_importance_selection_uses_only_the_current_training_fold():
    features = ["a", "b", "c"]
    first, first_dropped = pooled.select_nonzero_training_features(features, {"a": 1.0, "b": 0.0, "c": 0.0})
    second, second_dropped = pooled.select_nonzero_training_features(features, {"a": 0.0, "b": 2.0, "c": 0.0})
    assert first == ["a"] and first_dropped == ["b", "c"]
    assert second == ["b"] and second_dropped == ["a", "c"]


def test_cost_backtest_applies_fees_and_slippage():
    ranked = pd.DataFrame([{"underlying": "NIFTY", "timestamp": pd.Timestamp("2024-01-01"), "ask": 10.0, "bid": 9.0,
        "target_option_return": .1, "dte_calendar_days": 5, "expiry_type": 0}])
    config = {"brokerage_per_order": 20, "exchange_rate": .00053, "sebi_per_crore": 10,
        "stamp_buy_rate": .00003, "stt_sell_rate": .001, "gst_rate": .18}
    metrics = pooled.calculate_cost_backtest(ranked, config, {"NIFTY": 75})
    assert metrics["trades"] == 1
    assert metrics["gross_pnl"] == pytest.approx(75)
    assert metrics["net_pnl"] < metrics["gross_pnl"]
    assert metrics["win_rate"] == pytest.approx(1)


def test_daily_option_chunks_are_reused_after_restart(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    archive.mkdir()
    rows = []
    for day in (pd.Timestamp("2024-01-02 10:00"), pd.Timestamp("2024-01-03 10:00")):
        for expiry in ("2024-01-09", "2024-01-30"):
            for strike, side in ((100, "CE"), (100, "PE")):
                rows.append({"timestamp": day, "underlying": "NIFTY", "expiry": expiry, "strike": strike, "option_type": side,
                    "open": 5, "high": 6, "low": 4, "close": 5, "volume": 100, "open_interest": 1000,
                    "bid": 4.9, "ask": 5.1, "spot": 100, "india_vix": 15})
    pd.DataFrame(rows).to_csv(archive / "options.csv", index=False)
    config = pooled.load_config()
    config["bhavcopy_paths"] = {"NSE": str(archive)}
    monkeypatch.setattr(pooled, "load_config", lambda: config)
    monkeypatch.setattr(pooled, "RAW_ROOT", tmp_path / "cached")
    source = pooled.OptionsDataSource()
    first, _ = source.load(["NIFTY"], "1d", threading.Event(), lambda **_: None)
    second, _ = source.load(["NIFTY"], "1d", threading.Event(), lambda **_: None)
    assert len(first) == len(second) == 8
    assert len(list((tmp_path / "cached" / "NIFTY" / "1d").glob("*.parquet"))) == 2

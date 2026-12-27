from pathlib import Path

from memecoin_research.data.candles import DataStatus

ROOT = Path(__file__).resolve().parents[1]


def test_data_contract_config_defaults():
    import yaml

    config = yaml.safe_load((ROOT / "config/data.yaml").read_text())

    assert config["sources"]["primary"]["name"] == "shrine_replay"
    assert config["sources"]["comparison"]["name"] == "pumpapi"
    assert config["sources"]["comparison"]["merge_with_primary"] is False
    assert config["integrity"]["require_sha256"] is True
    assert config["integrity"]["preserve_raw_archives"] is True
    assert config["time"]["market_event_clock"] == "chain_timestamp"
    assert config["time"]["receive_timestamp_use"] == "diagnostics_only"
    assert config["candles"]["base_interval"] == "1m"
    assert config["candles"]["derived_intervals"] == ["5m", "15m"]
    assert config["candles"]["missing_data_policy"] == "do_not_fabricate"
    assert config["normalization"]["canonical_dedup_before_candidates"] is True
    assert config["normalization"]["preserve_raw_fields"] is True
    assert config["normalization"]["quarantine_ambiguous"] is True


def test_strategy_config_is_draft_and_nothing_is_active():
    import yaml

    config = yaml.safe_load((ROOT / "config/strategies.yaml").read_text())

    assert config["status"] == "draft_not_frozen"
    assert config["active_strategy"] is None
    for name in ("trend_pullback", "breakout_retest", "volume_momentum"):
        assert config[name]["enabled"] is False
    assert config["shared"]["entry_latency_seconds"] == [0.5, 2, 5, 10]
    assert config["exits"]["partial_take_profit_r"] == 2.0
    assert config["exits"]["partial_take_profit_fraction"] == 0.5
    assert config["exits"]["trailing_stop_timeframe"] == "5m"
    assert config["exits"]["trailing_stop_period"] == 14
    assert config["exits"]["trailing_stop_multiplier"] == 2.0
    assert config["exits"]["time_exit_minutes"] == 60


def test_execution_config_requires_real_reserves_and_latency():
    import yaml

    config = yaml.safe_load((ROOT / "config/execution.yaml").read_text())

    assert config["model"] == "reserve_based"
    assert config["require_actual_reserves"] is True
    assert config["allow_virtual_reserves"] is False
    assert config["use_candle_close_only"] is False
    assert config["latency_seconds"]["entry"] == [0.5, 2, 5, 10]
    assert config["fills"]["assume_instant_execution"] is False
    assert config["emergency_liquidity_exit"]["min_pool_wsol_sol"] == 10.0
    assert config["emergency_liquidity_exit"]["assume_immediate_fill"] is False
    assert config["costs"]["buy_fee_fraction"] is None


def test_risk_config_matches_plan_with_uncalibrated_costs():
    import yaml

    config = yaml.safe_load((ROOT / "config/risk.yaml").read_text())

    assert config["initial_capital_sol"] == 10.0
    assert config["max_open_positions"] == 2
    assert config["max_order_size_sol"] == 0.2
    assert config["max_risk_per_trade_fraction"] == 0.0025
    assert config["max_portfolio_drawdown_fraction"] == 0.10
    assert config["max_portfolio_drawdown_sol"] == 1.0
    assert config["min_pool_wsol_sol"] == 10.0
    assert config["sizing"]["percentages_are_fractions"] is True
    assert config["sizing"]["fixed_round_trip_cost_sol"] is None
    assert config["sizing"]["variable_round_trip_cost_fraction"] is None
    assert config["stops"]["assume_theoretical_fill"] is False


def test_candle_statuses_are_exact_data_contract():
    assert [status.value for status in DataStatus] == ["valid", "no_trade", "missing"]

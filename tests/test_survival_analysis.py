from memecoin_research.survival.analysis import (
    ALIVE,
    DEAD,
    RIGHT_CENSORED,
    UNKNOWN,
    HorizonObservation,
    classify_horizon,
    summarize_survival,
)


def _obs(minutes=30, coverage=True, liquidity=20.0, volume=2.0):
    return HorizonObservation(minutes, 1000 + minutes * 60, coverage, liquidity, volume)


def test_survival_classification_thresholds_and_censoring():
    assert classify_horizon(_obs(), migration_ts=1000, dataset_end_ts=5000) == ALIVE
    assert (
        classify_horizon(_obs(liquidity=9.99), migration_ts=1000, dataset_end_ts=5000) == DEAD
    )
    assert (
        classify_horizon(_obs(volume=0.99), migration_ts=1000, dataset_end_ts=5000) == DEAD
    )
    assert (
        classify_horizon(_obs(coverage=False), migration_ts=1000, dataset_end_ts=5000)
        == UNKNOWN
    )
    assert (
        classify_horizon(_obs(minutes=240), migration_ts=1000, dataset_end_ts=5000)
        == RIGHT_CENSORED
    )


def test_survival_summary_counts_and_minimums():
    records = [
        {
            "valid_token": True,
            "warmup_sufficient": True,
            "horizons": {"30m": {"status": ALIVE}, "60m": {"status": DEAD}},
        },
        {
            "valid_token": True,
            "warmup_sufficient": False,
            "horizons": {"30m": {"status": UNKNOWN}, "60m": {"status": RIGHT_CENSORED}},
        },
    ]
    summary = summarize_survival(records, [30, 60])
    assert summary["token_count"] == 2
    assert summary["per_horizon"]["30m"] == {
        ALIVE: 1,
        DEAD: 0,
        UNKNOWN: 1,
        RIGHT_CENSORED: 0,
    }
    assert summary["stage2_minimums"]["passed"] is False

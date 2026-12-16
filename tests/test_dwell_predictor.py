from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.dwell_predictor import FALLBACK_QUANTILES, DwellPredictor

PT = ZoneInfo("America/Los_Angeles")


def _fake_training_df(n=400):
    rng = np.random.default_rng(42)
    base = datetime(2026, 12, 1, 9, 0, tzinfo=PT)
    rows = []
    for i in range(n):
        sched = base + timedelta(minutes=45 * i)
        dwell = float(rng.normal(18, 4)) + (3 if i % 2 else 0)
        rows.append(
            {
                "route_abbrev": "sea-bi" if i % 2 == 0 else "ed-king",
                "departing_terminal_id": 3,
                "day_of_week": sched.weekday(),
                "hour_of_day": sched.hour,
                "is_weekend": int(sched.weekday() >= 5),
                "is_peak_hour": int((6 <= sched.hour <= 9) or (15 <= sched.hour <= 19)),
                "inbound_full": float(rng.uniform(0, 1)),
                "dwell_minutes": max(dwell, 5.0),
            }
        )
    return pd.DataFrame(rows)


class TestDwellPredictor:
    def test_fallback_when_untrained(self):
        pred = DwellPredictor()
        assert not pred.is_trained
        out = pred.predict(
            sailing_departure=datetime(2026, 12, 7, 10, 0, tzinfo=PT),
            departing_terminal_id=3,
            arriving_terminal_id=7,
            route_abbrev="sea-bi",
        )
        assert out == FALLBACK_QUANTILES["sea-bi"]

    def test_unknown_route_untrained_returns_none(self):
        pred = DwellPredictor()
        out = pred.predict(
            sailing_departure=datetime(2026, 12, 7, 10, 0, tzinfo=PT),
            departing_terminal_id=99,
            arriving_terminal_id=100,
            route_abbrev="unknown-route",
        )
        assert out is None

    def test_train_and_predict_ordering(self, monkeypatch):
        pred = DwellPredictor()
        monkeypatch.setattr(pred, "build_training_data", lambda: _fake_training_df())
        assert pred.train() is True
        assert pred.is_trained
        assert pred.training_data_size == 400

        out = pred.predict(
            sailing_departure=datetime(2026, 12, 7, 10, 0, tzinfo=PT),
            departing_terminal_id=3,
            arriving_terminal_id=7,
            route_abbrev="sea-bi",
            inbound_fullness=0.5,
        )
        assert out is not None
        assert out["p10"] <= out["p50"] <= out["p90"]
        assert 5 < out["p50"] < 40

    def test_save_load_roundtrip(self, tmp_path, monkeypatch):
        pred = DwellPredictor()
        monkeypatch.setattr(
            pred, "build_training_data", lambda: _fake_training_df(n=300)
        )
        assert pred.train() is True
        assert pred.save(tmp_path)

        loaded = DwellPredictor()
        assert loaded.load(tmp_path) is True
        assert loaded.is_trained
        out = loaded.predict(
            sailing_departure=datetime(2026, 12, 7, 10, 0, tzinfo=PT),
            departing_terminal_id=3,
            arriving_terminal_id=7,
            route_abbrev="ed-king",
        )
        assert out is not None
        assert out["p10"] <= out["p50"] <= out["p90"]

    def test_load_missing_returns_false(self, tmp_path):
        pred = DwellPredictor()
        assert pred.load(tmp_path) is False
        assert not pred.is_trained

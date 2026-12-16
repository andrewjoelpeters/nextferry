"""Dwell-time predictor: quantiles of dock dwell (turnaround) by sailing context.

Dock dwell = actual departure - first at-dock snapshot. Trained nightly alongside
the fill risk model on the daily 2 AM schedule. Predicts p10/p50/p90 dwell minutes
conditional on route, terminal, hour, day of week, weekend, and inbound car
fullness. The p50 feeds the gated chain floor in next_sailings; the p10/p90 give
an optional confidence band around the single predicted departure.

Falls back to fixed route quantiles (next_sailings defaults) when untrained.
"""

import logging
import os
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .database import get_connection

logger = logging.getLogger(__name__)

MINIMUM_DWELL_SAILINGS = 200
QUANTILES = (0.10, 0.50, 0.90)
# Fixed fallback quantiles (minutes) when no model is loaded. Mirrors the
# constants in next_sailings (Nov 22-Dec 2 2026 clean daytime sample).
FALLBACK_QUANTILES = {
    "sea-bi": {"p10": 9.3, "p50": 16.4, "p90": 23.9},
    "ed-king": {"p10": 14.8, "p50": 20.6, "p90": 27.6},
}


def _get_volume_model_dir() -> Path:
    volume_path = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    data_dir = Path(volume_path) if volume_path else Path("./data")
    model_dir = data_dir / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    return model_dir


def _get_bundled_model_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "models"


def _is_peak_hour(hour: int) -> bool:
    return (6 <= hour <= 9) or (15 <= hour <= 19)


class DwellPredictor:
    def __init__(self):
        self.models: dict[float, HistGradientBoostingRegressor | None] = {
            q: None for q in QUANTILES
        }
        self.is_trained: bool = False
        self.last_trained: datetime | None = None
        self.training_data_size: int = 0
        self._route_mapping: dict = {}
        self._terminal_mapping: dict = {}

    def build_training_data(self) -> pd.DataFrame | None:
        """Extract per-sailing dwell from sailing_events + vessel/space snapshots."""
        conn = get_connection()
        try:
            # dock-in per (vessel, scheduled departure)
            dock = conn.execute(
                """
                SELECT vessel_id, scheduled_departure, MIN(collected_at) AS docked_at
                FROM vessel_snapshots
                WHERE at_dock = 1 AND scheduled_departure IS NOT NULL
              GROUP BY vessel_id, scheduled_departure
                """
            ).fetchall()
            dock_map = {
                (r["vessel_id"], r["scheduled_departure"]): r["docked_at"] for r in dock
            }
            events = conn.execute(
                """
                SELECT vessel_id, vessel_name, route_abbrev, departing_terminal_id,
                       arriving_terminal_id, scheduled_departure, actual_departure,
                       delay_minutes, day_of_week, hour_of_day
                FROM sailing_events
                WHERE route_abbrev IN ('sea-bi', 'ed-king')
                ORDER BY vessel_id, scheduled_departure
                """
            ).fetchall()
            space = conn.execute(
                """
                SELECT departing_terminal_id, arriving_terminal_id, departure_time,
                       collected_at, max_space_count, drive_up_space_count
                FROM sailing_space_snapshots
                WHERE max_space_count > 0
                ORDER BY departing_terminal_id, collected_at
                """
            ).fetchall()
        finally:
            conn.close()

        if not events:
            return None

        # previous sailing per vessel (for inbound fullness)
        prev_by_key: dict = {}
        prev_row = None
        prev_vessel = None
        for r in events:
            if r["vessel_id"] == prev_vessel and prev_row is not None:
                prev_by_key[(r["vessel_id"], r["scheduled_departure"])] = prev_row
            prev_vessel = r["vessel_id"]
            prev_row = r

        def fullness_at(dep_term, sched, when_iso):
            best = None
            best_time = None
            for s in space:
                if (
                    s["departing_terminal_id"] == dep_term
                    and s["departure_time"] == sched
                    and s["collected_at"] <= when_iso
                    and (best_time is None or s["collected_at"] > best_time)
                ):
                    best_time = s["collected_at"]
                    best = 1 - s["drive_up_space_count"] / max(s["max_space_count"], 1)
            return best

        rows = []
        for r in events:
            key = (r["vessel_id"], r["scheduled_departure"])
            docked_at = dock_map.get(key)
            if not docked_at:
                continue
            dep = datetime.fromisoformat(r["actual_departure"].replace("Z", "+00:00"))
            dock = datetime.fromisoformat(docked_at.replace("Z", "+00:00"))
            dwell = (dep - dock).total_seconds() / 60
            sched = datetime.fromisoformat(
                r["scheduled_departure"].replace("Z", "+00:00")
            )
            slack = (sched - dock).total_seconds() / 60
            # clean daytime turns only: exclude overnight layovers and artifacts
            if not (3 <= dwell <= 75) or not (-30 <= slack <= 60):
                continue
            prev = prev_by_key.get(key)
            inbound_full = np.nan
            if prev is not None and prev["route_abbrev"] == r["route_abbrev"]:
                inbound_full = fullness_at(
                    prev["departing_terminal_id"],
                    prev["scheduled_departure"],
                    prev["actual_departure"],
                )
            rows.append(
                {
                    "route_abbrev": r["route_abbrev"],
                    "departing_terminal_id": r["departing_terminal_id"],
                    "day_of_week": r["day_of_week"],
                    "hour_of_day": r["hour_of_day"],
                    "is_weekend": int(r["day_of_week"] >= 5),
                    "is_peak_hour": int(_is_peak_hour(r["hour_of_day"])),
                    "inbound_full": inbound_full
                    if inbound_full is not None
                    else np.nan,
                    "dwell_minutes": dwell,
                }
            )
        if len(rows) < MINIMUM_DWELL_SAILINGS:
            return None
        return pd.DataFrame(rows)

    def train(self) -> bool:
        df = self.build_training_data()
        if df is None:
            return False

        feature_cols = [
            "route_abbrev",
            "departing_terminal_id",
            "day_of_week",
            "hour_of_day",
            "is_weekend",
            "is_peak_hour",
            "inbound_full",
        ]
        categorical_features = [0, 1, 2]

        X = df[feature_cols].copy()
        X["route_abbrev"] = X["route_abbrev"].astype("category").cat.codes
        X["departing_terminal_id"] = (
            X["departing_terminal_id"].astype("category").cat.codes
        )
        X["day_of_week"] = X["day_of_week"].astype("category").cat.codes
        self._route_mapping = dict(
            zip(
                df["route_abbrev"].astype("category").cat.categories,
                range(len(df["route_abbrev"].astype("category").cat.categories)),
                strict=True,
            )
        )
        self._terminal_mapping = dict(
            zip(
                df["departing_terminal_id"].astype("category").cat.categories,
                range(
                    len(df["departing_terminal_id"].astype("category").cat.categories)
                ),
                strict=True,
            )
        )

        y = df["dwell_minutes"].values
        X_values = X.values
        for q in QUANTILES:
            model = HistGradientBoostingRegressor(
                loss="quantile",
                quantile=q,
                max_iter=200,
                max_depth=4,
                learning_rate=0.1,
                categorical_features=categorical_features,
                random_state=42,
            )
            model.fit(X_values, y)
            self.models[q] = model
            logger.info(f"Trained dwell quantile model q={q} on {len(df)} sailings")

        self.is_trained = True
        self.last_trained = datetime.now()
        self.training_data_size = len(df)
        return True

    def predict(
        self,
        sailing_departure: datetime,
        departing_terminal_id: int,
        arriving_terminal_id: int,
        route_abbrev: str,
        inbound_fullness: float | None = None,
    ) -> dict | None:
        """Predict dwell quantiles {'p10','p50','p90'} in minutes."""
        fallback = FALLBACK_QUANTILES.get(route_abbrev)
        if not self.is_trained or any(m is None for m in self.models.values()):
            return dict(fallback) if fallback else None

        route_code = self._route_mapping.get(route_abbrev, -1)
        terminal_code = self._terminal_mapping.get(departing_terminal_id, -1)
        if sailing_departure.tzinfo is None:
            from zoneinfo import ZoneInfo

            sailing_departure = sailing_departure.replace(
                tzinfo=ZoneInfo("America/Los_Angeles")
            )
        dow = sailing_departure.weekday()
        hour = sailing_departure.hour
        x = np.array(
            [
                [
                    route_code,
                    terminal_code,
                    dow,
                    hour,
                    int(dow >= 5),
                    int(_is_peak_hour(hour)),
                    inbound_fullness if inbound_fullness is not None else np.nan,
                ]
            ]
        )
        preds = {}
        for q in QUANTILES:
            preds[f"p{int(q * 100)}"] = float(self.models[q].predict(x)[0])
        # enforce ordering
        vals = sorted(preds.values())
        return {"p10": vals[0], "p50": vals[1], "p90": vals[2]}

    def save(self, path: Path | None = None) -> bool:
        model_dir = path or _get_volume_model_dir()
        try:
            joblib.dump(
                {
                    "models": self.models,
                    "route_mapping": self._route_mapping,
                    "terminal_mapping": self._terminal_mapping,
                    "training_data_size": self.training_data_size,
                    "last_trained": self.last_trained,
                },
                model_dir / "dwell_quantile_models.joblib",
            )
            return True
        except Exception as e:
            logger.warning(f"Failed to save dwell model: {e}")
            return False

    def _load_from_dir(self, model_dir: Path) -> bool:
        path = model_dir / "dwell_quantile_models.joblib"
        if not path.exists():
            return False
        try:
            data = joblib.load(path)
            self.models = data["models"]
            self._route_mapping = data["route_mapping"]
            self._terminal_mapping = data["terminal_mapping"]
            self.training_data_size = data.get("training_data_size", 0)
            self.last_trained = data.get("last_trained")
            self.is_trained = all(m is not None for m in self.models.values())
            return self.is_trained
        except Exception as e:
            logger.warning(f"Failed to load dwell model from {model_dir}: {e}")
            return False

    def load(self, path: Path | None = None) -> bool:
        if path:
            return self._load_from_dir(path)
        if self._load_from_dir(_get_volume_model_dir()):
            return True
        return self._load_from_dir(_get_bundled_model_dir())


dwell_predictor = DwellPredictor()

"""Query and aggregation layer: turns raw garmin.db rows into report-ready data.

Everything here is read-only and reusable from a notebook, a test, or the
``garmin_analysis.report`` CLI — no state is mutated.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta

from garmin_mcp.db import get_connection, init_db, query

RUNNING_TYPES = ("running", "trail_running", "treadmill_running")
CYCLING_TYPES = ("road_biking", "cycling", "indoor_cycling", "mountain_biking", "gravel_cycling")

# Garmin's self-reported post-activity "feel" scale: 0 VeryWeak, 25 Weak, 50 Normal,
# 75 Strong, 100 VeryStrong. <=25 is treated as a "weak/ruim" workout.
WEAK_FEEL_THRESHOLD = 25

# How degraded (100 - factor_percent) a training_readiness factor must be before
# it's considered a plausible cause for a weak workout, rather than noise.
CAUSE_GAP_THRESHOLD = 30

DATA_AVAILABILITY_TABLES = {
    "steps": "Passos",
    "activity": "Treinos (corrida/ciclismo/etc.)",
    "sleep": "Sono",
    "heart_rate": "Frequência cardíaca",
    "weight": "Peso",
    "stress": "Estresse",
    "body_battery": "Body Battery",
    "hrv": "VFC (HRV)",
    "spo2": "SpO2",
    "blood_pressure": "Pressão arterial",
    "nutrition_daily": "Nutrição",
    "health_snapshot": "Health Snapshot",
}


def connect():
    """Open the project's garmin.db with the schema guaranteed present."""
    conn = get_connection()
    init_db(conn)
    return conn


def format_pace(sec_per_km: float | None) -> str | None:
    if sec_per_km is None:
        return None
    minutes, seconds = divmod(round(sec_per_km), 60)
    return f"{minutes}:{seconds:02d}/km"


def _week_start(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return (d - timedelta(days=d.weekday())).isoformat()


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), 2) if values else None


def load_activities(conn, activity_types) -> list[dict]:
    """Activities of the given types, enriched with date/week/pace/speed."""
    placeholders = ",".join("?" for _ in activity_types)
    rows = query(
        conn,
        f"""
        SELECT activity_id, activity_name, activity_type, start_time_local,
               duration_seconds, distance_meters, average_hr, max_hr,
               training_load, aerobic_training_effect, anaerobic_training_effect,
               direct_workout_feel, direct_workout_rpe, avg_cadence
        FROM activity
        WHERE activity_type IN ({placeholders})
          AND distance_meters > 0 AND duration_seconds > 0
        ORDER BY start_time_local
        """,
        activity_types,
    )
    for r in rows:
        r["date"] = r["start_time_local"][:10]
        r["week"] = _week_start(r["date"])
        r["distance_km"] = r["distance_meters"] / 1000
        r["pace_sec_per_km"] = r["duration_seconds"] / r["distance_km"]
        r["speed_kmh"] = r["distance_km"] / (r["duration_seconds"] / 3600)
    return rows


def weekly_summary(conn) -> list[dict]:
    """Weekly volume/load across every activity type."""
    rows = query(
        conn,
        """
        SELECT activity_type, start_time_local, duration_seconds, distance_meters,
               average_hr, training_load
        FROM activity
        WHERE duration_seconds > 0
        ORDER BY start_time_local
        """,
    )
    weeks: dict[str, dict] = defaultdict(
        lambda: {"distance_km": 0.0, "duration_h": 0.0, "load": 0.0, "hr": [], "sessions": 0}
    )
    for r in rows:
        wk = _week_start(r["start_time_local"][:10])
        bucket = weeks[wk]
        bucket["distance_km"] += (r["distance_meters"] or 0) / 1000
        bucket["duration_h"] += (r["duration_seconds"] or 0) / 3600
        bucket["load"] += r["training_load"] or 0
        if r["average_hr"]:
            bucket["hr"].append(r["average_hr"])
        bucket["sessions"] += 1

    out = []
    for wk in sorted(weeks):
        b = weeks[wk]
        out.append(
            {
                "week": wk,
                "distance_km": round(b["distance_km"], 1),
                "duration_h": round(b["duration_h"], 1),
                "load": round(b["load"], 1),
                "avg_hr": _mean(b["hr"]),
                "sessions": b["sessions"],
            }
        )
    return out


def weekly_running_pace(conn) -> list[dict]:
    """Weekly distance-weighted running pace and average HR."""
    rows = load_activities(conn, RUNNING_TYPES)
    weeks: dict[str, dict] = defaultdict(lambda: {"dist": 0.0, "dur": 0.0, "hr": []})
    for r in rows:
        b = weeks[r["week"]]
        b["dist"] += r["distance_km"]
        b["dur"] += r["duration_seconds"]
        if r["average_hr"]:
            b["hr"].append(r["average_hr"])

    out = []
    for wk in sorted(weeks):
        b = weeks[wk]
        if b["dist"] <= 0:
            continue
        pace = b["dur"] / b["dist"]
        out.append(
            {
                "week": wk,
                "pace_sec_per_km": round(pace, 1),
                "pace_label": format_pace(pace),
                "avg_hr": _mean(b["hr"]),
                "distance_km": round(b["dist"], 1),
            }
        )
    return out


def weekly_health_metrics(conn) -> list[dict]:
    """Weekly averages for sleep, resting HR, stress, body battery and HRV."""
    rows = query(
        conn,
        """
        SELECT ds.calendar_date, ds.resting_heart_rate, ds.average_stress_level,
               ds.body_battery_at_wake, sl.sleep_score_overall, sl.sleep_time_seconds,
               hr.last_night_avg AS hrv_last_night
        FROM daily_summary ds
        LEFT JOIN sleep sl ON sl.calendar_date = ds.calendar_date
        LEFT JOIN hrv hr ON hr.calendar_date = ds.calendar_date
        ORDER BY ds.calendar_date
        """,
    )
    weeks: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        bucket = weeks[_week_start(r["calendar_date"])]
        if r["resting_heart_rate"] is not None:
            bucket["resting_hr"].append(r["resting_heart_rate"])
        if r["average_stress_level"] is not None:
            bucket["stress"].append(r["average_stress_level"])
        if r["body_battery_at_wake"] is not None:
            bucket["bb_wake"].append(r["body_battery_at_wake"])
        if r["sleep_score_overall"] is not None:
            bucket["sleep_score"].append(r["sleep_score_overall"])
        if r["sleep_time_seconds"]:
            bucket["sleep_hours"].append(r["sleep_time_seconds"] / 3600)
        if r["hrv_last_night"] is not None:
            bucket["hrv"].append(r["hrv_last_night"])

    out = []
    for wk in sorted(weeks):
        b = weeks[wk]
        out.append(
            {
                "week": wk,
                "resting_hr": _mean(b["resting_hr"]),
                "stress": _mean(b["stress"]),
                "body_battery_wake": _mean(b["bb_wake"]),
                "sleep_score": _mean(b["sleep_score"]),
                "sleep_hours": _mean(b["sleep_hours"]),
                "hrv": _mean(b["hrv"]),
            }
        )
    return out


def _readiness_factor(tr: dict | None, prefix: str) -> float | None:
    """A training_readiness factor's percent, or None if there was no reading
    for it that day (feedback 'NONE') — a 0% "NONE" factor means no data, not
    a bad score, and must not be treated as one."""
    if not tr:
        return None
    pct = tr.get(f"{prefix}_factor_percent")
    feedback = tr.get(f"{prefix}_factor_feedback")
    if pct is None or feedback in (None, "NONE"):
        return None
    return pct


def classify_weak_workout_cause(tr: dict | None, gap_threshold: int = CAUSE_GAP_THRESHOLD) -> dict:
    """Likely root cause for a weak workout from that day's training_readiness
    factor breakdown: sleep_history vs. the worst of stress_history/acwr/hrv
    (the stress + accumulated-load + recovery signals). Ties favor "sono"."""
    sleep_pct = _readiness_factor(tr, "sleep_history")
    stress_pct = _readiness_factor(tr, "stress_history")
    acwr_pct = _readiness_factor(tr, "acwr")
    hrv_pct = _readiness_factor(tr, "hrv")

    sleep_gap = (100 - sleep_pct) if sleep_pct is not None else None
    load_gaps = [100 - p for p in (stress_pct, acwr_pct, hrv_pct) if p is not None]
    load_gap = max(load_gaps) if load_gaps else None

    cause = "indeterminado"
    if sleep_gap is not None and sleep_gap >= gap_threshold and (load_gap is None or sleep_gap >= load_gap):
        cause = "sono"
    elif load_gap is not None and load_gap >= gap_threshold and (sleep_gap is None or load_gap > sleep_gap):
        cause = "estresse_carga"

    return {
        "cause": cause,
        "sleep_factor_pct": sleep_pct,
        "stress_factor_pct": stress_pct,
        "acwr_factor_pct": acwr_pct,
        "hrv_factor_pct": hrv_pct,
        "sleep_gap": sleep_gap,
        "load_gap": load_gap,
    }


def identify_weak_workouts(conn, feel_threshold: int = WEAK_FEEL_THRESHOLD) -> list[dict]:
    """Running workouts the athlete self-rated as weak, with a probable cause
    drawn from that morning's training-readiness factor breakdown."""
    runs = load_activities(conn, RUNNING_TYPES)
    results = []
    for r in runs:
        if r["direct_workout_feel"] is None or r["direct_workout_feel"] > feel_threshold:
            continue

        tr_rows = query(conn, "SELECT * FROM training_readiness WHERE calendar_date = ?", (r["date"],))
        tr = tr_rows[0] if tr_rows else None
        sl_rows = query(conn, "SELECT * FROM sleep WHERE calendar_date = ?", (r["date"],))
        sl = sl_rows[0] if sl_rows else {}
        ds_rows = query(conn, "SELECT * FROM daily_summary WHERE calendar_date = ?", (r["date"],))
        ds = ds_rows[0] if ds_rows else {}

        cause_info = classify_weak_workout_cause(tr)

        results.append(
            {
                "date": r["date"],
                "activity_name": r["activity_name"],
                "feel": r["direct_workout_feel"],
                "rpe": r["direct_workout_rpe"],
                "distance_km": round(r["distance_km"], 2),
                "pace": format_pace(r["pace_sec_per_km"]),
                "avg_hr": r["average_hr"],
                "sleep_score": sl.get("sleep_score_overall"),
                "sleep_hours": round(sl["sleep_time_seconds"] / 3600, 1) if sl.get("sleep_time_seconds") else None,
                "readiness_score": tr.get("score") if tr else None,
                "readiness_level": tr.get("level") if tr else None,
                "body_battery_at_wake": ds.get("body_battery_at_wake"),
                **cause_info,
            }
        )
    return results


def weight_history(conn) -> list[dict]:
    rows = query(conn, "SELECT timestamp, calendar_date, weight, bmi FROM weight ORDER BY timestamp")
    for r in rows:
        r["weight_kg"] = round(r["weight"] / 1000, 1) if r["weight"] else None
        r["bmi"] = round(r["bmi"], 1) if r["bmi"] else None
    return rows


def overall_summary(conn) -> dict:
    """Headline numbers for the report's opening section."""
    date_range = query(conn, "SELECT MIN(calendar_date) AS first, MAX(calendar_date) AS last FROM daily_summary")[0]

    activity_counts = query(
        conn,
        "SELECT activity_type, COUNT(*) AS n FROM activity GROUP BY activity_type ORDER BY n DESC",
    )

    sleep_scores = [
        r["sleep_score_overall"] for r in query(conn, "SELECT sleep_score_overall FROM sleep ORDER BY calendar_date")
    ]
    resting_hr = [
        r["resting_heart_rate"]
        for r in query(conn, "SELECT resting_heart_rate FROM daily_summary ORDER BY calendar_date")
    ]
    readiness = [r["score"] for r in query(conn, "SELECT score FROM training_readiness ORDER BY calendar_date")]

    def _halves(values):
        values = [v for v in values if v is not None]
        if len(values) < 4:
            return None, None
        mid = len(values) // 2
        return _mean(values[:mid]), _mean(values[mid:])

    sleep_first, sleep_second = _halves(sleep_scores)
    hr_first, hr_second = _halves(resting_hr)

    hrv_status = query(
        conn, "SELECT status, COUNT(*) AS n FROM hrv WHERE status IS NOT NULL GROUP BY status ORDER BY n DESC"
    )

    table_counts = {}
    for table in DATA_AVAILABILITY_TABLES:
        try:
            table_counts[table] = query(conn, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
        except Exception:
            table_counts[table] = 0

    return {
        "first_date": date_range["first"],
        "last_date": date_range["last"],
        "activity_counts": activity_counts,
        "sleep_score_mean": _mean(sleep_scores),
        "sleep_score_first_half": sleep_first,
        "sleep_score_second_half": sleep_second,
        "resting_hr_mean": _mean(resting_hr),
        "resting_hr_first_half": hr_first,
        "resting_hr_second_half": hr_second,
        "readiness_mean": _mean(readiness),
        "hrv_status_counts": hrv_status,
        "table_counts": table_counts,
    }

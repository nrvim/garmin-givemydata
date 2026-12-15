"""Tests for garmin_analysis: the training/health report data layer."""

from garmin_analysis import data
from garmin_analysis.charts import line_chart
from garmin_analysis.report import build_html


def _insert_activity(
    conn, activity_id, start_time_local, feel=None, rpe=None, distance_m=5000, duration_s=1800, avg_hr=140
):
    conn.execute(
        """
        INSERT INTO activity (
            activity_id, activity_name, activity_type, start_time_local,
            distance_meters, duration_seconds, average_hr, direct_workout_feel, direct_workout_rpe
        ) VALUES (?, 'Test Run', 'running', ?, ?, ?, ?, ?, ?)
        """,
        (activity_id, start_time_local, distance_m, duration_s, avg_hr, feel, rpe),
    )


def _insert_training_readiness(conn, calendar_date, **factors):
    defaults = dict(
        score=70,
        level="MODERATE",
        sleep_history_factor_percent=70,
        sleep_history_factor_feedback="GOOD",
        stress_history_factor_percent=90,
        stress_history_factor_feedback="GOOD",
        acwr_factor_percent=100,
        acwr_factor_feedback="VERY_GOOD",
        hrv_factor_percent=80,
        hrv_factor_feedback="GOOD",
    )
    defaults.update(factors)
    conn.execute(
        """
        INSERT INTO training_readiness (
            calendar_date, score, level,
            sleep_history_factor_percent, sleep_history_factor_feedback,
            stress_history_factor_percent, stress_history_factor_feedback,
            acwr_factor_percent, acwr_factor_feedback,
            hrv_factor_percent, hrv_factor_feedback
        ) VALUES (:cd, :score, :level, :sleep_history_factor_percent, :sleep_history_factor_feedback,
                  :stress_history_factor_percent, :stress_history_factor_feedback,
                  :acwr_factor_percent, :acwr_factor_feedback, :hrv_factor_percent, :hrv_factor_feedback)
        """,
        {"cd": calendar_date, **defaults},
    )


class TestFormatPace:
    def test_format_pace_rounds_to_mmss(self):
        assert data.format_pace(330) == "5:30/km"

    def test_format_pace_none(self):
        assert data.format_pace(None) is None


class TestClassifyWeakWorkoutCause:
    def test_poor_sleep_factor_wins(self):
        tr = {
            "sleep_history_factor_percent": 35,
            "sleep_history_factor_feedback": "POOR",
            "stress_history_factor_percent": 95,
            "stress_history_factor_feedback": "GOOD",
            "acwr_factor_percent": 100,
            "acwr_factor_feedback": "VERY_GOOD",
            "hrv_factor_percent": 90,
            "hrv_factor_feedback": "GOOD",
        }
        result = data.classify_weak_workout_cause(tr)
        assert result["cause"] == "sono"

    def test_poor_hrv_and_acwr_outweigh_sleep(self):
        tr = {
            "sleep_history_factor_percent": 80,
            "sleep_history_factor_feedback": "GOOD",
            "stress_history_factor_percent": 60,
            "stress_history_factor_feedback": "MODERATE",
            "acwr_factor_percent": 20,
            "acwr_factor_feedback": "POOR",
            "hrv_factor_percent": 15,
            "hrv_factor_feedback": "POOR",
        }
        result = data.classify_weak_workout_cause(tr)
        assert result["cause"] == "estresse_carga"

    def test_none_feedback_excluded_not_treated_as_zero(self):
        # hrv_factor_percent is 0.0 but feedback NONE means "no reading", not "terrible" —
        # it must not drag the stress/load gap to 100 and dominate the sleep gap.
        tr = {
            "sleep_history_factor_percent": 65,
            "sleep_history_factor_feedback": "MODERATE",
            "stress_history_factor_percent": 98,
            "stress_history_factor_feedback": "GOOD",
            "acwr_factor_percent": 100,
            "acwr_factor_feedback": "VERY_GOOD",
            "hrv_factor_percent": 0.0,
            "hrv_factor_feedback": "NONE",
        }
        result = data.classify_weak_workout_cause(tr)
        assert result["hrv_factor_pct"] is None
        assert result["cause"] == "sono"

    def test_all_factors_fine_is_indeterminate(self):
        tr = {
            "sleep_history_factor_percent": 75,
            "sleep_history_factor_feedback": "GOOD",
            "stress_history_factor_percent": 95,
            "stress_history_factor_feedback": "GOOD",
            "acwr_factor_percent": 100,
            "acwr_factor_feedback": "VERY_GOOD",
            "hrv_factor_percent": 85,
            "hrv_factor_feedback": "GOOD",
        }
        result = data.classify_weak_workout_cause(tr)
        assert result["cause"] == "indeterminado"

    def test_missing_training_readiness_is_indeterminate(self):
        assert data.classify_weak_workout_cause(None)["cause"] == "indeterminado"


class TestIdentifyWeakWorkouts:
    def test_only_weak_feel_runs_are_flagged(self, temp_db):
        _insert_activity(temp_db, 1, "2026-06-01 08:00:00", feel=75, rpe=40)  # strong, not flagged
        _insert_activity(temp_db, 2, "2026-06-02 08:00:00", feel=25, rpe=60)  # weak, flagged
        _insert_training_readiness(
            temp_db, "2026-06-02", sleep_history_factor_percent=30, sleep_history_factor_feedback="POOR"
        )
        temp_db.commit()

        weak = data.identify_weak_workouts(temp_db)
        assert len(weak) == 1
        assert weak[0]["date"] == "2026-06-02"
        assert weak[0]["cause"] == "sono"

    def test_non_running_activities_are_ignored(self, temp_db):
        temp_db.execute(
            """
            INSERT INTO activity (activity_id, activity_name, activity_type, start_time_local,
                                   distance_meters, duration_seconds, direct_workout_feel)
            VALUES (3, 'Weights', 'strength_training', '2026-06-01 08:00:00', 0, 1800, 0)
            """
        )
        temp_db.commit()
        assert data.identify_weak_workouts(temp_db) == []


class TestWeeklyAggregation:
    def test_weekly_summary_groups_by_iso_week(self, temp_db):
        _insert_activity(temp_db, 1, "2026-06-01 08:00:00", distance_m=5000, duration_s=1800, avg_hr=140)
        _insert_activity(temp_db, 2, "2026-06-02 08:00:00", distance_m=5000, duration_s=1800, avg_hr=150)
        temp_db.commit()

        weekly = data.weekly_summary(temp_db)
        assert len(weekly) == 1
        assert weekly[0]["sessions"] == 2
        assert weekly[0]["distance_km"] == 10.0
        assert weekly[0]["avg_hr"] == 145

    def test_weekly_running_pace_is_distance_weighted(self, temp_db):
        _insert_activity(temp_db, 1, "2026-06-01 08:00:00", distance_m=5000, duration_s=1500)  # 5:00/km
        _insert_activity(temp_db, 2, "2026-06-02 08:00:00", distance_m=10000, duration_s=3600)  # 6:00/km
        temp_db.commit()

        pace = data.weekly_running_pace(temp_db)
        assert len(pace) == 1
        # (1500 + 3600) / (5 + 10) km = 340 s/km, not a plain average of the two paces.
        assert pace[0]["pace_sec_per_km"] == 340.0


class TestLineChart:
    def test_renders_svg_with_values(self):
        svg = line_chart(["2026-W01", "2026-W02"], [10, 20], title="Test")
        assert "<svg" in svg
        assert "Test" in svg

    def test_empty_series_renders_placeholder_not_svg(self):
        out = line_chart(["2026-W01"], [None], title="Empty")
        assert "<svg" not in out
        assert "Empty" in out


class TestBuildHtmlSmoke:
    def test_build_html_does_not_raise_on_minimal_db(self, temp_db):
        _insert_activity(temp_db, 1, "2026-06-01 08:00:00", feel=25, rpe=50)
        _insert_training_readiness(temp_db, "2026-06-01")
        temp_db.execute("INSERT INTO daily_summary (calendar_date, resting_heart_rate) VALUES ('2026-06-01', 50)")
        temp_db.commit()

        html_out = build_html(temp_db)
        assert "<html" in html_out
        assert "Relatório de treino e saúde" in html_out

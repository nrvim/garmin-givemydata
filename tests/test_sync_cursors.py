"""Tests for per-data-type sync cursors (garmin_mcp.db).

Different Garmin data types become final at different speeds — sleep score
can be revised a day or two after the calendar date closes, weight is often
logged retroactively — so each data type gets its own "last synced" cursor
plus a safety-overlap, instead of one global "since last sync" window.
"""

from garmin_mcp.db import (
    SYNC_DATA_TYPES,
    advance_sync_cursors,
    get_sync_cursors,
    widen_start_for_data_type_cursors,
)


class TestGetSyncCursors:
    def test_all_none_before_any_sync(self, temp_db):
        cursors = get_sync_cursors(temp_db)
        assert set(cursors) == set(SYNC_DATA_TYPES)
        assert all(v is None for v in cursors.values())

    def test_reflects_stored_values(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-01", data_types=("sleep",))
        cursors = get_sync_cursors(temp_db)
        assert cursors["sleep"] == "2026-10-01"
        assert cursors["weight"] is None


class TestAdvanceSyncCursors:
    def test_advances_all_types_by_default(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-05")
        cursors = get_sync_cursors(temp_db)
        assert all(v == "2026-10-05" for v in cursors.values())

    def test_advances_only_requested_types(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-05", data_types=("weight",))
        cursors = get_sync_cursors(temp_db)
        assert cursors["weight"] == "2026-10-05"
        assert cursors["sleep"] is None

    def test_never_regresses(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-05", data_types=("steps",))
        advance_sync_cursors(temp_db, "2026-09-01", data_types=("steps",))  # explicit backfill, earlier date
        cursors = get_sync_cursors(temp_db)
        assert cursors["steps"] == "2026-10-05"

    def test_advancing_forward_again_updates(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-05", data_types=("steps",))
        advance_sync_cursors(temp_db, "2026-10-09", data_types=("steps",))
        cursors = get_sync_cursors(temp_db)
        assert cursors["steps"] == "2026-10-09"


class TestWidenStartForDataTypeCursors:
    TODAY = "2026-10-09"

    def test_no_cursors_returns_start_unchanged(self, temp_db):
        assert widen_start_for_data_type_cursors(temp_db, "2026-10-07", self.TODAY) == "2026-10-07"

    def test_widens_to_cursor_minus_overlap_when_earlier(self, temp_db):
        # weight's overlap is 7 days — a weight cursor of 2026-10-01 widens the
        # start back to 2026-09-24, well before the given 2026-10-07 start.
        advance_sync_cursors(temp_db, "2026-10-01", data_types=("weight",))
        start = widen_start_for_data_type_cursors(temp_db, "2026-10-07", self.TODAY)
        assert start == "2026-09-24"

    def test_does_not_narrow_when_cursor_is_recent(self, temp_db):
        # steps' overlap is 1 day — a cursor of 2026-10-08 only wants 2026-10-07,
        # which is later than the given start, so the start must not move forward.
        advance_sync_cursors(temp_db, "2026-10-08", data_types=("steps",))
        start = widen_start_for_data_type_cursors(temp_db, "2026-09-01", self.TODAY)
        assert start == "2026-09-01"

    def test_clamped_to_max_catch_up_days(self, temp_db):
        advance_sync_cursors(temp_db, "2026-01-01", data_types=("weight",))
        start = widen_start_for_data_type_cursors(temp_db, "2026-10-07", self.TODAY, max_catch_up_days=30)
        assert start == "2026-09-09"  # 2026-10-09 - 30 days, not 2026-01-01 - 7 days

    def test_multiple_types_take_the_earliest(self, temp_db):
        advance_sync_cursors(temp_db, "2026-10-05", data_types=("sleep",))  # -3d overlap -> 10-02
        advance_sync_cursors(temp_db, "2026-10-08", data_types=("weight",))  # -7d overlap -> 10-01
        start = widen_start_for_data_type_cursors(temp_db, "2026-10-07", self.TODAY)
        assert start == "2026-10-01"

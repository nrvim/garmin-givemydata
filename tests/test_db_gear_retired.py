"""gear/v2/list returns active gear only, so a pair retired in Garmin Connect
drops out of the list instead of coming back with a retired status. Without
help its last stored row said ACTIVE forever."""

from garmin_mcp.db import save_to_db


def _gear(uuid, name, gear_type="SHOES"):
    return {"uuid": uuid, "name": name, "gearType": gear_type, "status": "ACTIVE", "distanceUsedMeters": 1000.0}


def _status(conn):
    return {r["gear_id"]: r["status"] for r in conn.execute("SELECT gear_id, status FROM gear")}


class TestRetiredGear:
    def test_gear_missing_from_the_list_is_retired(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair"), _gear("b", "New pair"), _gear("k", "Kite", "OTHER")])
        save_to_db(temp_db, "gear_list", [_gear("b", "New pair"), _gear("k", "Kite", "OTHER")])
        assert _status(temp_db) == {"a": "RETIRED", "b": "ACTIVE", "k": "ACTIVE"}

    def test_retired_row_keeps_its_usage(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair"), _gear("b", "New pair")])
        save_to_db(temp_db, "gear_list", [_gear("b", "New pair")])
        row = temp_db.execute("SELECT display_name, distance_used_meters FROM gear WHERE gear_id = 'a'").fetchone()
        assert (row["display_name"], row["distance_used_meters"]) == ("Old pair", 1000.0)

    def test_gear_back_in_the_list_is_active_again(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair"), _gear("b", "New pair")])
        save_to_db(temp_db, "gear_list", [_gear("b", "New pair")])
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair"), _gear("b", "New pair")])
        assert _status(temp_db) == {"a": "ACTIVE", "b": "ACTIVE"}

    def test_empty_list_retires_nothing(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair")])
        save_to_db(temp_db, "gear_list", [])
        assert _status(temp_db) == {"a": "ACTIVE"}

    def test_list_without_gear_ids_retires_nothing(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair")])
        save_to_db(temp_db, "gear_list", [{"name": "No id"}])
        assert _status(temp_db) == {"a": "ACTIVE"}

    def test_gear_types_response_retires_nothing(self, temp_db):
        save_to_db(temp_db, "gear_list", [_gear("a", "Old pair")])
        save_to_db(temp_db, "gear_types", [{"gearTypePk": 1, "gearTypeName": "Shoes"}])
        assert _status(temp_db) == {"a": "ACTIVE"}

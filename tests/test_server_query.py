"""Tests for the garmin_query tool."""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from garmin_mcp import server


class TestGarminQuery(unittest.TestCase):
    """Issue #108: a cut or failed query must be recognizable in the reply."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "test.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t (id INTEGER)")
        conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(10001)])
        conn.commit()
        conn.close()
        patcher = patch("garmin_mcp.db.DB_PATH", path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_complete_result_is_a_plain_array(self):
        self.assertEqual(
            json.loads(server.garmin_query("SELECT id FROM t WHERE id < 3", limit=3)),
            [{"id": 0}, {"id": 1}, {"id": 2}],
        )

    def test_cut_result_says_so(self):
        for limit, expected in ((2, 2), (1000, 1000), (99999, 10000)):
            with self.subTest(limit=limit):
                result = json.loads(server.garmin_query("SELECT id FROM t ORDER BY id", limit=limit))
                self.assertEqual(len(result["rows"]), expected)
                self.assertIs(result["truncated"], True)
                self.assertEqual(result["limit"], expected)

    def test_failed_query_is_an_error(self):
        with self.assertRaisesRegex(Exception, "Query failed"):
            asyncio.run(server.mcp.call_tool("garmin_query", {"sql": "SELECT * FROM missing"}))


if __name__ == "__main__":
    unittest.main()

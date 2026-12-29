"""Exercise the MCP boundary against real desktop cache formats and isolated data."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from mcp import Client, StdioServerParameters

from schedule.schedule_database import database_proxy
from schedule.schedule_service import ScheduleService
from xjtu_mcp import create_server
from xjtu_mcp.__main__ import main
from xjtu_mcp.tools import MAX_JSON_BYTES

TEST_DOMAIN = "ai"


class McpServerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.account = uuid4()
        self.private = self.root / "data" / str(self.account)
        self.private.mkdir(parents=True)
        self.public = self.root / "cache"
        self.public.mkdir()
        self.enterContext(patch("platformdirs.user_data_path", return_value=self.root))
        self.enterContext(patch("platformdirs.user_cache_path", return_value=self.public))

    def test_cli_requires_explicit_scopes_and_valid_account(self):
        for args in ([], ["--allow", "scores"], ["--allow", "all"],
                     ["--allow", "schedule", "--account", "../other"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                main(args)
            self.assertEqual(exc.exception.code, 2)

    def test_local_account_listing_only_shows_cache_uuids(self):
        (self.root / "data" / "unrelated").mkdir()
        (self.root / "accounts.json").write_text("private", encoding="utf-8")
        with redirect_stdout(io.StringIO()) as output:
            main(["--list-accounts"])
        self.assertEqual(output.getvalue().splitlines(), [str(self.account)])

    async def test_only_granted_tools_are_listed_and_callable(self):
        async with Client(create_server({"notices"})) as client:
            tools = (await client.list_tools()).tools
            self.assertEqual([tool.name for tool in tools], ["get_notices"])
            self.assertTrue(tools[0].annotations.read_only_hint)
            self.assertFalse(tools[0].annotations.open_world_hint)
            denied = await client.call_tool("get_scores", {"account": str(self.account)})
            self.assertTrue(denied.is_error)
            self.assertNotIn(str(self.account), str(denied))

    async def test_notices_filtered_sorted_paged_and_reloaded_without_metadata(self):
        path = self.public / "notification.json"
        path.write_text(json.dumps([
            {"title": "旧通知", "date": "2026-01-01", "is_read": True, "description": "private"},
            {"title": "新通知", "date": "2026-01-03", "link": "private", "source": "dean/jxtz"},
            {"title": "其他", "date": "2026-01-02"},
        ]), encoding="utf-8")
        async with Client(create_server({"notices"})) as client:
            args = {"keyword": "通知", "limit": 1}
            first = await client.call_tool("get_notices", args)
            self.assertNotIn("private", str(first))
            self.assertEqual(first.structured_content["items"], [
                {"title": "新通知", "source": "教务处 · 教学通知", "date": "2026-01-03"},
            ])
            by_source = await client.call_tool("get_notices", {"keyword": "教务处"})
            self.assertEqual(by_source.structured_content["items"], first.structured_content["items"])
            self.assertEqual(first.structured_content["next_offset"], 1)
            second = await client.call_tool("get_notices", {**args, "offset": 1})
            self.assertEqual(second.structured_content["items"][0]["title"], "旧通知")
            self.assertIsNone(second.structured_content["next_offset"])
            path.write_text("[]", encoding="utf-8")
            empty = await client.call_tool("get_notices")
            self.assertEqual(empty.structured_content["items"], [])
            for invalid in ({"limit": 51}, {"limit": 0}, {"offset": -1}, {"keyword": "x" * 101}):
                self.assertTrue((await client.call_tool("get_notices", invalid)).is_error)

    async def test_scores_bound_to_one_account_and_statistics_cover_all_matches(self):
        other = self.private.with_name(str(uuid4()))
        other.mkdir()
        (other / "score.json").write_text('{"scores":[{"courseName":"private"}]}', encoding="utf-8")
        path = self.private / "score.json"
        path.write_text(json.dumps({"terms": ["2025-2026-1"], "scores": [
            {"courseName": "高数一", "score": 90, "coursePoint": 3, "gpa": 4, "itemList": ["private"]},
            {"courseName": "高数二", "score": 80, "coursePoint": 1, "gpa": 3},
            {"courseName": "其他", "score": 60, "coursePoint": 1},
        ]}), encoding="utf-8")
        async with Client(create_server({"scores"}, self.account)) as client:
            tool, = (await client.list_tools()).tools
            self.assertEqual(set(tool.input_schema["properties"]), {"keyword", "limit", "offset"})
            scoped = await client.call_tool("get_scores", {"account": other.name, "path": str(other)})
            self.assertNotIn("private", str(scoped))
            result = await client.call_tool("get_scores", {"keyword": "高数", "limit": 1})
            self.assertNotIn("private", str(result))
            data = result.structured_content
            self.assertEqual(data["terms"], ["2025-2026-1"])
            self.assertEqual(data["statistics"]["weighted_average"], 87.5)
            self.assertEqual(data["statistics"]["weighted_gpa"], 3.75)
            self.assertEqual(data["next_offset"], 1)
            path.unlink()
            self.assertTrue((await client.call_tool("get_scores")).is_error)

    async def test_attendance_only_shows_selected_day_without_record_ids(self):
        (self.private / "attendance_flow.json").write_text(json.dumps([
            {"watertime": "2026-01-01 10:10:00", "eqno": "A101", "isdone": 1, "sBh": "private"},
            {"watertime": "2026-01-02 12:30:00", "eqno": "A102", "isdone": 0},
        ]), encoding="utf-8")
        async with Client(create_server({"attendance"}, self.account)) as client:
            result = await client.call_tool("get_attendance", {"on_date": "2026-01-01"})
            self.assertEqual(result.structured_content["items"], [
                {"time": "2026-01-01 10:10:00", "location": "A101", "status": "有效"},
            ])

    async def test_calendar_filters_real_database_without_mutating_or_mixing_scopes(self):
        path = self.private / "schedule.db"
        self.addCleanup(database_proxy.initialize, database_proxy.obj)
        service = ScheduleService(str(path))
        try:
            service.setTermInfo("2025-2026-1", "2025-09-08", current=True)
            service.addCourse("代数", 2, 3, 4, "教室", "老师", [1, 2, 3])
            service.addCourse("往期", 2, 3, 4, "教室", "老师", [2], term_number="2024-2025-1")
            service.addExamFromJson({"term_number": "2025-2026-1", "exams": [{
                "KCM": "代数", "KSSJMS": "2026-01-05 08:00-10:00(星期一)", "JASMC": "教室", "ZWH": "12",
            }]})
        finally:
            service.database.close()
        original = path.read_bytes()
        async with Client(create_server({"schedule"}, self.account)) as client:
            result = await client.call_tool("get_schedule", {"week": 2, "weekday": 2})
            self.assertEqual(result.structured_content["items"], [{
                "name": "代数", "start": 3, "end": 4, "location": "教室", "teacher": "老师",
                "week": 2, "weekday": 2, "date": "2025-09-16",
            }])
            by_date = await client.call_tool("get_schedule", {"on_date": "2025-09-16"})
            self.assertEqual(by_date.structured_content, result.structured_content)
            conflict = await client.call_tool("get_schedule", {"on_date": "2025-09-16", "week": 1})
            self.assertTrue(conflict.is_error)
            unknown_start = await client.call_tool("get_schedule", {"on_date": "2024-09-10", "term": "2024-2025-1"})
            self.assertTrue(unknown_start.is_error)
            self.assertTrue((await client.call_tool("get_exams")).is_error)
            self.assertTrue((await client.call_tool("get_schedule", {"weekday": 8})).is_error)
            page = await client.call_tool("get_schedule", {"limit": 1, "offset": 1})
            self.assertEqual(page.structured_content["next_offset"], 2)
            other = await client.call_tool("get_schedule", {"term": "2024-2025-1"})
            self.assertEqual(other.structured_content["items"][0]["name"], "往期")
        async with Client(create_server({"exams"}, self.account)) as client:
            result = await client.call_tool("get_exams", {"on_date": "2026-01-05"})
            exam, = result.structured_content["items"]
            self.assertEqual((exam["date"], exam["start"], exam["seat_number"]), ("2026-01-05", "08:00:00", "12"))
        self.assertEqual(path.read_bytes(), original)

    async def test_unavailable_caches_do_not_disclose_paths_or_create_databases(self):
        path = self.private / "score.json"
        async with Client(create_server({"schedule", "scores"}, self.account)) as client:
            self.assertTrue((await client.call_tool("get_schedule")).is_error)
            self.assertFalse((self.private / "schedule.db").exists())
            (self.private / "schedule.db").write_bytes(b"private")
            broken = await client.call_tool("get_schedule")
            self.assertTrue(broken.is_error)
            self.assertNotIn(str(self.account), str(broken))
            for raw in (b"private", b'{"scores":null}', b" " * (MAX_JSON_BYTES + 1)):
                path.write_bytes(raw)
                error = await client.call_tool("get_scores")
                self.assertTrue(error.is_error)
                self.assertNotIn("private", str(error))
                self.assertNotIn(str(self.account), str(error))

    async def test_cache_cannot_redirect_to_another_account(self):
        other = self.private.with_name(str(uuid4()))
        other.mkdir()
        (other / "score.json").write_text('{"scores":[]}', encoding="utf-8")
        try:
            (self.private / "score.json").symlink_to(other / "score.json")
        except OSError:
            self.skipTest("当前环境无法创建符号链接")
        async with Client(create_server({"scores"}, self.account)) as client:
            self.assertTrue((await client.call_tool("get_scores")).is_error)

    async def test_stdio_client_can_launch_server_and_negotiate(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "xjtu_mcp", "--allow", "schedule", "--account", str(self.account)],
            cwd=Path(__file__).resolve().parents[2],
        )
        async with Client(params, mode="legacy") as client:
            self.assertEqual([t.name for t in (await client.list_tools()).tools], ["get_schedule"])
            self.assertTrue((await client.call_tool("get_schedule")).is_error)

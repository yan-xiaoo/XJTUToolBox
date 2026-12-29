"""Fixed projections of the desktop cache formats, without starting the GUI."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from functools import cache
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from score_statistics import calculate_score_statistics

Limit = Annotated[int, Field(strict=True, ge=1, le=50)]
Offset = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
Keyword = Annotated[str, Field(max_length=100)]
Term = Annotated[str, Field(min_length=1, max_length=40, description="学期编号，默认使用课表中选定的学期")]
Week = Annotated[int, Field(strict=True, ge=1, le=53)]
Weekday = Annotated[int, Field(strict=True, ge=1, le=7, description="周一为 1，周日为 7")]
MAX_JSON_BYTES = 8 * 1024 * 1024


@contextmanager
def _cache(path: Path, page: str):
    """Check the account directory and file again on every call, including after deletion."""
    try:
        expected = path.parent.parent.resolve() / path.parent.name / path.name
        if path.resolve(strict=True) != expected or not path.is_file():
            raise ValueError
        yield datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    except (OSError, ValueError, OverflowError, RuntimeError, sqlite3.Error) as error:
        raise ToolError(f"本机缓存不可用，请在百宝箱「{page}」页面刷新后重试。") from error


def _read_json(path: Path):
    with path.open("rb") as file:
        data = file.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ToolError("缓存文件过大，无法读取。")
    return json.loads(data)


def _rows(data) -> list[dict]:
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError
    return data


@cache
def _source_names() -> dict[str, str]:
    # Importing notification also loads the desktop login stack. Only use the bundled labels.
    registry = Path(__file__).resolve().parents[1] / "notification" / "sources.json"
    try:
        return {
            f"{site['id']}/{channel['id']}": f"{site['name']} · {channel['name']}"
            for site in _read_json(registry)["sites"] for channel in site["channels"]
        }
    except (OSError, ValueError, KeyError, TypeError, ToolError):
        return {}


def _text(value) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    return " ".join(str(value).split())[:256]


def _page(rows: list[dict], modified: str, offset: int, limit: int) -> dict:
    return {
        "cache_modified_at": modified,
        "items": rows[:limit],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


@dataclass(frozen=True)
class CacheTools:
    cache_dir: Path
    account_dir: Path | None

    def _personal(self, name: str) -> Path:
        if self.account_dir is None:
            raise ToolError("未指定账户")
        return self.account_dir / name

    def get_notices(self, keyword: Keyword = "", limit: Limit = 20, offset: Offset = 0) -> dict[str, Any]:
        """按标题或来源搜索已缓存的公开通知，日期倒序。不包含正文或阅读状态。"""
        path = self.cache_dir / "notification.json"
        with _cache(path, "通知") as modified:
            rows = []
            names = _source_names()
            for item in _rows(_read_json(path)):
                title = _text(item.get("title"))
                source_id = _text(item.get("source"))
                source = names.get(source_id, source_id)
                if title and keyword.casefold() in f"{title} {source} {source_id}".casefold():
                    rows.append({"title": title, "source": source, "date": _text(item.get("date"))})
            rows.sort(key=lambda row: row["date"], reverse=True)
            return _page(rows[offset:], modified, offset, limit)

    def get_scores(self, keyword: Keyword = "", limit: Limit = 20, offset: Offset = 0) -> dict[str, Any]:
        """按课程名查询上次缓存的成绩。统计覆盖匹配的全部课程，可能只有部分学期。"""
        path = self._personal("score.json")
        with _cache(path, "成绩") as modified:
            data = _read_json(path)
            if not isinstance(data, dict) or not isinstance(data.get("terms", []), list):
                raise ValueError
            rows = []
            for item in _rows(data.get("scores")):
                name = _text(item.get("courseName"))
                if name and keyword.casefold() in name.casefold():
                    rows.append({
                        "courseName": name,
                        "coursePoint": _text(item.get("coursePoint")),
                        "score": _text(item.get("score")),
                        "gpa": _text(item.get("gpa")),
                    })
            stats = calculate_score_statistics(rows)
            return {
                **_page(rows[offset:], modified, offset, limit),
                "terms": [_text(term) for term in data.get("terms", [])[:100]],
                "statistics": asdict(stats) if stats else None,
            }

    def get_attendance(
        self, on_date: date | None = None, limit: Limit = 20, offset: Offset = 0,
    ) -> dict[str, Any]:
        """查询上次查看的一页考勤流水，可按日期筛选。流水匹配情况不能用于判断缺勤。"""
        path = self._personal("attendance_flow.json")
        with _cache(path, "考勤流水") as modified:
            rows = []
            for item in _rows(_read_json(path)):
                time = _text(item.get("watertime"))
                if not time or (on_date and not time.startswith(on_date.isoformat())):
                    continue
                rows.append({
                    "time": time,
                    "location": _text(item.get("eqno")),
                    "status": {"0": "未匹配", "1": "有效"}.get(_text(item.get("isdone")), "未知"),
                })
            return {**_page(rows[offset:], modified, offset, limit), "scope": "上次查看的一页考勤流水"}

    def get_schedule(
        self, term: Term | None = None, week: Week | None = None, weekday: Weekday | None = None,
        on_date: date | None = None, limit: Limit = 20, offset: Offset = 0,
    ) -> dict[str, Any]:
        """查询学期课表。可按日期或教学周、星期筛选。起止时间为节次，不返回考勤状态。"""
        return self._calendar(term, week, weekday, on_date, limit, offset, exams=False)

    def get_exams(
        self, term: Term | None = None, week: Week | None = None, weekday: Weekday | None = None,
        on_date: date | None = None, limit: Limit = 20, offset: Offset = 0,
    ) -> dict[str, Any]:
        """查询已同步到课表的考试安排。可按日期或教学周、星期筛选。时间为具体时刻。"""
        return self._calendar(term, week, weekday, on_date, limit, offset, exams=True)

    def _calendar(self, term, week, weekday, on_date, limit, offset, *, exams: bool) -> dict:
        path = self._personal("schedule.db")
        with _cache(path, "课表") as modified, closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.row_factory = sqlite3.Row
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
            db.execute("BEGIN")
            if term is None:
                current = db.execute("SELECT value FROM config WHERE key = 'current_term'").fetchone()
                if not current or not current[0]:
                    raise ToolError("请先在百宝箱课表中选择学期，或传入学期编号 term。")
                term = current[0]
            entry = db.execute("SELECT start_date FROM term WHERE term_number = ?", (term,)).fetchone()
            start = datetime.strptime(_text(entry[0]), "%Y-%m-%d").date() if entry and entry[0] else None
            if on_date:
                if week is not None or weekday is not None:
                    raise ToolError("请单独使用 on_date，或使用 week 和 weekday 筛选。")
                if start is None:
                    raise ToolError("该学期缺少开学日期，请在百宝箱课表中设置，或改用教学周查询。")
                week, weekday = divmod((on_date - start).days, 7)
                week += 1
                weekday += 1
            if exams:
                table = "exam"
                fields = "start_exact_time AS start, end_exact_time AS end, seat_number"
            else:
                table = "courseinstance"
                fields = "start_time AS start, end_time AS end, teacher"
            rows = db.execute(
                f"""SELECT name, location, week_number AS week, day_of_week AS weekday, {fields}
                    FROM {table} WHERE term_number = :term
                        AND (:week IS NULL OR week_number = :week)
                        AND (:weekday IS NULL OR day_of_week = :weekday)
                    ORDER BY week_number, day_of_week, start, id LIMIT :limit OFFSET :offset""",
                {"term": term, "week": week, "weekday": weekday, "limit": limit + 1, "offset": offset},
            ).fetchall()
            items = []
            for row in rows:
                if not isinstance(row["week"], int) or not isinstance(row["weekday"], int):
                    raise ValueError
                days = (row["week"] - 1) * 7 + row["weekday"] - 1
                day = (start + timedelta(days=days)).isoformat() if start else None
                item = {key: _text(value) if isinstance(value, str) else value for key, value in dict(row).items()}
                items.append({**item, "date": day})
            return {**_page(items, modified, offset, limit), "term": term}

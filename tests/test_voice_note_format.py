from datetime import datetime, timedelta, timezone
import io
import json

import pytest

from proximic_ring.text_processing.llm import OpenAICompatibleTextProcessor
from proximic_ring.text_processing.model import LLMSettings
from proximic_ring.text_processing.voice_note_format import (
    parse_voice_note_format,
    resolve_voice_note_due_at,
)


def test_structured_items_keep_category_and_grounded_clocks():
    transcript = "上周五15:00交过样品。再确认报价。明天下午三点半发方案。后天交表。"
    recorded = datetime(2026, 12, 2, 20, 55).astimezone()
    items = parse_voice_note_format({"memo_items": [
        dict(kind="memo", text="上周五交过样品", date_text="上周五", time_text="15:00"),
        dict(kind="todo", text="再确认报价", date_text=None, time_text=None),
        dict(kind="todo", text="  发方案  ", date_text="明天", time_text="下午三点半"),
        dict(kind="todo", text="交表", date_text="后天", time_text="下午六点"),
        dict(kind="bogus", text="无效条目"),
    ]}, transcript, recorded)
    assert [(item["kind"], item["text"], item["due_at"]) for item in items] == [
        ("memo", "上周五交过样品", None),
        ("todo", "再确认报价", None),
        ("todo", "发方案", datetime(2026, 12, 3, 15, 30).astimezone().isoformat(timespec="minutes")),
        ("todo", "交表（后天）", None),
    ]
    assert "date_text" not in items[0]
    assert (items[2]["date_text"], items[2]["time_text"]) == ("明天", "下午三点半")


@pytest.mark.parametrize(("day", "clock", "recorded_at", "expected"), [
    ("二〇二七年一月四日", "下午三点一刻", None, datetime(2027, 1, 4, 15, 15).astimezone()),
    ("2026-12-04", "09:10+02:00", None, datetime(2026, 12, 4, 9, 10, tzinfo=timezone(timedelta(hours=2)))),
    ("2026年12月4日", "北京时间下午四点前", None, datetime(2026, 12, 4, 16, tzinfo=timezone(timedelta(hours=8)))),
    ("下周一", "上午 九 点", datetime(2026, 12, 2, 20, 55), datetime(2026, 12, 7, 9).astimezone()),
    ("tomorrow", "3:45 p.m.", datetime(2026, 12, 31, 20, 55), datetime(2027, 1, 1, 15, 45).astimezone()),
    ("明天", "下午三点半", None, None),
    ("明天", "三点", datetime(2026, 12, 2, 20, 55), None),
    ("2026-02-30", "15:00", None, None),
    ("2026-12-03", "15:00+08:99", None, None),
])
def test_due_time_is_normalized_only_from_complete_quotes(day, clock, recorded_at, expected):
    due = resolve_voice_note_due_at(f"时间是 {day} {clock}。", day, clock, recorded_at)
    assert (datetime.fromisoformat(due) if due else None) == expected


def test_relative_quotes_allow_late_recording_time():
    transcript = "明天下午三点提交报告"
    row, = parse_voice_note_format(
        {"memo_items": [dict(kind="todo", text="提交报告", date_text="明天", time_text="下午三点")]},
        transcript, None,
    )
    assert row["due_at"] is None and "明天" in row["text"]
    assert resolve_voice_note_due_at(transcript, row["date_text"], row["time_text"], datetime(2026, 12, 2))


def test_unrelated_date_and_clock_cannot_create_todo_time():
    transcript = "明天交表。上午九点小李在办公室。"
    assert resolve_voice_note_due_at(transcript, "明天", "上午九点", datetime(2026, 12, 2)) is None


def test_formatting_uses_configured_local_transport_and_preserves_items_across_chunks():
    calls = []

    def respond(request, *, timeout):
        calls.append(json.loads(request.data))
        if len(calls) == 1:
            entry = dict(kind="memo", text="会议已结束")
        else:
            entry = dict(kind="todo", text="发图", date_text="明天", time_text="15:00")
        message = {"content": "```json\n" + json.dumps({"memo_items": [entry, entry]}) + "\n```"}
        return io.BytesIO(json.dumps({"choices": [{"message": message}]}).encode())

    settings = LLMSettings(provider="local", base_url="http://localhost:12345/v1", model="test", api_key_env="")
    processor = OpenAICompatibleTextProcessor(urlopen=respond)
    transcript = "会议已结束。" * 294 + "明天15:00发图。" * 10
    items = processor.format_voice_note(transcript, settings, datetime(2026, 12, 2))
    assert [item["text"] for item in items] == ["会议已结束", "发图"]
    assert datetime.fromisoformat(items[1]["due_at"]).day == 3
    assert len(calls) == 2 and all(call["response_format"] == {"type": "json_object"} for call in calls)
    assert "".join(json.loads(call["messages"][1]["content"])["transcript"] for call in calls) == transcript


def test_unstructured_reply_is_retryable():
    with pytest.raises(ValueError, match="备忘条目"):
        parse_voice_note_format('{"summary":"只有摘要"}', "只有摘要", None)
    with pytest.raises(ValueError, match="有效的备忘条目"):
        parse_voice_note_format('{"memo_items":[{"text":"没有分类"}]}', "没有分类", None)

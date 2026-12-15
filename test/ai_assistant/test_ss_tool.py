import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

TEST_DOMAIN = "ai"
TEST_REGRESSION = True

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ai_assistant import ChatMessage, ProviderConfig, ToolCall
from ai_assistant.capabilities import collect_local_context
from ai_assistant.providers import AIClient, ChatResult, PRESET_BY_ID
from ai_assistant.ss_tool import make_activity_runner, run_activity
from ss.activity import ActivityDetail

OPEN_DETAIL = {
    "HDDM": "A1", "HDMC": "保研分享会", "SFXYBM": "1", "BMFS": "1", "HASAPPLY": "0",
    "BMKSSJ": "2000-01-01 00:00", "BMJSSJ": "2999-01-01 00:00",
}


class ActivityToolTest(unittest.TestCase):
    def test_apply_refuses_when_window_closed_without_calling_server(self):
        api = Mock()
        api.detail.return_value = ActivityDetail.from_row({**OPEN_DETAIL, "BMJSSJ": "2001-01-01 00:00"})
        reply = run_activity(api, {"action": "apply", "id": "A1"})
        self.assertIn("已截止", reply)
        api.apply.assert_not_called()

    def test_writes_require_explicit_client_confirmation(self):
        for action, applied in (("apply", "0"), ("cancel", "1")):
            with self.subTest(action=action):
                api = Mock()
                api.detail.return_value = ActivityDetail.from_row({
                    **OPEN_DETAIL, "HASAPPLY": applied, "SFZBMSJN": "1",
                })
                args = {"action": action, "id": "A1", "confirmed": True}
                run_activity(api, args)
                getattr(api, action).assert_not_called()
                confirm = Mock(return_value=False)
                run_activity(api, args, confirm=confirm)
                confirm.assert_called_once_with(action, api.detail.return_value)
                getattr(api, action).assert_not_called()
                confirm.return_value = True
                run_activity(api, args, confirm=confirm)
                getattr(api, action).assert_called_once_with("A1")

    def test_apply_goes_through_when_open(self):
        api = Mock()
        api.detail.return_value = ActivityDetail.from_row(OPEN_DETAIL)
        self.assertIn("已报名", run_activity(api, {"action": "apply", "id": "A1"}, confirm=Mock(return_value=True)))
        api.apply.assert_called_once_with("A1")

    def test_runner_reports_login_failure_as_text(self):
        def factory():
            raise RuntimeError("login ticket=secret")
        run = make_activity_runner(factory)
        reply = run(ToolCall("c1", "activity", {"action": "mine"}))
        self.assertIn("登录", reply)
        self.assertNotIn("secret", reply)

    def test_tool_capability_reads_no_local_cache(self):
        context = collect_local_context(["ss_activity"])
        self.assertEqual((context.text, context.unavailable), ("", ()))


class ToolLoopTest(unittest.TestCase):
    def test_thread_feeds_tool_results_back_until_text_answer(self):
        from app.AIInterface import _AIRequestThread

        calls = (ToolCall("c1", "activity", {"action": "group_proof"}),)
        client = Mock()
        client.complete.side_effect = [
            ChatResult("", "m", tool_calls=calls),
            ChatResult("找到 1 个讲座", "m"),
        ]
        runner = Mock(return_value="id A1｜高数讲座")
        thread = _AIRequestThread(
            [ChatMessage("user", "我要集体活动证明")],
            ProviderConfig("openai", "https://api.example.com/v1", "m"),
            tool_runner=runner,
        )
        thread.ai_client = client
        messages = [ChatMessage("user", "我要集体活动证明")]
        result = thread._complete(messages)
        self.assertEqual(result.text, "找到 1 个讲座")
        runner.assert_called_once_with(calls[0])
        self.assertEqual([m.role for m in messages], ["user", "assistant", "tool"])
        self.assertEqual(messages[-1].tool_call_id, "c1")
        self.assertEqual(client.complete.call_args.kwargs["tools"][0].name, "activity")

    def test_deepseek_reasoning_is_only_replayed_for_tool_round(self):
        from app.AIInterface import _AIRequestThread

        def reply(message):
            return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": message}]})

        session = Mock()
        session.post.side_effect = [
            reply({"content": None, "reasoning_content": "fixture", "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "activity", "arguments": '{"action":"search"}'},
            }]}),
            reply({"content": "完成", "reasoning_content": "private"}),
        ]
        preset = PRESET_BY_ID["deepseek"]
        config = ProviderConfig(preset.protocol, preset.base_url, preset.default_model, "fixture")
        messages = [ChatMessage("user", "查询活动")]
        thread = _AIRequestThread(messages, config, tool_runner=Mock(return_value="没有活动"))
        thread.ai_client = AIClient(session=session)
        result = thread._complete(messages)
        self.assertEqual(result.text, "完成")
        request = session.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(request[-2].get("reasoning_content"), "fixture")
        self.assertNotIn("reasoning_content", request[-1])
        self.assertIsNone(result.reasoning_content)
        self.assertEqual(len(thread.messages), 1)

    def test_final_tool_result_is_summarized_without_more_tools(self):
        from app.AIInterface import _AIRequestThread

        messages = [ChatMessage("user", "查询活动")]
        thread = _AIRequestThread(messages, ProviderConfig("openai", "https://example.org", "m"),
                                  tool_runner=Mock(return_value="活动列表"))
        thread.MAX_TOOL_ROUNDS = 1
        thread.ai_client = Mock()
        thread.ai_client.complete.side_effect = [
            ChatResult("", "m", tool_calls=(ToolCall("c1", "activity", {"action": "search"}),)),
            ChatResult("完成", "m"),
        ]
        self.assertEqual(thread._complete(messages).text, "完成")
        self.assertEqual(messages[-1].content, "活动列表")
        self.assertNotIn("tools", thread.ai_client.complete.call_args.kwargs)

    def test_thread_without_tools_keeps_two_argument_call(self):
        from app.AIInterface import _AIRequestThread

        client = Mock()
        client.complete.return_value = ChatResult("你好", "m")
        thread = _AIRequestThread([ChatMessage("user", "hi")], ProviderConfig("openai", "https://api.example.com/v1", "m"))
        thread.ai_client = client
        self.assertEqual(thread._complete([ChatMessage("user", "hi")]).text, "你好")
        self.assertEqual(len(client.complete.call_args.args), 2)
        self.assertEqual(client.complete.call_args.kwargs, {})


if __name__ == "__main__":
    unittest.main()

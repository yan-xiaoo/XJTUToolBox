import os
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from app.SsActivityInterface import SsActivityInterface
from app.threads.CampusFeatureThread import CampusFeatureThread
from ss import ActivityDetail
from test.ss.test_activity import DETAIL

TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True
APP = QApplication.instance() or QApplication([])


class ActivityPageTest(unittest.TestCase):
    def setUp(self):
        self.page = SsActivityInterface()
        self.addCleanup(self.page.close)
        self.page._show_detail(ActivityDetail.from_row(DETAIL))
        self.page.codeEdit.setText("ABC123")
        self.page.success = Mock()
        self.page.warn = Mock()
        self.api = Mock()
        self.api.detail.return_value = ActivityDetail.from_row(DETAIL)
        account = SimpleNamespace(uuid="test", username="test", password="", session_manager=Mock())
        self.accounts = SimpleNamespace(current=account)
        for module in ("app.SsActivityInterface", "app.components.CampusPage", "app.utils.campus_job"):
            self.enterContext(patch(module + ".accounts", self.accounts))
        self.enterContext(patch("app.SsActivityInterface.SsActivity", return_value=self.api))

    def wait_for_jobs(self):
        for worker in self.page.findChildren(CampusFeatureThread):
            self.assertTrue(worker.wait(5000))
        APP.processEvents()

    def test_sign_in_cannot_repeat_during_submission_or_refresh(self):
        started, release = Event(), Event()

        def submit(*args):
            started.set()
            release.wait(5)

        self.api.sign_in.side_effect = submit
        try:
            self.page.signButton.click()
            self.assertTrue(started.wait(2))
            self.page.signButton.click()
        finally:
            release.set()
            self.wait_for_jobs()
        refreshing = not self.page.signButton.isEnabled()
        self.wait_for_jobs()
        self.api.sign_in.assert_called_once_with("A1", "ABC123")
        self.assertTrue(refreshing)
        self.api.detail.assert_called_once_with("A1")
        self.assertTrue(self.page.signButton.isEnabled())
        self.assertEqual(self.page.codeEdit.text(), "")

    def test_account_switch_discards_inflight_and_queued_details(self):
        started, release = Event(), Event()

        def detail(activity_id):
            started.set()
            release.wait(5)
            return ActivityDetail.from_row({**DETAIL, "HDDM": activity_id})

        self.api.detail.side_effect = detail
        try:
            self.page._start_prefetch([str(i) for i in range(10)])
            self.assertTrue(started.wait(2))
            self.page.on_account_changed()
        finally:
            release.set()
            self.assertTrue(self.page._prefetch.waitForDone(5000))
            APP.processEvents()
        self.assertLessEqual(self.api.detail.call_count, 3)
        self.assertEqual(self.page._cardInfo, {})

    def test_sign_in_error_allows_retry(self):
        self.api.sign_in.side_effect = RuntimeError("提交失败")
        self.page.signButton.click()
        self.wait_for_jobs()
        self.page.warn.assert_called_once()
        self.assertTrue(self.page.signButton.isEnabled())
        self.assertEqual(self.page.codeEdit.text(), "ABC123")

    def test_switching_activity_clears_code_and_previous_actions(self):
        self.page._ids = ["A2"]
        self.api.detail.return_value = ActivityDetail.from_row({**DETAIL, "HDDM": "A2"})
        self.page.load_detail(0)
        enabled = self.page.signButton.isEnabled()
        self.wait_for_jobs()
        self.assertFalse(enabled)
        self.assertEqual(self.page.codeEdit.text(), "")
        self.assertEqual(self.page._detail.base.id, "A2")


class ActivityConfirmationTest(unittest.TestCase):
    def run_prompt(self, action, outcome):
        from time import monotonic
        from PyQt5.QtCore import QThread
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QWidget
        from ai_assistant import ChatMessage, ProviderConfig, ToolCall
        from ai_assistant.providers import ChatResult
        from app.AIInterface import AIInterface, _AIRequestThread

        call = ToolCall("c1", "activity", {"action": action, "id": "A1"})
        thread = _AIRequestThread([ChatMessage("user", "活动")], ProviderConfig("openai", "https://example.org", "m"))
        thread.ai_client = Mock()
        thread.ai_client.complete.side_effect = [ChatResult("", "m", tool_calls=(call,)), ChatResult("完成", "m")]
        account = SimpleNamespace(username="student", password="", session_manager=Mock())
        accounts = SimpleNamespace(current=account)
        page = QWidget()
        self.addCleanup(page.close)
        page.requestThread = thread
        page.capabilityChecks = {"ss_activity": Mock()}
        api = Mock()
        api.detail.return_value = ActivityDetail.from_row({
            **DETAIL, "BMJSSJ": "2999-01-01 00:00", "BMKSSJ": "2000-01-01 00:00",
            "HASAPPLY": "1" if action == "cancel" else "0", "SFZBMSJN": "1",
        })
        prompts = []

        def decide(box):
            prompts.append((QThread.currentThread() == APP.thread(), box.contentLabel.text(), box.yesButton.text()))
            if outcome == "switch":
                accounts.current = None
            if outcome == "stop":
                thread.cancel()
            return outcome != "reject"

        with (patch("app.utils.accounts", accounts),
              patch("ai_assistant.ss_tool.SsActivity", return_value=api),
              patch("app.AIInterface.MessageBox.exec", new=decide)):
            AIInterface._configureActivityTool(page, thread)
            thread.start()
            try:
                deadline = monotonic() + 5
                while thread.isRunning() and monotonic() < deadline:
                    QTest.qWait(10)
            finally:
                if thread.isRunning():
                    thread.cancel()
                self.assertTrue(thread.wait(5000))
        self.assertEqual(len(prompts), 1)
        in_gui_thread, prompt, button = prompts[0]
        self.assertTrue(in_gui_thread)
        self.assertIn(account.username, prompt)
        self.assertIn(DETAIL["HDMC"], prompt)
        self.assertEqual(button, "报名" if action == "apply" else "取消报名")
        if outcome == "accept":
            getattr(api, action).assert_called_once_with("A1")
        else:
            api.apply.assert_not_called()
            api.cancel.assert_not_called()

    def test_client_confirms_each_action_on_the_gui_thread(self):
        for action in ("apply", "cancel"):
            for outcome in ("reject", "accept", "switch", "stop"):
                with self.subTest(action=action, outcome=outcome):
                    self.run_prompt(action, outcome)

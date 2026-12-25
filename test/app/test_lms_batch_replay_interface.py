import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QDialog
from qfluentwidgets import ScrollArea

from app.LMSInterface import LMSInterface
from app.threads.LMSBatchDownloadThread import LMSBatchDownloadThread


class BatchHost(LMSInterface):
    """保留入口与信号槽，无需创建播放器、加载课程或登录。"""

    def __init__(self):
        ScrollArea.__init__(self)
        self._onlyNotice = None
        self._download_jobs = []
        self._current_activities = [{"id": 1, "type": "lesson", "title": "第一节"}]
        self.activityPage = SimpleNamespace(activity_type_filter="lesson")
        self.selected_course_name = "测试课程"


class ReplayInterfaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = BatchHost()
        self.addCleanup(self.host.deleteLater)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.notice = self.enterContext(patch("app.LMSInterface.InfoBar"))

    def request(self, *, archive=False, encoder=True, instructor=False, accepted=True):
        with (
            patch("app.LMSInterface.LMSBatchDownloadDialog") as dialog,
            patch("app.LMSInterface.accounts"),
            patch("app.LMSInterface.ProgressInfoBar"),
            patch("app.LMSInterface.LMSBatchDownloadThread", wraps=LMSBatchDownloadThread) as factory,
            patch.object(LMSBatchDownloadThread, "start") as start,
        ):
            dialog.return_value = SimpleNamespace(
                exec=lambda: QDialog.Accepted if accepted else QDialog.Rejected,
                target_dir=self.directory.name, layout_mode="flat", archive=archive,
                download_uploads=True, download_submissions=True, download_marked=False,
                download_encoder=encoder, download_instructor=instructor,
            )
            self.host.onBatchDownloadRequested(self.host._current_activities)
            if not accepted:
                factory.assert_not_called()
                return
            start.assert_called_once_with()
            self.assertIs(factory.call_args.kwargs["download_encoder"], encoder)
            self.assertIs(factory.call_args.kwargs["download_instructor"], instructor)
            self.assertIs(factory.call_args.kwargs["archive"], archive)
            batch = self.host._download_jobs[-1][1]
            batch._ensure_login = Mock(return_value=True)
            batch._util = Mock()
            return batch

    def test_cancel_does_not_create_thread(self):
        self.request(accepted=False)

    def test_no_match_notice_survives_completion_and_keeps_archive_path(self):
        for archive in (False, True):
            with self.subTest(archive=archive):
                self.notice.reset_mock()
                batch = self.request(archive=archive, encoder=archive, instructor=not archive)
                batch._util.get_activity_detail.return_value = {
                    "replay_videos": [{"label": "INSTRUCTOR" if archive else "ENCODER"}],
                }
                batch.run()
                self.notice.info.assert_called_once()
                message = " ".join(self.notice.info.call_args.args)
                self.assertIn("没有找到符合所选类型的回放视频", message)
                if archive:
                    self.assertIn(str(batch._archive.path), message)
                self.notice.success.assert_not_called()
                self.notice.warning.assert_not_called()

    def test_collection_error_is_not_reported_as_no_match_or_success(self):
        for archive in (False, True):
            with self.subTest(archive=archive):
                self.notice.reset_mock()
                batch = self.request(archive=archive)
                batch._util.get_activity_detail.return_value = {"replay_error": 403, "replay_videos": []}
                batch.run()
                self.notice.warning.assert_called_once()
                if archive:
                    self.assertIn("归档部分完成", self.notice.warning.call_args.args[0])
                    self.assertEqual(self.notice.warning.call_args.args[1], str(batch._archive.path))
                self.notice.info.assert_not_called()
                self.notice.success.assert_not_called()

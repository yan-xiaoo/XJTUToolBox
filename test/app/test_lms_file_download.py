import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QSaveFile
from PyQt5.QtWidgets import QApplication
from requests import ConnectionError, HTTPError

from app.threads.LMSFileDownloadThread import LMSFileDownloadThread
from app.threads.lms_download_resume import PartialDownload, download_identity


class LMSFileDownloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "上课讲义.pdf"
        self.original = b"previous lecture notes"
        self.path.write_bytes(self.original)
        self.session = Mock()
        self.response = self.session.get.return_value
        self.response.status_code = 200
        self.response.headers = {}
        self.worker = LMSFileDownloadThread(self.session, "https://example.invalid/lecture", str(self.path), self.path.name)
        self.finished = Mock()
        self.canceled = Mock()
        self.worker.hasFinished.connect(self.finished)
        self.worker.canceled.connect(self.canceled)

    def assert_existing_file_preserved(self):
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), self.original)
        self.canceled.assert_called_once_with()
        self.finished.assert_not_called()
        self.response.close.assert_called_once_with()

    def test_http_error_before_writing_preserves_existing_destination(self):
        self.response.raise_for_status.side_effect = HTTPError("503 Service Unavailable")
        self.worker.run()
        self.assert_existing_file_preserved()

    def test_interrupted_stream_preserves_existing_destination(self):
        def chunks():
            yield b"partial replacement"
            raise ConnectionError("connection interrupted")

        self.response.iter_content.return_value = chunks()
        self.worker.run()
        self.assert_existing_file_preserved()

    def test_records_a_checkpoint_while_the_transfer_is_still_running(self):
        prefix = b"A" * 8192
        suffix = b"B" * 8192
        self.response.url = self.worker.url
        self.response.headers = {"Content-Length": str(len(prefix) + len(suffix)), "ETag": '"v1"'}
        partial = PartialDownload(self.path.resolve(), download_identity(self.worker.url))
        checkpoints = []

        def chunks():
            yield prefix
            checkpoints.append(partial.read())
            self.assertEqual(self.path.read_bytes(), self.original)
            yield suffix

        self.response.iter_content.return_value = chunks()
        with patch("app.threads.LMSFileDownloadThread._CHECKPOINT_INTERVAL", len(prefix)):
            self.worker.run()

        self.assertEqual(self.path.read_bytes(), prefix + suffix)
        self.assertEqual(len(checkpoints), 1)
        self.assertIsNotNone(checkpoints[0])
        self.assertEqual(checkpoints[0].offset, len(prefix))
        self.finished.assert_called_once_with()

    def test_progress_messages_are_throttled_across_fast_chunks(self):
        messages = []
        self.worker.messageChanged.connect(messages.append)
        self.response.iter_content.return_value = [b"chunk"] * 32
        with patch("app.threads.LMSFileDownloadThread.monotonic", return_value=1):
            self.worker.run()

        self.assertEqual(len(messages), 3)
        self.assertEqual(messages[-1], "下载完成")
        self.finished.assert_called_once_with()

    def test_cancel_at_end_of_stream_preserves_existing_destination(self):
        def chunks():
            yield b"replacement"
            self.worker.onStopSignal()

        self.response.iter_content.return_value = chunks()
        self.worker.run()
        self.assert_existing_file_preserved()

    def test_flush_error_preserves_existing_destination(self):
        self.response.iter_content.return_value = [b"replacement contents"]
        error = Mock()
        self.worker.error.connect(error)
        with patch.object(QSaveFile, "flush", return_value=False):
            self.worker.run()
        self.assert_existing_file_preserved()
        error.assert_called_once()

    def test_cancel_while_flushing_preserves_existing_destination(self):
        def cancel_during_flush():
            self.worker.onStopSignal()
            return True

        self.response.iter_content.return_value = [b"replacement contents"]
        with patch.object(QSaveFile, "flush", side_effect=cancel_during_flush):
            self.worker.run()
        self.assert_existing_file_preserved()

    def test_complete_stream_replaces_existing_destination(self):
        self.response.iter_content.return_value = [b"new ", b"lecture notes"]
        self.worker.run()
        self.assertEqual(self.path.read_bytes(), b"new lecture notes")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.finished.assert_called_once_with()
        self.canceled.assert_not_called()
        self.response.close.assert_called_once_with()

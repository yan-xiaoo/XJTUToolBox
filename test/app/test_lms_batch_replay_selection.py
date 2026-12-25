import os
import tempfile
import unittest
from unittest.mock import patch

TEST_DOMAIN = "qt-ui"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QApplication, QFileDialog, QWidget

from app.sub_interfaces.lms.batch_download_dialog import LMSBatchDownloadDialog


class LMSBatchReplaySelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.resize(900, 700)
        self.window.show()

    def tearDown(self):
        # 在本用例内销毁弹窗和淡入动画，避免回调留到下一次事件循环。
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(self.window, QEvent.DeferredDelete)

    def show_dialog(self, activity_type="lesson"):
        activities = [{"id": 1, "title": "活动", "type": activity_type}]
        dialog = LMSBatchDownloadDialog(activity_type, activities, "课程", 1, parent=self.window)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_lesson_defaults_to_both_streams_on_each_open(self):
        previous = self.show_dialog()
        previous.encoderCheck.click()
        previous.hide()
        dialog = self.show_dialog()
        self.assertTrue(dialog.optionLabel.isVisible())
        self.assertEqual(dialog.encoderCheck.text(), "电脑内录")
        self.assertEqual(dialog.instructorCheck.text(), "教室录像")
        for check in (dialog.encoderCheck, dialog.instructorCheck):
            self.assertTrue(check.isVisible())
            self.assertTrue(check.isChecked())
        for check in (dialog.uploadCheck, dialog.submissionCheck, dialog.markedCheck):
            self.assertFalse(check.isVisible())
        self.assertTrue(dialog.download_encoder)
        self.assertTrue(dialog.download_instructor)
        self.assertFalse(dialog.replayHintLabel.isVisible())
        self.assertTrue(dialog.yesButton.isEnabled())

    def test_empty_selection_blocks_download_until_either_stream_is_restored(self):
        dialog = self.show_dialog()
        dialog.target_dir = tempfile.gettempdir()
        dialog.encoderCheck.click()
        self.assertFalse(dialog.download_encoder)
        self.assertTrue(dialog.download_instructor)
        self.assertFalse(dialog.replayHintLabel.isVisible())
        self.assertTrue(dialog.yesButton.isEnabled())
        self.assertTrue(dialog.validate())

        dialog.instructorCheck.click()
        self.assertFalse(dialog.download_instructor)
        self.assertTrue(dialog.replayHintLabel.isVisible())
        self.assertEqual(dialog.replayHintLabel.text(), "请至少选择一种视频类型")
        self.assertFalse(dialog.yesButton.isEnabled())
        self.assertFalse(dialog.validate())
        dialog.archiveCheck.click()
        self.assertTrue(dialog.archive)
        self.assertFalse(dialog.yesButton.isEnabled())

        dialog.encoderCheck.click()
        self.assertTrue(dialog.download_encoder)
        self.assertFalse(dialog.download_instructor)
        self.assertFalse(dialog.replayHintLabel.isVisible())
        self.assertTrue(dialog.yesButton.isEnabled())
        self.assertTrue(dialog.validate())

    def test_directory_still_required_with_valid_selection(self):
        dialog = self.show_dialog()
        self.assertFalse(dialog.validate())
        self.assertTrue(dialog.dirEdit.isError())
        with patch.object(QFileDialog, "getExistingDirectory", return_value=tempfile.gettempdir()):
            dialog.dirButton.click()
        self.assertFalse(dialog.dirEdit.isError())
        self.assertTrue(dialog.validate())

    def test_replay_selection_does_not_affect_other_activity_types(self):
        for activity_type in ("homework", "material", "lecture_live"):
            with self.subTest(activity_type=activity_type):
                dialog = self.show_dialog(activity_type)
                homework = activity_type == "homework"
                self.assertEqual(dialog.optionLabel.isVisible(), homework)
                for check in (dialog.uploadCheck, dialog.submissionCheck, dialog.markedCheck):
                    self.assertEqual(check.isVisible(), homework)
                for check in (dialog.encoderCheck, dialog.instructorCheck):
                    self.assertFalse(check.isVisible())
                    check.setChecked(False)
                self.assertFalse(dialog.replayHintLabel.isVisible())
                self.assertTrue(dialog.yesButton.isEnabled())
                dialog.target_dir = tempfile.gettempdir()
                self.assertTrue(dialog.validate())
                dialog.hide()

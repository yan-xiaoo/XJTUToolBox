"""Exercise the replay filter from raw LMS responses to downloaded files and manifests."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QObject

from app.threads.LMSBatchDownloadThread import LMSBatchDownloadThread


def video(label, **urls):
    return {
        "id": 1, "label": label, "mute": False, "is_best_audio": True,
        "play_type": "video/mp4", "file_key": "example", "size": 4, **urls,
    }


class ReplayBatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def batch(self, *captures, archive=True, **options):
        activities, responses = [], []
        for i, capture in enumerate(captures, start=1):
            activity = {"id": i, "title": f"课{i}", "type": "lesson"}
            activities.append(activity)
            responses.extend([
                {**activity, "course_id": 1, "published": True, "replay_code": str(i)},
                {"url": "https://example.invalid/player?token=mock"},
                {"data": "mock"},
                capture,
            ])
        account = Mock()
        self.session = account.session_manager.get_session.return_value
        response = self.session.get.return_value
        response.json.side_effect = responses
        response.headers = {}
        response.iter_content.return_value = [b"data"]
        batch = LMSBatchDownloadThread(activities, "lesson", account, str(self.root), "hierarchical",
                                       archive=archive, **options)
        self.completed, self.saved = [], []
        batch.allCompleted.connect(lambda ok, fail: self.completed.append(
            (ok, fail, batch.replay_no_match, batch.replay_collection_failed)))
        batch.archiveSaved.connect(lambda path, status: self.saved.append(
            (status, batch.replay_no_match, batch.replay_collection_failed)))
        return batch

    def downloads(self):
        return [call.args[0] for call in self.session.get.call_args_list if call.kwargs.get("stream")]

    @staticmethod
    def manifest(batch):
        return json.loads(batch._archive.path.read_text(encoding="utf-8"))

    def test_default_keeps_unknown_streams_and_single_selection_filters_before_download(self):
        encoder, instructor, unknown = [f"https://example.invalid/{i}" for i in range(3)]
        capture = {"lesson_videos": [
            video(" ENCODER ", download_url=encoder, play_url="https://example.invalid/unused"),
            video("INSTRUCTOR", download_url=instructor, play_url=""),
            video("OTHER", download_url=unknown, play_url=""),
        ]}
        for options, urls, labels in [
            ({}, [encoder, instructor, unknown], ["电脑内录", "教室录像", "OTHER"]),
            ({"download_instructor": False}, [encoder], ["电脑内录"]),
            ({"download_encoder": False}, [instructor], ["教室录像"]),
        ]:
            with self.subTest(options=options):
                batch = self.batch(capture, **options)
                batch.run()
                self.assertCountEqual(self.downloads(), urls)
                self.assertEqual(self.completed, [(len(urls), 0, False, False)])
                manifest = self.manifest(batch)
                self.assertEqual(manifest["status"], "complete")
                self.assertEqual([Path(f["path"]).name for f in manifest["files"]],
                                 [f"{label}_4 B.mp4" for label in labels])

    def test_missing_url_keys_on_unselected_stream_and_play_url_fallback(self):
        url = "https://example.invalid/fallback"
        batch = self.batch(
            {"lesson_videos": [video("INSTRUCTOR")]},
            {"lesson_videos": [video("INSTRUCTOR"), video("ENCODER", play_url=url)]},
            download_instructor=False,
        )
        batch.run()
        self.assertEqual(self.downloads(), [url])
        self.assertEqual(self.saved, [("complete", False, False)])
        manifest = self.manifest(batch)
        self.assertEqual(manifest["collection_failures"], [])
        row, = manifest["files"]
        self.assertEqual(row["label"], "课2_电脑内录")
        self.assertEqual(row["sha256"], hashlib.sha256(b"data").hexdigest())
        self.assertEqual((batch._archive.root / row["path"]).read_bytes(), b"data")

    def test_missing_streams_are_not_failures(self):
        for archive in (True, False):
            with self.subTest(archive=archive):
                batch = self.batch({"lesson_videos": [video("INSTRUCTOR")]}, {"lesson_videos": []},
                                   archive=archive, download_instructor=False)
                batch.run()
                self.assertEqual(self.completed, [(0, 0, True, False)])
                self.assertEqual(self.downloads(), [])
                if archive:
                    self.assertEqual(self.saved, [("complete", True, False)])
                    manifest = self.manifest(batch)
                    self.assertEqual(manifest["status"], "complete")
                    self.assertEqual(manifest["files"], [])
                    self.assertEqual(manifest["collection_failures"], [])
                else:
                    self.assertEqual(self.saved, [])
                    self.assertIsNone(batch._archive)

    def test_rms_error_and_selected_stream_missing_url_are_not_silent_skips(self):
        for capture, reason in [
            ({"error": {"code": 123, "message": "private"}}, "replay_unavailable"),
            ({"data": {"error": {"code": "-1"}}}, "replay_unavailable"),
            ({"lesson_videos": [video("ENCODER")]}, "missing_download_url"),
        ]:
            for archive in (True, False):
                with self.subTest(reason=reason, archive=archive):
                    batch = self.batch(capture, archive=archive, download_instructor=False)
                    batch.run()
                    self.assertEqual(self.completed, [(0, 0, False, True)])
                    self.assertEqual(self.downloads(), [])
                    if archive:
                        self.assertEqual(self.saved, [("partial", False, True)])
                        manifest = self.manifest(batch)
                        self.assertEqual(manifest["status"], "partial")
                        self.assertEqual(manifest["collection_failures"], [
                            {"id": 1, "source": "replay", "reason": reason}])
                        self.assertNotIn("private", json.dumps(manifest))

    def test_detail_request_failure_is_not_reported_as_no_match_without_archive(self):
        batch = self.batch({"lesson_videos": []}, archive=False)
        self.session.get.side_effect = OSError("unavailable")
        with self.assertLogs("default", level="ERROR"):
            batch.run()
        self.assertEqual(self.completed, [(0, 0, False, True)])

    def test_error_does_not_prevent_downloading_other_lessons(self):
        url = "https://example.invalid/ok"
        batch = self.batch({"error": {"code": 42}}, {"lesson_videos": [video("ENCODER", download_url=url)]})
        batch.run()
        self.assertEqual(self.downloads(), [url])
        self.assertEqual(self.completed, [(1, 0, False, True)])
        self.assertEqual(self.saved, [("partial", False, True)])

    def test_empty_selection_does_not_login_or_create_archive(self):
        batch = self.batch({"lesson_videos": []}, download_encoder=False, download_instructor=False)
        finished = Mock()
        batch.hasFinished.connect(finished)
        batch.run()
        batch._account.session_manager.get_session.assert_not_called()
        self.session.get.assert_not_called()
        self.assertEqual(self.completed, [(0, 0, False, False)])
        finished.assert_called_once_with()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_positional_parent_and_non_lesson_behavior_are_unchanged(self):
        parent = QObject()
        batch = LMSBatchDownloadThread([{"id": 1, "type": "material"}], "material", Mock(), str(self.root),
                                       "flat", True, True, False, parent,
                                       download_encoder=False, download_instructor=False)
        self.assertIs(batch.parent(), parent)
        session = batch._account.session_manager.get_session.return_value
        session.get.return_value.json.return_value = {
            "id": 1, "course_id": 1, "type": "material", "title": "资料", "published": True,
        }
        batch.run()
        session.get.assert_called_once()
        self.assertFalse(batch.replay_no_match)
        self.assertFalse(batch.replay_collection_failed)


if __name__ == "__main__":
    unittest.main()

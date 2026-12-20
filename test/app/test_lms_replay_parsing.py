"""回放原始响应到活动详情的离线回归测试。"""
import unittest
from unittest.mock import Mock

from lms import LMSUtil


TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True


class ReplayParsingTest(unittest.TestCase):
    activity = {
        "id": 1, "course_id": 2, "type": "lesson", "title": "第一课",
        "published": True, "replay_code": "capture",
    }
    video = {
        "id": 11, "label": "ENCODER", "mute": False, "is_best_audio": True,
        "play_type": "video/mp4", "file_key": "sample", "size": 128,
        "download_url": "https://example.invalid/download", "play_url": "https://example.invalid/play",
    }

    def client(self, *responses):
        session = Mock()
        session.get.return_value.json.side_effect = [
            self.activity, {"url": "https://example.invalid/player?token=test"}, {"data": "test"},
            *responses,
        ]
        return LMSUtil(session)

    def test_missing_url_keys_preserve_video_and_other_stream(self):
        for missing in (("download_url",), ("play_url",), ("download_url", "play_url")):
            with self.subTest(missing=missing):
                other = dict(self.video, id=12, label="INSTRUCTOR")
                for key in missing:
                    del other[key]
                util = self.client({"lesson_videos": [self.video, other]})
                detail = util.get_activity_detail(1)
                self.assertNotIn("replay_error", detail)
                self.assertEqual(detail["replay_video_count"], 2)
                self.assertEqual(detail["replay_videos"][0], self.video)
                self.assertEqual(detail["replay_videos"][1], {**other, **dict.fromkeys(missing)})
                self.assertEqual(detail["replay_download_urls"], [
                    video["download_url"] for video in (self.video, other) if "download_url" in video
                ])

    def test_business_error_is_not_cached_or_exposed_as_server_text(self):
        error = {"code": "403", "message": "https://example.invalid/?secret", "details": {"key": "secret"}}
        for response in ({"error": error}, {"data": {"error": error}},
                         {"error": {"code": 0}, "data": {"error": error}}):
            with self.subTest(response=response):
                util = self.client(response, self.activity, {"data": {"lesson_videos": [self.video]}})
                failed = util.get_activity_detail(1)
                self.assertEqual(failed["replay_error"], 403)
                self.assertEqual(failed["replay_videos"], [])
                self.assertNotIn("secret", str(failed))
                recovered = util.get_activity_detail(1)
                self.assertNotIn("replay_error", recovered)
                self.assertEqual(recovered["replay_videos"], [self.video])

    def test_normal_empty_list_is_cached_without_error(self):
        util = self.client({"error": {"code": 0}, "lesson_videos": []}, self.activity)
        for _ in range(2):
            detail = util.get_activity_detail(1)
            self.assertNotIn("replay_error", detail)
            self.assertEqual(detail["replay_video_count"], 0)
            self.assertEqual(detail["replay_videos"], [])

    def test_malformed_response_is_not_a_normal_empty_list(self):
        for value in ({}, [None]):
            with self.subTest(value=value):
                util = self.client({"data": {"lesson_videos": value}})
                with self.assertRaisesRegex(ValueError, "lesson_videos"):
                    util.get_activity_detail(1)

    def test_invalid_video_does_not_leak_urls_in_exception(self):
        invalid = dict(self.video)
        del invalid["size"]
        util = self.client({"lesson_videos": [invalid]})
        with self.assertRaisesRegex(ValueError, "size") as caught:
            util.get_activity_detail(1)
        self.assertNotIn("example.invalid", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

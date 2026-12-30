"""Regression tests for prose matching and the write boundary on merged events."""
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import issue_links as links

REPO = "example/toolbox"
ROOT = Path(__file__).resolve().parents[2]


def event(*, merged=True, base="main", action="closed"):
    return {
        "repository": {"full_name": REPO, "default_branch": "main"},
        "action": action,
        "pull_request": {
            "number": 42, "merged": merged, "body": "修复内容，Closes #7",
            "base": {"ref": base, "repo": {"full_name": REPO}},
        },
    }


class TestIssueLinks(unittest.TestCase):
    def test_inline_chinese_punctuation_and_multiple_references(self):
        text = "<p>本次改动Closes #12，后续还 FIXES: #34；同时 <b>Resolves</b>：#56。Closes #12</p>"
        self.assertEqual(links.closing_numbers(text, REPO), [12, 34, 56])

    def test_lists_and_local_names(self):
        html = "<ul><li>补丁（fixed EXAMPLE/Toolbox#3）</li><li>另见 close https://github.com/example/toolbox/issues/5</li></ul>"
        self.assertEqual(links.closing_numbers(html, REPO), [3, 5])

    def test_rendered_autolink_must_match_its_destination(self):
        url = "https://github.com/example/toolbox/issues/8"
        html = f'<p>修复，Closes <a href="{url}">{url}</a></p>'
        self.assertEqual(links.closing_numbers(html, REPO), [8])
        self.assertEqual(links.closing_numbers(html.replace(url, url + "9", 1), REPO), [])
        self.assertEqual(links.closing_numbers(f"<blockquote>{html}</blockquote>", REPO), [])

    def test_rendered_autolink_with_chinese_sentence_ending(self):
        url = "https://github.com/example/toolbox/issues/8"
        html = f'<p>修复，Closes <a href="{url}%E3%80%82">{url}。</a></p>'
        self.assertEqual(links.closing_numbers(html, REPO), [8])
        self.assertEqual(links.closing_numbers(html.replace("%E3%80%82", "/more"), REPO), [])
        self.assertEqual(links.closing_numbers(html.replace(url, url + "9", 1), REPO), [])

    def test_github_keyword_forms(self):
        for word in ("close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved"):
            with self.subTest(word=word):
                self.assertEqual(links.closing_numbers(f"Inline {word} #9.", REPO), [9])

    def test_ignore_examples_negations_and_unrelated_references(self):
        html = """<pre><code>Closes #1</code></pre>
        <p>示例 <code>Closes #2</code> <a href="#">Fixes #3</a> <!-- fixes #4 --></p>
        <blockquote><p>fixes #5</p></blockquote><del>closes #6</del>
        <p>does not fix #7， 不要关闭也不要Closes #8，refs #9，prefixes #10</p>
        <p>Fixes outside/other#11, closes https://github.com/outside/other/issues/12</p>
        <p>closes #34abc，fix #0，closes #1234567890</p>"""
        self.assertEqual(links.closing_numbers(html, REPO), [])

    @patch.object(links, "api")
    def test_only_default_branch_merge_can_write(self, api):
        for payload in (event(merged=False), event(base="dev"), event(action="edited")):
            links.process(payload, "pull_request_target", REPO)
        links.process(event(), "pull_request_target", "different/project")
        api.assert_not_called()

    @patch.object(links, "native_links", return_value={7})
    @patch.object(links, "api")
    def test_preview_never_writes(self, api, native):
        api.side_effect = ["正文 closes #7 也 Fixes #8"] + [
            {"state": "open", "url": f"https://api.github.com/repos/{REPO}/issues/{n}"} for n in (7, 8)
        ]
        with patch("builtins.print"):
            report = links.process(event(merged=False, action="edited"), "pull_request", REPO)
        self.assertIn("已关联", report[0])
        self.assertIn("补关", report[1])
        self.assertFalse(any(c.kwargs.get("method") == "PATCH" for c in api.call_args_list))

    @patch.object(links, "api")
    def test_close_only_remaining_open_local_issue(self, api):
        path = f"repos/{REPO}/issues/7"
        api.side_effect = [
            "这里 closes #7，fixes #7；closed #8，resolved #9，fixes #10，fixes #11",
            {"state": "open", "url": "https://api.github.com/" + path},
            {"state": "closed"}, {"state": "closed", "url": f"https://api.github.com/repos/{REPO}/issues/8"},
            {"state": "open", "pull_request": {}},
            None, {"state": "open", "url": "https://api.github.com/repos/other/r/issues/11"},
        ]
        with patch("builtins.print"):
            links.process(event(), "pull_request_target", REPO)
        writes = [c for c in api.call_args_list if c.kwargs.get("method") == "PATCH"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].args, (path, {"state": "closed", "state_reason": "completed"}))

    @patch.object(links, "api", return_value=" ".join(f"closes #{n}" for n in range(1, 12)))
    def test_large_batch_is_rejected_before_writes(self, api):
        with self.assertRaises(ValueError):
            links.process(event(), "pull_request_target", REPO)
        self.assertEqual(api.call_count, 1)

    def test_privileged_job_uses_only_trusted_base_script(self):
        workflow = (ROOT / ".github/workflows/issue-links.yml").read_text(encoding="utf8")
        preview, close = workflow.split("  close:\n", 1)
        self.assertNotIn("issues: write", preview)
        self.assertIn("edited", preview)
        self.assertIn("github.event.pull_request.merged == true", close)
        self.assertIn("ref: ${{ github.sha }}", close)
        self.assertIn("sparse-checkout: scripts/issue_links.py", close)
        self.assertIn("persist-credentials: false", close)
        self.assertNotIn("pull_request.head", workflow)
        self.assertNotIn("pull_request.body", workflow)


if __name__ == "__main__":
    unittest.main()

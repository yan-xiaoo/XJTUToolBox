"""Preview closing keywords and finish explicit local links after a default-branch merge."""
from __future__ import annotations

import json
import os
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote


ISSUE_LINK = re.compile(
    r"(https://github\.com/[\w.-]+/[\w.-]+/issues/[1-9][0-9]{0,8})[。，；！？、：）】》]*",
    re.I | re.ASCII,
)


class Prose(HTMLParser):
    """Keep prose, including inline formatting, but never examples or quoted material."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignore = []
        self.link = None
        self.skip = {"pre", "code", "blockquote", "a", "del", "s", "script", "style", "details"}

    def handle_starttag(self, tag, attrs):
        if tag == "a" and not self.ignore:
            self.link = (dict(attrs).get("href"), [])
            self.ignore.append(tag)
            return
        if tag in self.skip:
            self.ignore.append(tag)
            self.parts.append("\0")
        elif tag in {"p", "li", "br", "div", "hr", "td"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.ignore and tag == self.ignore[-1]:
            self.ignore.pop()
            if tag == "a" and self.link:
                href, label = self.link
                self.link = None
                # Bare URLs may include percent-encoded Chinese punctuation in the href.
                visible = "".join(label)
                link = ISSUE_LINK.fullmatch(visible)
                if link and href and href.startswith(link[1]) and unquote(href) == visible:
                    self.parts.append(link[1])
            self.parts.append("\0")

    def handle_data(self, data):
        if not self.ignore:
            self.parts.append(data)
        elif self.link and self.ignore == ["a"]:
            self.link[1].append(data)


KEYWORD = re.compile(
    r"(?<![a-z0-9_])(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)[ \t]*[:：]?[ \t]*"
    r"(?:(?:(?P<repo>[\w.-]+/[\w.-]+)?#)|(?:https://github\.com/(?P<url>[\w.-]+/[\w.-]+)/issues/))"
    r"(?P<num>[1-9][0-9]{0,8})(?![a-z0-9_/])",
    re.ASCII | re.IGNORECASE,
)
NEGATED = re.compile(r"(?:\bnot|\bnever|\bdon't|\bdoesn't|不要|无需|不应|不会|不)[ \t]*$", re.IGNORECASE)


def closing_numbers(html: str, repo: str) -> list[int]:
    parser = Prose()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    numbers = {}
    for match in KEYWORD.finditer(text):
        owner = match["repo"] or match["url"] or repo
        if owner.casefold() != repo.casefold() or NEGATED.search(text[max(0, match.start() - 24):match.start()]):
            continue
        numbers[int(match["num"])] = None
    return list(numbers)


def api(endpoint, payload=None, *, method="GET", raw=False):
    args = ["gh", "api", endpoint, "--method", method]
    if payload is not None:
        args.extend(["--input", "-"])
    result = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                            text=True, capture_output=True, timeout=30)
    if result.returncode:
        if method == "GET" and "HTTP 404" in result.stderr:
            return None
        raise RuntimeError(f"GitHub API failed for {method} {endpoint}")
    return result.stdout if raw else json.loads(result.stdout)


def native_links(repo, number):
    owner, name = repo.split("/")
    data = api("graphql", {
        "query": """query($owner:String!, $name:String!, $number:Int!) {
            repository(owner:$owner, name:$name) { pullRequest(number:$number) {
                closingIssuesReferences(first:100) { nodes { number repository { nameWithOwner } } }
            }} }""",
        "variables": {"owner": owner, "name": name, "number": number},
    }, method="POST")
    nodes = data["data"]["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]
    return {node["number"] for node in nodes if node["repository"]["nameWithOwner"].lower() == repo.lower()}


def process(event, event_name, repo):
    pr = event["pull_request"]
    closing = event_name == "pull_request_target"
    if (event["repository"]["full_name"] != repo or pr["base"]["repo"]["full_name"] != repo
            or pr["base"]["ref"] != event["repository"]["default_branch"] or pr["base"]["ref"] != "main"):
        return ["非本仓库默认分支，跳过。"]
    if closing:
        if event["action"] != "closed" or pr.get("merged") is not True:
            return ["未合并，跳过。"]
    elif event_name != "pull_request":
        return ["跳过无关事件。"]

    # Render the event snapshot, not a body that may be edited after merge.
    body = pr.get("body") or ""
    if not body.strip():
        return ["PR 正文为空。"]
    html = api("markdown", {"text": body, "mode": "markdown"}, method="POST", raw=True)
    numbers = closing_numbers(html, repo)
    if len(numbers) > 10:
        raise ValueError("一次最多处理 10 个明确引用，请拆分 PR。")
    if not numbers:
        return ["未发现明确引用的本仓库 Issue。"]
    native = set() if closing else native_links(repo, pr["number"])
    reports = []
    for n in numbers:
        path = f"repos/{repo}/issues/{n}"
        issue = api(path)
        if not issue or "pull_request" in issue:
            message = "编号不存在、不可见或指向 PR，跳过"
            print(f"::warning::#{n} {message}")
        elif issue["url"] != f"https://api.github.com/{path}":
            message = "Issue 已转移，跳过"
        elif issue["state"] != "open":
            message = "已关闭，无需操作"
        elif not closing:
            message = "GitHub 已关联" if n in native else "GitHub 尚未关联，合入 main 后将检查并补关"
            if n not in native:
                print(f"::notice::#{n} {message}")
        else:
            api(path, {"state": "closed", "state_reason": "completed"}, method="PATCH")
            message = "已在合并后关闭"
        reports.append(f"#{n} {message}")
    return reports


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    results = process(event, os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REPOSITORY"])
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print("## 关联 Issue", file=summary)
        for line in results:
            print(line)
            print(f"- {line}", file=summary)

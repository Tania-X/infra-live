#!/usr/bin/env python3
"""把一份新的规则文件变成一个 PR。

只做四件事：建分支 → 写文件 → 提交 → 开 PR。
不 merge、不碰云、不改别的文件。

token 只从环境变量读，不落盘、不进日志。
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request

API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, method: str, path: str, code: int, detail: str) -> None:
        super().__init__(f"{method} {path} 失败（{code}）：{detail[:300]}")
        self.code = code


def _request(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        f"{API}{path}",
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        raise GitHubError(method, path, exc.code, exc.read().decode(errors="replace")) from None


def open_pull_request(
    *,
    repo: str,
    base: str,
    path: str,
    content: str,
    branch: str,
    title: str,
    body: str,
    token: str,
) -> str:
    """从 base 拉一个分支，只改 path 这一个文件，然后开 PR。返回 PR 链接。"""
    base_sha = _request("GET", f"/repos/{repo}/git/ref/heads/{base}", token)["object"]["sha"]

    try:
        _request(
            "POST",
            f"/repos/{repo}/git/refs",
            token,
            {"ref": f"refs/heads/{branch}", "sha": base_sha},
        )
    except GitHubError as exc:
        if exc.code != 422:          # 422 = 分支已存在，那就直接在它上面加一次提交
            raise

    payload = {
        "message": title,
        "content": base64.b64encode(content.encode()).decode(),
        "branch": branch,
    }
    try:
        existing = _request("GET", f"/repos/{repo}/contents/{path}?ref={branch}", token)
        payload["sha"] = existing["sha"]
    except GitHubError as exc:
        if exc.code != 404:
            raise

    _request("PUT", f"/repos/{repo}/contents/{path}", token, payload)

    pr = _request(
        "POST",
        f"/repos/{repo}/pulls",
        token,
        {"title": title, "head": branch, "base": base, "body": body},
    )
    return pr["html_url"]


def get_pull_state(repo: str, number: int, token: str) -> dict:
    """查一个 PR 的当前状态：open / merged / closed。"""
    pr = _request("GET", f"/repos/{repo}/pulls/{number}", token)
    merged = bool(pr.get("merged"))
    return {
        "state": "merged" if merged else pr.get("state", "open"),
        "merged": merged,
        "merge_commit_sha": pr.get("merge_commit_sha"),
        "merged_by": (pr.get("merged_by") or {}).get("login"),
        "merged_at": pr.get("merged_at"),
    }


RECEIPT_MARKER = "infra-live:receipt"
TICKET_PATTERN = re.compile(r"Ticket:\s*(p-\d{8}-\d{3})")
_BOT_LOGINS = {"github-actions[bot]"}


def find_pull_for_commit(repo: str, sha: str, token: str) -> dict | None:
    """从 commit 反查它属于哪个 PR（push 事件里拿不到 PR 号）。"""
    pulls = _request("GET", f"/repos/{repo}/commits/{sha}/pulls", token)
    return pulls[0] if pulls else None


def post_comment(repo: str, number: int, body: str, token: str) -> dict:
    return _request("POST", f"/repos/{repo}/issues/{number}/comments", token, {"body": body})


def get_pull(repo: str, number: int, token: str) -> dict:
    return _request("GET", f"/repos/{repo}/pulls/{number}", token)


def list_comments(repo: str, number: int, token: str) -> list[dict]:
    return _request("GET", f"/repos/{repo}/issues/{number}/comments?per_page=100", token)


def list_closed_pulls(repo: str, token: str, limit: int = 30) -> list[dict]:
    return _request(
        "GET",
        f"/repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={limit}",
        token,
    )


def ticket_from_body(body: str | None) -> str | None:
    match = TICKET_PATTERN.search(body or "")
    return match.group(1) if match else None


def parse_receipt(comments: list[dict]) -> dict | None:
    """从评论里找回执。只认机器人发的，人写的标记一律不认。"""
    for comment in reversed(comments):
        login = (comment.get("user") or {}).get("login", "")
        if login not in _BOT_LOGINS:
            continue
        match = re.search(
            r"<!--\s*" + RECEIPT_MARKER + r"\s+(\{.*?\})\s*-->",
            comment.get("body") or "",
            re.S,
        )
        if not match:
            continue
        try:
            return json.loads(match.group(1))
        except ValueError:
            continue
    return None

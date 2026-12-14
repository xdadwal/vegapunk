"""The only code that talks to GitHub, and it only reads.

Every request is a GET to api.github.com: the host is fixed here, never taken from a
setting or a request, and owner and repository names are checked against GitHub's own rules
before they are put in a path. A test pins the public methods, as for Docker. Errors are
short sentences safe to show people, and never contain the token.
"""

import base64
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

API = "https://api.github.com"
TIMEOUT_SECONDS = 10
OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NAME = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$")


MAX_PATH = 400
MAX_FILE_BYTES = 400_000  # larger files are not read
MAX_QUERY = 100
MAX_LISTED = 300  # repositories offered to pick from
FINE_GRAINED = "github_pat_"
MAX_PULL_NUMBER = 1_000_000_000
PULL_STATES = ("open", "closed", "all")
PROBES_AT_ONCE = 8


class GitHubError(Exception):
    """GitHub could not be read. The message is safe to show."""


def check_names(owner: str, name: str) -> None:
    if not (isinstance(owner, str) and OWNER.match(owner)):
        raise GitHubError("That isn't a GitHub owner name.")
    if not (isinstance(name, str) and NAME.match(name)):
        raise GitHubError("That isn't a GitHub repository name.")


def repo_path(path: str) -> str:
    """A path inside a repository, ready for a URL: each part quoted, and none of them
    empty, `.` or `..`. `""` is the top. Raises GitHubError."""
    if not isinstance(path, str) or len(path) > MAX_PATH or not path.isprintable():
        raise GitHubError("That isn't a path in a repository.")
    parts = [p for p in path.strip().strip("/").split("/") if p != ""]
    if any(p in (".", "..") or "\\" in p for p in parts):
        raise GitHubError("That isn't a path in a repository.")
    return "/".join(quote(p, safe="") for p in parts)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def check_number(number: Any) -> int:
    """A pull request's number, 1 to MAX_PULL_NUMBER. Raises GitHubError."""
    if isinstance(number, bool) or not isinstance(number, int):
        raise GitHubError("That isn't a pull request number.")
    if not 1 <= number <= MAX_PULL_NUMBER:
        raise GitHubError("That isn't a pull request number.")
    return number


def _pull_row(item: dict) -> dict:
    """One pull request as the list and the single read both give it."""
    labels = [
        label["name"]
        for label in item.get("labels") or []
        if isinstance(label, dict) and isinstance(label.get("name"), str)
    ]
    merged_at = _text(item.get("merged_at"))
    merged = item.get("merged")
    return {
        "number": item["number"],
        "title": _text(item.get("title")) or "",
        "state": _text(item.get("state")) or "",
        "merged": merged if isinstance(merged, bool) else merged_at is not None,
        "author": _text((item.get("user") or {}).get("login")) or "",
        "created_at": _text(item.get("created_at")),
        "updated_at": _text(item.get("updated_at")),
        "merged_at": merged_at,
        "labels": labels[:10],
        "head": _text((item.get("head") or {}).get("ref")) or "",
        "base": _text((item.get("base") or {}).get("ref")) or "",
        "body": _text(item.get("body")) or "",
    }


def _is_pull(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("number"), int)
        and not isinstance(item.get("number"), bool)
    )


class GitHub:
    def __init__(
        self, token: str | None = None, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "vegapunk",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._authenticated = bool(token)
        # A fine-grained token is granted particular repositories; a classic one is not.
        self._fine_grained = bool(token) and token.startswith(FINE_GRAINED)
        # Redirects are not followed: a renamed repository is reported, not chased.
        self._client = httpx.Client(
            base_url=API,
            headers=headers,
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError:
            raise GitHubError("Couldn't reach GitHub.") from None
        status = response.status_code
        if status == 200:
            try:
                return response.json()
            except ValueError:
                raise GitHubError("GitHub's answer could not be read.") from None
        if status == 401:
            raise GitHubError("GitHub rejected the token.")
        if status in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError(self._limit_message(response.headers.get("x-ratelimit-reset")))
        if status in (403, 404):
            hint = "" if self._authenticated else " A private repository needs a GitHub token."
            raise GitHubError(f"GitHub has no such repository, or it can't be read.{hint}")
        if status in (301, 302, 307, 308):
            raise GitHubError("That repository has moved. Add it under its new name.")
        raise GitHubError(f"GitHub answered with an error ({status}).")

    def _limit_message(self, reset: str | None) -> str:
        when = ""
        if reset and reset.isdigit():
            at = datetime.fromtimestamp(int(reset), UTC)
            when = f" until {at.strftime('%I:%M %p').lstrip('0')} UTC"
        more = "" if self._authenticated else " A GitHub token raises the limit."
        return f"GitHub's request limit is used up{when}.{more}"

    def repo(self, owner: str, name: str) -> dict:
        """What a repository is: its exact name, description, default branch, whether it is
        private."""
        check_names(owner, name)
        data = self._get(f"/repos/{owner}/{name}")
        if not isinstance(data, dict):
            raise GitHubError("GitHub's answer could not be read.")
        return {
            "owner": str((data.get("owner") or {}).get("login") or owner),
            "name": str(data.get("name") or name),
            "description": data.get("description")
            if isinstance(data.get("description"), str)
            else None,
            "default_branch": str(data.get("default_branch") or "") or None,
            "private": bool(data.get("private")),
        }

    def latest_release(self, owner: str, name: str) -> dict | None:
        """The newest published release, or None when the repository has none."""
        check_names(owner, name)
        try:
            data = self._get(f"/repos/{owner}/{name}/releases/latest")
        except GitHubError as exc:
            # A repository with no release answers 404, like one that does not exist; the
            # caller has already read the repository itself, so this means "no release".
            if "no such repository" in str(exc):
                return None
            raise
        if not isinstance(data, dict) or not isinstance(data.get("tag_name"), str):
            return None
        return {
            "tag": data["tag_name"],
            "name": data.get("name") if isinstance(data.get("name"), str) else None,
            "published_at": data.get("published_at")
            if isinstance(data.get("published_at"), str)
            else None,
            "url": data.get("html_url") if isinstance(data.get("html_url"), str) else None,
        }

    def my_repos(self, limit: int = MAX_LISTED) -> list[dict]:
        """The repositories the token was given, by name. Needs a token: there is no "my
        repositories" for an anonymous caller.

        GitHub's list is of everything the token's owner can see, which for a fine-grained
        token includes every public repository of theirs, selected for the token or not,
        and GitHub has no call that lists a token's own selection. So each public one is
        asked a question only a granted repository answers (`_granted`); a private one is
        only ever listed when it was granted."""
        if not self._authenticated:
            raise GitHubError("Listing your repositories needs a GitHub token.")
        out: list[dict] = []
        for page in range(1, limit // 100 + 2):
            data = self._get("/user/repos", {"per_page": 100, "page": page, "sort": "full_name"})
            rows = data if isinstance(data, list) else []
            for item in rows:
                owner = (item.get("owner") or {}).get("login") if isinstance(item, dict) else None
                name = item.get("name") if isinstance(item, dict) else None
                if (
                    isinstance(owner, str)
                    and isinstance(name, str)
                    and OWNER.match(owner)
                    and NAME.match(name)
                ):
                    out.append({"owner": owner, "name": name, "private": bool(item.get("private"))})
            if len(rows) < 100 or len(out) >= limit:
                break
        out = out[:limit]
        if not self._fine_grained:
            return out
        public = [r for r in out if not r["private"]]
        with ThreadPoolExecutor(max_workers=PROBES_AT_ONCE) as pool:
            granted = dict(
                zip(
                    ((r["owner"], r["name"]) for r in public),
                    pool.map(lambda r: self._granted(r["owner"], r["name"]), public),
                    strict=True,
                )
            )
        return [r for r in out if r["private"] or granted[(r["owner"], r["name"])]]

    def _granted(self, owner: str, name: str) -> bool:
        """Whether a fine-grained token was given this repository. Its collaborators can be
        listed (one is asked for, and not kept) only through a token that was; a public
        repository the token was not given answers 403. A repository its owner cannot push
        to answers 403 too, so one of those is left out even when it was selected."""
        try:
            response = self._client.get(
                f"/repos/{owner}/{name}/collaborators", params={"per_page": 1}
            )
        except httpx.HTTPError:
            raise GitHubError("Couldn't reach GitHub.") from None
        if response.status_code == 200:
            return True
        if response.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError(self._limit_message(response.headers.get("x-ratelimit-reset")))
        if response.status_code == 401:
            raise GitHubError("GitHub rejected the token.")
        return False

    def releases(self, owner: str, name: str, limit: int = 5) -> list[dict]:
        """The newest releases, newest first, with their notes."""
        check_names(owner, name)
        data = self._get(f"/repos/{owner}/{name}/releases", {"per_page": max(1, min(limit, 20))})
        out = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict) and isinstance(item.get("tag_name"), str):
                out.append(
                    {
                        "tag": item["tag_name"],
                        "name": _text(item.get("name")),
                        "published_at": _text(item.get("published_at")),
                        "prerelease": bool(item.get("prerelease")),
                        "notes": _text(item.get("body")) or "",
                    }
                )
        return out

    def issues(self, owner: str, name: str, limit: int = 15) -> list[dict]:
        """Open issues, most recently updated first. Pull requests are left out."""
        check_names(owner, name)
        data = self._get(
            f"/repos/{owner}/{name}/issues",
            # GitHub lists pull requests among issues. A full page is asked for, so that a
            # repository with many open pull requests still yields its issues.
            {"state": "open", "sort": "updated", "per_page": 100},
        )
        out = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict) or "pull_request" in item:
                continue
            labels = [
                label["name"]
                for label in item.get("labels") or []
                if isinstance(label, dict) and isinstance(label.get("name"), str)
            ]
            out.append(
                {
                    "number": item.get("number") if isinstance(item.get("number"), int) else None,
                    "title": _text(item.get("title")) or "",
                    "labels": labels[:10],
                    "updated_at": _text(item.get("updated_at")),
                    "comments": item.get("comments")
                    if isinstance(item.get("comments"), int)
                    else 0,
                    "body": _text(item.get("body")) or "",
                }
            )
            if len(out) >= limit:
                break
        return out

    def pulls(self, owner: str, name: str, state: str = "open", limit: int = 15) -> list[dict]:
        """Pull requests (`open`, `closed` or `all`), most recently updated first."""
        check_names(owner, name)
        if state not in PULL_STATES:
            raise GitHubError("A pull request's state is open, closed or all.")
        data = self._get(
            f"/repos/{owner}/{name}/pulls",
            {
                "state": state,
                "sort": "updated",
                "direction": "desc",
                "per_page": max(1, min(limit, 100)),
            },
        )
        rows = data if isinstance(data, list) else []
        return [_pull_row(item) for item in rows if _is_pull(item)][:limit]

    def pull(self, owner: str, name: str, number: int) -> dict:
        """One pull request, with its commit, line and file counts."""
        check_names(owner, name)
        check_number(number)
        data = self._get(f"/repos/{owner}/{name}/pulls/{number}")
        if not _is_pull(data):
            raise GitHubError("GitHub's answer could not be read.")
        return {
            **_pull_row(data),
            "commits": _count(data.get("commits")),
            "additions": _count(data.get("additions")),
            "deletions": _count(data.get("deletions")),
            "changed_files": _count(data.get("changed_files")),
        }

    def pull_files(self, owner: str, name: str, number: int, limit: int = 100) -> list[dict]:
        """The files a pull request changes (at most `limit`, up to 100), with their
        patches."""
        check_names(owner, name)
        check_number(number)
        data = self._get(
            f"/repos/{owner}/{name}/pulls/{number}/files", {"per_page": max(1, min(limit, 100))}
        )
        out = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict) and isinstance(item.get("filename"), str):
                out.append(
                    {
                        "filename": item["filename"],
                        "status": _text(item.get("status")) or "",
                        "additions": _count(item.get("additions")),
                        "deletions": _count(item.get("deletions")),
                        "patch": _text(item.get("patch")) or "",
                    }
                )
        return out[:limit]

    def directory(
        self, owner: str, name: str, path: str = "", ref: str | None = None
    ) -> list[dict]:
        """What is in a folder: each entry's name, path, type (file, dir, ...) and size."""
        check_names(owner, name)
        data = self._contents(owner, name, path, ref)
        if not isinstance(data, list):
            raise GitHubError("That path is a file, not a folder.")
        return [
            {
                "name": str(item.get("name") or ""),
                "path": str(item.get("path") or ""),
                "type": str(item.get("type") or ""),
                "size": item.get("size") if isinstance(item.get("size"), int) else 0,
            }
            for item in data
            if isinstance(item, dict)
        ]

    def file(self, owner: str, name: str, path: str, ref: str | None = None) -> str:
        """A text file's content. Raises GitHubError for a folder, a binary file, or one
        over MAX_FILE_BYTES."""
        check_names(owner, name)
        data = self._contents(owner, name, path, ref)
        if isinstance(data, list):
            raise GitHubError("That path is a folder, not a file.")
        if not isinstance(data, dict) or data.get("type") != "file":
            raise GitHubError("That path is not a file.")
        size = data.get("size") if isinstance(data.get("size"), int) else 0
        if size > MAX_FILE_BYTES or data.get("encoding") != "base64":
            raise GitHubError(f"That file is too large to read ({size:,} bytes).")
        try:
            raw = base64.b64decode(data.get("content") or "", validate=False)
        except ValueError:
            raise GitHubError("GitHub's answer could not be read.") from None
        if b"\0" in raw[:8000]:
            raise GitHubError("That file is not text.")
        return raw.decode("utf-8", errors="replace")

    def _contents(self, owner: str, name: str, path: str, ref: str | None) -> Any:
        quoted = repo_path(path)
        params = {"ref": ref} if ref else None
        return self._get(f"/repos/{owner}/{name}/contents/{quoted}".rstrip("/"), params)

    def search_code(self, owner: str, name: str, query: str, limit: int = 20) -> list[dict]:
        """Files in this repository whose content matches `query`, with the matching
        fragments. GitHub only searches code for a signed-in caller, so this needs a token.

        The search is held to this one repository: anything in the query that could name
        another (a `repo:` or `org:` qualifier) is taken out, and results from anywhere
        else are dropped."""
        check_names(owner, name)
        if not self._authenticated:
            raise GitHubError("Searching code needs a GitHub token. Add one in Settings.")
        words = " ".join(str(query).replace(":", " ").split())[:MAX_QUERY]
        if not words:
            raise GitHubError("Enter something to search for.")
        full = f"{owner}/{name}".lower()
        try:
            response = self._client.get(
                "/search/code",
                params={"q": f"{words} repo:{owner}/{name}", "per_page": max(1, min(limit, 30))},
                headers={"Accept": "application/vnd.github.text-match+json"},
            )
        except httpx.HTTPError:
            raise GitHubError("Couldn't reach GitHub.") from None
        if response.status_code != 200:
            if response.status_code == 401:
                raise GitHubError("GitHub rejected the token.")
            if response.headers.get("x-ratelimit-remaining") == "0":
                raise GitHubError(self._limit_message(response.headers.get("x-ratelimit-reset")))
            raise GitHubError(f"GitHub could not search ({response.status_code}).")
        try:
            items = response.json().get("items") or []
        except (ValueError, AttributeError):
            raise GitHubError("GitHub's answer could not be read.") from None
        out = []
        for item in items:
            if not isinstance(item, dict):
                continue
            where = (item.get("repository") or {}).get("full_name")
            if not isinstance(where, str) or where.lower() != full:
                continue
            fragments = [
                m["fragment"]
                for m in item.get("text_matches") or []
                if isinstance(m, dict) and isinstance(m.get("fragment"), str)
            ]
            out.append({"path": str(item.get("path") or ""), "fragments": fragments[:3]})
        return out

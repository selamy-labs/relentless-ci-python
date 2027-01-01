#!/usr/bin/env python3
"""Stop public text that names a repository the public cannot see.

One standard-library file, so other repositories can run it from a pinned
checkout. Messages never repeat a name: the log of a public check is public.
"""

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from functools import partial
from http.client import HTTPException
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from typing import TypeVar
from urllib.error import HTTPError
from urllib.request import Request, urlopen

Answer = TypeVar("Answer")

SITE = "https://github.com"
OWNERS = ("selamy-labs", "pselamy", "Matchpoint-AI")
REFERENCE = re.compile(
    rf"(?<![A-Za-z0-9-])(?<!github\.com/orgs/)(?:{'|'.join(OWNERS)})/[A-Za-z0-9._-]+",
    re.IGNORECASE,
)
MERGE_SUBJECT = re.compile(r"^(Merge pull request #\d+ from )[^/\s]+/", re.MULTILINE)
SCISSORS = "# ------------------------ >8 ------------------------"
TRY_AFTER_SECONDS = (0, 5, 15)
ANSWER_SECONDS = 20
NOT_FOUND = 404
UNANSWERED = (
    "GitHub gave no usable answer after several tries, so the references could"
    " not be checked. Run the check again later."
)
FOUND = (
    "A repository that the public cannot see (private, or not existing) is named"
    " in: {places}. The name is not repeated here. Remove the reference; for a"
    " commit, rewrite the message."
)


def references(text: str) -> set[str]:
    """Find owner/repository in plain text, issue references and addresses."""
    # GitHub's own merge subject says owner/branch, which is not a repository.
    names = REFERENCE.findall(MERGE_SUBJECT.sub(r"\1", text))
    return {name.lower().rstrip("._").removesuffix(".git") for name in names}


def patiently(ask: Callable[[], Answer]) -> Answer:
    """Try a network question a limited number of times, then fail closed."""
    for seconds in TRY_AFTER_SECONDS:
        time.sleep(seconds)
        try:
            return ask()
        except (OSError, HTTPException, CalledProcessError):
            continue
    raise SystemExit(UNANSWERED)


def is_public(name: str) -> bool:
    """Ask like a visitor without an account; only 404 means not visible."""
    request = Request(f"{SITE}/{name}", method="HEAD")
    try:
        with urlopen(request, timeout=ANSWER_SECONDS):
            return True
    except HTTPError as error:
        error.close()
        if error.code == NOT_FOUND:
            return False
        raise


def git(folder: str, *args: str) -> str:
    """Run Git quietly: its errors could repeat submitted text."""
    return subprocess.check_output(
        ["git", "-C", folder, *args], stderr=subprocess.DEVNULL
    ).decode("utf-8", errors="replace")


def commit_messages(url: str, base: str, head: str) -> dict[str, str]:
    """Fetch only commits, as data; no submitted file is checked out or run."""
    with TemporaryDirectory() as folder:
        git(folder, "init", "--bare", "--quiet")
        git(folder, "remote", "add", "origin", url)
        refs = (f"+refs/heads/{base}:refs/heads/base", f"+{head}:refs/heads/head")
        git(folder, "fetch", "--no-tags", "--filter=tree:0", "origin", *refs)
        log = git(folder, "log", "-z", "--format=%H%n%B", "base..head")
    entries = (entry.partition("\n") for entry in log.split("\0") if entry)
    return {f"commit {commit}": message for commit, _, message in entries}


def event_texts(path: Path) -> dict[str, str]:
    """Collect every public text of the pull request from GitHub's event file."""
    pull = json.loads(path.read_text(encoding="utf-8"))["pull_request"]
    base, head = pull["base"], pull["head"]
    texts = {
        "title": pull["title"],
        "description": pull["body"] or "",
        "branch name": head["ref"],
    }
    url = base["repo"]["clone_url"]
    texts.update(patiently(partial(commit_messages, url, base["ref"], head["sha"])))
    return texts


def message_texts(path: Path) -> dict[str, str]:
    """Read a commit message without the diff that `git commit -v` appends."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return {"commit message": text.partition(SCISSORS)[0]}


def hidden(names: set[str]) -> set[str]:
    """Ask once for every repository, whatever number of texts names it."""
    return {name for name in names if not patiently(partial(is_public, name))}


def verify(texts: dict[str, str]) -> None:
    """Name only the places that must change, never the repository."""
    found = {place: references(text) for place, text in texts.items()}
    unseen = hidden(set[str]().union(*found.values()))
    places = [place for place, names in found.items() if names & unseen]
    if places:
        raise SystemExit(FOUND.format(places=", ".join(places)))


SOURCES = {"event": event_texts, "message": message_texts}


def main(source: str, file: str) -> None:
    """Check the texts of a pull request event or of one commit message."""
    verify(SOURCES[source](Path(file)))


if __name__ in {"__main__"}:
    main(*sys.argv[1:])

"""Probe public text with a real local web server and real Git repositories."""

import importlib
import json
import runpy
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.client import BadStatusLine
from pathlib import Path
from types import ModuleType
from urllib.request import Request, urlopen
from wsgiref.simple_server import WSGIRequestHandler, make_server
from wsgiref.types import StartResponse, WSGIEnvironment

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

OWNERS = ("selamy-labs", "pselamy", "Matchpoint-AI")
HIDDEN = "selamy-labs/example-hidden"
VISIBLE = "selamy-labs/example-visible"
BUSY = "selamy-labs/example-busy"
REFUSED = "selamy-labs/example-refused"
STATUS = {
    f"/{VISIBLE}": "200 OK",
    f"/{HIDDEN}": "404 Not Found",
    f"/{BUSY}": "503 Service Unavailable",
    f"/{REFUSED}": "403 Forbidden",
}


@pytest.fixture(scope="session")
def checker() -> ModuleType:
    """Import inside a test, so that a broken module fails tests, not collection."""
    return importlib.import_module("quality.public_references")


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def asked(
    checker: ModuleType, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> Iterator[list[tuple[str, str, bool]]]:
    """Serve the public site locally and record what a visitor asks."""
    questions: list[tuple[str, str, bool]] = []

    def site(environ: WSGIEnvironment, start: StartResponse) -> list[bytes]:
        path = str(environ["PATH_INFO"])
        signed_in = "HTTP_AUTHORIZATION" in environ
        questions.append((str(environ["REQUEST_METHOD"]), path, signed_in))
        start(STATUS[path], [])
        return []

    def quiet(*_: object) -> None:
        """An access log on the real stderr would spoil a mutation trial."""

    monkeypatch.setattr(WSGIRequestHandler, "log_message", quiet)
    with make_server("127.0.0.1", 0, site) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(checker, "SITE", address)
        yield questions
        server.shutdown()


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.check_output(
        ["git", "-C", str(root), *identity, *args], text=True
    ).strip()


def commit(root: Path, message: str) -> str:
    git(root, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    root = tmp_path / "origin"
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    commit(root, "Already public")
    git(root, "switch", "--quiet", "-c", "topic")
    return root


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"see {HIDDEN}", {HIDDEN}),
        (f"Refs {HIDDEN}#12", {HIDDEN}),
        (f"https://github.com/{HIDDEN}/pull/3", {HIDDEN}),
        (f"[text](http://www.github.com/{HIDDEN})", {HIDDEN}),
        (f"git@github.com:{HIDDEN}.git", {HIDDEN}),
        (f"It is in {HIDDEN}.", {HIDDEN}),
        (f"_{HIDDEN}_", {HIDDEN}),
        (HIDDEN.upper(), {HIDDEN}),
        (f"{HIDDEN} and {VISIBLE}", {HIDDEN, VISIBLE}),
        ("selamy-labs/.github", {"selamy-labs/.github"}),
        ("example-hidden", set[str]()),
        ("other-selamy-labs/example", set[str]()),
        ("someone/example#4", set[str]()),
        ("https://github.com/orgs/selamy-labs/projects/3", set[str]()),
        ("Merge pull request #4 from selamy-labs/topic", set[str]()),
        (f"Merge pull request #4 from someone/topic\n\n{HIDDEN}", {HIDDEN}),
    ],
)
def test_reference_forms(checker: ModuleType, text: str, expected: set[str]) -> None:
    assert checker.references(text) == expected


@given(
    owner=st.sampled_from(OWNERS),
    name=st.from_regex(r"[a-z0-9]([a-z0-9-]{0,20}[a-z0-9])?", fullmatch=True),
    form=st.sampled_from(["{}", "{}#7", "https://github.com/{}/issues/7", "({}),"]),
)
def test_every_owner_is_found_in_every_form(
    checker: ModuleType, owner: str, name: str, form: str
) -> None:
    text = f"before {form.format(f'{owner}/{name}')} after"
    assert checker.references(text) == {f"{owner}/{name}".lower()}


@pytest.mark.parametrize(("name", "public"), [(VISIBLE, True), (HIDDEN, False)])
def test_visibility_is_asked_without_sign_in(
    checker: ModuleType, asked: list[tuple[str, str, bool]], name: str, public: bool
) -> None:
    answer = checker.is_public(name)
    assert (answer, asked) == (public, [("HEAD", f"/{name}", False)])


def test_question_has_a_deadline(
    checker: ModuleType,
    asked: list[tuple[str, str, bool]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadlines: list[float] = []

    def recording(request: Request, timeout: float) -> object:
        deadlines.append(timeout)
        return urlopen(request, timeout=timeout)

    monkeypatch.setattr(checker, "urlopen", recording)
    checker.is_public(VISIBLE)
    assert deadlines == [20]


@pytest.mark.parametrize("name", [BUSY, REFUSED])
def test_unusable_answer_is_red_after_three_tries(
    checker: ModuleType,
    asked: list[tuple[str, str, bool]],
    waits: list[float],
    name: str,
) -> None:
    with pytest.raises(SystemExit, match="no usable answer after several tries"):
        checker.verify({"title": name})
    assert (waits, len(asked)) == ([0, 5, 15], 3)


@pytest.mark.parametrize(
    "problem",
    [ConnectionResetError(), BadStatusLine(""), subprocess.CalledProcessError(1, "")],
)
def test_later_answer_is_accepted(
    checker: ModuleType, waits: list[float], problem: Exception
) -> None:
    def ask() -> str:
        if len(waits) < 2:
            raise problem
        return "answer"

    result = checker.patiently(ask)
    assert (result, waits) == ("answer", [0, 5])


def test_hidden_repository_is_red_without_its_name(
    checker: ModuleType,
    asked: list[tuple[str, str, bool]],
) -> None:
    texts = {"title": HIDDEN, "description": VISIBLE, "branch name": f"x/{HIDDEN}"}
    with pytest.raises(SystemExit) as failure:
        checker.verify(texts)
    message = str(failure.value)
    assert ("in: title, branch name." in message, HIDDEN in message) == (True, False)


def test_visible_repository_is_asked_once(
    checker: ModuleType,
    asked: list[tuple[str, str, bool]],
) -> None:
    checker.verify({"title": VISIBLE, "description": f"{VISIBLE}#1"})
    assert asked == [("HEAD", f"/{VISIBLE}", False)]


def test_only_new_commits_are_read_completely(
    checker: ModuleType, origin: Path
) -> None:
    first = commit(origin, "First\n\nbody\nend")
    second = commit(origin, "Second")
    messages = checker.commit_messages(str(origin), "main", second)
    assert messages == {
        f"commit {second}": "Second\n",
        f"commit {first}": "First\n\nbody\nend\n",
    }


@pytest.mark.parametrize(("body", "description"), [("Text", "Text"), (None, "")])
def test_event_supplies_every_public_text(
    checker: ModuleType, origin: Path, tmp_path: Path, body: object, description: str
) -> None:
    head = commit(origin, "Change")
    pull = {
        "title": "Title",
        "body": body,
        "base": {"ref": "main", "repo": {"clone_url": str(origin)}},
        "head": {"ref": "topic", "sha": head},
    }
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": pull}))
    assert checker.event_texts(event) == {
        "title": "Title",
        "description": description,
        "branch name": "topic",
        f"commit {head}": "Change\n",
    }


def test_unreachable_commits_are_red(
    checker: ModuleType, tmp_path: Path, waits: list[float]
) -> None:
    with pytest.raises(SystemExit, match="no usable answer"):
        checker.patiently(
            lambda: checker.commit_messages(str(tmp_path / "none"), "main", "0" * 40)
        )
    assert waits == [0, 5, 15]


def test_appended_diff_is_not_part_of_the_message(
    checker: ModuleType, tmp_path: Path
) -> None:
    file = tmp_path / "message"
    file.write_text(f"Subject\n{checker.SCISSORS}\n+{HIDDEN}\n{checker.SCISSORS}\n")
    assert checker.message_texts(file) == {"commit message": "Subject\n"}


def test_command_checks_a_message_file(
    checker: ModuleType, asked: list[tuple[str, str, bool]], tmp_path: Path
) -> None:
    file = tmp_path / "message"
    file.write_text(HIDDEN)
    with pytest.raises(SystemExit, match="in: commit message"):
        checker.main("message", str(file))


def test_script_reads_its_arguments(
    checker: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    waits: list[float],
) -> None:
    file = tmp_path / "message"
    file.write_text("No reference")
    script = str(checker.__file__)
    monkeypatch.setattr(sys, "argv", [script, "message", str(file)])
    runpy.run_path(script, run_name="__main__")
    assert waits == []


def test_workflow_checks_edits_and_trusts_only_own_branches() -> None:
    workflow = yaml.safe_load(
        Path(".github/workflows/public-references.yml").read_text()
    )
    job = workflow["jobs"]["public-references"]
    own = "github.event.pull_request.head.repo.full_name == github.repository"
    trusted = f"{own} && github.sha || github.event.repository.default_branch"
    assert (workflow["on"], job["permissions"], job["steps"][0]["with"]) == (
        {"pull_request": {"types": ["opened", "edited", "reopened", "synchronize"]}},
        {"contents": "read"},
        {"ref": "${{ " + trusted + " }}", "persist-credentials": False},
    )


def test_local_and_shared_hook_are_the_same() -> None:
    local = yaml.safe_load(Path(".pre-commit-config.yaml").read_text())
    shared = yaml.safe_load(Path(".pre-commit-hooks.yaml").read_text())
    assert shared[0] in local["repos"][0]["hooks"]

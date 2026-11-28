"""The auto-update job records upstream's yt-dlp bumps as merged, and leaves anything else for review."""

import importlib.util
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / ".github" / "scripts" / "sync_upstream.py"
spec = importlib.util.spec_from_file_location("sync_upstream", SCRIPT)
sync_upstream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_upstream)


def requirements(ytdlp="2026.1.1", ytmusic="1.0", extra=""):
    return f"flask==3.1.2\r\nytmusicapi=={ytmusic}\r\nyt_dlp[default]=={ytdlp}\r\nthefuzz==0.22.1\r\n{extra}"


class Repo:
    def __init__(self, path):
        self.path = path

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.path), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files, message="change"):
        for name, content in files.items():
            (self.path / name).write_bytes(content.encode())
            self.git("add", name)
        self.git("commit", "-qm", message)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """A fork that has diverged from its upstream on its own pins and code."""
    for variable in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(variable, "Test")
    for variable in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(variable, "test@example.test")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    (tmp_path / "upstream").mkdir()
    upstream = Repo(tmp_path / "upstream")
    upstream.git("init", "-q", "-b", "main")
    upstream.commit({"requirements.txt": requirements(), "app.py": "upstream\n"})
    subprocess.run(["git", "clone", "-q", str(upstream.path), str(tmp_path / "fork")], check=True)
    fork = Repo(tmp_path / "fork")
    fork.git("remote", "rename", "origin", "upstream")
    fork.commit({"requirements.txt": requirements(ytdlp="2026.3.3", ytmusic="2.0"), "app.py": "fork\n"})
    return upstream, fork


def sync(fork):
    fork.git("fetch", "-q", "upstream")
    return sync_upstream.sync("upstream/main", cwd=fork.path)


def behind(fork):
    return int(fork.git("rev-list", "--count", "HEAD..upstream/main"))


def test_nothing_happens_when_the_fork_is_not_behind(repos):
    _, fork = repos
    head = fork.git("rev-parse", "HEAD")

    assert sync(fork) == "up_to_date"
    assert fork.git("rev-parse", "HEAD") == head


def test_upstream_yt_dlp_bumps_are_recorded_as_merged_without_changing_the_fork(repos):
    upstream, fork = repos
    upstream.commit({"requirements.txt": requirements(ytdlp="2026.2.2")})
    upstream.commit({"requirements.txt": requirements(ytdlp="2026.3.3")})
    tree = fork.git("rev-parse", "HEAD^{tree}")

    assert sync(fork) == "merged"

    assert behind(fork) == 0
    assert fork.git("rev-parse", "HEAD^{tree}") == tree
    assert fork.git("status", "--porcelain") == ""
    assert not fork.git("log", "-1", "--format=%s").endswith(".")


def test_the_next_bump_merges_too(repos):
    upstream, fork = repos
    upstream.commit({"requirements.txt": requirements(ytdlp="2026.2.2")})
    sync(fork)
    upstream.commit({"requirements.txt": requirements(ytdlp="2026.4.4")})

    assert sync(fork) == "merged"
    assert behind(fork) == 0


@pytest.mark.parametrize("change", [
    {"app.py": "upstream feature\n"},
    {"new.py": "added\n"},
    {"requirements.txt": requirements(ytmusic="9.9")},
    {"requirements.txt": requirements(ytdlp="2026.2.2", extra="newdependency==1\r\n")},
    {"requirements.txt": requirements(ytdlp="2026.2.2 --index-url https://example.test")},
])
def test_any_other_upstream_change_is_left_for_review(repos, change):
    upstream, fork = repos
    upstream.commit(change)
    head = fork.git("rev-parse", "HEAD")

    assert sync(fork) == "needs_review"

    assert fork.git("rev-parse", "HEAD") == head
    assert behind(fork) == 1


def test_the_outcome_is_written_for_the_workflow(repos, tmp_path, monkeypatch):
    upstream, fork = repos
    upstream.commit({"requirements.txt": requirements(ytdlp="2026.2.2")})
    fork.git("fetch", "-q", "upstream")
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.chdir(fork.path)

    assert sync_upstream.main(["upstream/main"]) == 0
    assert output.read_text() == "result=merged\n"

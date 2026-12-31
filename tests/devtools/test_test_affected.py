"""Tests for `tools/test_affected.py` (the affected-tests selector).

The tool is a planning aid that gates what a developer runs, so its two failure
modes matter more than its happy path: a *false negative* (a test that should
have run did not) and a *false "everything"* (which only costs time). These
tests pin both, on a synthetic tree, so they never touch the real suite.

Contract under test (`tools/test_affected.py` docstring):
- stdout: one repo-relative test path per line, sorted;
- exit 0 = the printed list is the affected set; exit 2 = full tier (fail-closed);
- `--explain` adds the import chain that pulled each test in.

Falsification story: the module and these assertions did not exist before; the
synthetic tree is built from scratch, so a green run proves the graph is built
from imports rather than from file names, and that the shared-module rule fires
before any graph work.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "test_affected.py"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """Synthetic tree: leaf <- service <- test_service (a 2-hop import chain)."""
    _write(tmp_path / "src" / "core" / "store.py", "VALUE = 1\n")
    _write(tmp_path / "src" / "app" / "leaf.py", "X = 1\n")
    _write(tmp_path / "src" / "app" / "service.py", "from app.leaf import X\n\nY = X + 1\n")
    _write(tmp_path / "src" / "other" / "thing.py", "Z = 3\n")
    _write(tmp_path / "tests" / "test_leaf.py", "from app.leaf import X\n")
    _write(tmp_path / "tests" / "test_service.py", "from app.service import Y\n")
    _write(tmp_path / "tests" / "test_nothing.py", "def test_nothing():\n    assert True\n")
    return tmp_path


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_TOOL), "--root", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_leaf_change_pulls_direct_and_transitive_importers(repo: Path):
    proc = _run(repo, "src/app/leaf.py")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["tests/test_leaf.py", "tests/test_service.py"]
    # The test that imports nothing from the changed tree stays out.
    assert "test_nothing" not in proc.stdout


def test_depth_one_stops_before_the_transitive_importer(repo: Path):
    proc = _run(repo, "--depth", "1", "src/app/leaf.py")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["tests/test_leaf.py"]


def test_mid_module_pulls_only_its_own_test(repo: Path):
    proc = _run(repo, "src/app/service.py")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["tests/test_service.py"]


def test_shared_module_fails_closed_to_full_tier(repo: Path):
    proc = _run(repo, "src/core/store.py")

    assert proc.returncode == 2, proc.stdout + proc.stderr
    first_line = proc.stdout.splitlines()[0]
    assert first_line.startswith("full-tier:")
    assert "src/core/store.py" in proc.stdout


def test_root_pytest_ini_fails_closed_to_full_tier(repo: Path):
    _write(repo / "pytest.ini", "[pytest]\n")

    proc = _run(repo, "pytest.ini")

    assert proc.returncode == 2
    assert proc.stdout.splitlines()[0].startswith("full-tier:")


def test_nonexistent_file_is_skipped_with_an_explicit_message(repo: Path):
    proc = _run(repo, "src/app/ghost.py")

    assert proc.returncode == 0
    assert proc.stdout.strip() == ""
    assert "src/app/ghost.py" in proc.stderr
    assert "does not exist" in proc.stderr


def test_unimported_module_prints_a_note_instead_of_guessing(repo: Path):
    proc = _run(repo, "src/other/thing.py")

    assert proc.returncode == 0
    assert proc.stdout.strip() == ""
    assert "no test imports src/other/thing.py" in proc.stderr


def test_changed_test_file_selects_itself(repo: Path):
    proc = _run(repo, "tests/test_service.py")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["tests/test_service.py"]


def test_explain_prints_the_import_chain(repo: Path):
    proc = _run(repo, "--explain", "src/app/leaf.py")

    assert proc.returncode == 0, proc.stderr
    assert "tests/test_service.py" in proc.stdout
    assert "why: src/app/leaf.py -> src/app/service.py -> tests/test_service.py" in proc.stdout
    # The changed module must not be repeated as its own importer.
    assert "src/app/leaf.py -> src/app/leaf.py" not in proc.stdout


def test_docs_change_maps_to_the_docs_link_graph_test(repo: Path):
    _write(repo / "docs" / "dev" / "a.md", "# A\n")
    _write(repo / "tests" / "devtools" / "test_docs_link_graph.py", "def test_x():\n    pass\n")

    proc = _run(repo, "docs/dev/a.md")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["tests/devtools/test_docs_link_graph.py"]


def test_a_non_python_source_file_fails_closed(repo: Path) -> None:
    """A locale JSON is not "no tests affected" — it is "we cannot know".

    Measured 2026-10-28 on the first-frame PR: eight `resources/i18n/**/*.json`
    files changed and the selector mapped them to nothing, so a locale-only
    change would have run zero tests while looking green.
    """
    _write(repo / "src" / "plugins" / "demo" / "resources" / "i18n" / "ru" / "demo.json", "{}")

    proc = _run(repo, "src/plugins/demo/resources/i18n/ru/demo.json")

    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "non-Python source with no path rule" in proc.stdout


def test_tab_change_pulls_its_tab_suite_by_path_rule(repo: Path) -> None:
    """Dynamic tab loading is invisible to ast; the owning tab suite is the floor."""
    _write(repo / "src/tabs/demo/ui/card.py", "X = 1\n")
    _write(repo / "src/tabs/demo/tests/test_card.py", "def test_card():\n    assert True\n")
    _write(
        repo / "src/tabs/demo/tests/runtime/test_card_runtime.py",
        "def test_runtime():\n    assert True\n",
    )

    proc = _run(repo, "src/tabs/demo/ui/card.py")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [
        "src/tabs/demo/tests/runtime/test_card_runtime.py",
        "src/tabs/demo/tests/test_card.py",
    ]
    explained = _run(repo, "--explain", "src/tabs/demo/ui/card.py")
    assert "tab suite path rule" in explained.stdout


def test_shared_tab_loader_fails_closed(repo: Path) -> None:
    _write(repo / "src/tabs/lazy_tab_service.py", "X = 1\n")

    proc = _run(repo, "src/tabs/lazy_tab_service.py")

    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "full-tier:" in proc.stdout


def test_committed_ignores_dirty_worktree_changes(tmp_path: Path) -> None:
    repo = tmp_path / "git-repo"
    _write(repo / "src/app/leaf.py", "X = 1\n")
    _write(repo / "src/app/service.py", "from app.leaf import X\nY = X + 1\n")
    _write(repo / "tests/test_leaf.py", "from app.leaf import X\n")
    _write(repo / "tests/test_service.py", "from app.service import Y\n")
    _write(repo / "requirements-gui.txt", "pytest\n")

    def git(*args: str) -> None:
        env = {
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "PATH": "/usr/bin:/bin",
        }
        proc = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, env=env, check=False
        )
        assert proc.returncode == 0, proc.stderr

    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    _write(repo / "src/app/leaf.py", "X = 2\n")
    git("commit", "-qam", "change leaf")
    _write(repo / "requirements-gui.txt", "pytest\n-r requirements-extra.txt\n")

    dirty = _run(repo, "--since", "HEAD~1")
    assert dirty.returncode == 2, dirty.stdout + dirty.stderr
    committed = _run(repo, "--committed", "--since", "HEAD~1")
    assert committed.returncode == 0, committed.stderr
    assert committed.stdout.splitlines() == ["tests/test_leaf.py", "tests/test_service.py"]


def test_committed_requires_since(repo: Path) -> None:
    proc = _run(repo, "--committed", "src/app/leaf.py")

    assert proc.returncode == 1
    assert "--committed requires --since" in proc.stderr

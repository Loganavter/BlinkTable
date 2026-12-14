"""Red/green fixtures for the two comment gates, shared by all four repos.

The test file is copied with the checkers. It finds the repo root by walking up
to the directory that owns ``scripts/check_comment_residue.py``; the citation
smoke skips when that repo has not adopted the citation checker yet.
prompt-quote-allow — the quoted request shapes below are the subject of the
request-quote detector, not pasted provenance.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


def repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "scripts" / "check_comment_residue.py").exists():
            return parent
    pytest.skip("check_comment_residue.py not present in this checkout")


def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=cwd,
        text=True,
        capture_output=True,
    )


def test_residue_ratchet_red_then_green(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    target = src / "a.py"
    baseline = tmp_path / "baseline.txt"
    target.write_text("def f():\n    # self.old_call()\n    return 1\n")

    made = run(
        root / "scripts" / "check_comment_residue.py",
        "--root", "src", "--baseline", str(baseline), "--update-baseline",
        cwd=tmp_path,
    )
    assert made.returncode == 0, made.stderr
    assert "a.py\t1" in baseline.read_text()

    green = run(
        root / "scripts" / "check_comment_residue.py",
        "--root", "src", "--baseline", str(baseline),
        cwd=tmp_path,
    )
    assert green.returncode == 0, green.stdout

    target.write_text(
        "def f():\n    # self.old_call()\n    # AI: generated this helper\n    return 1\n"
    )
    red = run(
        root / "scripts" / "check_comment_residue.py",
        "--root", "src", "--baseline", str(baseline),
        cwd=tmp_path,
    )
    assert red.returncode == 1
    assert "agent-attribution" in red.stdout


def test_residue_ignores_prose_that_parses(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "def f():\n"
        "    # scaled_px(36)\n"
        "    # paused (item, gen)\n"
        "    # why: the clamp ate the last motion\n"
        "    return 1\n"
    )
    result = run(root / "scripts" / "check_comment_residue.py", "--root", "src", cwd=tmp_path)
    assert result.returncode == 0, result.stdout


def test_residue_flags_pasted_request_quote_in_comment(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "def f():\n"
        "    # owner's report: \"move the button left\"\n"
        "    return 1\n"
    )
    result = run(root / "scripts" / "check_comment_residue.py", "--root", "src", cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert "request-quote" in result.stdout


def test_residue_flags_pasted_request_quote_in_docstring(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "def f():\n"
        "    \"\"\"Kept for call-site compatibility.\n\n"
        "    Decision (owner, 2026-10-26: \"why camera? it is not needed\").\n"
        "    \"\"\"\n"
        "    return 1\n"
    )
    result = run(root / "scripts" / "check_comment_residue.py", "--root", "src", cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert "request-quote" in result.stdout


def test_residue_accepts_normal_why_comment(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("def f():\n    # why: the clamp ate the last motion\n    return 1\n")
    result = run(root / "scripts" / "check_comment_residue.py", "--root", "src", cwd=tmp_path)
    assert result.returncode == 0, result.stdout


def test_residue_accepts_owner_report_without_quote(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "def f():\n"
        "    # owner report 2026-10-27: chose the second option\n"
        "    return 1\n"
    )
    result = run(root / "scripts" / "check_comment_residue.py", "--root", "src", cwd=tmp_path)
    assert result.returncode == 0, result.stdout


def test_restatement_is_advisory_and_never_fails(tmp_path: Path) -> None:
    root = repo_root()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("value = 1\n# value result\nresult = value\n")
    result = run(
        root / "scripts" / "check_comment_residue.py",
        "--root", "src", "--report-restatement",
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout
    assert "advisory" in result.stdout and "restatement" in result.stdout


def test_citation_checker_red_then_green(tmp_path: Path) -> None:
    root = repo_root()
    script = root / "scripts" / "check_comment_citations.py"
    if not script.exists():
        pytest.skip("check_comment_citations.py not adopted in this checkout")
    src = tmp_path / "src"
    src.mkdir()
    target = src / "a.py"
    target.write_text("# see a.py:999\nx = 1\n")
    red = run(script, "--root", "src", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert red.returncode == 1, red.stdout
    assert "line-out-of-range" in red.stdout

    target.write_text("# see a.py:1\nx = 1\n")
    green = run(script, "--root", "src", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert green.returncode == 0, green.stdout

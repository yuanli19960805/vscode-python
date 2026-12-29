# Copyright (c) Microsoft Corporation. All rights reserved.
# Licensed under the MIT License.

import os
from pathlib import Path

import coverage
import pytest
from packaging.version import Version

from .pytestadapter.helpers import runner_with_cwd_env


@pytest.mark.parametrize("provider", ["pytest", "unittest"])
def test_accumulate_coverage(tmp_path: Path, provider: str):
    """Rerun selected tests, taking opposite exits of a branch in separate processes."""
    source = tmp_path / "example.py"
    # A namespace package isn't automatically touched when only its sibling is imported.
    (tmp_path / "src").mkdir()
    module_a = tmp_path / "src" / "module_a.py"
    module_b = tmp_path / "src" / "module_b.py"
    module_a.write_text("VALUE = 1\n")
    module_b.write_text("VALUE = 2\n")
    source.write_text("def choose(flag):\n    if flag:\n        return 1\n    return 2\n")
    (tmp_path / "test_example.py").write_text(
        "import unittest\n"
        "from example import choose\n"
        "class Tests(unittest.TestCase):\n"
        "    def test_true(self):\n"
        "        from src import module_a\n"
        "        self.assertEqual(choose(True), module_a.VALUE)\n"
        "    def test_false(self):\n"
        "        from src import module_b\n"
        "        self.assertEqual(choose(False), module_b.VALUE)\n"
    )
    previous = tmp_path / "previous.json"
    previous.write_text("{}")

    def run(name: str):
        env = {"VSCODE_PYTHON_COVERAGE_HISTORY": os.fspath(tmp_path)}
        if provider == "pytest":
            args = [f"test_example.py::Tests::{name}"]
            env["COVERAGE_ENABLED"] = "True"
        else:
            script = Path(__file__).parents[1] / "unittestadapter" / "execution.py"
            args = [
                str(script),
                "--udiscovery",
                "-s",
                ".",
                "-p",
                "*test*.py",
                f"test_example.Tests.{name}",
            ]
            env.update({"COVERAGE_ENABLED": str(tmp_path), "_TEST_VAR_UNITTEST": "True"})

        messages = runner_with_cwd_env(args, tmp_path, env)
        assert messages
        (tmp_path / "next.json").replace(previous)
        return messages[-1]["result"]

    first = run("test_true")[str(source)]
    assert first["lines_missed"] == [4]
    assert run("test_true")[str(source)] == first
    report = run("test_false")
    assert report[str(module_a)]["lines_covered"] == [1]
    assert report[str(module_b)]["lines_covered"] == [1]
    combined = report[str(source)]
    assert combined["lines_missed"] == []
    if Version(coverage.__version__) >= Version("7.7.0"):
        assert first["executed_branches"] == 1
        assert combined["executed_branches"] == combined["total_branches"] == 2

    # External tools should still see just the most recent run.
    raw = coverage.Coverage(data_file=str(tmp_path / ".coverage"))
    raw.load()
    assert raw.analysis2(str(source))[3] == [3]

    # Reuse line numbers, but change the source so the earlier hit is stale.
    source.write_text(source.read_text() + "# edited\n")
    assert run("test_false")[str(source)]["lines_missed"] == [3]


def test_lines_only(tmp_path: Path):
    """Coverage without branch tracking uses sets of line numbers."""
    from testing_tools.coverage_history import accumulate_coverage

    source = str(tmp_path / "sample.py")
    Path(source).write_text("a = 1\nb = 2\nc = 3\n")
    previous = tmp_path / "previous.json"
    previous.write_text("{}")
    for line in [1, 2, 2]:
        run = coverage.Coverage(data_file=None)
        run.get_data().add_lines({source: [line]})
        combined = accumulate_coverage(run, tmp_path)
        (tmp_path / "next.json").replace(previous)
    assert combined.analysis2(source)[3] == [3]

    # A change in collection mode cannot be merged with old measurements.
    run = coverage.Coverage(data_file=None)
    run.get_data().add_arcs({source: [(1, 3)]})
    combined = accumulate_coverage(run, tmp_path)
    assert combined.analysis2(source)[3] == [2]


@pytest.mark.parametrize("snapshot", ["[]", "not JSON"])
def test_invalid_history(tmp_path: Path, snapshot: str):
    """A corrupt snapshot must not suppress the current report."""
    from testing_tools.coverage_history import accumulate_coverage

    (tmp_path / "previous.json").write_text(snapshot)
    source = str(tmp_path / "sample.py")
    Path(source).write_text("a = 1\nb = 2\n")
    run = coverage.Coverage(data_file=None)
    run.get_data().add_lines({source: [1]})
    assert accumulate_coverage(run, tmp_path).analysis2(source)[3] == [2]


def test_saved_files_require_matching_source_and_scope(tmp_path: Path):
    """Do not restore missing or changed files, or reuse data after narrowing the source."""
    from testing_tools.coverage_history import accumulate_coverage

    a, b, changed, deleted = (tmp_path / f"{name}.py" for name in ("a", "b", "changed", "deleted"))
    for path in (a, b, changed, deleted):
        path.write_text("x = 1\n")
    previous = tmp_path / "previous.json"
    previous.write_text("{}")

    def run(scope: str, *files: Path):
        current = coverage.Coverage(data_file=None, source=[scope])
        current.get_data().add_lines({str(file): [1] for file in files})
        combined = accumulate_coverage(current, tmp_path)
        (tmp_path / "next.json").replace(previous)
        return combined.get_data().measured_files()

    edited = tmp_path / "edited.py"
    edited.write_text("raise AssertionError()\n")
    later = previous.stat().st_mtime_ns + 2_000_000_000
    os.utime(edited, ns=(later, later))
    run(".", a, changed, deleted, edited)
    changed.write_text("x = 2\n")
    deleted.unlink()
    assert run(".", b) == {str(a), str(b)}
    assert run("b", b) == {str(b)}


def test_pytest_collection_failure_keeps_history(tmp_path: Path):
    """A collection error must not replace the last complete snapshot."""
    (tmp_path / "previous.json").write_text("{}")
    (tmp_path / "test_bad.py").write_text("def test_bad(:\n    pass\n")
    messages = runner_with_cwd_env(
        ["test_bad.py"],
        tmp_path,
        {"COVERAGE_ENABLED": "True", "VSCODE_PYTHON_COVERAGE_HISTORY": str(tmp_path)},
    )
    assert messages
    assert any(message.get("status") == "error" for message in messages)
    assert not (tmp_path / "next.json").exists()

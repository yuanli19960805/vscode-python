# Copyright (c) Microsoft Corporation. All rights reserved.
# Licensed under the MIT License.
"""Combine coverage measurements without modifying the runner's coverage database."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from coverage import Coverage


def accumulate_coverage(current: Coverage, history: Path) -> Coverage:
    """Reuse measurements only for unchanged files still in this run's coverage scope."""
    from coverage import Coverage

    try:
        snapshot = history / "previous.json"
        started = snapshot.stat().st_mtime_ns
        previous = json.loads(snapshot.read_bytes())
        data = current.get_data()
        branches = data.has_arcs()
        options = ("run:source", "run:include", "run:omit", "report:include", "report:omit")
        scope = {key: current.get_option(key) for key in options}
        scope["branches"] = branches
        saved_files = {}
        if isinstance(previous, dict) and previous.get("scope") == scope:
            saved_files = previous["files"]

        # CoverageData.update copies this run into memory. In particular, do not
        # append to .coverage: it belongs to the user's own reporting tools.
        combined = Coverage(data_file=None, config_file=current.config.config_file or False)
        measurements = combined.get_data()
        measurements.update(data)
        files = {}
        # A rerun can skip an entire namespace package. Such files won't even
        # appear in measured_files(), so also check unchanged historical files.
        measured = data.measured_files()
        for filename in measured | saved_files.keys():
            try:
                source = Path(filename)
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                # The extension writes the snapshot before starting the runner.
                # Don't cache hits for code edited during a long test run.
                if source.stat().st_mtime_ns > started:
                    continue
            except OSError:
                # Missing sources are handled by the runner's usual report logic.
                continue

            saved = saved_files.get(filename)
            if saved and saved["digest"] == digest and saved["hits"]:
                if branches:
                    measurements.add_arcs({filename: saved["hits"]})
                else:
                    measurements.add_lines({filename: saved["hits"]})
            elif filename not in measured:
                continue

            # Retain individual arcs, not just totals: two runs can take the same
            # branch or complementary ones with identical per-file counts.
            hits = measurements.arcs(filename) if branches else measurements.lines(filename)
            files[filename] = {"digest": digest, "hits": hits}

        # A killed subprocess must not publish a partial snapshot.
        pending = history / "pending.json"
        with pending.open("x", encoding="utf-8") as output:
            json.dump({"scope": scope, "files": files}, output)
        pending.replace(history / "next.json")
        return combined
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"Could not accumulate test coverage: {error}", file=sys.stderr)
        return current

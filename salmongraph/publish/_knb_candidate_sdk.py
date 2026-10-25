"""Exact local-Git installation proof for the adopted KNB preparation SDK.

The immutable local commit is not an upstream release. Verify both genuine
installation metadata and every runtime byte against its retained Git tree.
No source-import fallback or substitution of distribution metadata is allowed.
"""

from __future__ import annotations

import hashlib
import importlib.metadata as importlib_metadata
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys

from ..io import det

COMMIT = "3f5320abcc9cba653cee4bd78bae4c580d3b8477"
TREE = "72326a6e9f65b6a2b896e8fbee2e00f0c2472d99"
ROOT = Path("/Users/brettjohnson/code/hub-worktrees/workbench-metasalmonpy-knb-prepare-forward")


def _git(*args, input=None):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
         "-C", str(ROOT), *args], input=input, capture_output=True, check=False,
    )
    if result.returncode:
        raise ValueError("candidate SDK Git evidence is unavailable")
    return result.stdout


def _runtime(relative):
    parts = PurePosixPath(relative).parts
    return (parts and not any(p.startswith(".") or p in {"tests", "docs", "__pycache__"}
                              for p in parts)
            and (parts[0] == "data" or parts[-1].endswith(".py")))


def snapshot(ms):
    """Refuse wrong installs, dirty reference checkouts and bytes outside Git."""
    try:
        distribution = importlib_metadata.distribution("metasalmonpy")
        direct = json.loads(distribution.read_text("direct_url.json") or "{}")
        installed = Path(distribution.locate_file("metasalmonpy"))
    except (importlib_metadata.PackageNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("KNB planning requires the exact locally installed SDK3f5320a") from exc
    if (not isinstance(direct, dict) or direct.get("url") != ROOT.as_uri()
            or direct.get("vcs_info") != {"vcs": "git", "commit_id": COMMIT,
                                          "requested_revision": COMMIT}
            or "dir_info" in direct or "archive_info" in direct
            or distribution.version != "0.6.0"):
        raise ValueError("KNB planning requires the exact locally installed SDK3f5320a")
    origin = Path(getattr(ms, "__file__", ""))
    expected_init = installed / "__init__.py"
    if (origin != expected_init or origin.is_symlink() or installed.resolve() != installed
            or ROOT.resolve() != ROOT
            or getattr(ms, "__version__", None) != "0.6.0"
            or list(getattr(ms, "__path__", [])) != [str(installed)]
            or getattr(getattr(ms, "__spec__", None), "origin", None) != str(expected_init)
            or sys.modules.get("metasalmonpy") is not ms):
        raise ValueError("KNB planning requires the exact locally installed SDK3f5320a")
    if (_git("rev-parse", "HEAD").decode().strip() != COMMIT
            or _git("rev-parse", "HEAD^{tree}").decode().strip() != TREE
            or _git("rev-parse", "--show-toplevel").decode().strip() != str(ROOT)
            or _git("status", "--porcelain", "-z", "--untracked-files=all")):
        raise ValueError("candidate SDK checkout is dirty or has the wrong commit/tree/root")

    expected = {}
    for record in _git("ls-tree", "-r", "-z", COMMIT).split(b"\0"):
        if not record:
            continue
        metadata, name = record.split(b"\t", 1)
        relative = name.decode("utf-8")
        if _runtime(relative):
            mode, kind, blob = metadata.split()
            if kind != b"blob" or mode not in {b"100644", b"100755"}:
                raise ValueError("candidate runtime Git entries must be regular files")
            expected[relative] = blob.decode("ascii")
    actual = {}
    for path in installed.rglob("*"):
        relative = path.relative_to(installed).as_posix()
        if _runtime(relative) and not path.is_dir():
            if path.is_symlink() or not path.is_file():
                raise ValueError("candidate SDK runtime contains a link or special file")
            actual[relative] = path
    if not expected or set(actual) != set(expected):
        raise ValueError("candidate SDK runtime inventory differs from its committed tree")

    # One read-only Git batch returns the committed blob bytes; no checkout,
    # installation, package metadata substitution or network operation occurs.
    names = sorted(expected)
    blobs = _git("cat-file", "--batch", input="".join(expected[n] + "\n" for n in names).encode())
    offset, records = 0, []
    for name in names:
        end = blobs.index(b"\n", offset)
        blob, kind, size = blobs[offset:end].split()
        size = int(size)
        start = end + 1
        committed = blobs[start:start + size]
        offset = start + size + 1
        if (blob.decode() != expected[name] or kind != b"blob"
                or len(committed) != size or actual[name].read_bytes() != committed):
            raise ValueError("candidate SDK runtime bytes differ from committed source")
        records.append({"path": name, "sha256": hashlib.sha256(committed).hexdigest()})

    for name, module in list(sys.modules.items()):
        if name == "metasalmonpy" or name.startswith("metasalmonpy."):
            file = getattr(module, "__file__", None)
            if file is None:
                raise ValueError("candidate SDK has a loaded module without source evidence")
            path = Path(file)
            if (not path.is_relative_to(installed) or path.is_symlink()
                    or path.relative_to(installed).as_posix() not in expected
                    or getattr(getattr(module, "__spec__", None), "origin", None) != str(path)):
                raise ValueError("candidate SDK loaded modules do not match its verified source root")
    return {"version": ms.__version__, "source_sha256": det.sha256_bytes(det.json_bytes(records)),
            "source_files": records}

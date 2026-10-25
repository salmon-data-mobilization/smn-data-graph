"""Local planning through the exactly pinned SDK3f5320a preparation API.

This adopted local Git installation retains the 943 lineage and its
AgentBasedMatching support. The commit is not yet an upstream release.

Single-package planning produces a local, non-executable review wrapper with
the SDK's exact test-environment plan and artifact bytes. It is not a live
publication manifest or permission to publish. No credentials or live provider
operation is used. Release-wide planning remains a STUB.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .._stub import not_yet

__all__ = ["plan_dataset_publication", "plan_release_publication"]


def plan_dataset_publication(sdp_dir: Path, *, manifest_path: Path, eml_path: Path | None = None,
                             public: bool | None = None) -> dict[str, Any]:
    """Write a private, offline JSON review plan for one explicitly eligible SDP.

    ``public`` must be an explicit bool matching the final EML sidecar, whose
    ``rights_authorization`` must state confirmed rights and nonempty evidence.
    These are supplied claims, not authenticated rights or scientific approval.
    The exactly verified local Git SDK installation prepares its private test plan
    in an absent temporary destination; it never receives the source as a write
    target. Installation metadata and runtime bytes must match the exact locally
    pinned commit; no fallback to another installation is permitted.

    Only ``manifest_path`` and an optional ``eml_path`` are installed, outside
    the source package. The JSON contains a distinct, unmodified SDK manifest,
    its original bytes, and exact base64 object bytes with checked hashes. It
    is a review wrapper, not an executable SDK manifest or a publication-ready
    package. SDK paths are package-relative labels for the embedded inventory;
    scratch result paths are discarded. Raw data can be embedded: keep it local.

    All validation precedes replacement. Each file is replaced atomically and
    ordinary install errors roll back prior replacements. Two files are not an
    atomic transaction for concurrent readers or process/machine failure. The
    staging directories are 0700 and payloads are written through 0600 descriptors;
    replacement never adds permission bits, and rollback restores original modes.
    Preparation owns exact schema/cache/tempfile restoration. Offline guards
    temporarily change process-global settings; callers serialize SDK work.
    The retained local Git repository is required for runtime source verification;
    this local binding is not a public distribution strategy.
    """
    import base64
    import json
    import os
    import stat
    import tempfile
    from pathlib import PurePosixPath

    from .._build import _offline, _safe_path
    from . import _knb_candidate_sdk as candidate
    from ..io import det

    if type(public) is not bool:
        raise ValueError("KNB planning requires an explicit public bool")
    source = _safe_path(sdp_dir, existing=True)
    if not source.is_dir():
        raise ValueError("sdp_dir must be a local directory")
    targets = [_safe_path(manifest_path)]
    if eml_path is not None:
        targets.append(_safe_path(eml_path))
    for target in targets:
        if target == source or target.is_relative_to(source):
            raise ValueError("plan outputs must be outside the read-only SDP")
        if target.exists() and not stat.S_ISREG(target.stat().st_mode):
            raise ValueError("plan outputs must be regular files")
        if any(parent.exists() and not parent.is_dir() for parent in target.parents):
            raise ValueError("plan output parents must be directories")
    if len(targets) == 2 and (targets[0] == targets[1]
            or targets[0].is_relative_to(targets[1])
            or targets[1].is_relative_to(targets[0])):
        raise ValueError("manifest_path and eml_path must be distinct file targets")
    originals = {p: (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                 if p.exists() else None for p in targets}

    def source_entries():
        # Metadata only for unlisted files: no arbitrary note/secret contents.
        entries = {}
        for path in [source, *source.rglob("*")]:
            details = path.lstat()
            if not (stat.S_ISREG(details.st_mode) or stat.S_ISDIR(details.st_mode)):
                raise ValueError("the source SDP must not contain symlinks or special files")
            entries[path.relative_to(source).as_posix()] = (
                details.st_mode, details.st_size, details.st_mtime_ns)
        return entries

    source_state = source_entries()

    def checked_inputs(records):
        if not isinstance(records, list) or not records:
            raise ValueError("SDK preparation must return its copied input inventory")
        result = []
        for record in records:
            relative = record.get("path") if isinstance(record, dict) else None
            if not isinstance(relative, str):
                raise ValueError("SDK preparation returned an invalid input record")
            path = PurePosixPath(relative)
            if (not relative or path.is_absolute() or "\\" in relative
                    or path.as_posix() != relative or ".." in path.parts
                    or type(record.get("size")) is not int or record["size"] < 0
                    or not isinstance(record.get("sha256"), str)):
                raise ValueError("SDK preparation returned unsafe input evidence")
            local = _safe_path(source / path, existing=True)
            if not local.is_file() or not local.is_relative_to(source):
                raise ValueError("SDK input evidence escaped the source SDP")
            payload = local.read_bytes()
            if len(payload) != record["size"] or det.sha256_bytes(payload) != record["sha256"]:
                raise ValueError("source SDP changed during planning")
            # The SDK calls this size; the existing graph wrapper calls it bytes.
            result.append({"path": relative, "bytes": record["size"], "sha256": record["sha256"]})
        names = [item["path"] for item in result]
        if names != sorted(set(names)) or "metadata/eml-mapping.yml" not in names:
            raise ValueError("SDK preparation returned an incomplete or unordered input inventory")
        return result

    with _offline() as check_network:
        import metasalmonpy as ms
        from metasalmonpy import eml, knb_publication as sdk

        sdk_source = candidate.snapshot(ms)
        mapping_path = _safe_path(source / "metadata/eml-mapping.yml", existing=True)
        mapping_bytes = mapping_path.read_bytes()
        mapping = eml._read_mapping_yaml(mapping_path)
        if not isinstance(mapping, dict):
            raise ValueError("the reviewed EML sidecar must be a mapping")
        rights = mapping.get("rights_authorization")
        if (not isinstance(rights, dict) or rights.get("status") != "confirmed"
                or not isinstance(rights.get("evidence"), str)
                or not rights["evidence"].strip()):
            raise ValueError("KNB planning requires confirmed rights_authorization and evidence")
        publication = mapping.get("publication")
        if (mapping.get("status") != "final" or not isinstance(publication, dict)
                or publication.get("public") is not public):
            raise ValueError("a final sidecar must state publication.public exactly equal to public")

        with tempfile.TemporaryDirectory(prefix="salmongraph-knb-") as temporary:
            parent = Path(temporary).resolve()
            details = parent.stat()
            if stat.S_IMODE(details.st_mode) != 0o700 or details.st_uid != os.geteuid():
                raise ValueError("SDK preparation requires a private temporary parent")
            scratch = parent / "prepared"  # absent; copying belongs to the SDK
            result = ms.prepare_sdp_for_knb(source, scratch, public=public, representation="archive")
            if not isinstance(result, dict) or Path(result.get("destination", "")) != scratch:
                raise ValueError("SDK preparation returned the wrong destination")
            manifest = result["manifest"]
            if (result.get("status") != "dry_run" or not isinstance(manifest, dict)
                    or manifest.get("status") != "dry_run" or manifest.get("schema_version") != 3
                    or manifest.get("knb_environment") != "test" or manifest.get("public") is not public
                    or manifest.get("rights_authorization") != rights
                    or sdk._plan_fingerprint(manifest) != manifest.get("plan_sha256")):
                raise ValueError("SDK returned an inconsistent dry-run manifest")
            manifest_file = _safe_path(Path(result["manifest_path"]), existing=True)
            if not manifest_file.is_relative_to(scratch):
                raise ValueError("SDK manifest escaped preparation")
            manifest_bytes = manifest_file.read_bytes()
            if json.loads(manifest_bytes) != manifest:
                raise ValueError("SDK manifest bytes do not match its result")
            objects, seen, eml_bytes = [], set(), None
            for obj in manifest.get("objects", []):
                relative = obj["path"]
                path = PurePosixPath(relative)
                if (not relative or path.is_absolute() or "\\" in relative
                        or path.as_posix() != relative or ".." in path.parts
                        or relative in seen or obj.get("state") != "planned"):
                    raise ValueError("SDK returned an unsafe or duplicate object path/state")
                seen.add(relative)
                local = _safe_path(scratch / path, existing=True)
                if not local.is_relative_to(scratch) or not local.is_file():
                    raise ValueError("SDK object is not a regular preparation file")
                payload = local.read_bytes()
                if len(payload) != obj["size"] or det.sha256_bytes(payload) != obj["sha256"]:
                    raise ValueError("SDK object bytes do not match the dry-run manifest")
                objects.append({"path": relative, "role": obj["role"], "bytes": len(payload),
                                "sha256": obj["sha256"],
                                "content_base64": base64.b64encode(payload).decode("ascii")})
                if obj["role"] == "metadata":
                    if eml_bytes is not None:
                        raise ValueError("SDK returned multiple EML objects")
                    eml_bytes = payload
            if eml_bytes is None or {obj["role"] for obj in objects} != {
                    "data", "sdp_archive", "metadata", "resource_map"}:
                raise ValueError("SDK returned an incomplete archive plan")
            inputs = checked_inputs(result.get("inputs"))
            plan = {
                "schema": "salmongraph-knb-review-plan/1", "status": "dry_run",
                "publication_ready": False, "scope": "local private review only",
                "sdk_manifest_executable": False,
                "sdk_paths": "package-relative labels; use embedded bytes, not discarded scratch paths",
                "sdk": {"name": "metasalmonpy", "commit": candidate.COMMIT,
                        "version": sdk_source["version"], "source_sha256": sdk_source["source_sha256"]},
                "sdk_manifest": manifest,
                "sdk_manifest_bytes_base64": base64.b64encode(manifest_bytes).decode("ascii"),
                "objects": sorted(objects, key=lambda obj: obj["path"]), "inputs": inputs,
            }

            def verify_source_sdk():
                # Preparation already checked the complete SDK closure. This
                # output-boundary check is metadata plus returned input hashes;
                # it does not re-enter schema selection or recalculate closure.
                if source_entries() != source_state or mapping_path.read_bytes() != mapping_bytes:
                    raise ValueError("source SDP changed during planning")
                if checked_inputs(result["inputs"]) != inputs:
                    raise ValueError("source SDP changed during planning")
                if candidate.snapshot(ms) != sdk_source:
                    raise ValueError("runtime SDK source changed during planning")

            verify_source_sdk()
            check_network()

    # Shared det writers deliberately chmod 0644 for ordinary exports. Use only
    # their canonical JSON serializer here: sensitive payloads must stay private
    # throughout preparation, including when the destination parent is public.
    # A 0700 sibling directory also protects backups when restoring original modes.
    prepared, backups, installed, created_dirs, staging_dirs = {}, {}, [], [], {}
    try:
        for index, target in enumerate(targets):
            _safe_path(target)
            old = originals[target]
            if ((target.read_bytes(), stat.S_IMODE(target.stat().st_mode))
                    if target.exists() else None) != old:
                raise ValueError("a plan output changed during planning")
            missing = [p for p in (target.parent, *target.parent.parents) if not p.exists()]
            for directory in reversed(missing):
                directory.mkdir()
                created_dirs.append(directory)
            if target.parent not in staging_dirs:
                staging_dirs[target.parent] = Path(tempfile.mkdtemp(
                    prefix=".salmongraph-knb-", dir=target.parent))
            staging = staging_dirs[target.parent]
            fd, name = tempfile.mkstemp(prefix="prepared-", dir=staging)
            prepared[target] = Path(name)
            with os.fdopen(fd, "wb") as handle:
                handle.write(det.json_bytes(plan) if index == 0 else eml_bytes)
                # mkstemp starts 0600; retaining only prior owner bits never widens
                # an existing output that was more restrictive, such as 0400.
                os.fchmod(handle.fileno(), 0o600 if old is None else old[1] & 0o600)
            if old is not None:
                fd, name = tempfile.mkstemp(prefix="backup-", dir=staging)
                backups[target] = Path(name)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(old[0])
        verify_source_sdk()
        for target in targets:
            _safe_path(target)
            os.replace(prepared[target], target)
            installed.append(target)
    except BaseException as exc:
        recovery_errors = []
        for target in reversed(installed):
            try:
                if originals[target] is None:
                    target.unlink()
                else:
                    # This backup remains under 0700 until atomically restored;
                    # its original public mode is never exposed as a temp file.
                    os.chmod(backups[target], originals[target][1])
                    os.replace(backups[target], target)
            except OSError:
                recovery_errors.append(str(backups.get(target, target)))
        if recovery_errors:
            # Keep recovery files if the filesystem also refuses rollback.
            backups = {p: b for p, b in backups.items() if str(b) not in recovery_errors}
            raise RuntimeError("plan install/rollback failed; recover from: "
                               + ", ".join(recovery_errors)) from exc
        raise
    finally:
        for path in [*prepared.values(), *backups.values()]:
            path.unlink(missing_ok=True)
        for directory in staging_dirs.values():
            if directory.exists() and not any(directory.iterdir()):
                directory.rmdir()
        for directory in reversed(created_dirs):
            if directory.exists() and not any(directory.iterdir()):
                directory.rmdir()
    return plan


def plan_release_publication(release_dir: Path) -> dict[str, Any]:
    """Dry-run plans for every SDP in a release, plus the corpus release package with its EML."""
    raise not_yet("publish.knb.plan_release_publication")

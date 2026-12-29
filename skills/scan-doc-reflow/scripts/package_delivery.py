#!/usr/bin/env python3
"""Package an existing build with measured, bound QA and complete SHA-256 coverage.

This does not run OCR, visual review, or content audits. Missing evidence remains
not_run/unknown and delivery validation can reject those incomplete gates.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path

from _common import now_iso, sha256_file, read_utf8
from _metadata import format_artifact_paths, resolve_delivery_formats


def inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"Packaging path escapes project: {path}")
    return resolved


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_record(path: Path, base: Path) -> dict:
    return {"path": Path(os.path.relpath(path, base)).as_posix(), "bytes": path.stat().st_size,
            "sha256": sha256_file(path)}


def existing_evidence(path: Path, fallback: dict) -> dict:
    """Retain an existing ledger/telemetry record instead of erasing it on rerun.

    Preserves any dict carrying real `items` or `records` even if its top-level
    status is `"pending"` (workbench-synced ledgers must never be silently wiped).
    """
    if path.is_file():
        data = json.loads(read_utf8(path))
        if isinstance(data, dict) and data:
            has_entries = bool(data.get("items") or data.get("records"))
            if has_entries or data.get("status") not in {"pending", "todo", "tbd"}:
                return data
    return fallback


def _merge_stage_timings(path: Path, qa_stages: dict | None, generated: str) -> dict:
    """Merge build timing into an existing stage_timings ledger without losing OCR/verify history."""
    merged_stages: dict = {}
    extra: dict = {}
    if path.is_file():
        try:
            old = json.loads(read_utf8(path))
            if isinstance(old, dict):
                if isinstance(old.get("stages"), dict):
                    merged_stages.update(old["stages"])
                for k, v in old.items():
                    if k not in {"generated_at", "stages"}:
                        extra[k] = v
        except (OSError, ValueError):
            pass
    if isinstance(qa_stages, dict):
        merged_stages.update(qa_stages)
    if not merged_stages:
        merged_stages["build"] = {"status": "unknown", "elapsed_sec": None}
    return {"generated_at": generated, **extra, "stages": merged_stages}


def package_delivery(project: Path, *, book: str, build_qa: Path | None = None,
                     audit_json: Path | None = None, formats=None) -> dict:
    from build_deliverables import evaluate_qa_gates
    from validate_project import validate_qa_summary, verify_sha256sums

    project = project.resolve()
    if not book or Path(book).name != book or "/" in book or "\\" in book or book in {".", ".."}:
        raise ValueError("Book must be a basename")
    delivery, archive = inside(project, project / "05_最终交付"), inside(project, project / "06_归档QA")
    # Reject aliases before reading or modifying anything in the delivery tree.
    for path in delivery.rglob("*"):
        inside(delivery, path)
    qa_path = inside(project, build_qa) if build_qa else None
    qa = copy.deepcopy(json.loads(read_utf8(qa_path))) if qa_path else None
    active_formats = resolve_delivery_formats(project, explicit=formats, qa=qa)
    required = [delivery / rel for rel in format_artifact_paths(book, active_formats)]
    for path in required:
        inside(project, path)
        if not path.is_file():
            raise ValueError(f"Missing build artifact: {path.relative_to(project)}")
    summary_names = ("format_qa_matrix", "gate_audit", "quality_review", "source_defects", "artifact_metrics",
                     "stage_timings", "ocr_telemetry_summary", "audit_index")
    for name in summary_names:
        inside(project, archive / f"{name}.json")
    audit_path = inside(project, audit_json) if audit_json else None
    if audit_path and audit_path in {archive / f"{name}.json" for name in summary_names}:
        raise ValueError("Audit input must be separate from packaging's QA output files; use content_audit.json")
    audit = json.loads(read_utf8(audit_path)) if audit_path else None
    generated = now_iso()
    archive.mkdir(parents=True, exist_ok=True)
    if qa is None:
        qa = {"schema_version": "3.1", "generated_at": generated, "formats": list(active_formats), "status": "not_run",
              "note": "No build QA supplied; file existence is not evidence of a successful build."}
        gates = {"status": "not_run", "checks": []}
    else:
        if qa.get("binding_base") != "qa_file_parent" or "source_md_sha256" not in qa:
            raise ValueError("Use build_deliverables --qa-out to supply hash-bound build QA")
        binding_errors = validate_qa_summary(qa_path, project, active_formats=active_formats)
        for meta in [qa.get("source_md"), *qa.get("artifacts", {}).values()]:
            if isinstance(meta, dict) and isinstance(meta.get("path"), str):
                target = inside(project, qa_path.parent / meta["path"])
                meta["path"] = Path(os.path.relpath(target, archive)).as_posix()
        qa["binding_base"] = "qa_file_parent"
        gates = evaluate_qa_gates(qa)
        if binding_errors:
            gates["status"] = "fail"
            gates["checks"].append({"name": "build_bindings", "status": "fail", "errors": binding_errors})
        qa.update(status=gates["status"], gates=gates)
    write_json(archive / "format_qa_matrix.json", qa)
    write_json(archive / "gate_audit.json", {"generated_at": generated, **gates})
    review = {"generated_at": generated, "status": "not_run", "note": "No content audit supplied; visual review remains not_run.",
              "visual_review": {"status": "not_run"}}
    if audit is not None:
        if not isinstance(audit, dict) or audit.get("status") not in {"pass", "warn", "fail", "degraded", "not_run"}:
            raise ValueError("Invalid content audit summary")
        # Audits must be bound to measured inputs AND match this book's current deliverables.
        bindings = audit.get("inputs", {})
        expected_targets = {
            key: (delivery / rel).resolve()
            for key, rel in zip(
                [k for k in ("pdf", "docx", "json", "md") if k in active_formats],
                format_artifact_paths(book, tuple(k for k in ("pdf", "docx", "json", "md") if k in active_formats)),
            )
        }
        # Normalize key name `md` -> `markdown` to match audit_deliverables.py
        if "md" in expected_targets:
            expected_targets["markdown"] = expected_targets.pop("md")
        bound = bool(bindings)
        target_mismatch = []
        for role, meta in bindings.items():
            if not isinstance(meta, dict) or not isinstance(meta.get("path"), str):
                bound = False
                continue
            target = inside(project, audit_path.parent / meta["path"])
            if not target.is_file() or sha256_file(target) != meta.get("sha256"):
                bound = False
                continue
            if role in expected_targets and target != expected_targets[role]:
                # Allow auditing the curated source Markdown when its bytes match the packaged deliverable.
                if role == "markdown" and sha256_file(target) == sha256_file(expected_targets[role]):
                    continue
                target_mismatch.append(f"Audit input '{role}' points to {target.name}, expected {expected_targets[role].name}")
                bound = False
        note = "Measured content audit; visual review status is separate."
        if target_mismatch:
            note = "; ".join(target_mismatch)
        review.update(status=audit["status"] if bound else "fail", audit=audit,
                      audit_evidence=file_record(audit_path, archive),
                      note=note)
        # Rebase nested audit inputs for standalone QA archive validation/readers.
        for meta in bindings.values():
            if isinstance(meta, dict) and isinstance(meta.get("path"), str):
                meta["path"] = Path(os.path.relpath(inside(project, audit_path.parent / meta["path"]), archive)).as_posix()
    write_json(archive / "quality_review.json", review)
    defects = existing_evidence(archive / "source_defects.json", {"generated_at": generated, "status": "unknown", "items": [],
               "note": "No source-defect ledger supplied; empty items do not assert zero source defects."})
    write_json(archive / "source_defects.json", defects)
    files = sorted(path for path in delivery.rglob("*") if path.is_file()
                   and path not in {delivery / "SHA256SUMS.txt", delivery / "delivery_manifest.json"})
    metrics = {"generated_at": generated, "status": "pass", "files": [file_record(path, delivery) for path in files],
               "total_bytes": sum(path.stat().st_size for path in files)}
    write_json(archive / "artifact_metrics.json", metrics)
    write_json(archive / "stage_timings.json", _merge_stage_timings(archive / "stage_timings.json", qa.get("stage_timings"), generated))
    telemetry = existing_evidence(archive / "ocr_telemetry_summary.json", {"generated_at": generated, "status": "not_run",
               "pages_processed": None, "elapsed_sec": None, "note": "Packaging did not run or measure OCR."})
    write_json(archive / "ocr_telemetry_summary.json", telemetry)
    summaries = [archive / f"{name}.json" for name in ("format_qa_matrix", "gate_audit", "quality_review", "source_defects",
                 "artifact_metrics", "stage_timings", "ocr_telemetry_summary")]
    write_json(archive / "audit_index.json", {"generated_at": generated, "summaries": [file_record(p, archive) for p in summaries]})
    statuses = {gates["status"], review["status"]}
    if defects.get("status") == "fail" or telemetry.get("status") == "fail":
        statuses.add("fail")
    status = "fail" if "fail" in statuses else "degraded" if statuses & {"not_run", "unknown", "degraded"} else "warn" if "warn" in statuses else "pass"
    manifest = {"schema_version": "1.1", "generated_at": generated, "book": book, "formats": list(active_formats), "status": status,
                "artifacts": metrics["files"], "qa": [file_record(p, delivery) for p in [*summaries, archive / "audit_index.json"]],
                "sha256_coverage": "Every file under delivery, including delivery_manifest.json; excludes root SHA256SUMS.txt only."}
    inside(delivery, delivery / "delivery_manifest.json")
    inside(delivery, delivery / "SHA256SUMS.txt")
    write_json(delivery / "delivery_manifest.json", manifest)
    # Manifest is written before hashing, avoiding a self-hash/circular manifest.
    covered = sorted(p for p in delivery.rglob("*") if p.is_file() and p != delivery / "SHA256SUMS.txt")
    (delivery / "SHA256SUMS.txt").write_text("".join(f"{sha256_file(p)}  {p.relative_to(delivery).as_posix()}\n" for p in covered), encoding="utf-8")
    errors = verify_sha256sums(delivery / "SHA256SUMS.txt", full_coverage=True)
    if errors:
        raise ValueError("; ".join(errors))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--book", required=True)
    parser.add_argument("--build-qa", type=Path, help="Hash-bound JSON from build_deliverables --qa-out")
    parser.add_argument("--audit-json", type=Path, help="Measured audit_deliverables --out result")
    parser.add_argument("--formats", default=None, help="Explicit comma-separated format set (defaults to manifest/QA/3-format default)")
    args = parser.parse_args()
    try:
        manifest = package_delivery(Path(args.project), book=args.book, build_qa=args.build_qa, audit_json=args.audit_json, formats=args.formats)
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 1 if manifest["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())

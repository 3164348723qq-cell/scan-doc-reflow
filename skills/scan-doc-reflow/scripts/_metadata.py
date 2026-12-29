"""Build metadata, evidence-based badges and project-local source bindings."""
from __future__ import annotations

import json
from pathlib import Path

from _common import read_utf8, sha256_file

ALL_DELIVERY_FORMATS = ("pdf", "docx", "json", "md")
DEFAULT_DELIVERY_FORMATS = ("pdf", "json", "md")
_FORMAT_ALIASES = {"markdown": "md", "markdown+image": "md", "markdown-with-picture": "md"}


def parse_formats_spec(spec) -> tuple[str, ...]:
    """Normalize format selections into canonical ordered tuple (`pdf`, `docx`, `json`, `md`)."""
    if isinstance(spec, str):
        tokens = [tok.strip().lower() for tok in spec.split(",") if tok.strip()]
    elif isinstance(spec, (list, tuple, set)):
        tokens = [str(tok).strip().lower() for tok in spec if str(tok).strip()]
    else:
        raise ValueError("Delivery formats must be a list or comma-separated string")
    if not tokens:
        raise ValueError("At least one delivery format must be specified")
    normalized = {_FORMAT_ALIASES.get(tok, tok) for tok in tokens}
    unknown = sorted(normalized - set(ALL_DELIVERY_FORMATS))
    if unknown:
        raise ValueError(f"Unsupported delivery format(s): {', '.join(unknown)}")
    return tuple(fmt for fmt in ALL_DELIVERY_FORMATS if fmt in normalized)


def resolve_delivery_formats(project: Path | None = None, *, explicit=None, qa: dict | None = None) -> tuple[str, ...]:
    """Resolve active delivery formats: explicit arg -> project_manifest.json -> QA summary -> 3-format default."""
    if explicit is not None:
        return parse_formats_spec(explicit)
    if project is not None:
        pm_path = Path(project) / "01_工程" / "00_共享" / "project_manifest.json"
        if pm_path.is_file():
            pm = load_json(pm_path)
            delivery = pm.get("delivery") if isinstance(pm.get("delivery"), dict) else {}
            if "formats" in delivery:
                return parse_formats_spec(delivery["formats"])
    if isinstance(qa, dict) and isinstance(qa.get("formats"), list):
        return parse_formats_spec(qa["formats"])
    return DEFAULT_DELIVERY_FORMATS


def format_artifact_paths(book: str, formats: tuple[str, ...]) -> list[str]:
    paths: list[str] = []
    if "pdf" in formats:
        paths.append(f"{book}.pdf")
    if "docx" in formats:
        paths.append(f"{book}.docx")
    if "json" in formats:
        paths.append(f"{book}.json")
    if "md" in formats:
        paths.append(f"markdown-with-picture/{book}.md")
    return paths


def load_json(path: Path) -> dict:
    value = json.loads(read_utf8(path))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def locked_source(project: Path, *, required: bool = False) -> dict | None:
    """Verify the locked PDF against its source manifest before claiming a binding."""
    manifest = project / "00_原始扫描件" / "source_manifest.json"
    if not manifest.is_file():
        if required:
            raise ValueError("Missing source_manifest.json; cannot verify source binding")
        return None
    data = load_json(manifest)
    rel, digest = data.get("locked_pdf_rel"), data.get("locked_pdf_sha256")
    if not isinstance(rel, str) or not isinstance(digest, str):
        if required:
            raise ValueError("Source manifest lacks locked_pdf_rel/locked_pdf_sha256")
        return None
    path = (project / rel).resolve()
    if Path(rel).is_absolute() or not path.is_relative_to(project.resolve()):
        raise ValueError("Locked source path escapes project")
    if not path.is_file() or sha256_file(path) != digest:
        raise ValueError("Stale locked source: PDF hash does not match source_manifest.json")
    expected_bytes = data.get("locked_pdf_bytes")
    actual_bytes = path.stat().st_size
    if isinstance(expected_bytes, int) and not isinstance(expected_bytes, bool) and actual_bytes != expected_bytes:
        raise ValueError("Stale locked source: PDF byte count does not match source_manifest.json")
    return {"path": path.relative_to(project.resolve()).as_posix(), "sha256": digest, "bytes": actual_bytes}


def resolve_build_metadata(args, md: Path, project: Path) -> dict:
    config_path = Path(args.meta_json).resolve() if getattr(args, "meta_json", None) else None
    config = load_json(config_path) if config_path else {}
    allowed = {"author", "subject", "version", "date", "subtitle", "cover_title", "profile", "badge", "badge_provenance", "verification_json", "ocr_route"}
    unknown = set(config) - allowed
    if unknown:
        raise ValueError(f"Unknown metadata keys: {', '.join(sorted(unknown))}")
    metadata = {"title": args.book, "author": "", "subject": "", "version": "", "date": "",
                "subtitle": "重排样页审阅版", "profile": "default", **config}
    for field in allowed:
        value = getattr(args, field, None)
        if value is not None:
            metadata[field] = value
    cover_title = metadata.pop("cover_title", None)
    if cover_title is not None:
        if not isinstance(cover_title, str):
            raise ValueError("Metadata values must be strings")
        if cover_title.strip():
            metadata["title"] = cover_title.strip()
    if any(not isinstance(value, str) for value in metadata.values()):
        raise ValueError("Metadata values must be strings")
    if metadata["profile"] not in {"default", "question-bank"}:
        raise ValueError("profile must be default or question-bank")
    verification = {"status": "not_run", "basis": "no_verified_cross_source_evidence"}
    evidence_path = metadata.pop("verification_json", None)
    if evidence_path:
        evidence_path = Path(evidence_path)
        if not evidence_path.is_absolute():
            base = config_path.parent if config_path and getattr(args, "verification_json", None) is None else Path.cwd()
            evidence_path = base / evidence_path
        evidence_path = evidence_path.resolve()
        evidence = load_json(evidence_path)
        engines = (evidence.get("primary_engine"), evidence.get("verifier_engine"))
        verified = (evidence.get("status") == "pass" and evidence.get("mode") == "cross-source"
                    and evidence.get("independent") is True and all(isinstance(e, str) and e.strip() for e in engines)
                    and engines[0].strip().casefold() != engines[1].strip().casefold()
                    and evidence.get("source_md_sha256") == sha256_file(md)
                    and evidence.get("book") == args.book and evidence.get("version", "") == metadata["version"]
                    and evidence.get("scope") in {"document", "sample"}
                    and isinstance(evidence.get("provenance"), str) and bool(evidence["provenance"].strip()))
        if not verified:
            raise ValueError("Verification evidence is not passing, independent, provenance-backed or bound to this Markdown/book/version")
        verification = {"status": "pass", "basis": "cross_source_evidence", "scope": evidence["scope"],
                        "evidence_sha256": sha256_file(evidence_path), "provenance": evidence["provenance"],
                        "primary_engine": engines[0], "verifier_engine": engines[1]}
    badge = metadata.get("badge")
    provenance = metadata.pop("badge_provenance", "").strip()
    if badge is not None:
        if not provenance:
            raise ValueError("An explicit --badge/config badge requires --badge-provenance (review record or reason)")
        verification = {**verification, "badge_override": True, "override_provenance": provenance}
    else:
        badge = ("已通过异源校验" if verification.get("scope") == "document" else "已通过异源抽检") if verification["status"] == "pass" else (
            "仅本地单路待复核" if metadata.get("ocr_route") in {"local", "b2"} else "待核验")
    metadata["badge"] = badge
    metadata["verification"] = verification
    metadata["book_id"] = args.book
    return metadata


def make_build_binding(project: Path, md: Path, pdf: Path, metadata: dict) -> dict:
    source = locked_source(project)
    stable_book = metadata.get("book_id") or metadata["title"]
    return {"book": stable_book, "display_title": metadata["title"], "version": metadata["version"],
            "source_pdf": source, "source_md": {"path": md.relative_to(project).as_posix(), "sha256": sha256_file(md)} if md.is_relative_to(project) else None,
            "pdf_sha256": sha256_file(pdf)}

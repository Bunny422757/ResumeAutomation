import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path
from threading import Lock

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .coverage import source_coverage
from .extraction import load_source_with_docling
from .paths import INPUT_DIR, LEGACY_INPUT_DIR, MASTER_TEMPLATE, OUTPUT_DIR, resolve_input_path
from .pipeline import build_graph, verify
from .schema import CoforgeResumeSchema
from .studio.config import FORMATS
from .studio.directory import convert_directory
from .studio.uploads import BatchError
from .template_registry import (
    DEFAULT_TEMPLATE_ID,
    TEMPLATE2_ID,
    TEMPLATE_REGISTRY,
    canonical_id,
    get_template,
)


def discover(folder):
    folder = resolve_input_path(folder)
    extensions = FORMATS
    if folder.is_file():
        if folder.name.startswith("~$") or folder.suffix.lower() not in extensions:
            raise ValueError(f"Unsupported resume: {folder.name}. Supported extensions: {', '.join(sorted(extensions))}.")
        return [folder]
    if folder.resolve() == INPUT_DIR.resolve() and not folder.exists() and LEGACY_INPUT_DIR.is_dir():
        folder = LEGACY_INPUT_DIR
    if not folder.is_dir():
        raise ValueError(f"Input file or directory does not exist: {folder}")
    folders = [folder]
    if folder.resolve() == LEGACY_INPUT_DIR.resolve() and INPUT_DIR.is_dir():
        folders.insert(0, INPUT_DIR)
    elif folder.resolve() == INPUT_DIR.resolve() and LEGACY_INPUT_DIR.is_dir():
        folders.append(LEGACY_INPUT_DIR)
    return sorted(
        p for source in folders for p in source.iterdir()
        if p.is_file() and not p.name.startswith("~$") and p.suffix.lower() in extensions
    )


# Identical files in concurrent batch slots share one checkpoint and output.
_thread_locks = [Lock() for _ in range(64)]


def _source_digest(path: Path, template_id=DEFAULT_TEMPLATE_ID) -> str:
    digest = sha256(b"coforge-v10\0")
    if template_id == TEMPLATE2_ID:
        digest = sha256(b"coforge-universal-v6\0")
    elif template_id != DEFAULT_TEMPLATE_ID:
        # Domain-separate new layouts from every legacy v7 source digest.
        digest = sha256(b"coforge-template\0" + template_id.encode() + b"\0")
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def process(graph, path, approve_all=False, *, template_id=DEFAULT_TEMPLATE_ID):
    # Regenerate with the current extraction and layout after the format upgrade.
    template_id = canonical_id(template_id)
    get_template(template_id)
    digest = _source_digest(path, template_id)
    with _thread_locks[int(digest[:2], 16) % len(_thread_locks)]:
        return _process_thread(graph, path, approve_all, digest, template_id)


def _process_thread(graph, path, approve_all, digest, template_id):
    config = {"configurable": {"thread_id": digest}}
    snapshot = graph.get_state(config)
    if snapshot.values.get("extracted_data") and (
            not snapshot.values.get("overviews_checked") or "coverage_issues" not in snapshot.values):
        data = CoforgeResumeSchema.model_validate(snapshot.values["extracted_data"])
        source = load_source_with_docling(path)
        coverage = source_coverage(data, source, repair=True)
        updates = {"extracted_data": data.model_dump(), "overviews_checked": True, "coverage_issues": coverage}
        if coverage or updates["extracted_data"] != snapshot.values["extracted_data"] or snapshot.next:
            updates["flagged_issues"] = verify(data, source, coverage, unsupported=coverage)
            graph.update_state(config, updates, as_node="extract")
        else:
            graph.update_state(config, {**updates, "validation_passed": True}, as_node="review")
        snapshot = graph.get_state(config)
    if snapshot.interrupts:
        result = {"__interrupt__": snapshot.interrupts}
    elif snapshot.next:
        result = graph.invoke(None, config)
    elif (snapshot.values and Path(snapshot.values["output_docx_path"]).is_file()
          and (not get_template(template_id).evidence_mapper or Path(snapshot.values["output_pdf_path"]).is_file())):
        return f"Generated {snapshot.values['output_docx_path']}"
    elif snapshot.values:
        # Re-render a removed output from the approved checkpoint.
        graph.update_state(config, {"validation_passed": True}, as_node="review")
        result = graph.invoke(None, config)
    else:
        result = graph.invoke({"file_path": str(path.resolve()), "template_id": template_id}, config)
    if result.get("__interrupt__"):
        if not approve_all or result["__interrupt__"][0].value.get("coverage_issues"):
            return f"Review {digest}"
        result = graph.invoke(Command(resume={"approved": True}), config)
        if result.get("__interrupt__"):
            return f"Review {digest}"
    return f"Generated {result['output_docx_path']}"


def main():
    parser = argparse.ArgumentParser(description="Generate or review Coforge resumes")
    parser.add_argument("--inputs", type=Path, default=INPUT_DIR,
                        help="Resume file or directory (default: local_data/incoming)")
    parser.add_argument("--template", type=Path, default=MASTER_TEMPLATE)
    parser.add_argument("--template-id", type=canonical_id, choices=tuple(TEMPLATE_REGISTRY),
                        default=DEFAULT_TEMPLATE_ID, help="Registered layout (default: template1)")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--workers", type=int, default=3)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show", metavar="THREAD_ID")
    mode.add_argument("--approve", metavar="THREAD_ID")
    mode.add_argument("--approve-all", action="store_true",
                      help="Approve routine review flags. Detected source omissions require a corrected payload.")
    parser.add_argument("--corrected", type=Path, help="Reviewed resume payload JSON for --approve")
    args = parser.parse_args()
    if args.workers < 1 or (args.corrected and not args.approve):
        parser.error("Use positive --workers and use --corrected only with --approve.")
    thread = args.show or args.approve
    if not thread:
        try:
            files = discover(args.inputs)
            if not resolve_input_path(args.inputs).is_file():
                print(f"Generated {convert_directory(files, args.output, args.template, args.workers, args.template_id)}")
                return 0
        except (ValueError, BatchError) as exc:
            parser.error(str(exc))
    args.output.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(args.output / "checkpoints.sqlite")) as saver:
        graph = build_graph(saver, args.template, args.output, automatic=not thread)
        if not thread:
            try:
                status = process(graph, files[0], args.approve_all, template_id=args.template_id)
                print(status)
                return int(args.approve_all and status.startswith("Review "))
            except Exception as exc:
                print(f"Conversion failed ({type(exc).__name__}).", file=sys.stderr)
                return 1
        config = {"configurable": {"thread_id": thread}}
        pending = graph.get_state(config).interrupts
        if not pending:
            parser.error("No pending review for this thread.")
        if args.show:
            print(json.dumps(pending[0].value, indent=2))
            return 0
        decision = {"approved": True}
        if args.corrected:
            raw = args.corrected.read_text(encoding="utf-8-sig")
            decision["corrected_payload"] = (json.loads(raw) if "source_records" in pending[0].value
                                             else CoforgeResumeSchema.model_validate_json(raw).model_dump())
        result = graph.invoke(Command(resume=decision), config)
        if result.get("__interrupt__"):
            print(json.dumps(result["__interrupt__"][0].value, indent=2))
            return 1
        print(result["output_docx_path"])
        return 0


if __name__ == "__main__":
    sys.exit(main())

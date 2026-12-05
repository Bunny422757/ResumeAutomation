"""Single-file conversion graph with persisted review, correction and publication steps."""

from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver

# pyrefly: ignore[missing-import]
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .coverage import source_coverage
from .extraction import SourceDocument, extract_source, load_source_with_docling
from .paths import OUTPUT_DIR
from .preparation import prepare_resume
from .schema import CoforgeResumeSchema
from .template2.flow import corrected_records, mapping_node, publish_pair, review_correction
from .template_registry import DEFAULT_TEMPLATE_ID, TEMPLATE2_ID, canonical_id, get_template
from .validation import verify


class OrchestrationState(TypedDict, total=False):
    file_path: str
    template_id: str
    extracted_data: dict
    flagged_issues: list[str]
    validation_passed: bool
    output_docx_path: str
    output_pdf_path: str
    source_records: list[dict]
    reviewed_source_text: str
    overviews_checked: bool
    coverage_issues: list[str]
    additional_details: list[str]


def build_graph(checkpointer=None, template_path=None, output_dir=OUTPUT_DIR, extractor=extract_source, *, automatic=False):
    def extraction(state):
        get_template(state.get("template_id", DEFAULT_TEMPLATE_ID))
        path = Path(state["file_path"])
        if automatic:
            from .studio.sources import load_source

            source = load_source(path.suffix.lower(), path.read_bytes())
            data, details, warnings = prepare_resume(source, extractor)
            return {"extracted_data": data.model_dump(), "flagged_issues": warnings, "coverage_issues": [],
                    "overviews_checked": True, "additional_details": details}
        source = load_source_with_docling(path)
        return extract_fields(source)

    def extract_fields(source):
        data = CoforgeResumeSchema.model_validate(extractor(source))
        coverage = source_coverage(data, source, repair=True)
        issues = verify(data, source, coverage, unsupported=coverage)
        return {
            "extracted_data": data.model_dump(),
            "flagged_issues": issues,
            "coverage_issues": coverage,
            "overviews_checked": True,
        }

    def verification(state):
        return {"validation_passed": (automatic and "additional_details" in state) or not state["flagged_issues"]}

    def review(state):
        evidence = {"source_records": state["source_records"]} if state.get("source_records") else {}
        decision = interrupt(
            {
                "file": state["file_path"],
                "issues": state["flagged_issues"],
                "coverage_issues": state.get("coverage_issues", []),
                "payload": state["extracted_data"],
                **evidence,
            }
        )
        if not isinstance(decision, dict) or decision.get("approved") is not True:
            raise ValueError("Explicit review approval required.")
        if get_template(state.get("template_id", DEFAULT_TEMPLATE_ID)).evidence_mapper:
            return review_correction(state, decision)
        if state.get("source_records") and canonical_id(state["template_id"]) == TEMPLATE2_ID:
            # Resume pending reviews created by the previous local evidence mapper.
            records = corrected_records(state, decision)
            source = SourceDocument("\n".join(record.text for record in records), [])
            fields = extract_fields(source)
            return {
                **fields,
                "source_records": [],
                "reviewed_source_text": source.text,
                "validation_passed": not fields["flagged_issues"],
            }
        reviewed = CoforgeResumeSchema.model_validate(
            decision.get("corrected_payload", state["extracted_data"])
        )
        source = (
            SourceDocument(state["reviewed_source_text"], [])
            if state.get("reviewed_source_text")
            else load_source_with_docling(Path(state["file_path"]))
        )
        coverage = source_coverage(reviewed, source)
        verify(reviewed, source, coverage, unsupported=coverage)
        return {
            "extracted_data": reviewed.model_dump(),
            "validation_passed": not coverage,
            "coverage_issues": coverage,
            "flagged_issues": coverage or state["flagged_issues"],
        }

    def generate(state, config):
        if state.get("coverage_issues"):
            raise ValueError("Resolve the reported source discrepancies before generating the document.")
        selected_id = canonical_id(state.get("template_id", DEFAULT_TEMPLATE_ID))
        template = get_template(selected_id)
        thread_id = config["configurable"]["thread_id"]
        folder_name = sha256(thread_id.encode()).hexdigest()[:16]
        output_folder = Path(output_dir).resolve() / folder_name
        if template.evidence_mapper:
            return publish_pair(template, state["extracted_data"], output_folder)
        data = CoforgeResumeSchema.model_validate(state["extracted_data"])
        master = template_path if selected_id == DEFAULT_TEMPLATE_ID else None
        document = template.write(data, output_folder, master=master, additional_details=state.get("additional_details", ()))
        if template.export_cli_pdf:
            from .studio.conversion import optional_preview

            preview = optional_preview(document, document.parent)
            return {"output_docx_path": str(document), "output_pdf_path": str(preview) if preview else ""}
        return {"output_docx_path": str(document)}

    def first_node(state):
        selected = get_template(state.get("template_id", DEFAULT_TEMPLATE_ID))
        return "map_template2" if selected.evidence_mapper else "extract"

    def next_after_validation(state):
        return "generate" if state["validation_passed"] else "review"

    graph = StateGraph(OrchestrationState)
    graph.add_node("extract", extraction)
    graph.add_node("verify", verification)
    graph.add_node("review", review)
    graph.add_node("generate", generate)
    graph.add_node("map_template2", mapping_node)
    graph.add_conditional_edges(START, first_node, ["map_template2", "extract"])
    graph.add_edge("map_template2", "verify")
    graph.add_edge("extract", "verify")
    graph.add_conditional_edges("verify", next_after_validation, ["review", "generate"])
    graph.add_conditional_edges("review", next_after_validation, ["generate", "review"])
    graph.add_edge("generate", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())

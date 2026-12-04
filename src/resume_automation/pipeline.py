from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver

# pyrefly: ignore[missing-import]
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .coverage import source_coverage
from .extraction import extract_source, load_source_with_docling
from .paths import OUTPUT_DIR
from .schema import CoforgeResumeSchema
from .template2.flow import mapping_node, publish_pair, review_correction
from .template_registry import DEFAULT_TEMPLATE_ID, canonical_id, get_template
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
    overviews_checked: bool
    coverage_issues: list[str]


def build_graph(checkpointer=None, template_path=None,
                output_dir=OUTPUT_DIR, extractor=extract_source):
    def extraction(state):
        get_template(state.get("template_id", DEFAULT_TEMPLATE_ID))
        source = load_source_with_docling(Path(state["file_path"]))
        data = CoforgeResumeSchema.model_validate(extractor(source))
        coverage = source_coverage(data, source, repair=True)
        return {"extracted_data": data.model_dump(), "flagged_issues": verify(data, source, coverage),
                "coverage_issues": coverage, "overviews_checked": True}

    def verification(state):
        return {"validation_passed": not state["flagged_issues"]}

    def review(state):
        evidence = {"source_records": state["source_records"]} if state.get("source_records") else {}
        decision = interrupt({"file": state["file_path"], "issues": state["flagged_issues"],
                              "coverage_issues": state.get("coverage_issues", []),
                              "payload": state["extracted_data"], **evidence})
        if not isinstance(decision, dict) or decision.get("approved") is not True:
            raise ValueError("Explicit review approval required.")
        if get_template(state.get("template_id", DEFAULT_TEMPLATE_ID)).evidence_mapper:
            return review_correction(state, decision)
        reviewed = CoforgeResumeSchema.model_validate(decision.get("corrected_payload", state["extracted_data"]))
        coverage = state.get("coverage_issues", [])
        if "corrected_payload" in decision or "coverage_issues" not in state:
            source = load_source_with_docling(Path(state["file_path"]))
            coverage = source_coverage(reviewed, source)
        return {"extracted_data": reviewed.model_dump(), "validation_passed": not coverage,
                "coverage_issues": coverage, "flagged_issues": coverage or state["flagged_issues"]}

    def generate(state, config):
        if state.get("coverage_issues"):
            raise ValueError("Resolve the reported source omissions before generating the document.")
        selected_id = canonical_id(state.get("template_id", DEFAULT_TEMPLATE_ID))
        template = get_template(selected_id)
        key = sha256(config["configurable"]["thread_id"].encode()).hexdigest()[:16]
        if template.evidence_mapper:
            return publish_pair(template, state["extracted_data"], Path(output_dir).resolve() / key)
        data = CoforgeResumeSchema.model_validate(state["extracted_data"])
        master = template_path if selected_id == DEFAULT_TEMPLATE_ID else None
        dest = template.write(data, Path(output_dir).resolve() / key, master=master)
        return {"output_docx_path": str(dest)}

    graph = StateGraph(OrchestrationState)
    for name, node in [("extract", extraction), ("verify", verification),
                       ("review", review), ("generate", generate)]:
        graph.add_node(name, node)
    graph.add_node("map_template2", mapping_node)
    def first_node(state):
        selected = get_template(state.get("template_id", DEFAULT_TEMPLATE_ID))
        return "map_template2" if selected.evidence_mapper else "extract"

    graph.add_conditional_edges(START, first_node, ["map_template2", "extract"])
    graph.add_edge("map_template2", "verify")
    graph.add_edge("extract", "verify")
    graph.add_conditional_edges("verify", lambda s: "generate" if s["validation_passed"] else "review",
                                ["review", "generate"])
    graph.add_conditional_edges("review", lambda s: "generate" if s["validation_passed"] else "review",
                                ["generate", "review"])
    graph.add_edge("generate", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())

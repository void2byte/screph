"""Curated demonstrations for the topics of the built-in documentation."""

from .data import DocPage


# Generated desktop-section-N anchors are positional. Match the canonical
# English heading instead, then use the actual section/anchor in this snapshot.
# A renamed or missing heading has no recommendation until it is reviewed.
DOCUMENTATION_DEMONSTRATIONS = {
    "index": {
        None: ("demo.program-overview", "demo.guided-tour", "demo.applied-workspace"),
        "First project": ("demo.canvas-project", "demo.applied-coins", "demo.guided-tour"),
        "Setup and help": ("demo.setup-models-accounts", "demo.applied-workspace", "demo.context-feedback"),
        "Core concepts": ("demo.program-overview",),
    },
    "getting_started": {
        None: ("demo.program-overview", "demo.canvas-project", "demo.setup-models-accounts"),
        "Mode and task": ("demo.documentation-surfaces",),
        "Workspace window and new project": ("demo.program-overview", "demo.documentation-surfaces", "demo.canvas-project"),
        "First area and object properties": ("demo.canvas-project", "demo.applied-coins"),
        "One operation and a result check": ("demo.processing-panel", "demo.cv-methods"),
        "Next task route": ("demo.setup-models-accounts", "demo.agent-skills", "demo.applied-workspace"),
    },
    "program_modes": {
        None: ("demo.documentation-surfaces",),
        "Available modes": ("demo.documentation-surfaces",),
        "General": ("demo.program-overview",),
        "Switching mode": ("demo.documentation-surfaces",),
    },
    "capture_manual": {
        None: ("demo.applied-capture", "demo.video-import", "demo.screen-capture"),
        "Supported sources": ("demo.applied-capture", "demo.video-import"),
        "Recording Modes": ("demo.screen-capture", "demo.applied-capture"),
        "Timeline": ("demo.applied-capture", "demo.video-import", "demo.screen-capture-codex"),
        "Before annotation": ("demo.video-import", "demo.canvas-project"),
    },
    "user_manual": {
        None: ("demo.canvas-project", "demo.canvas-multiselect", "demo.applied-coins"),
        "Selector workspace": ("demo.documentation-surfaces", "demo.canvas-project"),
        "Creating and editing elements": (
            "demo.canvas-project", "demo.canvas-multiselect", "demo.canvas-profile-screph",
        ),
        "Features and regions of interest": ("demo.canvas-project", "demo.applied-coins"),
        "Relationships and groups": ("demo.canvas-project", "demo.canvas-multiselect"),
        "Text and voice descriptions": ("demo.canvas-project", "demo.setup-models-accounts"),
        "Multiple views and image analysis": ("demo.canvas-comparison", "demo.applied-document"),
        "History of changes": ("demo.canvas-multiselect", "demo.documentation-surfaces"),
        "Saving and Loading": ("demo.canvas-project", "demo.applied-coins"),
        "Computer vision": ("demo.processing-panel", "demo.cv-pipeline", "demo.applied-color"),
        "External agents over MCP": ("demo.mcp-practice",),
        "Screph Code": ("demo.applied-code", "demo.project-code", "demo.agent-skills"),
    },
    "cv_gui_manual": {
        None: ("demo.processing-panel", "demo.cv-methods", "demo.cv-pipeline"),
        "From annotating an example to running a program": ("demo.processing-panel", "demo.cv-methods"),
        "Source and area of interest": ("demo.canvas-project", "demo.applied-document"),
        "Operation categories": ("demo.cv-methods", "demo.cv-code-method", "demo.cv-ai-method"),
        "One operation": (
            "demo.cv-methods", "demo.cv-lighting", "demo.cv-practice-edges",
            "demo.cv-practice-color", "demo.cv-practice-threshold",
        ),
        "Processing chain": ("demo.cv-pipeline", "demo.applied-color"),
        "Processing graph": ("demo.cv-graph", "demo.cv-pipeline", "demo.processing-panel", "demo.documentation-surfaces"),
        "Preview, save and apply": ("demo.processing-panel", "demo.canvas-comparison", "demo.cv-methods"),
        "Reviewing the proposed change": ("demo.applied-color", "demo.applied-document", "demo.cv-lighting"),
        "Models and dependencies": ("demo.setup-models-accounts",),
    },
}


def demonstrations_for_topic(page: DocPage, anchor: str | None) -> tuple[str, ...]:
    """Resolve only existing sections, including capability-filtered pages."""
    topics = DOCUMENTATION_DEMONSTRATIONS.get(page.key, {})
    if anchor is None:
        return topics.get(None, ())
    section = next((section for section in page.sections if section.anchor == anchor), None)
    return topics.get(section.titles.get("en"), ()) if section is not None else ()

"""Pure project-file category policy shared by settings and runtime owners."""

PROJECT_FILE_CATEGORIES = (
    "project_document", "images", "cv_results", "cv_code", "guides",
    "models", "runtime", "task_context",
)


def normalize_project_file_policy(value):
    if not isinstance(value, dict) or set(value) != {"copy_categories"}:
        raise ValueError("project file policy must contain only copy_categories")
    categories = value["copy_categories"]
    if (not isinstance(categories, (list, tuple))
            or any(not isinstance(item, str) or item not in PROJECT_FILE_CATEGORIES for item in categories)
            or len(categories) != len(set(categories))):
        raise ValueError("project file policy contains unknown or duplicate categories")
    return {"copy_categories": [item for item in PROJECT_FILE_CATEGORIES if item in categories]}


def all_project_file_policy():
    return {"copy_categories": list(PROJECT_FILE_CATEGORIES)}


def project_resource_category(role: str, media_type: str = "") -> str:
    if role == "authoring_guide":
        return "guides"
    if role.startswith("ml_model_"):
        return "models"
    if role.startswith("cv_code_") or role == "cv_method_code":
        return "cv_code"
    if role.startswith("cv_result_"):
        return "cv_results"
    if role in {"source_visual_evidence", "element_visual_evidence", "cv_reference_image", "cv_artifact"}:
        return "images" if (media_type.startswith("image/") or media_type == "application/vnd.screph.image-view+json") else "cv_results"
    if role in {"project_runtime_environment", "runtime_dependency_source", "python_environment_contract", "ros_program_contract",
                "project_cv_runtime_contract"}:
        return "runtime"
    if role.startswith("agent_document_"):
        return "project_document"
    return "task_context"

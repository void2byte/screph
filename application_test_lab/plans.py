"""One validated run-plan contract for the panel, CLI and live server."""

from dataclasses import asdict, dataclass, field
from pathlib import Path
import json

from .catalog import scenario_catalog
from .model_budget import ModelLimits

PLAN_FORMAT = "screph.application-test-plan.v1"
PROFILE_IDS = ("quick", "canvas", "reliability", "stress", "external", "ml", "ml-runtime", "all", "none")


def profile_scenarios(profile: str) -> tuple[str, ...]:
    if profile not in PROFILE_IDS:
        raise ValueError(f"Unknown test profile: {profile}")
    definitions = scenario_catalog()
    if profile == "none":
        return ()
    if profile == "all":
        return tuple(item.scenario_id for item in definitions)
    if profile == "quick":
        return tuple(item.scenario_id for item in definitions if item.default_selected)
    if profile == "canvas":
        return tuple(item.scenario_id for item in definitions if item.group == "Canvas")
    if profile in {"reliability", "stress", "external"}:
        return tuple(item.scenario_id for item in definitions if item.group.lower() == profile)
    if profile == "ml-runtime":
        return ("app.startup.composition", "selector.canvas.contract", "learning.training-candidate.automation-runtime")
    return tuple(
        item.scenario_id for item in definitions
        if item.scenario_id.startswith("learning.")
        or item.scenario_id in {"app.startup.composition", "selector.canvas.contract"}
    )


@dataclass(frozen=True)
class RunPlan:
    scenario_ids: tuple[str, ...]
    parameters: dict[str, dict] = field(default_factory=dict)
    repetitions: int = 1
    timeout_multiplier: int = 3
    stop_on_failure: bool = False
    model_limits: ModelLimits = field(default_factory=ModelLimits)

    def validated(self) -> "RunPlan":
        definitions = {item.scenario_id: item for item in scenario_catalog()}
        ids = self.scenario_ids
        if not isinstance(ids, (list, tuple)) or not ids or any(type(item) is not str for item in ids) or len(set(ids)) != len(ids):
            raise ValueError("Test plan requires unique non-empty scenario IDs")
        unknown = set(ids).difference(definitions)
        if unknown:
            raise ValueError("Unknown test scenarios: " + ", ".join(sorted(unknown)))
        if type(self.repetitions) is not int or not 1 <= self.repetitions <= 20:
            raise ValueError("Repetitions must be between 1 and 20")
        if type(self.timeout_multiplier) is not int or not 1 <= self.timeout_multiplier <= 10:
            raise ValueError("Timeout multiplier must be between 1 and 10")
        if type(self.stop_on_failure) is not bool:
            raise ValueError("stop_on_failure must be a boolean")
        if not isinstance(self.parameters, dict) or set(self.parameters).difference(ids):
            raise ValueError("Parameters must belong to selected scenarios")
        parameters = {}
        for scenario_id in ids:
            supplied = self.parameters.get(scenario_id, {})
            fields = {field.name: field for field in definitions[scenario_id].parameters}
            if not isinstance(supplied, dict) or set(supplied).difference(fields):
                raise ValueError(f"Unknown parameters for {scenario_id}")
            parameters[scenario_id] = {
                name: spec.validate(supplied.get(name, spec.default))
                for name, spec in fields.items()
            }
            if parameters[scenario_id].get("demo_script"):
                from .demo_authoring import validated_parameter
                validated_parameter(parameters[scenario_id]["demo_script"], scenario_id)
        # The same bound applies before serializing to the live IPC boundary.
        if len(json.dumps(parameters, ensure_ascii=True).encode()) > 768_000:
            raise ValueError("Суммарный размер правок плана превышает 768 КБ; разделите план")
        return RunPlan(tuple(ids), parameters, self.repetitions, self.timeout_multiplier, self.stop_on_failure,
                       self.model_limits.validated())

    def to_document(self) -> dict:
        return {
            "format": PLAN_FORMAT,
            "scenario_ids": list(self.scenario_ids),
            "parameters": {key: dict(value) for key, value in self.parameters.items()},
            "repetitions": self.repetitions,
            "timeout_multiplier": self.timeout_multiplier,
            "stop_on_failure": self.stop_on_failure,
            "model_limits": asdict(self.model_limits),
        }

    @classmethod
    def from_document(cls, value: object) -> "RunPlan":
        if not isinstance(value, dict) or value.get("format") != PLAN_FORMAT:
            raise ValueError("Unsupported test-plan format")
        if set(value).difference({"format", "scenario_ids", "parameters", "repetitions", "timeout_multiplier", "stop_on_failure", "model_limits"}):
            raise ValueError("Unknown test-plan fields")
        ids = value.get("scenario_ids")
        if not isinstance(ids, list) or any(type(item) is not str for item in ids):
            raise ValueError("scenario_ids must be an array of strings")
        return cls(
            tuple(ids), value.get("parameters", {}), value.get("repetitions", 1),
            value.get("timeout_multiplier", 3), value.get("stop_on_failure", False),
            ModelLimits.from_document(value.get("model_limits", {})),
        ).validated()

    @classmethod
    def load(cls, path: Path) -> "RunPlan":
        return cls.from_document(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        from .reports import write_document

        write_document(path, self.validated().to_document())

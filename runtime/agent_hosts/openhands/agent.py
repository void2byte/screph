"""Explicit tool composition for surfaces that cannot inherit ambient SDK tools."""

from pathlib import Path

from openhands.sdk.agent import agent as sdk_agent
from openhands.sdk.agent.agent import Agent
from openhands.sdk.tool import BUILT_IN_TOOL_CLASSES


class ExplicitToolsAgent(Agent):
    """Keep the SDK's prompt and dispatch map within the caller's finite specs.

    SDK 1.47 auto-attaches VisionInspect from user profiles after its regex
    filter. The public tools_map boundary covers both LLM schemas and execution.
    This top-level class also preserves the SDK's native type check on resume.
    """

    @property
    def prompt_dir(self) -> str:
        # Only tool composition is specialized; keep the SDK's native prompt
        # templates and presets instead of resolving beside this subclass.
        return str(Path(sdk_agent.__file__).parent / "prompts")

    @property
    def tools_map(self):
        allowed = {tool.name for tool in self.tools}
        allowed.update(BUILT_IN_TOOL_CLASSES[name].name for name in self.include_default_tools)
        return {name: tool for name, tool in super().tools_map.items() if name in allowed}

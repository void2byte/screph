"""Reusable Screph character. Importing this package creates no application."""
from .brand_robot import BrandRobot
from .agent_effects import AgentEffectTarget, preview_board
from .agent_performance import ContactGestures, MonitorPerformance
from .robot_actor import RobotActor
from .movement_settings import MovementSettings
from .presentation.host import PresentationHost
from .skits.sight import Sight

CHARACTER_NAME = "Скреп"

__all__ = ["BrandRobot", "RobotActor", "MovementSettings", "PresentationHost",
           "AgentEffectTarget", "preview_board", "ContactGestures", "MonitorPerformance", "Sight", "CHARACTER_NAME"]

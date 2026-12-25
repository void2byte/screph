"""Reusable Screph character. Importing this package creates no application."""
from .brand_robot import BrandRobot
from .robot_actor import RobotActor
from .movement_settings import MovementSettings
from .presentation.host import PresentationHost

CHARACTER_NAME = "Скреп"

__all__ = ["BrandRobot", "RobotActor", "MovementSettings", "PresentationHost", "CHARACTER_NAME"]

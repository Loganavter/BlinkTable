"""Re-export the canonical toolkit navigation API."""

from sli_ui_toolkit.managers import (
    ControlCapability,
    NavigationControl,
    NavigationManager,
    NavigationNode,
    NavigationRegion,
    declare_control_capabilities,
)

__all__ = [
    "ControlCapability",
    "NavigationControl",
    "NavigationManager",
    "NavigationNode",
    "NavigationRegion",
    "declare_control_capabilities",
]

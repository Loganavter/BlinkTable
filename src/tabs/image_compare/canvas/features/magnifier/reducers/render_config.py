from __future__ import annotations

from core.state_management.action_base import Action


def reduce_magnifier_render_config(config, action: Action):
    """Magnifier owns no render-config actions; the main filter is the only one."""
    return config

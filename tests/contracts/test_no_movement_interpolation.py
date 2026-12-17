"""The movement-only interpolation mechanism is gone end to end.

One interpolation filter is the contract: the loupe must not carry hidden
movement-only state, actions, capability aliases, settings plumbing or
render-config fields that can change the sampled filter while moving.
"""

from __future__ import annotations

from pathlib import Path

from core.store_viewport import RenderConfig

from ._framework import SRC, iter_py, rel

_FORBIDDEN_TOKENS = (
    "movement_interpolation_method",
    "SetMovementInterpolationMethodAction",
    "SetMagnifierMovementInterpolationMethodAction",
    "set_movement_interpolation",
    "SET_MOVEMENT_INTERPOLATION_METHOD",
    "SET_MAGNIFIER_MOVEMENT_INTERPOLATION_METHOD",
    "magnifier_interpolation_method",
    "combo_mag_interp",
)


def test_no_movement_only_interpolation_mechanism_in_src():
    offenders: list[str] = []
    for path in iter_py(SRC):
        rel_path = rel(path)
        if "tests" in Path(rel_path).parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for token in _FORBIDDEN_TOKENS:
            if token in text:
                offenders.append(f"{rel(path)}: {token}")
    assert not offenders, (
        "movement-only interpolation mechanism must stay removed:\n  "
        + "\n  ".join(offenders)
    )


def test_render_config_has_only_the_main_interpolation_method():
    config = RenderConfig()
    assert config.interpolation_method == "NEAREST"
    assert not hasattr(config, "movement_interpolation_method")
    assert not hasattr(config, "interactive_movement_interpolation_method")
    assert not hasattr(config, "zoom_interpolation_method")
    payload = config.to_dict()
    assert "movement_interpolation_method" not in payload
    assert "interactive_movement_interpolation_method" not in payload

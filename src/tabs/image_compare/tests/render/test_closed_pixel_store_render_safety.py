"""A closed TiledPixelStore shared through the pixel registry must never raise
out of LOD key resolution / commit on the render path.

Shared-registry views carry the same image uid as the open base entry (pyramid
dedupe).  Closing one view (slot replace, cache eviction, tab switch) leaves
the uid's pyramid valid because another object with that uid is still open;
``resolve_lod_texture_keys`` then saw ``pyramid.valid`` and read
``source.size`` on the closed view, raising ``RuntimeError("TiledPixelStore is
closed")`` inside ``QRhiWidget::render``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from engine.cache.image_identity import image_uid
from engine.store import pyramid_registry, shared_pixel_registry
from engine.store.tiled_pixel_store import TiledPixelStore
from tabs.image_compare.canvas.rhi_renderer.residency import (
    _pil_image_for_texture_key,
    resolve_lod_texture_keys,
)
from tabs.image_compare.canvas.rhi_renderer.use_cases.lod_commit import (
    commit_lod_keys,
)


@pytest.fixture(autouse=True)
def _clean_registries():
    pyramid_registry.clear()
    shared_pixel_registry.clear()
    yield
    pyramid_registry.clear()
    shared_pixel_registry.clear()


def _base_image():
    return SimpleNamespace(
        zoom=1.0,
        pan_offset_x=0.0,
        pan_offset_y=0.0,
        letterbox1=(0.0, 0.0, 1.0, 1.0),
        letterbox2=(0.0, 0.0, 1.0, 1.0),
    )


def _closed_view_with_live_shared_pyramid(tmp_path):
    path = tmp_path / "shared.png"
    Image.new("RGBA", (64, 48), "red").save(path)
    base = TiledPixelStore.from_path(str(path))
    handle = shared_pixel_registry.publish(str(path), base)
    assert handle is not None
    live_view = handle.store
    other = shared_pixel_registry.acquire(str(path))
    assert other is not None
    dead_view = other.store
    assert image_uid(dead_view) == image_uid(live_view)
    pyramid = pyramid_registry.ensure_pyramid(live_view)
    assert pyramid is not None
    pyramid.build_all()
    dead_view.close()
    assert dead_view.is_open is False
    assert live_view.is_open is True
    assert pyramid_registry.pyramid_for(dead_view) is pyramid
    return dead_view, live_view


def test_resolve_lod_texture_keys_skips_a_closed_shared_view(tmp_path):
    dead_view, live_view = _closed_view_with_live_shared_pyramid(tmp_path)

    keys = resolve_lod_texture_keys(
        ("source_0", "source_1"),
        (dead_view, live_view),
        _base_image(),
        (1000.0, 1000.0),
    )

    assert keys[0] == "source_0", (
        "a closed pixel store must stay on its bare key, not be resolved as "
        "a live pyramid source"
    )
    assert keys[1] == "source_1"


def test_commit_lod_keys_survives_a_closed_shared_view(tmp_path):
    from tabs.image_compare.canvas.rhi_renderer.renderer import RhiCanvasRenderer

    dead_view, live_view = _closed_view_with_live_shared_pyramid(tmp_path)
    renderer = RhiCanvasRenderer()

    keys, source_changed = commit_lod_keys(
        renderer,
        ("source_0", "source_1"),
        (dead_view, live_view),
        _base_image(),
        (1000.0, 1000.0),
    )

    assert keys == ("source_0", "source_1")
    assert source_changed is True


def test_level_key_lookup_refuses_a_closed_base_under_a_live_pyramid(tmp_path):
    dead_view, live_view = _closed_view_with_live_shared_pyramid(tmp_path)
    widget = SimpleNamespace(
        texture_ids=["stored_0", "stored_1"],
        _source_texture_ids=["source_0", "source_1"],
        _diff_source_texture_id="diff",
        runtime_state=SimpleNamespace(
            _stored_pil_images=[None, None],
            _source_pil_images=[dead_view, None],
            _diff_source_pil_image=None,
        ),
    )

    from engine.cache.lod import LevelKey

    assert _pil_image_for_texture_key(widget, LevelKey("source_0", 0)) is None

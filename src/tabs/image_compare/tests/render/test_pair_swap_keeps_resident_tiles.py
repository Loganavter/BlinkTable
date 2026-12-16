"""A pair swap exchanges two already-resident pictures between the two slot
keys; it must not re-register both grids empty and refill tile by tile.

``swap_current_pair`` publishes the two swapped display stores under the same
stable slot keys (``stored_0`` / ``stored_1``).  The realizer's per-key stash
recognises a same-slot swap back only on the SECOND swap: on the first swap
each incoming picture is still resident under the OTHER slot's key, which the
per-slot stash never looks at, so both keys are reset to blank grids and
re-cropped/re-uploaded under the upload budget.  A pair swap is a relabel of
resident content, not a new upload.
"""

from __future__ import annotations

from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image

from engine.store.tiled_pixel_store import TiledPixelStore
from engine.cache.tile_texture_service import TileTextureService
from tabs.image_compare.canvas.rhi_renderer.resources import RhiResources


def _tps(image: Image.Image, tmp_path) -> TiledPixelStore:
    return TiledPixelStore.from_pil(image, tmp_dir=str(tmp_path))


def _widget(stored0, stored1, update_calls: list):
    state = SimpleNamespace(
        _pending_texture_uploads=[],
        _images_uploaded=[False, False],
        _texture_upload_cache=OrderedDict(),
        _qimage_by_uid_cache=OrderedDict(),
        _stored_pil_images=[None, None],
        _stored_image_ids=None,
        _source_pil_images=[None, None],
        _source_image_ids=None,
        _source_images_ready=False,
        _shader_letterbox_mode=False,
        _letterbox_params=[None, None],
        _content_rect_px=None,
        _inner_content_rect_px=None,
        _clip_overlays_to_content_rect=False,
        _host_texture_upload_cache=None,
    )
    widget = SimpleNamespace(
        runtime_state=state,
        texture_ids=["stored_0", "stored_1"],
        _source_texture_ids=["source_0", "source_1"],
        _diff_source_texture_id="diff",
        width=lambda: 800,
        height=lambda: 600,
        update=lambda: update_calls.append(1),
    )
    from tabs.image_compare.canvas.texture_parts.base_images import upload_pil_images

    upload_pil_images(widget, stored0, stored1, shader_letterbox=True)
    return widget


def _resources():
    resources = RhiResources()
    resources.rhi = MagicMock()
    resources.textures = {}
    resources.texture_sizes = {}
    resources.upload_whole = MagicMock()
    return resources


def _base_image():
    return SimpleNamespace(
        letterbox1=(0.0, 0.0, 1.0, 1.0),
        letterbox2=(0.0, 0.0, 1.0, 1.0),
        zoom=1.0,
        pan_offset_x=0.0,
        pan_offset_y=0.0,
    )


def _resident(service, key):
    grid = service.grid_for(key)
    return {
        index
        for index in service.visible_tiles(key)
        if service.is_resident(key, index)
    }, grid


def test_first_pair_swap_keeps_both_slots_resident_without_reupload(
    tmp_path, monkeypatch
):
    from engine.cache import residency as residency_module

    monkeypatch.setattr(residency_module, "TILE_UPLOAD_BUDGET_PER_CALL", 2)

    store_a = _tps(Image.new("RGBA", (1200, 800), "red"), tmp_path)
    store_b = _tps(Image.new("RGBA", (1200, 800), "blue"), tmp_path)
    update_calls: list = []
    widget = _widget(store_a, store_b, update_calls)
    resources = _resources()
    tile_service = TileTextureService(max_tile_extent=512)
    updates = MagicMock()
    base_image = _base_image()

    for _ in range(10):
        resources.residency.realize_tile_plan(
            tile_service, widget, ("stored_0", "stored_1"), base_image, updates
        )
        res0, _ = _resident(tile_service, "stored_0")
        res1, _ = _resident(tile_service, "stored_1")
        if res0 and res1 and len(res0) == len(res1) == 6:
            break
    else:
        raise AssertionError("fixture: initial pair never became fully resident")

    res0_before, grid0_before = _resident(tile_service, "stored_0")
    res1_before, grid1_before = _resident(tile_service, "stored_1")
    slots0_before = {i: tile_service.slot_for("stored_0", i) for i in res0_before}
    slots1_before = {i: tile_service.slot_for("stored_1", i) for i in res1_before}
    assert res0_before and res1_before
    assert grid0_before is not grid1_before

    # The pair swap republishes the two already-resident stores swapped.
    from tabs.image_compare.canvas.texture_parts.base_images import upload_pil_images

    upload_pil_images(widget, store_b, store_a, shader_letterbox=True)

    uploads: list = []
    original_upload = resources.residency._upload_tile

    def _recording_upload(*args, **kwargs):
        uploads.append(args[2])
        return original_upload(*args, **kwargs)

    resources.residency._upload_tile = _recording_upload
    resources.residency.realize_tile_plan(
        tile_service, widget, ("stored_0", "stored_1"), base_image, updates
    )

    res0_after, grid0_after = _resident(tile_service, "stored_0")
    res1_after, grid1_after = _resident(tile_service, "stored_1")
    # The incoming pictures were already resident under the opposite slot key:
    # the swap must hand their grids/slots over, not reset and re-upload.
    assert uploads == [], (
        "the first pair swap re-uploaded tiles instead of exchanging the "
        "already-resident slot content"
    )
    assert res0_after == res1_before, (
        "slot 1 lost residency on the first swap (blank/partial frame)"
    )
    assert res1_after == res0_before, (
        "slot 2 lost residency on the first swap (blank/partial frame)"
    )
    assert grid0_after is grid1_before, "slot 1's grid was not handed over"
    assert grid1_after is grid0_before, "slot 2's grid was not handed over"
    assert {
        i: tile_service.slot_for("stored_0", i) for i in res0_after
    } == slots1_before
    assert {
        i: tile_service.slot_for("stored_1", i) for i in res1_after
    } == slots0_before

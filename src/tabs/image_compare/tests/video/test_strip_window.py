"""Strip window phase 1 — CPU-side contracts (no GPU, no display).

Proves the parts of ``strip_window.build_window`` that decide what the one-pass
renderer will draw, without a QRhi surface:

* one plan + one packed uniform block + one packed instance per visible block,
  and the per-tile rects tile the window target exactly (17/32/64 blocks);
* a newer window supersedes an older one and a stale/cancelled window is never
  applied (``render_window`` refuses before any GPU work);
* a block whose frame state / source pair / plan is missing becomes a
  placeholder tile of its own (fail-closed identity) and the window reports
  why — never a silent blank, never a neighbour's pixels;
* texture-array layers come from ``TileTextureService``, never ``index * 2``;
* block layout + tile size have exactly one source (the timeline layout).

The GPU exactness half is the bench's job: ``src/devtools/bench_strip_batch.py
--renderer production`` at N=2/17/32/64 on a display.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
    LAYER_PX,
    PLACEHOLDER_RGBA,
    StripBlockLayout,
    StripWindowCancelled,
    StripWindowError,
    build_window,
    cancel,
    current_generation,
    is_current,
    live_window,
    render_window,
    uniform_block_size,
)

_TILE = (160, 90)


def _plan(block: int, size=_TILE):
    """A minimal plan stand-in carrying distinct pixels per block."""
    scene = SimpleNamespace(
        split_position_visual=0.1 + 0.01 * (block % 64),
        is_horizontal=False,
        overlay_clip_rect=None,
        feature_overrides={},
        channel_mode_int=0,
        diff_mode_int=0,
    )
    return SimpleNamespace(
        render_scene=scene,
        image1=_image(block, 1, size),
        image2=_image(block, 2, size),
        canvas_w=size[0],
        canvas_h=size[1],
        fill_rgba=(0, 0, 0, 0),
        geometry_letterbox=False,
        image_is_padded_composite=False,
    )


def _image(block: int, side: int, size=_TILE):
    image = Image.new("RGBA", size, (0, 0, 0, 255))
    image.putpixel((0, 0), ((block * 7) % 256, (side * 40) % 256, 17, 255))
    return image


class _Recording:
    """Duck-typed recording: frame state + source pair per block."""

    def __init__(self, *, blocks: int = 64, no_state=(), no_source=()):
        self.layout = StripBlockLayout(
            tile_size=_TILE, fps=10.0, block_count=blocks
        )
        self.fps = 10.0
        self.block_count = blocks
        self._no_state = set(no_state)
        self._no_source = set(no_source)
        self.evaluate_calls: list[float] = []

    def evaluate_at(self, timestamp: float):
        block = int(round(float(timestamp) * 10.0))
        self.evaluate_calls.append(float(timestamp))
        if block in self._no_state:
            return None
        return SimpleNamespace(block=block, timestamp=float(timestamp))

    def images_for(self, snapshot, tile_size):
        if snapshot.block in self._no_source:
            return None
        size = (int(tile_size[0]), int(tile_size[1]))
        return (_image(snapshot.block, 1, size), _image(snapshot.block, 2, size))


def _plan_builder(snapshot, request, image1, image2):
    assert image1 is not None and image2 is not None
    surface = getattr(request, "target_surface", None)
    size = _TILE
    if surface is not None:
        size = (
            max(1, int(getattr(surface, "width", 0) or _TILE[0])),
            max(1, int(getattr(surface, "height", 0) or _TILE[1])),
        )
    return SimpleNamespace(plan=_plan(snapshot.block, size))


def _build(count: int, *, recording=None, **kwargs):
    return build_window(
        recording if recording is not None else _Recording(blocks=max(64, count)),
        0,
        count,
        _TILE[0],
        _TILE[1],
        request=SimpleNamespace(target_surface=SimpleNamespace(width=_TILE[0], height=_TILE[1])),
        plan_builder=_plan_builder,
        **kwargs,
    )


def _one_row(count: int):
    """The timeline's band geometry: every block in ONE row (cols == count)."""
    return build_window(
        _Recording(blocks=max(64, count)),
        0,
        count,
        _TILE[0],
        _TILE[1],
        request=SimpleNamespace(
            target_surface=SimpleNamespace(width=_TILE[0], height=_TILE[1])
        ),
        layout=StripBlockLayout(
            tile_size=_TILE, fps=10.0, block_count=count, cols=count
        ),
        plan_builder=_plan_builder,
    )


@pytest.mark.parametrize("count", [17, 32, 64])
def test_window_plans_each_visible_block_once(count):
    window = _build(count)

    assert window.count == count
    assert len(window.tiles) == count
    assert [tile.block for tile in window.tiles] == list(range(count))
    assert [tile.index for tile in window.tiles] == list(range(count))
    assert window.tiles[-1].block == count - 1
    assert window.last_block == count - 1
    assert all(not tile.is_placeholder for tile in window.tiles)
    assert window.placeholder_reasons == {}
    assert window.cols >= 1 and window.rows == -(-count // window.cols)
    assert (window.target_w, window.target_h) == (
        window.cols * _TILE[0],
        window.rows * _TILE[1],
    )


@pytest.mark.parametrize("count", [17, 32, 64])
def test_one_uniform_block_and_instance_per_tile(count):
    window = _build(count)
    block_size = uniform_block_size()

    assert [len(tile.uniforms) for tile in window.tiles] == [block_size] * count
    assert [len(tile.instance) for tile in window.tiles] == [len(window.tiles[0].instance)] * count
    # Distinct frame state -> distinct packed uniforms (the pass must not
    # sample one frame's split for every tile).
    assert len({tile.uniforms for tile in window.tiles}) == count
    # And the instance carries each tile's own allocated layers.
    assert len({tile.instance for tile in window.tiles}) == count


@pytest.mark.parametrize("count", [17, 32, 64])
def test_tile_rects_tile_the_target_without_overlap(count):
    window = _build(count)
    rects = window.rects()

    assert len(rects) == count
    assert all((w, h) == _TILE for _x, _y, w, h in rects)
    assert all(x + w <= window.target_w for x, _y, w, _h in rects)
    assert all(y + h <= window.target_h for _x, y, _w, h in rects)
    cells = {(x // _TILE[0], y // _TILE[1]) for x, y, _w, _h in rects}
    assert len(cells) == count
    assert cells == {(index % window.cols, index // window.cols) for index in range(count)}
    drawn = sum(w * h for _x, _y, w, h in rects)
    assert drawn == count * _TILE[0] * _TILE[1]


def test_layers_come_from_the_production_allocator():
    window = _build(17)
    layers = [layer for tile in window.tiles for layer in (tile.layer1, tile.layer2)]
    service = window.tile_service

    assert service is not None
    assert window.layer_count == 2 * len(window.tiles)
    assert len(set(layers)) == len(layers)
    assert all(0 <= layer < window.layer_count for layer in layers)
    assert all(
        service.is_resident(window.tile_source_key(tile, side), (0, 0))
        for tile in window.tiles
        for side in (1, 2)
    )
    # Deterministic: two windows allocate the same slots.
    replay = _build(17)
    assert [tile.layer1 for tile in replay.tiles] == [tile.layer1 for tile in window.tiles]


def test_newer_window_supersedes_the_older_one():
    first = _build(17)
    assert is_current(first)
    assert live_window() is first

    second = _build(32)
    assert is_current(second)
    assert live_window() is second
    assert not is_current(first)
    assert first.cancelled
    assert "superseded" in first.cancel_reason
    assert second.generation > first.generation
    assert current_generation() == second.generation


def test_a_superseded_window_is_never_applied():
    stale = _build(17)
    _build(17)
    # The generation guard fires before any GPU lookup: no rhi/target needed.
    with pytest.raises(StripWindowCancelled):
        render_window(None, stale, rhi=None, tile_service=None)
    assert stale.applied is False


def test_cancel_abandons_a_window_and_is_idempotent():
    window = _build(8)
    cancel(window, "scrolled away")
    assert window.cancelled
    assert window.cancel_reason == "scrolled away"
    assert live_window() is None
    assert not is_current(window)
    cancel(window, "again")
    assert window.cancel_reason == "scrolled away"
    with pytest.raises(StripWindowCancelled):
        render_window(None, window, rhi=None, tile_service=None)


def test_explicit_generation_is_honoured():
    window = _build(4, generation=4242)
    assert window.generation == 4242
    assert current_generation() >= 4242
    assert is_current(window)


def test_missing_source_pair_becomes_an_own_placeholder_tile():
    recording = _Recording(blocks=64, no_source={3})
    window = _build(17, recording=recording)

    tile = window.tiles[3]
    assert tile.is_placeholder
    assert "source" in tile.placeholder_reason
    assert window.placeholder_reasons == {3: tile.placeholder_reason}
    assert len(window.placeholder_tiles) == 1
    # Fail-closed identity: the placeholder draws its OWN flat image, never a
    # neighbour's pixels, and still owns two layers.
    assert tile.image1.size == _TILE and tile.image2.size == _TILE
    assert tile.image1.getcolors(maxcolors=1) == [(tile.image1.width * tile.image1.height, PLACEHOLDER_RGBA)]
    assert tile.layer1 >= 0 and tile.layer2 >= 0
    assert (tile.layer1, tile.layer2) != (window.tiles[2].layer1, window.tiles[2].layer2)
    assert tile.layer1 != window.tiles[2].layer1
    assert tile.uniforms and tile.instance


def test_missing_frame_state_becomes_a_placeholder():
    window = _build(17, recording=_Recording(blocks=64, no_state={5}))
    tile = window.tiles[5]
    assert tile.is_placeholder
    assert "frame state" in tile.placeholder_reason
    assert window.placeholder_reasons == {5: "no frame state"}


def test_failing_plan_builder_becomes_a_placeholder_not_a_crash():
    def exploding_plan(snapshot, _request, _image1, _image2):
        raise RuntimeError("plan builder exploded")

    window = build_window(
        _Recording(blocks=64),
        0,
        8,
        _TILE[0],
        _TILE[1],
        request=SimpleNamespace(),
        plan_builder=exploding_plan,
    )
    assert len(window.placeholder_tiles) == 8
    assert all("plan failed" in reason for reason in window.placeholder_reasons.values())
    # Every placeholder still packs a uniform + an instance: the pass draws
    # N tiles whatever happened during planning.
    assert all(tile.uniforms and tile.instance for tile in window.tiles)


def test_tile_size_has_one_source_the_timeline_layout():
    recording = _Recording(blocks=64)
    with pytest.raises(StripWindowError):
        build_window(
            recording,
            0,
            4,
            320,
            180,
            request=SimpleNamespace(),
            plan_builder=_plan_builder,
        )


def test_tile_must_fit_one_array_layer():
    with pytest.raises(StripWindowError):
        build_window(
            _Recording(blocks=64),
            0,
            4,
            LAYER_PX + 16,
            90,
            request=SimpleNamespace(),
            plan_builder=_plan_builder,
        )


def test_window_reports_its_own_grid():
    window = _build(32)
    assert window.to_dict()["grid"] == (window.cols, window.rows)
    assert window.to_dict()["target"] == (window.target_w, window.target_h)
    assert window.to_dict()["placeholders"] == {}


class _FakeRhi:
    """Minimal RHI double for the composited-scissor Y rule."""

    def __init__(self, *, y_up: bool) -> None:
        self._y_up = bool(y_up)

    def isYUpInFramebuffer(self):  # noqa: N802 - QRhi API name
        return self._y_up


class _FakeTarget:
    def __init__(self, width: int, height: int) -> None:
        from PySide6.QtCore import QSize

        self._size = QSize(int(width), int(height))

    def pixelSize(self):  # noqa: N802 - QRhi API name
        return self._size


def test_framebuffer_rects_follow_the_target_pixel_size_and_y_rule():
    from tabs.image_compare.services.video_snapshot_rendering.strip_pass import (
        framebuffer_rects,
    )

    window = _build(4)
    assert (window.target_w, window.target_h) == (2 * _TILE[0], 2 * _TILE[1])
    target = _FakeTarget(window.target_w, window.target_h)

    # A shown widget on a top-down framebuffer keeps the top-down rects.
    top_down = framebuffer_rects(
        window, target, rhi=_FakeRhi(y_up=False), never_shown=False
    )
    assert top_down == list(window.rects())

    # A never-shown (grab-only) widget skips Qt's compositing step, so the
    # bottom-up framebuffer mirrors every row: without this the atlas reads
    # back as another tile's frame (the phase-0 row-order bug).
    flipped = framebuffer_rects(
        window, target, rhi=_FakeRhi(y_up=False), never_shown=True
    )
    assert flipped == [(x, window.target_h - (y + h), w, h)
                       for (x, y, w, h) in window.rects()]

    # OpenGL reports a bottom-left origin: flip even for a shown widget.
    gl = framebuffer_rects(window, target, rhi=_FakeRhi(y_up=True), never_shown=False)
    assert gl == flipped

    # The target's pixel size does NOT scale the cells any more: the window's
    # tile size is already in device pixels (the layout multiplies the cell by
    # the DPR), and the pass places cells 1:1. Scaling here was the defect that
    # made the cell width follow the window's column count.
    hidpi = framebuffer_rects(
        window,
        _FakeTarget(window.target_w * 2, window.target_h * 2),
        rhi=_FakeRhi(y_up=False),
        never_shown=False,
    )
    assert hidpi == top_down


def test_framebuffer_rects_keep_fixed_cells_and_crop_at_the_band():
    """The band never rescales the grid: a cell keeps its planned tile width.

    Regression for the owner's 2026-12-08 zoom flicker ("every other frame the
    strip narrows and recovers"). The window covers the blocks its visible span
    INTERSECTS, so its column count changes with the scroll's sub-cell phase
    (8 -> 9 when the span crosses a cell boundary). Mapping ``target_w`` onto
    the band's width made the CELL width follow that count; measured live on
    the video editor's timeline, 128 px cells became 113, 102 and 92 px during
    one zoom gesture. A fixed-cell filmstrip crops the partial cells instead.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_pass import (
        framebuffer_rects,
    )

    for count in (8, 9):
        window = _one_row(count)
        assert (window.target_w, window.target_h) == (count * _TILE[0], _TILE[1])
        rects = framebuffer_rects(
            window,
            _FakeTarget(1020, _TILE[1]),
            rhi=_FakeRhi(y_up=False),
            never_shown=False,
        )
        # Same width for every cell, whatever the count: no rescale.
        assert [w for (_x, _y, w, _h) in rects] == [_TILE[0]] * count
        for left, right in zip(rects, rects[1:]):
            assert right[0] == left[0] + left[2], f"{left} and {right} do not tile"
        assert all(h == _TILE[1] for (_x, _y, _w, h) in rects)
        # The cells past the band are placed, not shrunk: the pass scissors
        # them away (the viewport stays the cell's full rect).
        assert rects[-1][0] + rects[-1][2] >= 1020


def test_the_window_takes_the_layouts_scroll_phase():
    """``origin_px`` (the sub-cell phase) reaches the window and the rects.

    The first column usually starts up to one cell before the band's left edge;
    the band must crop that partial cell, so its x is negative and its width is
    still the planned tile width.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_pass import (
        placed_tile_rects,
    )

    window = build_window(
        _Recording(blocks=64),
        0,
        9,
        _TILE[0],
        _TILE[1],
        request=SimpleNamespace(
            target_surface=SimpleNamespace(width=_TILE[0], height=_TILE[1])
        ),
        layout=StripBlockLayout(
            tile_size=_TILE, fps=10.0, block_count=9, cols=9, origin_px=-37.0
        ),
        plan_builder=_plan_builder,
    )
    assert window.origin_x == -37.0
    rects = placed_tile_rects(window)
    assert rects[0][0] == -37
    assert rects[0][2] == _TILE[0]
    assert [w for (_x, _y, w, _h) in rects] == [_TILE[0]] * 9


# ---------------------------------------------------------------------------
# Planned-tile cache: a scroll tick plans only the newly exposed block
# ---------------------------------------------------------------------------


def _request(tile=_TILE):
    """The per-tile request stand-in (its surface size is part of the cache key)."""
    return SimpleNamespace(
        target_surface=SimpleNamespace(width=tile[0], height=tile[1])
    )


def _window_with_cache(
    cache,
    *,
    first_block=0,
    count=8,
    recording=None,
    tile=_TILE,
    tile_service=None,
    dpr=1.0,
    plan_builder=None,
):
    recording = recording if recording is not None else _Recording(blocks=64)
    return build_window(
        recording,
        first_block,
        count,
        tile[0],
        tile[1],
        request=_request(tile),
        layout=StripBlockLayout(tile_size=tile, fps=10.0, block_count=count, cols=count),
        plan_builder=_plan_builder if plan_builder is None else plan_builder,
        tile_cache=cache,
        tile_service=tile_service,
        dpr=dpr,
    )


def _prepare(cache, *, recording=None, tile=_TILE, first_block=0, count=8, plan_builder=None, **kwargs):
    """The adjacent-level cache fill, driven the way the band host drives it."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        level_for_layout,
        prepare_level,
    )

    recording = recording if recording is not None else _Recording(blocks=64)
    layout = StripBlockLayout(
        tile_size=tile, fps=10.0, block_count=count, cols=count
    )
    return prepare_level(
        recording,
        level_for_layout(layout, kwargs.pop("dpr", 1.0)),
        first_block,
        count,
        request=_request(tile),
        layout=layout,
        plan_builder=_plan_builder if plan_builder is None else plan_builder,
        tile_cache=cache,
        **kwargs,
    )


def test_scroll_tick_plans_only_the_newly_exposed_block():
    """One cache per recording: blocks that stayed visible are not re-planned.

    This is the interaction budget's whole shape — a window build plans every
    visible block (16-25 ms of CPU), and a scroll moves the range by a block.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    recording = _Recording(blocks=64)
    first = _window_with_cache(cache, first_block=0, recording=recording)
    assert (first.cache_hits, first.cache_misses) == (0, 8)

    scrolled = _window_with_cache(cache, first_block=1, recording=recording)
    assert (scrolled.cache_hits, scrolled.cache_misses) == (7, 1)
    # Content identity: the reused tile still carries ITS block's plan/pixels.
    for tile in scrolled.tiles:
        assert tile.block == tile.index + 1
        pixel = tile.image1.getpixel((0, 0))
        assert pixel[0] == (tile.block * 7) % 256, tile.block
        assert tile.plan.render_scene.split_position_visual == pytest.approx(
            0.1 + 0.01 * (tile.block % 64)
        )


def test_a_new_tile_size_is_a_miss():
    """A zoom re-plans every tile: the geometry, not just the range, changed."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    recording = _Recording(blocks=64)
    _window_with_cache(cache, first_block=0, recording=recording)
    zoomed = _window_with_cache(cache, first_block=0, recording=recording, tile=(224, 126))

    assert (zoomed.cache_hits, zoomed.cache_misses) == (0, 8)


def test_a_placeholder_is_never_cached():
    """A missing proxy is transient: caching it would pin a blank cell."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    recording = _Recording(blocks=64, no_source=(3,))
    _window_with_cache(cache, first_block=0, recording=recording)
    again = _window_with_cache(cache, first_block=0, recording=recording)

    assert (again.cache_hits, again.cache_misses) == (7, 1)
    assert again.tiles[3].is_placeholder


def test_a_different_recording_starts_from_a_cold_cache():
    """Cut/undo/re-open: the plan belongs to the recording it was made for."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    _window_with_cache(cache, first_block=0, recording=_Recording(blocks=64))
    other = _window_with_cache(cache, first_block=0, recording=_Recording(blocks=64))

    assert (other.cache_hits, other.cache_misses) == (0, 8)


def test_the_cache_keeps_one_plan_builder_per_scope():
    """The renderer's caches must outlive a window (a cold first tile is ~13 ms)."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    assert cache.planner() is cache.planner()
    cache.clear()
    assert cache.planner() is not None


# ---------------------------------------------------------------------------
# Array-slot reuse: a scroll tick must not re-upload every visible tile
# ---------------------------------------------------------------------------


def _service(capacity: int = 128):
    """The band host's allocator (one per band, ``2 * MAX_BLOCKS`` layers)."""
    from engine.cache.tile_texture_service import TileTextureService

    return TileTextureService(max_array_size=int(capacity))


def test_the_same_block_at_the_same_tile_size_shares_a_source_key():
    """Content identity, not window identity: the key a re-upload hangs on.

    With the generation in the key every scroll tick addressed brand-new slots,
    so the pass had to upload every visible tile again (the measured 5.2/17.4/
    32.4 ms of a tick against 0.8/1.3/2.4 ms for a draw-only frame).
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    recording = _Recording(blocks=64)
    first = _window_with_cache(StripTileCache(), first_block=0, recording=recording)
    scrolled = _window_with_cache(
        StripTileCache(), first_block=1, recording=recording
    )

    stayed = first.tile_source_key(first.tiles[1], 1)
    assert first.tiles[1].block == scrolled.tiles[0].block == 1
    assert stayed == scrolled.tile_source_key(scrolled.tiles[0], 1)
    # ... even though they are different windows (a new generation each).
    assert first.generation != scrolled.generation
    assert stayed[0] == "strip-tile"
    assert stayed[1] == first.source_scope == scrolled.source_scope
    # The two sides of one block and two blocks of one window never collide.
    assert first.tile_source_key(first.tiles[1], 2) != stayed
    assert first.tile_source_key(first.tiles[2], 1) != stayed

    # A zoom (new tile size) is a different key by construction.
    zoomed = _window_with_cache(
        StripTileCache(), first_block=0, recording=recording, tile=(224, 126)
    )
    assert zoomed.tile_source_key(zoomed.tiles[1], 1) != stayed
    # Another recording never shares a block's key, even at the same geometry.
    other = _window_with_cache(
        StripTileCache(), first_block=0, recording=_Recording(blocks=64)
    )
    assert other.tile_source_key(other.tiles[1], 1) != stayed


def test_a_scroll_tick_reuses_the_slot_of_a_block_that_stayed_visible():
    """One allocator across windows: unchanged blocks keep their layers."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    service = _service()
    cache = StripTileCache()
    recording = _Recording(blocks=64)
    first = _window_with_cache(
        cache, first_block=0, recording=recording, tile_service=service
    )
    scrolled = _window_with_cache(
        cache, first_block=1, recording=recording, tile_service=service
    )

    stayed_before, stayed_after = first.tiles[1], scrolled.tiles[0]
    assert (stayed_before.block, stayed_after.block) == (1, 1)
    assert (stayed_before.layer1, stayed_before.layer2) == (
        stayed_after.layer1,
        stayed_after.layer2,
    )
    assert service.slot_for(scrolled.tile_source_key(stayed_after, 1), (0, 0)) == (
        0,
        stayed_after.layer1,
    )

    # The block that left the range released its layers through the service, so
    # the allocator can hand them out again instead of opening a second array.
    departed = first.tile_source_key(first.tiles[0], 1)
    assert first.tiles[0].block == 0
    assert service.slot_for(departed, (0, 0)) is None
    assert service.grid_for(departed) is None
    assert not service.is_resident(departed, (0, 0))

    # The newly exposed block owns its own layers (never a departed block's).
    fresh = scrolled.tiles[-1]
    assert fresh.block == 8
    assert service.slot_for(scrolled.tile_source_key(fresh, 1), (0, 0)) is not None
    assert {fresh.layer1, fresh.layer2}.isdisjoint(
        {stayed_after.layer1, stayed_after.layer2}
    )
    # One array, and its capacity addresses every slot in use.
    layers = [layer for tile in scrolled.tiles for layer in (tile.layer1, tile.layer2)]
    assert scrolled.layer_count == 2 * scrolled.count
    assert max(layers) < scrolled.layer_count


def test_a_jump_to_a_whole_new_range_stays_inside_one_array():
    """The departed layers are released BEFORE the new ones are allocated."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    service = _service()
    recording = _Recording(blocks=200)
    first = _window_with_cache(
        StripTileCache(), first_block=0, count=64, recording=recording,
        tile_service=service,
    )
    second = _window_with_cache(
        StripTileCache(), first_block=100, count=64, recording=recording,
        tile_service=service,
    )

    assert first.layer_count == second.layer_count == 128
    layers = [layer for tile in second.tiles for layer in (tile.layer1, tile.layer2)]
    assert max(layers) < second.layer_count
    assert service.slot_for(first.tile_source_key(first.tiles[0], 1), (0, 0)) is None


def test_a_placeholder_never_shares_the_key_of_the_frame_it_replaces():
    """A blank cell must not be "already uploaded" when its proxy arrives.

    The placeholder draws its own flat image; if it owned the block's real key,
    the pass would skip the upload of the frame that resolves the cell and the
    strip would keep showing the blank tile.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    recording = _Recording(blocks=64, no_source={3})
    cache = StripTileCache()
    missing = _window_with_cache(cache, recording=recording)
    assert missing.tiles[3].is_placeholder

    recording._no_source = set()  # the proxy becomes available on the next tick
    resolved = _window_with_cache(cache, recording=recording)
    assert not resolved.tiles[3].is_placeholder
    assert resolved.tile_source_key(
        resolved.tiles[3], 1
    ) != missing.tile_source_key(missing.tiles[3], 1)


def test_the_upload_skip_predicate_is_fail_closed():
    """A skip needs key + layer + content size + allocator to all still match.

    A wrong cell (a tile drawn from another frame's layer) is the worst failure
    this path can ship; a redundant upload is only a cost. So every uncertainty
    is an upload.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_pass import (
        UploadedSides,
    )

    uploaded = UploadedSides()
    service = SimpleNamespace()
    key = ("strip-tile", 7, 3, 160, 90, 1)

    # An unknown key is never skipped.
    assert uploaded.needs_upload(key, 4, (160, 90), service) is True

    uploaded.mark_uploaded(key, 4, (160, 90), service)
    assert uploaded.needs_upload(key, 4, (160, 90), service) is False
    # A key REBUILT from the same parts is the same content identity: the
    # production key is a fresh tuple on every call, so an identity comparison
    # here answered "another key owns this layer" for the very same key and no
    # side was ever skipped (measured on a lease 2026-11-04: 0 of 2N sides,
    # a 32-block scroll tick still 25-30 ms).
    rebuilt = tuple(list(key))  # a genuinely new tuple (``tuple(t)`` returns t)
    assert rebuilt is not key and rebuilt == key
    assert uploaded.needs_upload(rebuilt, 4, (160, 90), service) is False
    # The assigned slot changed: the pixels are somewhere else now.
    assert uploaded.needs_upload(key, 5, (160, 90), service) is True
    # The content size changed under the same key (a different upload shape).
    assert uploaded.needs_upload(key, 4, (224, 126), service) is True
    # A different allocator numbers its layers from zero again.
    assert uploaded.needs_upload(key, 4, (160, 90), SimpleNamespace()) is True
    # Another key now owns that layer: it holds THAT key's pixels.
    borrowed = ("strip-tile", 7, 9, 160, 90, 1)
    uploaded.mark_uploaded(borrowed, 4, (160, 90), service)
    assert uploaded.needs_upload(key, 4, (160, 90), service) is True
    # A cleared map (array rebuilt / released / content changed) uploads all.
    uploaded.clear()
    assert uploaded.needs_upload(borrowed, 4, (160, 90), service) is True


def test_the_band_host_owns_one_allocator_and_drops_it_with_the_content():
    """The host's half of the interface: ONE service per band, dropped on change."""
    from tabs.image_compare.plugins.video_editor.presenter_parts.strip_band import (
        STRIP_ARRAY_CAPACITY,
        StripBandHost,
    )
    from tabs.image_compare.plugins.video_editor.services.strip_recording import (
        MAX_BLOCKS,
    )

    assert STRIP_ARRAY_CAPACITY == 2 * MAX_BLOCKS
    host = StripBandHost(view=None, editor_service=SimpleNamespace())
    service = host.array_service()
    assert host.array_service() is service, "one allocator for the band's life"

    # A cut/undo changes the pixels behind the same tile keys: the allocator and
    # the pass's upload bookkeeping are dropped so nothing is painted from the
    # pre-cut frames.
    host.on_recording_changed()
    assert host.array_service() is not service
    host.detach()
    assert host._service is None


def test_the_adapter_scope_is_a_serial_not_an_address():
    """The band's adapter must project the recording's SERIAL, not ``id()``.

    The adapter is rebuilt on every view change, so its key has to come from
    the recording it wraps; and the scope now also names array slots in the
    pass, so an address reused by the next recording would alias another
    frame's layers. A serial is stable for one recording and never reused.
    """
    from tabs.image_compare.plugins.video_editor.services.strip_recording import (
        StripRecordingAdapter,
    )
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        recording_scope,
    )

    class _Plain:
        fps = 10.0

    first, second = _Plain(), _Plain()
    adapter_a = StripRecordingAdapter(first, proxy_pair=lambda *_: None)
    adapter_a_again = StripRecordingAdapter(first, proxy_pair=lambda *_: None)
    adapter_b = StripRecordingAdapter(second, proxy_pair=lambda *_: None)

    assert adapter_a.cache_key == adapter_a_again.cache_key
    assert adapter_a.cache_key[0] == recording_scope(first)
    assert adapter_a.cache_key != adapter_b.cache_key


# ---------------------------------------------------------------------------
# Levels: identity, the ahead-of-time fill, and the level-change swap
# ---------------------------------------------------------------------------


def test_the_same_tile_size_at_the_same_dpr_is_one_level():
    """A level is ``(tile_w, tile_h, dpr)`` — and only its normalized spelling.

    Two windows that would plan identical pixels must land in one level bucket;
    a different tile size or a different DPR is a different geometry and may
    never share a plan (a cell drawn at another level's geometry is the same
    content-identity failure as a cell from another frame).
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        strip_level,
    )

    base = strip_level(160, 90, 1.0)
    assert base == strip_level(160, 90, 1.0)
    assert hash(base) == hash(strip_level(160, 90, 1.0))
    assert {base: "plan"}[strip_level(160, 90, 1.0)] == "plan"
    # A DPR is a display property, not a measurement: 2 and 2.0 are one level.
    assert strip_level(160, 90, 2) == strip_level(160, 90, 2.0)
    assert strip_level(160, 90, 1.9999999) == strip_level(160, 90, 2.0)
    # A different tile size or DPR is a different level.
    assert strip_level(224, 126, 1.0) != base
    assert strip_level(160, 90, 2.0) != base
    assert strip_level(161, 90, 1.0) != base
    # The device size is what the plan is asked for.
    assert base.device_size == (160, 90)
    assert strip_level(160, 90, 2.0).device_size == (320, 180)


def test_the_level_comes_from_the_timeline_layout_and_the_target_dpr():
    """One function, one source: the layout's tile size plus the target's DPR."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        level_for_layout,
        strip_level,
    )

    layout = StripBlockLayout(tile_size=(224, 126), fps=10.0, block_count=8, cols=8)

    assert level_for_layout(layout, 1.0) == strip_level(224, 126, 1.0)
    assert level_for_layout(layout, 2.0) == strip_level(224, 126, 2.0)
    assert level_for_layout(layout).tile_size == layout.tile_size


def test_the_strip_layout_declares_the_device_tile_so_its_level_dpr_is_one():
    """A strip tile already IS device pixels: the level must not scale it twice.

    ``timeline_strip_layout`` sizes the tile from the block cell at the target's
    device pixel ratio (128x72 cell -> 256x144 tile at 2x), so the level that
    window plans at is ``(256, 144, 1.0)``: its ``device_size`` is exactly the
    pixels the plan has. Handing ``level_for_layout`` the target's DPR again
    would claim a 512x288 device level whose plans are 256x144 — a level the
    pass cannot draw, and a cache key that never hits the prepared rung.
    """
    from tabs.image_compare.plugins.video_editor.services.strip_recording import (
        TimelineStripLayout,
    )
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        level_for_layout,
        strip_level,
    )

    layout = TimelineStripLayout(
        tile_size=(256, 144),
        fps=10.0,
        block_count=8,
        cols=8,
        block_size=(128, 72),
        dpr=2.0,
    )

    level = level_for_layout(layout)

    assert level == strip_level(256, 144, 1.0)
    assert level.device_size == layout.tile_size
    assert level.device_size == (256, 144)


def test_the_adjacent_level_is_one_rung_and_fits_one_array_layer():
    """Up = the sharpest tile of the same aspect the layer holds; down = half."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        next_level,
        strip_level,
    )

    base = strip_level(160, 90, 1.0)
    up = next_level(base)
    assert up == strip_level(LAYER_PX, int(round(90 * LAYER_PX / 160)), 1.0)
    assert max(up.tile_size) == LAYER_PX, "one tile is uploaded 1:1 into one layer"
    assert up.tile_w / up.tile_h == pytest.approx(base.tile_w / base.tile_h)
    # At the ceiling there is no rung — never a silently equal level.
    assert next_level(up) is None
    assert next_level(strip_level(LAYER_PX, 100, 1.0)) is None
    # Down goes half a tile, and the DPR is part of the identity on both rungs.
    down = next_level(base, direction=-1)
    assert down == strip_level(80, 45, 1.0)
    assert next_level(strip_level(160, 90, 2.0)).dpr == 2.0


def test_a_prepared_level_makes_the_zoom_a_swap():
    """The whole point: the level-change tick reads plans, it does not plan.

    A warm zoom must call the planner ZERO times while still producing every
    tile of the new level (the counting planner is the discriminator: the same
    build without the fill calls it once per tile — see the next test).
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
        strip_level,
    )

    calls: list = []

    def counting(snapshot, request, image1, image2):
        calls.append(snapshot.block)
        return _plan_builder(snapshot, request, image1, image2)

    cache = StripTileCache(plan_builder=counting)
    recording = _Recording(blocks=64)
    cold = _window_with_cache(cache, recording=recording, plan_builder=counting)
    assert len(calls) == 8 and cold.level_warm is False

    report = _prepare(cache, recording=recording, tile=(224, 126), plan_builder=counting)
    assert (report.planned, report.reused, report.placeholders) == (8, 0, 0)
    assert report.complete
    assert len(calls) == 16, "the fill plans the prepared level's tiles"

    warm = _window_with_cache(
        cache, recording=recording, tile=(224, 126), plan_builder=counting
    )
    assert len(calls) == 16, "a warm level change must not call the planner"
    assert (warm.cache_hits, warm.cache_misses) == (8, 0)
    assert warm.level_warm is True
    assert warm.level == strip_level(224, 126, 1.0) != cold.level
    # The tiles are real and carry their own block's pixels at the new geometry.
    assert all(not tile.is_placeholder for tile in warm.tiles)
    assert [tile.block for tile in warm.tiles] == list(range(8))
    assert warm.tiles[0].image1.size == (224, 126)


def test_a_cold_zoom_plans_every_tile_and_reports_itself_cold():
    """Honest fallback: no prepared level means the tick pays the plan pass."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    calls: list = []

    def counting(snapshot, request, image1, image2):
        calls.append(snapshot.block)
        return _plan_builder(snapshot, request, image1, image2)

    cache = StripTileCache(plan_builder=counting)
    recording = _Recording(blocks=64)
    _window_with_cache(cache, recording=recording)
    calls.clear()

    zoomed = _window_with_cache(
        cache, recording=recording, tile=(224, 126), plan_builder=counting
    )

    assert calls == list(range(8)), "a cold level change plans every visible tile"
    assert (zoomed.cache_hits, zoomed.cache_misses) == (0, 8)
    assert zoomed.level_warm is False
    assert zoomed.to_dict()["level_warm"] is False


def test_preparation_never_touches_the_live_window_or_its_layers():
    """A cache fill, not a render: no adopt, no cancel, no allocator traffic.

    ``live_window()`` stays the visible window, it is not superseded and not
    marked applied, and the band's ``TileTextureService`` gains no key of the
    prepared level — this is what lets the fill run beside a frame at all.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
        strip_level,
    )

    service = _service()
    cache = StripTileCache()
    recording = _Recording(blocks=64)
    live = _window_with_cache(cache, recording=recording, tile_service=service)
    live_keys = [
        live.tile_source_key(tile, side)
        for tile in live.tiles
        for side in (1, 2)
    ]
    live_generation = live.generation

    _prepare(cache, recording=recording, tile=(224, 126))

    assert live_window() is live
    assert is_current(live)
    assert live.cancelled is False
    assert live.applied is False
    assert current_generation() == live_generation
    assert all(service.slot_for(key, (0, 0)) is not None for key in live_keys)
    # The prepared level registered nothing: its keys have no slot at all.
    for block in range(8):
        for side in (1, 2):
            prepared_key = ("strip-tile", live.source_scope, block, 224, 126, side)
            assert service.slot_for(prepared_key, (0, 0)) is None
            assert not service.is_resident(prepared_key, (0, 0))


def test_preparation_stops_the_moment_its_token_moves():
    """Latest-wins on the injected seam: a newer level/content stops the fill."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    calls: list = []

    def counting(snapshot, request, image1, image2):
        calls.append(snapshot.block)
        return _plan_builder(snapshot, request, image1, image2)

    cache = StripTileCache(plan_builder=counting)
    recording = _Recording(blocks=64)
    alive = {"ok": True}

    def should_continue() -> bool:
        return alive["ok"]

    real_plan = counting

    def stops_after_two(snapshot, request, image1, image2):
        planned = real_plan(snapshot, request, image1, image2)
        if len(calls) >= 2:
            alive["ok"] = False  # a newer level / a recording change arrived
        return planned

    report = _prepare(
        cache,
        recording=recording,
        tile=(224, 126),
        plan_builder=stops_after_two,
        should_continue=should_continue,
    )

    assert report.stopped == "interrupted"
    assert report.examined == 2
    assert report.planned == 2
    assert len(calls) == 2
    assert cache.level_tiles(strip_level_of(cache, (224, 126))) == 2


def strip_level_of(_cache, tile):
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        strip_level,
    )

    return strip_level(tile[0], tile[1], 1.0)


def test_preparation_respects_its_budget_slice():
    """Bounded: a slice over budget stops and says so (a fill pays a slice)."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    calls: list = []

    def counting(snapshot, request, image1, image2):
        calls.append(snapshot.block)
        return _plan_builder(snapshot, request, image1, image2)

    cache = StripTileCache(plan_builder=counting)
    report = _prepare(
        cache, tile=(224, 126), plan_builder=counting, budget_ms=0.0
    )

    assert report.stopped == "budget"
    assert report.examined == 0
    assert calls == []
    assert report.complete is False


def test_the_level_lru_evicts_the_oldest_level_first():
    """A level is a whole window of plans: the cap is levels, not tiles."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
        strip_level,
    )

    cache = StripTileCache(max_levels=3)
    recording = _Recording(blocks=64)
    tiles = [(160, 90), (224, 126), (96, 54), (64, 36)]
    for tile in tiles:
        _window_with_cache(cache, recording=recording, tile=tile)
        assert cache.level_tiles(strip_level(*tile, 1.0)) == 8

    kept = cache.levels()
    assert [level.tile_size for level in kept] == tiles[1:]
    evicted = strip_level(*tiles[0], 1.0)
    assert evicted not in kept
    assert cache.level_tiles(evicted) == 0
    assert cache.has_level(evicted) is False
    # Re-entering the evicted level is a cold plan again, not a silent hit.
    cold_again = _window_with_cache(cache, recording=recording, tile=tiles[0])
    assert (cold_again.cache_hits, cold_again.cache_misses) == (0, 8)
    assert [level.tile_size for level in cache.levels()] == tiles[2:] + [tiles[0]]


def test_a_level_swap_does_not_leak_array_layers():
    """The departed level's slots are handed back before the new ones are taken.

    One allocator serves every level (the pass binds one texture array), so a
    level change must release the previous level's keys — otherwise a second
    level's layers accumulate and the allocator opens a second array (the
    capacity contract's drift) or the band leaks 256 KiB per layer.
    """
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    service = _service()
    cache = StripTileCache()
    recording = _Recording(blocks=64)
    base = _window_with_cache(cache, recording=recording, tile_service=service)
    base_keys = [
        base.tile_source_key(tile, side) for tile in base.tiles for side in (1, 2)
    ]
    zoomed = _window_with_cache(
        cache, recording=recording, tile=(224, 126), tile_service=service
    )
    zoom_keys = [
        zoomed.tile_source_key(tile, side)
        for tile in zoomed.tiles
        for side in (1, 2)
    ]

    assert set(base_keys).isdisjoint(zoom_keys)
    assert all(service.slot_for(key, (0, 0)) is None for key in base_keys)
    assert all(not service.is_resident(key, (0, 0)) for key in base_keys)
    assert all(service.slot_for(key, (0, 0)) is not None for key in zoom_keys)
    # Exactly one level's layers are live: 2 per tile, all inside one array.
    layers = [layer for tile in zoomed.tiles for layer in (tile.layer1, tile.layer2)]
    assert zoomed.layer_count == 2 * zoomed.count
    assert max(layers) < zoomed.layer_count


def test_a_prepared_placeholder_is_not_cached():
    """A missing proxy at the prepared level is transient: no blank cell pinned."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
    )

    cache = StripTileCache()
    recording = _Recording(blocks=64, no_source={3})
    report = _prepare(cache, recording=recording, tile=(160, 90))

    assert report.placeholders == 1
    assert report.planned == 7
    assert cache.level_tiles(strip_level_of(cache, (160, 90))) == 7
    assert report.examined == 8


# ---------------------------------------------------------------------------
# Opaque pixels: a QRhiWidget under a translucent CSD shell must never present
# alpha < 255, or the strip row punches a see-through desktop hole while the
# video editor's previews are still arriving (Windows/D3D compositing).
# ---------------------------------------------------------------------------


def test_placeholder_rgba_is_opaque():
    """A missing frame is an OPAQUE empty cell, never a transparent hole."""
    assert PLACEHOLDER_RGBA[3] == 255


def test_strip_pass_begins_with_an_opaque_clear(monkeypatch):
    """The pass's clear color is the contract: alpha must be 255."""
    from tabs.image_compare.services.video_snapshot_rendering import strip_pass

    class _Batch:
        pass

    class _Rhi:
        def nextResourceUpdateBatch(self):
            return _Batch()

    class _Array:
        def ensure_array_pipeline(self, target):
            pass

        def _ensure_tile_array(self, index):
            pass

    class _CommandBuffer:
        def __init__(self):
            self.clear_colors = []

        def beginPass(self, target, clear_color, depth_stencil, batch):
            self.clear_colors.append(clear_color)

        def endPass(self):
            pass

    window = _build(4)
    resources = strip_pass.StripPassResources(_Rhi())
    resources._array = _Array()
    resources._srbs = [object()] * len(window.tiles)
    # The clear is the only thing under test: stub the resource/draw setup so
    # no live QRhi is needed and beginPass is the sole observable call.
    for name in (
        "_ensure_samplers",
        "_ensure_array",
        "_ensure_vertex_buffer",
        "_ensure_tile_buffers",
        "_upload",
        "_stage_dividers",
        "_stage_tile_uniforms",
        "_record",
    ):
        monkeypatch.setattr(resources, name, lambda *_a, **_k: None)

    command_buffer = _CommandBuffer()
    resources.render(object(), window, window.tile_service, command_buffer, False)

    assert command_buffer.clear_colors
    assert command_buffer.clear_colors[0].alpha() == 255


def test_opaque_clear_color_never_has_alpha_below_255():
    """Fail-open: a transparent or invalid color becomes an opaque clear."""
    from PySide6.QtGui import QColor

    from tabs.image_compare.services.video_snapshot_rendering.strip_pass import (
        opaque_clear_color,
    )

    assert opaque_clear_color().alpha() == 255
    resolved = opaque_clear_color(QColor(10, 20, 30, 0))
    assert resolved.alpha() == 255
    assert (resolved.red(), resolved.green(), resolved.blue()) == (10, 20, 30)
    half = opaque_clear_color(QColor(10, 20, 30, 128))
    assert half.alpha() == 255


def test_clear_target_records_one_opaque_pass_without_tiles():
    """The no-window fallback is a real clear-only pass (beginPass/endPass)."""
    from PySide6.QtGui import QColor

    from tabs.image_compare.services.video_snapshot_rendering import strip_pass

    class _Rhi:
        def nextResourceUpdateBatch(self):
            return object()

    class _CommandBuffer:
        def __init__(self):
            self.clear_colors = []
            self.ended = 0

        def beginPass(self, target, clear_color, depth_stencil, batch):
            self.clear_colors.append((target, clear_color))

        def endPass(self):
            self.ended += 1

    target = object()
    command_buffer = _CommandBuffer()
    assert (
        strip_pass.clear_strip_target(
            target,
            command_buffer,
            rhi=_Rhi(),
            clear_color=QColor(10, 20, 30, 0),
        )
        is True
    )
    assert len(command_buffer.clear_colors) == 1
    got_target, clear = command_buffer.clear_colors[0]
    assert got_target is target
    assert (clear.red(), clear.green(), clear.blue(), clear.alpha()) == (10, 20, 30, 255)
    assert command_buffer.ended == 1
    assert strip_pass.clear_strip_target(None, command_buffer, rhi=_Rhi()) is False
    assert strip_pass.clear_strip_target(target, None, rhi=_Rhi()) is False
    assert strip_pass.clear_strip_target(target, command_buffer, rhi=None) is False


def test_strip_window_clear_target_forwards_to_the_pass(monkeypatch):
    """The band host calls the public strip_window fallback, opaque and all."""
    from PySide6.QtGui import QColor

    from tabs.image_compare.services.video_snapshot_rendering import (
        strip_pass as pass_module,
        strip_window as window_module,
    )

    calls: list = []

    class _Rhi:
        pass

    def _fake_clear(target, command_buffer, *, rhi, clear_color=None):
        calls.append((target, command_buffer, rhi, clear_color))
        return True

    monkeypatch.setattr(pass_module, "clear_strip_target", _fake_clear)
    rhi = _Rhi()
    target = object()
    color = QColor(30, 40, 50, 255)
    assert (
        window_module.clear_target(
            target, rhi=rhi, command_buffer="cb", clear_color=color
        )
        is True
    )
    assert calls == [(target, "cb", rhi, color)]
    assert window_module.clear_target(None, rhi=rhi, command_buffer="cb") is False


def test_render_window_forwards_the_clear_color_to_the_pass(monkeypatch):
    """The public render entry passes the theme color through to the pass."""
    from PySide6.QtGui import QColor

    from tabs.image_compare.services.video_snapshot_rendering import (
        strip_pass as pass_module,
        strip_window as window_module,
    )

    window = _build(2)
    captured: list = []

    def _fake_render(target, built, *, rhi, tile_service, command_buffer,
                     never_shown, clear_color):
        captured.append(clear_color)

    monkeypatch.setattr(pass_module, "render_strip_window", _fake_render)
    color = QColor(30, 40, 50, 255)
    window_module.render_window(
        object(), window, rhi=object(), command_buffer=object(), clear_color=color
    )

    assert captured == [color]
    assert window.applied is True


# ---------------------------------------------------------------------------
# Divider stroke: content-space scaling for thumbnails
# ---------------------------------------------------------------------------


def _divider_plan_builder(snapshot, request, image1, image2):
    from PySide6.QtGui import QColor as _QColor

    prepared = _plan_builder(snapshot, request, image1, image2)
    prepared.plan.render_scene.feature_overrides = {
        "show_divider": True,
        "divider_color": _QColor(255, 255, 255, 255),
        "divider_thickness": 3,
    }
    return prepared


class _RecordingWithSource(_Recording):
    def __init__(self, *, blocks: int = 64, source_size=(2880, 1620)):
        super().__init__(blocks=blocks)
        self._source_size = source_size

    def source_size_for(self, snapshot):
        del snapshot
        return self._source_size


def test_divider_thickness_scales_by_thumbnail_content_scale():
    """A thumbnail shrinks the content-space divider like the live canvas.

    Live ``resolve_divider_spec`` multiplies the content-px setting by
    ``canvas_to_view * zoom``. The tile plan's canvas is already downscaled to
    the cell, so using the raw setting drew a 3 px bar on a 128 px tile (~15x
    thicker than the frame it depicts). ``divider_scale`` restores the
    content-space factor.
    """
    from PySide6.QtGui import QColor

    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTile,
        _strip_content_scale,
        divider_spec_for_tile,
    )

    def _tile(tile_w, tile_h, plan, scale):
        return StripTile(
            index=0,
            block=0,
            timestamp=0.0,
            rect=(0, 0, tile_w, tile_h),
            plan=plan,
            image1=plan.image1,
            image2=plan.image2,
            canvas_w=tile_w,
            canvas_h=tile_h,
            tile_w=tile_w,
            tile_h=tile_h,
            divider_scale=float(scale),
        )

    for source_size, tile_size in (
        ((2880, 1620), (128, 72)),
        ((640, 480), (256, 144)),
        ((480, 640), (128, 72)),
        ((64, 36), (128, 72)),  # upscaled: the line grows with the image
    ):
        scale = _strip_content_scale(tile_size[0], tile_size[1], source_size)
        plan = _plan(0, tile_size)
        plan.render_scene.feature_overrides = {
            "show_divider": True,
            "divider_color": QColor(255, 255, 255, 255),
            "divider_thickness": 3,
        }
        show, _position, thickness, _horizontal, _color, _clip = (
            divider_spec_for_tile(_tile(tile_size[0], tile_size[1], plan, scale))
        )
        assert show is True
        assert thickness == pytest.approx(3.0 * scale), (source_size, tile_size)

    # Missing source dimensions keep the synthetic default unchanged.
    default_plan = _plan(0, (128, 72))
    default_plan.render_scene.feature_overrides = {
        "show_divider": True,
        "divider_thickness": 3,
    }
    default_tile = _tile(128, 72, default_plan, 1.0)
    assert divider_spec_for_tile(default_tile)[2] == pytest.approx(3.0)


def test_pack_tile_divider_uses_the_scaled_thickness():
    import struct

    from engine.overlay.semantic import DIVIDER_UNIFORM_FMT

    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTile,
        _strip_content_scale,
        pack_tile_divider,
    )

    plan = _plan(0, (128, 72))
    plan.render_scene.feature_overrides = {
        "show_divider": True,
        "divider_thickness": 3,
    }
    scale = _strip_content_scale(128, 72, (2880, 1620))
    tile = StripTile(
        index=0,
        block=0,
        timestamp=0.0,
        rect=(0, 0, 128, 72),
        plan=plan,
        image1=plan.image1,
        image2=plan.image2,
        canvas_w=128,
        canvas_h=72,
        tile_w=128,
        tile_h=72,
        divider_scale=scale,
    )
    identity = (
        1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0,
    )
    block = pack_tile_divider(tile, identity)
    fields = struct.unpack(DIVIDER_UNIFORM_FMT, block)
    expected = 3.0 * (128.0 / 2880.0)
    assert fields[19] == pytest.approx(expected * 0.5)


def test_build_window_propagates_source_scale_and_cache_keeps_it():
    """The adapter's source dimensions reach the tile and survive cache reuse."""
    from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
        StripTileCache,
        divider_spec_for_tile,
    )

    recording = _RecordingWithSource(blocks=64)
    cache = StripTileCache()
    tile = (128, 72)
    first = _window_with_cache(
        cache,
        recording=recording,
        tile=tile,
        count=2,
        plan_builder=_divider_plan_builder,
    )
    expected = 128.0 / 2880.0
    assert first.tiles[0].divider_scale == pytest.approx(expected)
    assert divider_spec_for_tile(first.tiles[0])[2] == pytest.approx(3.0 * expected)

    scrolled = _window_with_cache(
        cache,
        first_block=1,
        recording=recording,
        tile=tile,
        count=2,
        plan_builder=_divider_plan_builder,
    )
    assert scrolled.cache_hits == 1
    reused = scrolled.tiles[0]
    assert reused.divider_scale == pytest.approx(expected)
    assert divider_spec_for_tile(reused)[2] == pytest.approx(3.0 * expected)


def test_adapter_source_size_for_uses_header_envelope_and_caches(monkeypatch):
    from shared.image_processing import progressive_loader

    from tabs.image_compare.plugins.video_editor.services.strip_recording import (
        StripRecordingAdapter,
    )

    dims = {"/a.png": (1000, 800), "/b.png": (1200, 900)}
    calls: list[str] = []

    def _fake_get_dimensions(path):
        calls.append(path)
        return dims.get(path)

    monkeypatch.setattr(
        progressive_loader, "get_image_dimensions", _fake_get_dimensions
    )
    adapter = StripRecordingAdapter(_Recording(), proxy_pair=lambda *_: None)
    snap = SimpleNamespace(image1_path="/a.png", image2_path="/b.png")
    assert adapter.source_size_for(snap) == (1200, 900)
    assert adapter.source_size_for(snap) == (1200, 900)
    assert calls == ["/a.png", "/b.png"], "header dimensions must be cached"
    assert adapter.source_size_for(SimpleNamespace(image1_path=None, image2_path=None)) is None

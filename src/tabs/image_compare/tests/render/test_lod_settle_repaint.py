"""LOD settle repaint after a discrete zoom reset (10% -> 100%).

Symptom (2026-12-16): Image Compare zoomed out to 10% commits the coarse
pyramid level; one press of zoom reset / fit (``reset_view`` -> one
``widget.update()``) moves zoom to 100%, but the LOD settle debounce in
``commit_lod_keys`` holds the coarse committed key for the
``LOD_FETCH_SETTLE_MS`` window and nothing schedules the follow-up frame.
The canvas stays on the downscaled frame until another wheel/pan/resize.

Red-before (base 92df5ebf5): after the reset repaint the renderer neither
schedules nor performs the deferred settle frame, so ``_lod_committed_keys``
stays on the coarse level forever.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.cache.lod import LevelKey


def _level_keys(level: int):
    return (
        LevelKey("stored_0", level, 1),
        LevelKey("stored_1", level, 1),
    )


COARSE = _level_keys(3)  # 10% zoom -> coarse pyramid level
MID = _level_keys(2)
FIT = _level_keys(0)  # 100% fit -> base level


class _Signal:
    def emit(self, *_args, **_kwargs):
        pass


class _FakeCanvas:
    """Canvas surface sufficient for renderer.render() with stubs + reset_view."""

    def __init__(self, renderer):
        from tabs.image_compare.canvas.state import CanvasRuntimeState

        self._rhi_renderer = renderer
        self.runtime_state = CanvasRuntimeState()
        self.runtime_state._stored_pil_images = [SimpleNamespace(), SimpleNamespace()]
        self.zoomChanged = _Signal()
        self.zoom_level = None
        self.pan_offset_x = None
        self.pan_offset_y = None
        self.display_split_position = None
        self.updated = 0
        self.render_target = SimpleNamespace(
            pixelSize=lambda: SimpleNamespace(
                width=lambda: 100, height=lambda: 80
            )
        )
        self.base_image = SimpleNamespace(
            zoom=1.0,
            use_hires=False,
            letterbox1=(0.0, 0.0, 1.0, 1.0),
            letterbox2=(0.0, 0.0, 1.0, 1.0),
            pan_offset_x=0.0,
            pan_offset_y=0.0,
        )

    def update(self):
        self.updated += 1

    def width(self):
        return 100

    def height(self):
        return 80

    def renderTarget(self):
        return self.render_target

    def fixedColorBufferSize(self):
        return SimpleNamespace(width=lambda: 100, height=lambda: 80)

    def objectName(self):
        return "ImageCompareCanvas"


def _install_render_stubs(monkeypatch, renderer, canvas, now, scheduled):
    """Stub the GPU boundary and patch LOD resolution + clock + QTimer."""
    import tabs.image_compare.canvas.rhi_renderer.renderer as renderer_mod
    import tabs.image_compare.canvas.rhi_renderer.use_cases.draw as draw_mod
    import tabs.image_compare.canvas.rhi_renderer.use_cases.frame_setup as fs
    import tabs.image_compare.canvas.rhi_renderer.use_cases.lod_commit as lod_mod

    ctx = SimpleNamespace(
        render_list=SimpleNamespace(base_image=canvas.base_image),
        images_uploaded=[True, True],
        scene_frame=SimpleNamespace(zoom_interpolation_method="linear"),
        canvas_width=100,
        canvas_height=80,
        canvas_offset_x=0.0,
        canvas_offset_y=0.0,
        source_texture_ids=("stored_0", "stored_1"),
        texture_ids=("stored_0", "stored_1"),
        stored_pil_images=tuple(canvas.runtime_state._stored_pil_images),
        diff_source_ready=False,
        diff_source_texture_id=None,
    )
    monkeypatch.setattr(fs, "build_render_runtime_context", lambda widget: ctx)
    monkeypatch.setattr(fs, "should_render_blank_white", lambda scene: False)
    monkeypatch.setattr(
        fs, "_viewport_zoom_offset_for_tile", lambda *a, **k: ((1.0, 1.0), (0.0, 0.0))
    )
    monkeypatch.setattr(
        lod_mod,
        "resolve_lod_texture_keys",
        lambda _texture_keys, _sources, base_image, _canvas_size: (
            COARSE if base_image.zoom <= 0.1 else MID if base_image.zoom <= 0.3 else FIT
        ),
    )
    monkeypatch.setattr(
        lod_mod, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    monkeypatch.setattr(
        renderer_mod, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    monkeypatch.setattr(
        renderer_mod,
        "QTimer",
        SimpleNamespace(
            singleShot=lambda ms, cb: scheduled.append((ms, cb))
        ),
        raising=False,
    )
    monkeypatch.setattr(renderer_mod, "_realize_main_tiles_impl", lambda *a, **k: False)
    monkeypatch.setattr(
        renderer_mod, "_realize_magnifier_tiles_impl", lambda *a, **k: None
    )
    monkeypatch.setattr(renderer_mod, "build_array_draw_plan", lambda *a, **k: [])
    monkeypatch.setattr(
        renderer_mod, "_evaluate_coverage_impl", lambda *a, **k: (1.0, 1.0, 1.0)
    )
    monkeypatch.setattr(
        renderer_mod, "_apply_first_paint_hold_impl", lambda *a, **k: []
    )
    monkeypatch.setattr(draw_mod, "submit_array_draw", lambda **k: None)

    renderer.resources.apply_pending_uploads = lambda *a, **k: None
    renderer.resources.generate_all_dirty_mips = lambda *a, **k: {}
    renderer._resolve_fallback_plan = lambda **k: (None, [])
    renderer.rhi = SimpleNamespace(nextResourceUpdateBatch=lambda: SimpleNamespace())


def _render_frame(renderer, canvas):
    from ui.canvas_infra.viewport.state import get_zoom_level

    canvas.base_image.zoom = get_zoom_level(canvas)
    command_buffer = SimpleNamespace(
        resourceUpdate=lambda batch: None,
        beginPass=lambda *a, **k: None,
        endPass=lambda: None,
    )
    assert renderer.render(canvas, command_buffer, None) is True


def test_request_lod_settle_rekick_schedules_one_deferred_frame(monkeypatch):
    """Held LOD keys arm exactly one deferred repaint, never a per-frame loop."""
    import tabs.image_compare.canvas.rhi_renderer.renderer as renderer_mod
    from tabs.image_compare.canvas.rhi_renderer.renderer import RhiCanvasRenderer

    scheduled: list = []
    monkeypatch.setattr(
        renderer_mod,
        "QTimer",
        SimpleNamespace(singleShot=lambda ms, cb: scheduled.append((ms, cb))),
    )
    renderer = RhiCanvasRenderer()
    canvas = _FakeCanvas(renderer)
    now = [100.0]
    _install_render_stubs(monkeypatch, renderer, canvas, now, scheduled)

    # Held: raw target differs from committed level, pending just armed.
    renderer._lod_committed_keys = COARSE
    renderer._lod_pending_keys = FIT
    renderer._lod_pending_since = now[0]

    seam = getattr(renderer, "_request_lod_settle_rekick", None)
    assert seam is not None, (
        "RhiCanvasRenderer has no deferred LOD-settle re-kick seam: a single "
        "repaint that lands on a raw LOD change holds the previous committed "
        "level with no follow-up frame scheduled"
    )
    assert seam(canvas) is True
    assert len(scheduled) == 1
    # Coalesced while the timer is already outstanding.
    assert seam(canvas) is False
    assert len(scheduled) == 1
    delay_ms, fire = scheduled[0]
    assert 1 <= delay_ms <= 100
    updates_before = canvas.updated
    fire()
    assert canvas.updated == updates_before + 1

    # No pending change / already committed -> no repaint request.
    renderer._lod_pending_keys = renderer._lod_committed_keys
    assert seam(canvas) is False
    assert len(scheduled) == 1


def test_single_zoom_reset_from_10_to_100_promotes_fit_lod(monkeypatch):
    """One reset repaint schedules the settle frame; next frame is sharp/fit."""
    from tabs.image_compare.canvas import interaction
    from tabs.image_compare.canvas.rhi_renderer.renderer import RhiCanvasRenderer
    from ui.canvas_infra.viewport.state import set_zoom_level

    renderer = RhiCanvasRenderer()
    canvas = _FakeCanvas(renderer)
    now = [100.0]
    scheduled: list = []
    _install_render_stubs(monkeypatch, renderer, canvas, now, scheduled)

    # 10% zoom: coarse level committed on the first frame.
    set_zoom_level(canvas, 0.1)
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    scheduled.clear()

    # User presses zoom reset: zoom becomes 100% and exactly one repaint is
    # requested.
    updates_before = canvas.updated
    interaction.reset_view(canvas)
    assert canvas.updated == updates_before + 1
    assert abs(canvas.zoom_level - 1.0) < 1e-9

    # That single repaint re-resolves raw keys to FIT but the settle window
    # keeps the committed level on COARSE -- and must schedule the deferred
    # settle frame.
    now[0] += 0.010  # 10 ms after the coarse frame
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    assert scheduled, (
        "single zoom reset repaint changed raw LOD keys but scheduled no "
        "follow-up frame: committed LOD stays downscaled with no further input"
    )
    delay_ms, fire = scheduled.pop(0)
    assert 1 <= delay_ms <= 100

    # The deferred settle frame fires after the window and commits FIT.
    now[0] += (delay_ms + 1) / 1000.0
    fire()
    assert canvas.updated == updates_before + 2
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == FIT
    assert scheduled == []


def test_continuous_zoom_debounce_still_waits_for_stable_target(monkeypatch):
    """Debounce parity: a moving raw target still holds until 100 ms stable."""
    from tabs.image_compare.canvas.rhi_renderer.renderer import RhiCanvasRenderer
    from ui.canvas_infra.viewport.state import set_zoom_level

    renderer = RhiCanvasRenderer()
    canvas = _FakeCanvas(renderer)
    now = [100.0]
    scheduled: list = []
    _install_render_stubs(monkeypatch, renderer, canvas, now, scheduled)

    set_zoom_level(canvas, 0.1)
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    scheduled.clear()

    # Burst step 1: raw target MID at t=+10 ms -> held, timer armed for 100 ms.
    now[0] = 100.010
    set_zoom_level(canvas, 0.25)
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    assert len(scheduled) == 1

    # Burst step 2 at t=+40 ms: raw target FIT resets the settle clock; the
    # outstanding timer is coalesced (still one arm), committed stays COARSE.
    now[0] = 100.040
    set_zoom_level(canvas, 1.0)
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    assert len(scheduled) == 1

    # Timer fires at t=+110 ms while the stable target is only 70 ms old:
    # still held, and a second arm waits the remaining 30 ms.
    now[0] = 100.110
    _delay, fire = scheduled.pop(0)
    fire()
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == COARSE
    assert len(scheduled) == 1
    delay_ms, fire = scheduled.pop(0)
    assert 25 <= delay_ms <= 35

    now[0] += (delay_ms + 1) / 1000.0
    fire()
    _render_frame(renderer, canvas)
    assert renderer._lod_committed_keys == FIT
    assert scheduled == []

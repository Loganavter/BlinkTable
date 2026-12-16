"""Preview-first display gate for the Multi Compare live canvas.

A fresh preview tier is the first display tier. Even when the pixel tier is
display-ready (including a shared spill whose pyramid another tab already
completed, so the same inherited uid resolves to a complete pyramid), the
composition flush must draw the preview first, mark it applied, and only
promote the full tier on a later composition refresh.

Red-before candidate: on the pre-fix tree ``cache.resolve`` returns the full
store immediately and the canvas never selects the preview.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QColor, QImage

from engine.store import pyramid_registry, shared_pixel_registry as spr
from engine.store.tiled_pixel_store import TiledPixelStore
from tabs.multi_compare.models import CompareSlot, LeafNode, MultiCompareState
from tabs.multi_compare.pipeline.cache import MultiComparePixelCache
from tabs.multi_compare.ui import canvas_widget as canvas_widget_mod


@pytest.fixture
def env(tmp_path):
    spr.clear()
    pyramid_registry.clear()
    e = _GateEnv(tmp_path)
    try:
        yield e
    finally:
        for cache in e.caches:
            cache.clear()
        for canvas in e.canvases:
            canvas._composition_flush.cancel()
            canvas.deleteLater()
        for handle in e.handles:
            spr.release(handle)
        spr.clear()
        pyramid_registry.clear()


@pytest.fixture(autouse=True)
def _qapp(qapp):
    return qapp


@pytest.fixture(autouse=True)
def _visible_canvas(monkeypatch):
    monkeypatch.setattr(canvas_widget_mod, "_is_canvas_visible", lambda _w: True)


class _GateEnv:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.handles: list = []
        self.caches: list[MultiComparePixelCache] = []
        self.canvases: list = []
        self._n = 0

    def write_png(self, name: str | None = None, *, color=(10, 120, 200)) -> Path:
        self._n += 1
        path = self.tmp_path / (name or f"img{self._n}.png")
        Image.new("RGBA", (320, 200), (*color, 255)).save(path)
        return path

    def shared_complete_store(self, path: Path) -> TiledPixelStore:
        """Publish a real shared spill, complete its pyramid as the first
        tab's base, then acquire the second tab's view (same inherited uid)."""
        base = TiledPixelStore.from_path(str(path))
        h_first = spr.publish(str(path), base)
        assert h_first is not None
        self.handles.append(h_first)
        pyr = pyramid_registry.ensure_pyramid(h_first.store)
        assert pyr is not None
        pyr.build_all()
        assert pyr.is_complete()

        h_second = spr.acquire(str(path))
        assert h_second is not None
        self.handles.append(h_second)
        inherited = pyramid_registry.pyramid_for(h_second.store)
        assert inherited is not None and inherited.is_complete()
        return h_second.store

    def acquire(self, path: Path) -> TiledPixelStore:
        handle = spr.acquire(str(path))
        assert handle is not None
        self.handles.append(handle)
        return handle.store

    def complete_store(self, width=320, height=200, color=(200, 40, 40)) -> TiledPixelStore:
        store = TiledPixelStore.from_pil(Image.new("RGBA", (width, height), color))
        pytest.importorskip("engine.store.pyramid_registry")
        pyr = pyramid_registry.ensure_pyramid(store)
        assert pyr is not None
        pyr.build_all()
        assert pyr.is_complete()
        return store

    def cache(self, **kwargs) -> MultiComparePixelCache:
        cache = MultiComparePixelCache(**kwargs)
        self.caches.append(cache)
        return cache

    def canvas(self, cache: MultiComparePixelCache, paths: list[Path]):
        canvas = canvas_widget_mod.MultiCompareCanvasWidget()
        canvas.pixel_cache = cache
        slots = [CompareSlot(id=i, path=p) for i, p in enumerate(paths)]
        root = LeafNode(0) if len(slots) == 1 else None
        canvas.state = MultiCompareState(slots=slots, root=root)
        uploads: list[tuple[int, object]] = []
        image_pass = canvas._renderer.image_pass

        def _upload(slot_id, source):
            uploads.append((int(slot_id), source))
            image_pass.slot_pixel_sources[int(slot_id)] = source

        def _remove(slot_id):
            image_pass.slot_pixel_sources.pop(int(slot_id), None)

        canvas.upload_pixel_source = _upload
        canvas.remove_texture = _remove
        canvas.update = lambda *a, **k: None
        canvas.request_view_update = lambda: None
        self.canvases.append(canvas)
        return canvas, uploads


def _preview(color: QColor | int = 0xFF3060A0, w=160, h=100) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGBA8888)
    img.fill(color if isinstance(color, QColor) else QColor(color).rgba())
    assert not img.isNull()
    return img


def _flush(canvas) -> None:
    canvas._composition_flush.cancel()
    canvas._flush_composition()


def test_shared_spill_fresh_load_picks_preview_then_flips_on_refresh(env):
    """Full shared spill + complete shared pyramid must not bypass preview."""
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview = _preview()
    cache = env.cache()
    cache.put_preview(path, preview)
    cache.put_pixel(path, store)
    # Pre-fix cache.resolve already returns the full store (the bypass).
    from tabs.multi_compare.pipeline.cache import resolve_slot_source

    slot = CompareSlot(id=0, path=path)
    assert resolve_slot_source(cache, slot) is store

    canvas, uploads = env.canvas(cache, [path])
    assert canvas._slot_sources()[0] is preview, (
        "a fresh preview must be the first display tier even with a complete "
        "shared pyramid"
    )

    _flush(canvas)
    assert uploads and uploads[-1] == (0, preview), (
        "the first composition flush must draw the preview, not the store"
    )

    # The same-tick full tier arrived before the first flush: a follow-up
    # composition refresh must be scheduled for a later tick.
    assert canvas._composition_flush.pending is True
    canvas._composition_flush.cancel()

    _flush(canvas)
    assert uploads[-1] == (0, store), "second composition refresh promotes the full store"
    assert canvas._slot_sources()[0] is store


def test_same_tick_preview_and_full_before_first_flush_schedules_followup(env):
    """Preview and full both land before the first flush: preview paints
    once, then the follow-up refresh promotes full without a fixed sleep."""
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview = _preview(0xFF20B060)
    cache = env.cache()
    cache.put_preview(path, preview)
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    _flush(canvas)
    assert [src for _sid, src in uploads] == [preview]
    assert canvas._composition_flush.pending is True
    canvas._composition_flush.cancel()

    _flush(canvas)
    assert [src for _sid, src in uploads] == [preview, store]


def test_same_image_preview_does_not_redegrade_after_flip(env):
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview = _preview()
    cache = env.cache()
    cache.put_preview(path, preview)
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    _flush(canvas)
    assert uploads[-1] == (0, preview)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store)

    for _ in range(2):
        _flush(canvas)
        assert canvas._slot_sources()[0] is store, (
            "same-image preview re-degraded the applied full store (flip-flop)"
        )
    assert all(src is not preview for _sid, src in uploads[1:])


def test_genuinely_new_preview_wins_over_applied_store(env):
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview_a = _preview(0xFF3060A0)
    preview_b = _preview(0xFFA06030)
    cache = env.cache()
    cache.put_preview(path, preview_a)
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    _flush(canvas)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store)

    cache.put_preview(path, preview_b)
    assert canvas._slot_sources()[0] is preview_b, (
        "a genuinely new image's preview must win over the previous store"
    )
    _flush(canvas)
    assert uploads[-1] == (0, preview_b)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store)


def test_slot_removal_and_id_reuse_resets_tracking(env):
    path_a = env.write_png("a.png", color=(10, 120, 200))
    path_b = env.write_png("b.png", color=(200, 120, 10))
    store_a = env.shared_complete_store(path_a)
    store_b = env.shared_complete_store(path_b)
    preview_a = _preview(0xFF3060A0)
    preview_b = _preview(0xFFA06030)
    cache = env.cache()
    cache.put_preview(path_a, preview_a)
    cache.put_pixel(path_a, store_a)
    cache.put_preview(path_b, preview_b)
    cache.put_pixel(path_b, store_b)
    canvas, uploads = env.canvas(cache, [path_a])

    _flush(canvas)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store_a)

    # Remove slot 0, then recycle id 0 for path_b.
    canvas.state = MultiCompareState(slots=[], root=None)
    _flush(canvas)
    canvas.state = MultiCompareState(
        slots=[CompareSlot(id=0, path=path_b)], root=LeafNode(0)
    )
    _flush(canvas)
    assert uploads[-1] == (0, preview_b), (
        "reused slot id inherited the old image's applied/superseded state"
    )


def test_path_change_same_slot_id_resets_tracking(env):
    path_a = env.write_png("a.png", color=(10, 120, 200))
    path_b = env.write_png("b.png", color=(200, 120, 10))
    store_a = env.shared_complete_store(path_a)
    store_b = env.shared_complete_store(path_b)
    preview_a = _preview(0xFF3060A0)
    preview_b = _preview(0xFFA06030)
    cache = env.cache()
    cache.put_preview(path_a, preview_a)
    cache.put_pixel(path_a, store_a)
    cache.put_preview(path_b, preview_b)
    cache.put_pixel(path_b, store_b)
    canvas, uploads = env.canvas(cache, [path_a])

    _flush(canvas)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store_a)

    canvas.state = MultiCompareState(
        slots=[CompareSlot(id=0, path=path_b)], root=LeafNode(0)
    )
    assert canvas._slot_sources()[0] is preview_b
    _flush(canvas)
    assert uploads[-1] == (0, preview_b)


def test_cache_eviction_and_reload_resets_tracking(env):
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview = _preview()
    cache = env.cache()
    cache.put_preview(path, preview)
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    _flush(canvas)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store)

    # Eviction + re-put of the same preview object (new cycle, same image uid):
    # the eviction must reset the superseded-preview guard so the preview is
    # shown as a fresh tier again instead of skipping straight to the store.
    cache.evict(path)
    new_store = env.acquire(path)
    cache.put_preview(path, preview)
    cache.put_pixel(path, new_store)
    assert canvas._slot_sources()[0] is preview, (
        "eviction/reload inherited the old superseded-preview guard"
    )
    _flush(canvas)
    assert uploads[-1] == (0, preview)


def test_in_place_file_overwrite_reload_resets_tracking(env):
    path = env.write_png()
    store = env.shared_complete_store(path)
    preview = _preview()
    cache = env.cache()
    cache.put_preview(path, preview)
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    _flush(canvas)
    canvas._composition_flush.cancel()
    _flush(canvas)
    assert uploads[-1] == (0, store)

    # Rewrite in place (new mtime/size -> new cache key) and supply the new
    # cycle's preview + full tiers. The preview must win again.
    Image.new("RGBA", (120, 90), (200, 10, 10, 255)).save(path)
    new_store = env.shared_complete_store(path)
    new_preview = _preview(0xFF109020)
    cache.put_preview(path, new_preview)
    cache.put_pixel(path, new_store)
    assert canvas._slot_sources()[0] is new_preview, (
        "in-place reload inherited the previous content's applied state"
    )


def test_no_preview_falls_back_to_display_ready_store(env):
    path = env.write_png()
    store = env.shared_complete_store(path)
    cache = env.cache()
    cache.put_pixel(path, store)
    canvas, uploads = env.canvas(cache, [path])

    assert canvas._slot_sources()[0] is store
    _flush(canvas)
    assert uploads == [(0, store)]
    assert canvas._composition_flush.pending is False

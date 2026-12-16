"""Cross-slot DnD guard: loading stays true through the full-res stage.

While one slot decodes a dropped image, a second drop into the other slot
emits ``document`` and runs ``resync_current_image_slots`` for both slots.
``set_current_image`` skips its destructive cache-miss clear only while
``ImageLoadService.is_loading(path)`` is true. The preview-first seam used to
pop the single-flight entry when the preview arrived, so the full-res stage
(which is where a large image actually spends its time) looked "not loading"
and a concurrent drop could clear/reload the first slot -> canvas flicker.

This pins the lifecycle at the service level: preview delivery keeps the
entry, full-store delivery releases it.
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage

from tabs.image_compare.pipeline.image_load_service import ImageLoadService


class _FakeCache:
    def get_pixel(self, path, crop_service=None):
        return None

    def get_preview(self, path, crop_service=None):
        return None

    def put_pixel(self, path, crop_service, store):
        pass

    def put_preview(self, *args, **kwargs):
        pass


def test_preview_delivery_keeps_loading_until_full_store_arrives(monkeypatch, tmp_path):
    from tabs._shared import loading_pipeline as seam
    from tabs.image_compare.pipeline.abort import AbortSignal
    from tabs.image_compare.use_cases import image_decode as decode

    path = tmp_path / "slow.png"
    path.write_bytes(b"slow-image")
    cache = _FakeCache()
    calls: list[object] = []

    def _fake_seam(_cache, _path, _slot, on_ready, on_error, **kwargs):
        calls.append(on_ready)
        return AbortSignal()

    monkeypatch.setattr(seam, "ensure_async", _fake_seam)
    monkeypatch.setattr(decode, "on_image_loaded", lambda *a, **k: None)
    full_loaded: list[tuple] = []
    controller = SimpleNamespace(
        pipeline=SimpleNamespace(cache=cache),
        thread_pool=None,
        _on_full_image_loaded=lambda *args: full_loaded.append(args),
    )
    service = ImageLoadService(
        cache=cache,
        get_crop_service=lambda: None,
        get_store=lambda: None,
        get_thread_pool=lambda: object(),
    )
    sig = service.ensure_async(str(path), 1, 0, controller)
    assert sig is not None
    assert len(calls) == 1
    on_ready = calls[0]

    preview = QImage(8, 8, QImage.Format.Format_RGBA8888)
    preview.fill(QColor(10, 20, 30))
    on_ready(1, str(path), preview)

    assert service.is_loading(str(path)) is True, (
        "a preview is only stage one; the full-res worker is still in flight"
    )
    assert service.key_for(str(path), None) in service._inflight
    assert full_loaded == []

    full_store = object()
    on_ready(1, str(path), full_store)

    assert full_loaded and full_loaded[-1][0] is full_store
    assert service.is_loading(str(path)) is False
    assert service.key_for(str(path), None) not in service._inflight

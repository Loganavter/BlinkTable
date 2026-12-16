"""Shared fresh-preview backing policy contract (one owner for IC + MC).

Pins the invariant moved into ``engine.cache.preview_backing``: a fresh
preview is the first display tier, a display-ready store replaces it only
after the preview was applied, a same-image preview never re-degrades an
applied store (superseded-preview guard), a genuinely new image preview
wins, cross-slot swap keeps an already-applied store, and no-preview
fallback is unchanged.
"""

from __future__ import annotations

from PIL import Image

from engine.cache.image_identity import image_uid
from engine.store import pyramid_registry
from engine.store.tiled_pixel_store import TiledPixelStore
from engine.cache.preview_backing import (
    PreviewBackingTracker,
    pick_display_with_preview_backing,
)


def _complete_store() -> TiledPixelStore:
    pyramid_registry.clear()
    store = TiledPixelStore.from_pil(Image.new("RGBA", (128, 128), "red"))
    pyramid = pyramid_registry.ensure_pyramid(store)
    assert pyramid is not None
    pyramid.build_all()
    assert pyramid.is_complete()
    return store


def test_shared_picker_fresh_preview_then_flip_then_superseded_guard():
    store = _complete_store()
    preview = Image.new("RGBA", (64, 48), "blue")
    preview_uid = image_uid(preview)
    try:
        assert pick_display_with_preview_backing(store, preview) is preview
        assert (
            pick_display_with_preview_backing(
                store, preview, last_applied_uid=preview_uid
            )
            is store
        )
        assert (
            pick_display_with_preview_backing(
                store,
                preview,
                last_applied_uid=image_uid(store),
                superseded_preview_uid=preview_uid,
            )
            is store
        )
    finally:
        store.close()
        pyramid_registry.clear()


def test_shared_picker_new_preview_wins_over_old_store():
    store = _complete_store()
    old_preview = Image.new("RGBA", (32, 32), "blue")
    new_preview = Image.new("RGBA", (48, 48), "green")
    try:
        picked = pick_display_with_preview_backing(
            store,
            new_preview,
            last_applied_uid=image_uid(store),
            superseded_preview_uid=image_uid(old_preview),
        )
        assert picked is new_preview
    finally:
        store.close()
        pyramid_registry.clear()


def test_shared_picker_cross_slot_swap_keeps_applied_store():
    store = _complete_store()
    preview = Image.new("RGBA", (64, 48), "blue")
    try:
        picked = pick_display_with_preview_backing(
            store,
            preview,
            last_applied_uid=12345,
            other_slot_applied_uid=image_uid(store),
        )
        assert picked is store
    finally:
        store.close()
        pyramid_registry.clear()


def test_shared_picker_no_preview_fallback_unchanged():
    store = _complete_store()
    try:
        assert pick_display_with_preview_backing(store, None) is store
        assert pick_display_with_preview_backing(None, None) is None
    finally:
        store.close()
        pyramid_registry.clear()


def test_tracker_records_preview_then_store_and_guards_same_image():
    store = _complete_store()
    preview = Image.new("RGBA", (64, 48), "blue")
    tracker = PreviewBackingTracker()
    try:
        tracker.sync_slots({"slot": ("path-a", 0)})
        first = tracker.pick("slot", store=store, preview=preview)
        assert first is preview
        tracker.note_applied("slot", first, store=store, preview=preview)

        second = tracker.pick("slot", store=store, preview=preview)
        assert second is store
        tracker.note_applied("slot", second, store=store, preview=preview)

        steady = tracker.pick("slot", store=store, preview=preview)
        assert steady is store

        new_preview = Image.new("RGBA", (64, 48), "yellow")
        assert tracker.pick("slot", store=store, preview=new_preview) is new_preview
    finally:
        store.close()
        pyramid_registry.clear()


def test_tracker_identity_change_and_slot_removal_reset():
    store = _complete_store()
    preview = Image.new("RGBA", (64, 48), "blue")
    tracker = PreviewBackingTracker()
    try:
        tracker.sync_slots({"slot": ("path-a", 0)})
        tracker.note_applied(
            "slot",
            tracker.pick("slot", store=store, preview=preview),
            store=store,
            preview=preview,
        )
        tracker.note_applied(
            "slot",
            tracker.pick("slot", store=store, preview=preview),
            store=store,
            preview=preview,
        )
        assert tracker.pick("slot", store=store, preview=preview) is store

        # Path/epoch identity change resets the slot's ledger.
        tracker.sync_slots({"slot": ("path-b", 0)})
        assert tracker.pick("slot", store=store, preview=preview) is preview

        # Slot removal prunes the entry entirely.
        tracker.note_applied(
            "slot",
            tracker.pick("slot", store=store, preview=preview),
            store=store,
            preview=preview,
        )
        tracker.sync_slots({})
        assert tracker.pick("slot", store=store, preview=preview) is preview
    finally:
        store.close()
        pyramid_registry.clear()


def test_ic_picker_delegates_to_shared_policy(monkeypatch):
    from tabs.image_compare.presenters.image_canvas.background_parts.use_cases import (
        preview as ic_preview,
    )
    from engine.cache import preview_backing as shared

    calls: list[tuple] = []

    def _spy(*candidates, **kwargs):
        calls.append((candidates, kwargs))
        return "shared-result"

    monkeypatch.setattr(shared, "pick_display_with_preview_backing", _spy)
    got = ic_preview.pick_display_with_preview_backing(
        "store",
        "preview",
        None,
        last_applied_uid=1,
        superseded_preview_uid=2,
        other_slot_applied_uid=3,
    )
    assert got == "shared-result"
    assert calls == [
        (
            ("store", "preview", None),
            {
                "last_applied_uid": 1,
                "superseded_preview_uid": 2,
                "other_slot_applied_uid": 3,
            },
        )
    ]

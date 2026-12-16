"""Fresh-preview display-tier policy shared by live canvases.

Invariant: a slot's fresh preview tier is its first display tier. A pixel/full
tier (including a shared spill whose pyramid is already complete through an
inherited image uid) may replace the preview only after the preview has been
applied to the canvas once. A same-image preview must never re-degrade an
already-applied store (superseded-preview guard); a genuinely new preview/image
wins immediately; with no preview, ``pick_display_image`` fallback is unchanged.

``pick_display_with_preview_backing`` is the stateless policy;
``record_preview_backing_choice`` is the per-slot uid bookkeeping;
``PreviewBackingTracker`` wraps both with slot-identity resets for canvases
whose slots can be removed, recycled, retargeted or evicted. Per-canvas
slot/epoch/flush integration stays in the canvas layer.
"""

from __future__ import annotations

from engine.cache.display_image_picker import pick_display_image
from engine.cache.image_identity import image_uid


def _safe_uid(obj):
    if obj is None:
        return None
    try:
        return image_uid(obj)
    except Exception:
        return None


def pick_display_with_preview_backing(
    *candidates,
    last_applied_uid=None,
    superseded_preview_uid=None,
    other_slot_applied_uid=None,
):
    """Pick the display (stored) role with fresh-preview backing.

    ``pick_display_image`` only returns a ``TiledPixelStore`` once its pyramid
    can back the display, so first load naturally shows the preview. Content
    changes (swap, next image, auto-crop resizing the store, a fresh preview
    arriving while a complete pyramid is still installed) can bypass that:
    the store's pyramid is already ready, so the canvas would flip straight to
    tiles whose fallback-LOD baseline is the previous content -- the new
    preview never appears.

    While the preview is fresh (its uid differs from the slot's last-applied
    display uid and from the preview the installed store superseded), prefer
    it regardless of pyramid state. A preview matching ``other_slot_applied_uid``
    through the store candidate is a cross-slot swap of an already-uploaded
    image and keeps the store (its preview would briefly mis-size canvas-px
    overlays).
    """
    preview = candidates[1] if len(candidates) > 1 else None
    if preview is not None:
        uid = _safe_uid(preview)
        applied_uids = set()
        if last_applied_uid is not None:
            applied_uids.add(last_applied_uid)
        store_candidate = candidates[0] if candidates else None
        store_uid = _safe_uid(store_candidate)
        if store_uid and other_slot_applied_uid and store_uid == other_slot_applied_uid:
            return store_candidate
        if uid and uid not in applied_uids and uid != superseded_preview_uid:
            return preview
    return pick_display_image(*candidates)


def record_preview_backing_choice(
    last_display: dict,
    applied_preview: dict,
    superseded_preview: dict,
    slot,
    picked,
    *,
    preview=None,
    store=None,
) -> None:
    """Update per-slot uid ledgers for one display pick applied to canvas.

    Uses ``image_uid`` equality (not ``is``): a recreated ``QImage`` from the
    same file has a new identity but the same stable uid. A store application
    records the previously-applied preview uid as superseded so the same
    image's preview can never preempt its store.
    """
    if picked is None:
        return
    uid = _safe_uid(picked)
    if uid is None or uid == 0:
        return
    last_display[slot] = uid
    preview_uid = _safe_uid(preview)
    store_uid = _safe_uid(store)
    if preview_uid is not None and preview_uid != 0 and uid == preview_uid:
        applied_preview[slot] = uid
    elif store_uid is not None and store_uid != 0 and uid == store_uid:
        prev_applied = applied_preview.get(slot)
        if prev_applied is not None:
            superseded_preview[slot] = prev_applied


class PreviewBackingTracker:
    """Per-slot applied-display ledger with identity-change resets.

    ``sync_slots(identities)`` is the authoritative live set: slots absent
    from the mapping are pruned, and an entry whose identity token changed
    (slot id reuse, path change, cache invalidation epoch, reload) is reset so
    the new cycle starts with its fresh preview. ``pick`` is read-only;
    ``note_applied`` advances the ledger only after a composition flush
    applied the chosen source.
    """

    def __init__(self) -> None:
        self._last_display: dict = {}
        self._applied_preview: dict = {}
        self._superseded_preview: dict = {}
        self._identities: dict = {}

    def _forget(self, slot) -> None:
        self._last_display.pop(slot, None)
        self._applied_preview.pop(slot, None)
        self._superseded_preview.pop(slot, None)
        self._identities.pop(slot, None)

    def sync_slots(self, identities: dict) -> None:
        live = set(identities)
        for ledger in (
            self._last_display,
            self._applied_preview,
            self._superseded_preview,
            self._identities,
        ):
            for slot in list(ledger):
                if slot not in live:
                    self._forget(slot)
        for slot, identity in identities.items():
            if slot in self._identities and self._identities[slot] != identity:
                self._forget(slot)
            self._identities[slot] = identity

    def pick(self, slot, *, store, preview, other_slot_applied_uid=None):
        return pick_display_with_preview_backing(
            store,
            preview,
            last_applied_uid=self._last_display.get(slot),
            superseded_preview_uid=self._superseded_preview.get(slot),
            other_slot_applied_uid=other_slot_applied_uid,
        )

    def note_applied(self, slot, picked, *, store=None, preview=None) -> None:
        record_preview_backing_choice(
            self._last_display,
            self._applied_preview,
            self._superseded_preview,
            slot,
            picked,
            preview=preview,
            store=store,
        )

    def last_applied_uid(self, slot):
        return self._last_display.get(slot)

    def reset(self) -> None:
        self._last_display.clear()
        self._applied_preview.clear()
        self._superseded_preview.clear()
        self._identities.clear()

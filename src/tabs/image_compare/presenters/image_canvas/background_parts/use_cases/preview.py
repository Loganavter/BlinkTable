"""Preview-tier picker for the IC live canvas (thin owner + use_cases).

Split from ``render_flow.py`` per ``docs/dev/CODE_PATTERNS.md`` — ``render_flow``
keeps the thin delegators (import forwarding), this module owns the picker
bodies as plain functions. ``_update_preview_tracking`` takes ``presenter``
as its first argument (CODE_PATTERNS: functions taking the owner); the
pure picker helpers keep their original signatures.

The fresh-preview backing policy itself lives in
``engine.cache.preview_backing`` (one owner shared by the live canvases).
"""

from engine.cache.image_identity import image_uid
from engine.cache import preview_backing as _shared_preview_backing


def pick_display_with_preview_backing(
    *candidates, last_applied_uid=None, superseded_preview_uid=None, other_slot_applied_uid=None
):
    """Display-pair picker for the live canvas (stored role).

    Thin delegator to the shared fresh-preview policy
    (``engine.cache.preview_backing.pick_display_with_preview_backing``);
    keep this signature for existing callers/tests.
    """
    return _shared_preview_backing.pick_display_with_preview_backing(
        *candidates,
        last_applied_uid=last_applied_uid,
        superseded_preview_uid=superseded_preview_uid,
        other_slot_applied_uid=other_slot_applied_uid,
    )


def _display_cache_key(image1, image2):
    """Stored-role ids for the *effective* display pair.

    Must mirror ``live_presentation.display_cache_key``'s shape
    (``(uid1, uid2, size1, size2)``): ``upload_pil_images`` persists it as
    ``_stored_image_ids`` and ``textures_are_current`` compares the next
    plan's key against it, so a preview-backed apply has to record the
    preview ids -- otherwise the pyramid-complete pick would compute store
    ids and the flip would be skipped by the scene-only path.
    """
    return (
        image_uid(image1),
        image_uid(image2),
        image1.size if image1 is not None else None,
        image2.size if image2 is not None else None,
    )


def _update_preview_tracking(presenter, picked_by_slot: dict) -> None:
    """Remember which preview uid was last shown per slot and which preview
    a store superseded -- using ``image_uid`` equality, not ``is``.

    Must be called on *any* successful pick (dual, scene-only, single-side)
    so the ``pick_display_with_preview_backing`` freshness check
    (last_applied/superseded) can gate the next store pick correctly.
    A recreated ``QImage`` from the same file has a different ``id``/``is``
    but the same ``image_uid`` -- ``is`` comparison misses it and the flip-
    flop guard never arms.
    """
    try:
        doc = presenter.store.get_session_state_slot("document")
    except Exception:
        doc = None
    try:
        img_state = presenter.store.viewport.session_data.image_state
    except Exception:
        img_state = None
    last_display = dict(getattr(presenter, "_last_display_uids", None) or {})
    applied = dict(getattr(presenter, "_last_applied_preview_uid", None) or {})
    superseded = dict(getattr(presenter, "_last_superseded_preview_uid", None) or {})
    for slot, picked in (picked_by_slot or {}).items():
        if picked is None:
            continue
        try:
            uid = image_uid(picked)
        except Exception:
            continue
        if uid is None or uid == 0:
            continue
        preview = None
        store_img = None
        try:
            if doc is not None:
                path = getattr(doc, f"image{slot}_path", None)
                # Phase 3: preview via PipelineCache, not document field
                from tabs.image_compare.pipeline.session import resolve_session_controller

                _ctrl2 = resolve_session_controller(presenter)
                _pl2 = getattr(_ctrl2, "pipeline", None) if _ctrl2 is not None else None
                if _pl2 is not None and path:
                    try:
                        preview = _pl2.peek_preview(path)
                    except Exception:
                        preview = None
                else:
                    try:
                        ps = presenter.store.get_session_state_slot("pipeline")
                        if ps is not None and path:
                            import os

                            from tabs.image_compare.pipeline.cache import _preview_key

                            k = _preview_key(path, None, None)
                            preview = ps.preview.get(k)  # type: ignore[attr-defined]
                            if preview is not None and hasattr(preview, "isNull") and preview.isNull():
                                preview = None
                    except Exception:
                        preview = None
        except Exception:
            preview = None
        try:
            if img_state is not None:
                store_img = getattr(img_state, f"image{slot}", None)
        except Exception:
            store_img = None
        _shared_preview_backing.record_preview_backing_choice(
            last_display,
            applied,
            superseded,
            slot,
            picked,
            preview=preview,
            store=store_img,
        )
    presenter._last_display_uids = last_display
    presenter._last_applied_preview_uid = applied
    presenter._last_superseded_preview_uid = superseded

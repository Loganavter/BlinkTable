from __future__ import annotations

from engine.store.tiled_pixel_store import TiledPixelStore


def pyramid_is_display_ready(store) -> bool:
    """Whether ``store``'s pyramid can back the display tier right now.

    A pyramid whose consumer recorded a demand target (``demand_target``,
    set by ``PyramidBuildCoordinator.demand_level``) is ready as soon as that
    level is built: the fit view only needs the demanded tier, and demanding
    k=0 (base store) or a level finer than the coarsest stop never built the
    remaining coarser levels -- the old ``is_complete()``-only gate held the
    preview forever and the full-res tiles never reached the canvas. A
    pyramid without a recorded target (eager ``start_build``, tests) keeps
    the historical ``is_complete()`` rule.
    """
    try:
        from engine.store import pyramid_registry

        pyramid = pyramid_registry.pyramid_for(store)
    except Exception:
        return False
    if pyramid is None:
        return False
    needed = getattr(pyramid, "demand_target", None)
    if needed is not None:
        try:
            return bool(pyramid.is_level_built(int(needed)))
        except Exception:
            return True
    try:
        return bool(pyramid.is_complete())
    except Exception:
        return True


def pick_first_real(*candidates):
    """Picks the first non-``None`` candidate.

    Single canonical implementation of the "which image do we actually show"
    fallback chain -- see docs/dev/rendering/display-image-pipeline.md.
    Callers pass their own ordered list of candidates (live unified image,
    preview/original fallbacks).
    """
    for candidate in candidates:
        if candidate is not None:
            return candidate
    return None


def pick_display_image(*candidates):
    """``pick_first_real`` for the display (stored) role.

    A ``TiledPixelStore`` is only eligible once its mipmap pyramid has the
    level the current view needs: without a coarse level the canvas would
    have to crop+upload raw level-0 tiles (gigabytes for a 20k pair) just to
    draw an overview. Until the pyramid builder catches up, the preview-tier
    candidate stays on screen -- the same UX the old display cache gave while
    it was being built. If every candidate is a not-yet-ready store (no
    preview to fall back to), the first non-None one is returned anyway: a
    slow first frame beats a blank canvas.
    """
    for candidate in candidates:
        if candidate is None:
            continue
        if isinstance(candidate, TiledPixelStore):
            if not pyramid_is_display_ready(candidate):
                continue
        return candidate
    return pick_first_real(*candidates)

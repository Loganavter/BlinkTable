# Audit-Meta: pattern=nav-surface-registry reason="one canonical host region registry/rebuilder shared by shell, dialogs, settings, tabs and overlays; splitting it would fork row/edge semantics"
"""Host-side canonical navigation surface declarations.

Shell, dialog, settings, help, tab and overlay call sites declare data-only
:class:`NavRegion` entries on a root :class:`NavSurface` via
:func:`declare_surface_region`; the toolkit ``NavigationManager`` owns geometry
edges, occlusion, refresh signatures, focus/opener restoration, claim resolution
and CSD title-bar focusability.

Host helpers here are declaration adapters over that canonical data only:
:func:`container_control_rows` / :func:`controls_for_container` derive focusable
rows and declare each control's canonical capabilities (including the linked
extension entry pre-action built on the toolkit's retained ``bind_flyout`` /
``bind_group_flyout`` / ``link`` metadata), and the remaining names
(:func:`undeclare`, :func:`refresh_surface`, :func:`focus_owner`,
:func:`iter_node_controls`, :func:`undeclare_all_for_root`,
:func:`widget_owner_node`, :func:`widget_region_id`, :func:`claim_widget`,
:class:`NavigationSurfaceHandle`) are thin queries/operations over the live
canonical surface.  No priority ordering, shadow registry or host claim filter
exists.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable
import weakref

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.ui.managers import (
    AttachmentPolicy,
    ControlCapability,
    NavClaim,
    NavRegion,
    NavSurface,
    NavigationControl,
    NavigationManager,
    NavigationNode,
    claim_widget as _toolkit_claim_widget,
    controls_for_container as _toolkit_controls_for_container,
    focus_first_child as _toolkit_focus_first_child,
    titlebar_role,
)
from sli_ui_toolkit.ui.managers.nav_rows import group_visual_rows
from sli_ui_toolkit.ui.managers.navigation_model import _resolve_node_regions

__all__ = [
    "NavClaim",
    "NavRegion",
    "NavSurface",
    "NavigationSurfaceHandle",
    "claim_widget",
    "attach_continuation_surface",
    "container_control_rows",
    "controls_for_container",
    "declare_surface_region",
    "focus_first_child",
    "focus_owner",
    "iter_node_controls",
    "refresh_surface",
    "retarget_continuation_surface",
    "surface_continuation",
    "titlebar_role",
    "undeclare",
    "undeclare_all_for_root",
    "widget_owner_node",
    "widget_region_id",
    "with_linked_extension_entry",
]


_BLUEPRINT_ATTR = "_canonical_nav_surface_blueprint"
_WATCHER_ATTR = "_canonical_nav_surface_watcher"

_SIDES_BY_DIRECTION = {
    "up": "above",
    "down": "below",
    "left": "left",
    "right": "right",
}


@dataclass
class _SurfaceBlueprint:
    root: QWidget
    kind: str = "base"
    opener: QWidget | None = None
    on_escape: Callable[[], object] | None = None
    scroll_containers: list[QWidget] = field(default_factory=list)
    regions: "OrderedDict[int, NavRegion]" = field(default_factory=OrderedDict)
    surface: NavSurface | None = None
    built_regions: tuple[int, ...] = ()
    watcher: QObject | None = None


class NavigationSurfaceHandle:
    """Handle for one declared host region owner (idempotent unregister)."""

    def __init__(self, owner: QWidget, tag: str, root: QWidget) -> None:
        self.owner = owner
        self.tag = tag
        self.root = root

    def unregister(self) -> None:
        undeclare(self.owner)

    def refresh(self) -> None:
        refresh_surface(self.root)


def _valid(widget: object) -> bool:
    if not isinstance(widget, QWidget):
        return False
    try:
        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def _manager() -> NavigationManager:
    return NavigationManager.get_instance()


class _SurfaceWatcher(QObject):
    """Root/owner visibility watcher that republishes the canonical surface."""

    def __init__(self, root: QWidget) -> None:
        super().__init__(root)
        self._root_ref = weakref.ref(root)
        self._refresh_pending = False

    def watch(self, owner: QWidget) -> None:
        try:
            if getattr(owner, _WATCHER_ATTR, None) is self:
                return
            owner.installEventFilter(self)
            setattr(owner, _WATCHER_ATTR, self)
        except RuntimeError:
            pass

    def schedule_refresh(self) -> None:
        if self._refresh_pending:
            return
        self._refresh_pending = True

        def _run() -> None:
            if not _valid(self):
                return
            self._refresh_pending = False
            root = self._root_ref()
            if root is not None and _valid(root):
                refresh_surface(root)

        QTimer.singleShot(0, _run)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            et = event.type()
        except Exception:
            return False
        if et in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self.schedule_refresh()
            return False
        if et not in (
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.ShowToParent,
            QEvent.Type.HideToParent,
        ):
            return False
        root = self._root_ref()
        if root is None or not _valid(root):
            return False
        if obj is root and et in (QEvent.Type.Hide, QEvent.Type.HideToParent):
            try:
                _manager().cancel_click_realign()
            except Exception:
                pass
        refresh_surface(root)
        self.schedule_refresh()
        return False


def _blueprint(root: QWidget) -> _SurfaceBlueprint:
    bp = getattr(root, _BLUEPRINT_ATTR, None)
    if not isinstance(bp, _SurfaceBlueprint):
        bp = _SurfaceBlueprint(root=root)
        watcher = _SurfaceWatcher(root)
        bp.watcher = watcher
        watcher.watch(root)
        setattr(root, _BLUEPRINT_ATTR, bp)
    return bp


def _watch_owner(bp: _SurfaceBlueprint, owner: QWidget) -> None:
    watcher = bp.watcher
    if isinstance(watcher, _SurfaceWatcher):
        watcher.watch(owner)


def _manager_has_extension_links(manager: object) -> bool:
    return bool(
        getattr(manager, "_extensions", None)
        or getattr(manager, "_group_extensions", None)
    )


def with_linked_extension_entry(
    control: NavigationControl | QWidget,
) -> NavigationControl:
    """Declare the canonical entry pre-action for a linked toolkit extension.

    Toolkit ``bind_flyout`` / ``bind_group_flyout`` / ``NavigationManager.link``
    retain the side metadata (``extension_for``); a control whose widget is
    bound to an extension declares the ``DRILL_IN`` capability whose
    ``on_drill_in`` enters the extension's ``focus_first_child`` on the bound
    side.  Controls without a bound extension (or that already declare
    ``DRILL_IN``) are returned unchanged.
    """
    if isinstance(control, QWidget):
        control = NavigationControl(control)
    if not isinstance(control, NavigationControl):
        return control  # type: ignore[return-value]
    capabilities = frozenset(control.capabilities)
    if ControlCapability.DRILL_IN in capabilities:
        return control
    try:
        manager = _manager()
    except Exception:
        return control
    if not _manager_has_extension_links(manager):
        return control
    widget = control.widget
    if not _valid(widget):
        return control
    has_extension = False
    for side in ("above", "below", "left", "right"):
        try:
            extension = manager.extension_for(widget, side)
        except Exception:
            extension = None
        if isinstance(extension, QWidget) and callable(
            getattr(extension, "focus_first_child", None)
        ):
            has_extension = True
            break
    if not has_extension:
        return control

    def _drill_in(direction: str, _widget: QWidget = widget) -> bool:
        side = _SIDES_BY_DIRECTION.get(str(direction))
        if side is None:
            return False
        try:
            mgr = _manager()
            extension = mgr.extension_for(_widget, side)
        except Exception:
            return False
        if not isinstance(extension, QWidget):
            return False
        if extension is _widget:
            return False
        try:
            if extension.isAncestorOf(_widget):
                return False
        except RuntimeError:
            return False
        enter = getattr(extension, "focus_first_child", None)
        if not callable(enter):
            return False
        try:
            mgr.note_keyboard_input()
            return bool(enter())
        except Exception:
            return False

    return replace(
        control,
        capabilities=capabilities | {ControlCapability.DRILL_IN},
        on_drill_in=_drill_in,
    )


def surface_continuation(
    anchor: QWidget,
    *,
    side: str = "below",
    enter_from: str | None = None,
    exit_to_anchor: str | None = None,
    key_authority: str = "shared",
    enter_policy: str = "optional",
    on_enter: Callable[[], object] | None = None,
) -> AttachmentPolicy:
    """Canonical attached-continuation policy for a host flyout/surface."""
    return AttachmentPolicy(
        anchor=anchor,
        side=side,
        enter_from=enter_from,
        exit_to_anchor=exit_to_anchor,
        key_authority=key_authority,
        enter_policy=enter_policy,
        on_enter=on_enter,
    )


def attach_continuation_surface(
    surface: object,
    anchor: QWidget,
    *,
    side: str = "below",
    enter_from: str | None = None,
    exit_to_anchor: str | None = None,
    key_authority: str = "shared",
    enter_policy: str = "optional",
    on_enter: Callable[[], object] | None = None,
    opener: QWidget | None = None,
) -> NavigationNode | None:
    """Attach a surface's registered canonical layer to *anchor*.

    ``SurfaceHost.register_nav_section`` creates the layer before the surface is
    shown; the host declares the continuation relationship right after show
    (opener focus return, shared band, no focus steal on push).
    """
    if not isinstance(anchor, QWidget):
        return None
    node = getattr(surface, "_navigation_layer", None)
    if node is None:
        return None
    node.attachment = surface_continuation(
        anchor,
        side=side,
        enter_from=enter_from,
        exit_to_anchor=exit_to_anchor,
        key_authority=key_authority,
        enter_policy=enter_policy,
        on_enter=on_enter,
    )
    node.opener = opener if isinstance(opener, QWidget) else anchor
    return node


def retarget_continuation_surface(surface: object, anchor: QWidget) -> bool:
    """Point an already attached surface layer at a new opener/anchor."""
    if not isinstance(anchor, QWidget):
        return False
    node = getattr(surface, "_navigation_layer", None)
    if node is None:
        return False
    attachment = getattr(node, "attachment", None)
    if not isinstance(attachment, AttachmentPolicy):
        return False
    node.attachment = replace(attachment, anchor=anchor)
    node.opener = anchor
    return True


def _shown_under(widget: QWidget, owner: QWidget | None) -> bool:
    try:
        current: QWidget | None = widget
        while current is not None:
            if current.isHidden():
                return False
            if owner is not None and current is owner:
                break
            current = current.parentWidget()
        return True
    except RuntimeError:
        return False


def container_control_rows(
    container: QWidget,
    owner: QWidget | None = None,
) -> list[list[NavigationControl]]:
    """Canonical control rows of one wrapper container, visual bands kept."""
    if not _valid(container):
        return []
    try:
        if container.isHidden():
            return []
    except RuntimeError:
        return []
    controls = [
        with_linked_extension_entry(control)
        for control in _toolkit_controls_for_container(container)
        if _shown_under(control.widget, owner or container)
    ]
    if not controls:
        return []
    by_widget = {id(control.widget): control for control in controls}
    rows: list[list[NavigationControl]] = []
    for band in group_visual_rows([control.widget for control in controls]):
        row: list[NavigationControl] = []
        for widget in band:
            control = by_widget.get(id(widget))
            if control is not None:
                row.append(control)
        if row:
            rows.append(row)
    return rows


def _publish_surface(bp: _SurfaceBlueprint, *, force: bool = False) -> None:
    root = bp.root
    if not _valid(root):
        return
    live_entries: list[tuple[int, NavRegion, str]] = []
    for key, region in bp.regions.items():
        owner = region.owner
        if owner is None or not _valid(owner):
            continue
        try:
            if owner.isHidden():
                continue
        except RuntimeError:
            continue
        base = region.id or type(owner).__name__
        live_entries.append((key, region, str(base)))
    live_keys = tuple(key for key, _region, _base in live_entries)
    try:
        manager = _manager()
        live_layers = list(manager.layers)
    except Exception:
        return
    if not force and bp.surface is not None and live_keys == bp.built_regions:
        own_index = None
        last_base_index = None
        for index, layer in enumerate(live_layers):
            if layer.owner is root and getattr(layer, "surface", None) is bp.surface:
                own_index = index
            if (
                getattr(layer, "kind", "base") == "base"
                and getattr(layer, "parent", None) is None
            ):
                last_base_index = index
        if own_index is not None and own_index == last_base_index:
            return
    used_ids: set[str] = set()
    built: list[NavRegion] = []
    for _key, region, base in live_entries:
        rid = base
        suffix = 2
        while rid in used_ids:
            rid = f"{base}-{suffix}"
            suffix += 1
        used_ids.add(rid)
        if rid != region.id:
            region = replace(region, id=rid)
        built.append(region)
    try:
        surface = NavSurface(
            root,
            tuple(built),
            kind=bp.kind,
            opener=bp.opener if _valid(bp.opener) else None,
            on_escape=bp.on_escape,
            scroll_containers=tuple(
                container
                for container in bp.scroll_containers
                if _valid(container)
            ),
        )
    except Exception:
        return
    try:
        manager.declare_nav_surface(surface)
    except Exception:
        return
    bp.surface = surface
    bp.built_regions = live_keys


def declare_surface_region(
    root: QWidget,
    region: NavRegion,
    *,
    kind: str = "base",
    opener: QWidget | None = None,
    on_escape: Callable[[], object] | None = None,
    scroll_containers: Iterable[QWidget] = (),
) -> NavigationSurfaceHandle:
    """Add/replace one canonical ``NavRegion`` on *root*'s ``NavSurface``."""
    if not isinstance(root, QWidget):
        raise TypeError("declare_surface_region expects a QWidget root")
    if not isinstance(region, NavRegion):
        raise TypeError("declare_surface_region expects a NavRegion")
    bp = _blueprint(root)
    if kind:
        bp.kind = kind
    if opener is not None:
        bp.opener = opener
    if on_escape is not None:
        bp.on_escape = on_escape
    for container in scroll_containers:
        if isinstance(container, QWidget) and all(
            existing is not container for existing in bp.scroll_containers
        ):
            bp.scroll_containers.append(container)
    key = id(region.owner)
    bp.regions[key] = region
    _watch_owner(bp, region.owner)
    _publish_surface(bp, force=True)
    return NavigationSurfaceHandle(region.owner, region.id, root)


def refresh_surface(root: QWidget) -> None:
    """Re-publish *root*'s canonical surface if its live node is gone/stale."""
    if not _valid(root):
        return
    bp = getattr(root, _BLUEPRINT_ATTR, None)
    if not isinstance(bp, _SurfaceBlueprint):
        return
    _publish_surface(bp, force=False)


def _root_for_owner(owner: QWidget) -> QWidget | None:
    current: QWidget | None = owner
    seen: set[int] = set()
    while isinstance(current, QWidget) and id(current) not in seen:
        seen.add(id(current))
        bp = getattr(current, _BLUEPRINT_ATTR, None)
        if isinstance(bp, _SurfaceBlueprint) and id(owner) in bp.regions:
            return current
        try:
            current = current.parentWidget()
        except RuntimeError:
            break
    try:
        window = owner.window()
    except RuntimeError:
        window = None
    if isinstance(window, QWidget):
        bp = getattr(window, _BLUEPRINT_ATTR, None)
        if isinstance(bp, _SurfaceBlueprint) and id(owner) in bp.regions:
            return window
    return None


def undeclare(owner: QWidget) -> None:
    if not isinstance(owner, QWidget):
        return
    root = _root_for_owner(owner)
    if root is None:
        return
    bp = getattr(root, _BLUEPRINT_ATTR, None)
    if not isinstance(bp, _SurfaceBlueprint):
        return
    if bp.regions.pop(id(owner), None) is None:
        return
    _publish_surface(bp, force=True)


def undeclare_all_for_root(root: QWidget) -> None:
    if not _valid(root):
        return
    bp = getattr(root, _BLUEPRINT_ATTR, None)
    if not isinstance(bp, _SurfaceBlueprint):
        return
    bp.regions.clear()
    _publish_surface(bp, force=True)


def focus_owner(
    owner: QWidget, *, reason: Qt.FocusReason | None = None
) -> bool:
    if not _valid(owner):
        return False
    try:
        manager = _manager()
    except Exception:
        return False
    if reason is None:
        reason = manager.current_focus_reason()
    try:
        layers = list(manager.layers)
    except Exception:
        return False
    for node in reversed(layers):
        if getattr(node, "owner", None) is owner:
            if _toolkit_focus_first_child(node, manager):
                return True
        try:
            resolved_regions = _resolve_node_regions(node, include_occluded=True)
        except Exception:
            resolved_regions = ()
        for resolved in resolved_regions:
            region = resolved.region
            region_owner = region.owner if region.owner is not None else getattr(node, "owner", None)
            if region_owner is not owner and getattr(region, "container", None) is not owner:
                continue
            for row in resolved.rows:
                for control in row:
                    if id(control) in resolved.painted_sub_ids:
                        continue
                    widget = control.widget
                    try:
                        if widget.isVisible() and widget.isEnabled():
                            widget.setFocus(reason)
                            return True
                    except RuntimeError:
                        continue
    return False


def iter_node_controls(node) -> list[tuple[Any, Any]]:
    """``(region, control)`` pairs resolved live for one canonical node."""
    try:
        from sli_ui_toolkit.ui.managers.navigation_model import _resolve_node_regions

        out: list[tuple[Any, Any]] = []
        for resolved in _resolve_node_regions(node, include_occluded=True):
            for row in resolved.rows:
                for control in row:
                    out.append((resolved.region, control))
        return out
    except Exception:
        pass
    out = []
    for region in getattr(node, "regions", ()) or ():
        source = getattr(region, "rows", ())
        if callable(source):
            try:
                raw = source() or ()
            except Exception:
                raw = ()
        else:
            raw = source or ()
        for item in raw:
            if item is None:
                continue
            members = list(item) if isinstance(item, (list, tuple)) else [item]
            for member in members:
                if isinstance(member, NavigationControl):
                    out.append((region, member))
                elif isinstance(member, QWidget):
                    out.append((region, NavigationControl(member)))
    return out


def controls_for_container(
    container: QWidget,
    scroll_containers: Iterable[QWidget] = (),
) -> list[NavigationControl]:
    return [
        with_linked_extension_entry(control)
        for control in _toolkit_controls_for_container(
            container, scroll_containers
        )
    ]


def claim_widget(
    widget: QWidget, manager: NavigationManager | None = None
) -> NavClaim | None:
    """Canonical widget -> owning layer/region/control claim (toolkit-owned)."""
    if not isinstance(widget, QWidget):
        return None
    mgr = manager if manager is not None else _manager()
    claim = _toolkit_claim_widget(widget, mgr)
    if claim is None or claim.region_id is None:
        return None
    return claim


def widget_owner_node(
    widget: QWidget | None, manager: NavigationManager | None = None
):
    if not isinstance(widget, QWidget):
        return None
    claim = claim_widget(widget, manager)
    return claim.node if claim is not None else None


def widget_region_id(
    widget: QWidget | None, manager: NavigationManager | None = None
) -> str | None:
    if not isinstance(widget, QWidget):
        return None
    claim = claim_widget(widget, manager)
    return claim.region_id if claim is not None else None

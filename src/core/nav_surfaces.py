# Audit-Meta: pattern=nav-surface-registry reason="one canonical host region registry/rebuilder shared by shell, dialogs, settings, tabs and overlays; splitting it would fork row/edge semantics"
"""Host-side canonical navigation surface declarations.

Every host surface (shell, tabs, dialogs, overlays) declares itself here as a
canonical :class:`NavigationRegion` inside one base surface per window.  The
toolkit owns key routing, edge policy, capabilities and focus restore; this
module only builds region/control data from widgets and row containers and
keeps the per-window base surface ordered like the host's visual layout.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLayout, QMainWindow, QWidget

from sli_ui_toolkit.managers import (
    NavigationControl,
    NavigationManager,
    NavigationRegion,
)
from sli_ui_toolkit.ui.managers.nav_rows import (
    accepts_keyboard_focus,
    group_visual_rows,
    is_scroll_pane,
)
from sli_ui_toolkit.ui.managers.navigation_model import (
    ControlCapability,
    _effective_capabilities,
    _effective_idle_keys,
    _is_editing,
)

__all__ = [
    "NavigationSurfaceHandle",
    "declare_auto_surface",
    "declare_rows_surface",
    "declare_toolbar_navigation",
    "controls_for_container",
    "focus_owner",
    "iter_node_controls",
    "refresh_surface",
    "undeclare",
    "undeclare_all_for_root",
    "widget_owner_node",
    "widget_region_id",
]


@dataclass
class _Entry:
    owner: QWidget
    tag: str
    region_id: str
    rows_provider: Callable[[], Any] | None
    mode: str = "containers"  # containers | explicit | auto
    layout: str = "rows"
    edges: dict[str, str] = field(default_factory=dict)
    wrap: bool = False
    on_escape: Callable[[], object] | None = None
    single_control: bool = True
    priority: int = 0
    handle: "NavigationSurfaceHandle | None" = None

    def alive(self) -> bool:
        owner = self.owner
        if not _valid(owner):
            return False
        try:
            return bool(owner.isVisible())
        except RuntimeError:
            return False


@dataclass
class _RootState:
    root: QWidget
    entries: "OrderedDict[int, _Entry]" = field(default_factory=OrderedDict)
    node: Any = None
    kind: str = "base"
    filter: QObject | None = None
    surface_owner: QWidget | None = None
    auto_region_ids: set[str] = field(default_factory=set)
    signature: Any = None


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


class _RootFilter(QObject):
    def __init__(self, root: QWidget) -> None:
        super().__init__(root)
        self._root_ref = root

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            et = event.type()
        except Exception:
            return False
        if et in (
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.ShowToParent,
            QEvent.Type.HideToParent,
        ):
            refresh_surface(self._root_ref)
        elif et in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            _schedule_refresh(self._root_ref)
        return False


def _valid(widget: object) -> bool:
    if not isinstance(widget, QWidget):
        return False
    try:
        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def _manager() -> NavigationManager:
    return NavigationManager.get_instance()


def _registry(manager: NavigationManager) -> dict[int, _RootState]:
    reg = getattr(manager, "_host_nav_surface_registry", None)
    if not isinstance(reg, dict):
        reg = {}
        setattr(manager, "_host_nav_surface_registry", reg)
    return reg


def _make_surface_owner(root: QWidget) -> QWidget:
    if isinstance(root, QDialog):
        return root
    anchor = QWidget(root)
    anchor.setObjectName("_HostNavSurfaceAnchor")
    anchor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    anchor.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    anchor.setFixedSize(1, 1)
    anchor.move(-4, -4)
    anchor.show()
    return anchor


def _root_state(
    root: QWidget, *, create: bool = True, surface_owner: QWidget | None = None
) -> _RootState | None:
    manager = _manager()
    reg = _registry(manager)
    key = id(root)
    state = reg.get(key)
    if state is not None:
        if not _valid(state.root):
            reg.pop(key, None)
            state = None
        elif state.root is not root:
            reg.pop(key, None)
            state = None
    if state is None and create:
        state = _RootState(
            root=root,
            surface_owner=surface_owner if surface_owner is not None else _make_surface_owner(root),
        )
        filt = _RootFilter(root)
        root.installEventFilter(filt)
        state.filter = filt
        reg[key] = state
        manager_ref = manager

        def _forget_root(_obj=None, k=key, m=manager_ref, r=reg):
            gone = r.pop(k, None)
            if gone is not None:
                gone.entries.clear()
                gone.node = None
            try:
                # Force the toolkit's stale-layer prune now that the owner's
                # C++ side is gone, so no dead base layer lingers until a read.
                m.layers
            except Exception:
                pass

        try:
            root.destroyed.connect(_forget_root)
        except Exception:
            pass
    elif surface_owner is not None and state is not None:
        state.surface_owner = surface_owner
    return state


def _schedule_refresh(root: QWidget) -> None:
    try:
        if not _valid(root):
            return
    except Exception:
        return
    filt = root.findChild(_RootFilter)
    if filt is not None:
        if getattr(filt, "_refresh_pending", False):
            return
        filt._refresh_pending = True
        QTimer.singleShot(
            0,
            lambda r=root, f=filt: (
                setattr(f, "_refresh_pending", False),
                refresh_surface(r),
                None,
            )[2],
        )
        return
    QTimer.singleShot(0, lambda r=root: (refresh_surface(r), None)[1])


def _center_x(widget: QWidget) -> float:
    try:
        point = widget.mapToGlobal(widget.rect().center())
        return float(point.x())
    except Exception:
        return 0.0


def _visible_to_owner(widget: QWidget, owner: QWidget | None) -> bool:
    """Whether *widget* is effectively visible inside *owner*'s shown subtree."""
    try:
        if widget.isHidden() or not widget.isVisible():
            return False
        parent = widget.parentWidget()
        while parent is not None:
            if parent.isHidden():
                return False
            if parent is owner:
                break
            parent = parent.parentWidget()
        return True
    except RuntimeError:
        return False


def _is_usable_leaf(widget: QWidget, owner: QWidget | None) -> bool:
    return (
        _valid(widget)
        and accepts_keyboard_focus(widget)
        and not is_scroll_pane(widget)
        and _visible_to_owner(widget, owner)
    )


def _leaf_focusables_in_container(
    row: QWidget, owner: QWidget | None = None
) -> list[QWidget]:
    """Live, visible, enabled keyboard-focusable leaves of *row* (no containers)."""
    if not _valid(row):
        return []
    try:
        candidates = [
            child
            for child in row.findChildren(QWidget)
            if _is_usable_leaf(child, owner)
        ]
    except RuntimeError:
        return []
    if not candidates:
        return [row] if _is_usable_leaf(row, owner) else []
    # A candidate that owns other candidates is a container, not a leaf.
    leaves = [
        child
        for child in candidates
        if not any(other is not child and child.isAncestorOf(other) for other in candidates)
    ]
    return leaves or candidates


def _container_visual_bands(
    row: QWidget, owner: QWidget | None = None
) -> list[list[QWidget]]:
    """Visual row bands for one declared container, in top-to-bottom order."""
    leaves = _leaf_focusables_in_container(row, owner)
    try:
        return [band for band in group_visual_rows(leaves) if band]
    except RuntimeError:
        return []


def _row_focusables_in_container(row: QWidget) -> list[QWidget]:
    leaves = _leaf_focusables_in_container(row)
    try:
        leaves.sort(key=_center_x)
    except Exception:
        pass
    return leaves


def _coerce_member(item: object) -> QWidget | None:
    if isinstance(item, NavigationControl):
        return item.widget
    if isinstance(item, QWidget):
        return item
    return None


def _control_for(widget: QWidget, entry: _Entry) -> NavigationControl:
    return NavigationControl(
        widget,
        on_escape=entry.on_escape,
    )


def _entry_rows(entry: _Entry) -> list[list[NavigationControl]]:
    if not entry.alive():
        return []
    owner = entry.owner
    try:
        if entry.mode == "auto":
            widgets = [
                w
                for w in owner.findChildren(QWidget)
                if w is not owner
                and accepts_keyboard_focus(w)
                and not is_scroll_pane(w)
                and w.isVisible()
                and w.isEnabled()
            ]
            rows: list[list[NavigationControl]] = []
            for band in group_visual_rows(widgets):
                if band:
                    rows.append([_control_for(w, entry) for w in band])
            return rows
    except RuntimeError:
        return []

    provider = entry.rows_provider
    if provider is None:
        return []
    try:
        raw = provider() or []
    except Exception:
        return []
    rows = []
    if entry.mode == "explicit":
        for item in raw:
            if item is None:
                continue
            if isinstance(item, (list, tuple)):
                controls = []
                for member in item:
                    if isinstance(member, NavigationControl):
                        controls.append(member)
                        continue
                    w = _coerce_member(member)
                    if w is not None:
                        controls.append(_control_for(w, entry))
            else:
                if isinstance(item, NavigationControl):
                    controls = [item]
                else:
                    w = _coerce_member(item)
                    controls = [_control_for(w, entry)] if w is not None else []
            if controls:
                rows.append(controls)
        return rows

    for item in raw:
        if item is None:
            continue
        if isinstance(item, NavigationControl):
            rows.append([item])
            continue
        if isinstance(item, (list, tuple)):
            controls = []
            for member in item:
                if isinstance(member, NavigationControl):
                    controls.append(member)
                    continue
                w = _coerce_member(member)
                if w is None or not _valid(w):
                    continue
                if controls:
                    rows.append(controls)
                    controls = []
                for band in _container_visual_bands(w, owner):
                    rows.append([_control_for(child, entry) for child in band])
            if controls:
                rows.append(controls)
            continue
        if isinstance(item, QWidget):
            if not _valid(item):
                continue
            for band in _container_visual_bands(item, owner):
                rows.append([_control_for(w, entry) for w in band])
    return rows


def _entry_edges(
    state: _RootState,
    active: list[_Entry],
    index: int,
    entry: _Entry,
) -> dict[str, str]:
    edges = {"left": "consume", "right": "consume", "tab": "yield", "backtab": "yield"}
    if entry.wrap:
        edges["up"] = "wrap"
        edges["down"] = "wrap"
    else:
        edges["up"] = active[index - 1].region_id if index > 0 else "consume"
        edges["down"] = (
            active[index + 1].region_id if index + 1 < len(active) else "consume"
        )
    if entry.edges:
        for key, value in entry.edges.items():
            if value == "prev":
                edges[key] = active[index - 1].region_id if index > 0 else "consume"
            elif value == "next":
                edges[key] = (
                    active[index + 1].region_id
                    if index + 1 < len(active)
                    else "consume"
                )
            else:
                edges[key] = value
    return edges


def _control_signature(control: NavigationControl) -> tuple:
    return (
        id(control.widget),
        tuple(sorted(control.capabilities)),
        tuple(sorted(control.idle_keys)),
        id(control.on_activate),
        id(control.on_adjust),
        id(control.on_idle_key),
        id(control.on_caret),
        id(control.on_page_scroll),
        id(control.on_escape),
        id(control.on_enter),
        id(control.on_leave),
        control.name,
        tuple(_control_signature(sub) for sub in control.sub_targets),
    )


def _rows_signature(entry: _Entry):
    try:
        rows = _entry_rows(entry)
    except Exception:
        return object()
    return tuple(
        tuple(_control_signature(control) for control in row)
        for row in rows
    )


def _surface_signature(
    state: _RootState,
    active: list[_Entry],
    edges_list: list[dict[str, str]],
) -> tuple:
    owner = state.surface_owner if state.surface_owner is not None else state.root
    return (
        state.kind,
        id(owner),
        tuple(
            (
                entry.region_id,
                entry.layout,
                entry.mode,
                id(entry.owner),
                tuple(sorted(edges.items())),
                tuple(sorted(entry.edges.items())),
                entry.wrap,
                id(entry.on_escape),
                _rows_signature(entry),
            )
            for entry, edges in zip(active, edges_list)
        ),
    )


def refresh_surface(root: QWidget) -> None:
    if not _valid(root):
        return
    state = _root_state(root, create=False)
    if state is None:
        return
    manager = _manager()
    for key, entry in list(state.entries.items()):
        if not _valid(entry.owner):
            state.entries.pop(key, None)
    entries_in_order = list(state.entries.values())
    active = [
        entry
        for _idx, entry in sorted(
            enumerate(entries_in_order),
            key=lambda pair: (pair[1].priority, pair[0]),
        )
        if entry.alive()
    ]
    used_ids: set[str] = set()
    for entry in active:
        base = entry.region_id or entry.tag or type(entry.owner).__name__
        rid = base
        suffix = 2
        while rid in used_ids:
            rid = f"{base}-{suffix}"
            suffix += 1
        entry.region_id = rid
        used_ids.add(rid)
    edges_list = [_entry_edges(state, active, index, entry) for index, entry in enumerate(active)]
    signature = _surface_signature(state, active, edges_list)
    node = state.node
    try:
        live = node is not None and any(layer is node for layer in manager.layers)
    except RuntimeError:
        live = False
    if node is not None and state.signature == signature and live:
        return
    regions: list[NavigationRegion] = []
    state.auto_region_ids = {
        entry.region_id for entry in active if entry.mode == "auto"
    }
    for entry, edges in zip(active, edges_list):
        regions.append(
            NavigationRegion(
                layout=entry.layout,
                id=entry.region_id,
                rows=lambda e=entry: _entry_rows(e),
                edges=edges,
            )
        )
    try:
        owner = state.surface_owner if state.surface_owner is not None else root
        node = manager.declare_surface(owner, regions, kind=state.kind)
    except Exception:
        return
    state.node = node
    state.signature = signature
    _ensure_extension_bridge()


def _ensure_entry_visible(owner: QWidget, root: QWidget) -> None:
    try:
        if owner is root or hasattr(owner, "_nav_surface_watch"):
            return
        owner._nav_surface_watch = True  # type: ignore[attr-defined]
        filt = root.findChild(_RootFilter)
        if filt is not None:
            owner.installEventFilter(filt)
    except Exception:
        pass


def _drop_entry(owner_key: int, root: QWidget) -> None:
    """Forget one destroyed region owner and refresh its root surface."""
    try:
        manager = _manager()
        reg = getattr(manager, "_host_nav_surface_registry", None)
        if not isinstance(reg, dict):
            return
        state = reg.get(id(root))
        if state is None or state.entries.pop(owner_key, None) is None:
            return
        if _valid(root):
            refresh_surface(root)
    except Exception:
        pass


def declare_rows_surface(
    owner: QWidget,
    rows: Sequence[Any] | Callable[[], Sequence[Any]],
    *,
    tag: str = "rows",
    mode: str = "containers",
    root: QWidget | None = None,
    layout: str = "rows",
    edges: dict[str, str] | None = None,
    wrap: bool = False,
    on_escape: Callable[[], object] | None = None,
    kind: str = "base",
    surface_owner: QWidget | None = None,
    priority: int = 0,
) -> NavigationSurfaceHandle:
    _ensure_bridge()
    target_root = root if root is not None else owner.window()
    if target_root is None:
        target_root = owner
    state = _root_state(target_root, surface_owner=surface_owner)
    assert state is not None
    state.kind = kind
    provider = rows if callable(rows) else (lambda rows=rows: rows)
    key = id(owner)
    existing = state.entries.get(key)
    if existing is not None and existing.owner is owner:
        entry = existing
        entry.tag = tag
        entry.rows_provider = provider
        entry.mode = mode
        entry.layout = layout
        entry.edges = dict(edges or {})
        entry.wrap = wrap
        entry.on_escape = on_escape
        entry.priority = priority
    else:
        entry = _Entry(
            owner=owner,
            tag=tag,
            region_id=tag,
            rows_provider=provider,
            mode=mode,
            layout=layout,
            edges=dict(edges or {}),
            wrap=wrap,
            on_escape=on_escape,
            priority=priority,
        )
        state.entries[key] = entry
        if owner is not target_root:
            try:
                owner.destroyed.connect(
                    lambda _obj=None, k=key, r=target_root: _drop_entry(k, r)
                )
            except Exception:
                pass
    handle = NavigationSurfaceHandle(owner, tag, target_root)
    entry.handle = handle
    _ensure_entry_visible(owner, target_root)
    refresh_surface(target_root)
    _reassert_surfaces()
    return handle


def declare_auto_surface(
    owner: QWidget,
    *,
    tag: str = "auto",
    root: QWidget | None = None,
    edges: dict[str, str] | None = None,
    wrap: bool = False,
    on_escape: Callable[[], object] | None = None,
    kind: str = "base",
    priority: int = 0,
) -> NavigationSurfaceHandle:
    return declare_rows_surface(
        owner,
        [],
        tag=tag,
        mode="auto",
        root=root,
        edges=edges,
        wrap=wrap,
        on_escape=on_escape,
        kind=kind,
        priority=priority,
    )


# Toolkit-compatible helper name used by tab code; canonical implementation.
def declare_toolbar_navigation(
    owner: QWidget,
    rows: Sequence[Any] | Callable[[], Sequence[Any]],
    *,
    tag: str = "toolbar",
    root: QWidget | None = None,
    edges: dict[str, str] | None = None,
    wrap: bool = False,
) -> NavigationSurfaceHandle:
    return declare_rows_surface(
        owner,
        rows,
        tag=tag,
        mode="containers",
        root=root,
        edges=edges,
        wrap=wrap,
    )


def undeclare(owner: QWidget) -> None:
    if not isinstance(owner, QWidget):
        return
    try:
        manager = _manager()
    except Exception:
        return
    reg = getattr(manager, "_host_nav_surface_registry", None)
    if not isinstance(reg, dict):
        return
    roots: list[QWidget] = []
    for state in list(reg.values()):
        entry = state.entries.pop(id(owner), None)
        if entry is not None:
            roots.append(state.root)
    for root in roots:
        refresh_surface(root)


def undeclare_all_for_root(root: QWidget) -> None:
    state = _root_state(root, create=False)
    if state is None:
        return
    state.entries.clear()
    refresh_surface(root)


def focus_owner(owner: QWidget, *, reason: Qt.FocusReason | None = None) -> bool:
    if not _valid(owner):
        return False
    try:
        manager = _manager()
    except Exception:
        return False
    if reason is None:
        reason = manager.current_focus_reason()
    reg = getattr(manager, "_host_nav_surface_registry", None)
    if not isinstance(reg, dict):
        return False
    for state in reg.values():
        entry = state.entries.get(id(owner))
        if entry is None:
            continue
        for row in _entry_rows(entry):
            for control in row:
                widget = control.widget
                try:
                    if widget.isVisible() and widget.isEnabled():
                        widget.setFocus(reason)
                        return True
                except RuntimeError:
                    continue
    return False


def _reassert_surfaces() -> None:
    """Keep each host root surface above toolkit-owned nested base surfaces."""
    try:
        manager = _manager()
    except Exception:
        return
    reg = getattr(manager, "_host_nav_surface_registry", None)
    if not isinstance(reg, dict):
        return
    layers = list(manager.layers)
    base_layers = [layer for layer in layers if getattr(layer, "kind", "") == "base"]
    if not base_layers:
        return
    for state in list(reg.values()):
        root = state.root
        if not _valid(root) or not state.entries:
            continue
        node = state.node
        if node is not None and any(layer is node for layer in base_layers):
            continue
        refresh_surface(root)


_BRIDGE: QObject | None = None
_BRIDGE_APP: object | None = None


class _FocusBridge(QObject):
    def __init__(self, app) -> None:
        super().__init__()
        try:
            app.focusChanged.connect(self._on_focus_changed)
        except Exception:
            pass

    def _on_focus_changed(self, _old, new) -> None:  # noqa: ANN001
        if not isinstance(new, QWidget):
            return
        try:
            manager_ns = __import__(
                "sli_ui_toolkit.ui.managers.navigation_manager", fromlist=["NavigationManager"]
            )
            mgr_cls = manager_ns.NavigationManager
            manager = mgr_cls._instance
        except Exception:
            return
        if manager is None:
            return
        reg = getattr(manager, "_host_nav_surface_registry", None)
        if not isinstance(reg, dict):
            return
        for state in list(reg.values()):
            root = state.root
            if not _valid(root):
                continue
            try:
                inside = new is root or root.isAncestorOf(new)
            except RuntimeError:
                continue
            if not inside:
                continue
            try:
                layers = list(manager.layers)
            except Exception:
                return
            base = [layer for layer in layers if getattr(layer, "kind", "") == "base"]
            node = state.node
            if node is not None and any(layer is node for layer in base):
                try:
                    from sli_ui_toolkit.ui.managers.navigation_model import widget_inside_node

                    if widget_inside_node(node, new):
                        node.active_focus = new
                except Exception:
                    pass
                # A non-modal base layer above the host (the scroll-value pill)
                # restores focus to its opener when it pops. Once the keyboard
                # has moved to another host control, that opener restore would
                # steal focus back from the new control; drop the stale opener
                # instead of rebuilding the host surface.
                host_owner = state.surface_owner if state.surface_owner is not None else root
                for layer in base:
                    owner = getattr(layer, "owner", None)
                    if owner is None or owner is host_owner or owner is root:
                        continue
                    opener = getattr(layer, "opener", None)
                    if opener is not None and opener is not new:
                        try:
                            layer.opener = None
                        except Exception:
                            pass
                continue
            refresh_surface(root)
            return


class _ExtensionBridge(QObject):
    """Enter a visible side-linked extension on the matching arrow.

    The legacy section graph walked ``NavigationManager.extension_for`` on
    Up/Down/Left/Right before normal row movement and called
    ``focus_first_child`` on the linked surface (colour picker below its
    swatch, value pill above its button, settings flyout below a toolbar
    group). Canonical layers own normal row movement; this bridge only
    performs the linked hand-off while a base layer has the keyboard.
    Installed last on the app so it runs before ``NavigationManager``'s own
    event filter.
    """

    _SIDES = {
        int(Qt.Key.Key_Up): "above",
        int(Qt.Key.Key_Down): "below",
        int(Qt.Key.Key_Left): "left",
        int(Qt.Key.Key_Right): "right",
    }

    def __init__(self, app) -> None:
        super().__init__()
        self._installed_app = app
        self._entering = False

    def _control_owns_key(self, control, key: int, manager) -> bool:
        caps = _effective_capabilities(control)
        if ControlCapability.CARET in caps:
            return True
        if ControlCapability.VALUE_EDIT in caps and _is_editing(manager, control):
            return True
        if (
            ControlCapability.IDLE_ARROWS in caps
            and key in _effective_idle_keys(control)
        ):
            return True
        return False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.KeyPress:
            return False
        side = self._SIDES.get(event.key())
        if side is None or self._entering:
            return False
        try:
            from sli_ui_toolkit.ui.managers.navigation_model import _ControlIndex

            manager = _manager()
            layers = list(manager.layers)
            if not layers or getattr(layers[-1], "kind", "") != "base":
                return False
            focused = QApplication.focusWidget()
            if not isinstance(focused, QWidget) or not _valid(focused):
                return False
            node = widget_owner_node(focused, manager)
            if node is None or getattr(node, "kind", "") != "base":
                return False
            located = _ControlIndex(node).locate(focused)
            if located is None:
                return False
            if self._control_owns_key(located[3], event.key(), manager):
                return False
            extension = manager.extension_for(focused, side)
            if extension is None or not isinstance(extension, QWidget):
                return False
            if extension is focused or extension.isAncestorOf(focused):
                return False
            enter = getattr(extension, "focus_first_child", None)
            if not callable(enter):
                return False
            NavigationManager.get_instance().note_keyboard_input(int(event.key()))
            self._entering = True
            try:
                return bool(enter())
            finally:
                self._entering = False
        except Exception:
            return False

    def ensure_installed(self, app) -> None:
        if self._installed_app is not app:
            try:
                self._installed_app.removeEventFilter(self)
            except Exception:
                pass
            self._installed_app = app
        app.removeEventFilter(self)
        app.installEventFilter(self)


_EXTENSION_BRIDGE: _ExtensionBridge | None = None


def _ensure_extension_bridge() -> None:
    global _EXTENSION_BRIDGE
    app = QApplication.instance()
    if app is None:
        return
    if _EXTENSION_BRIDGE is None:
        _EXTENSION_BRIDGE = _ExtensionBridge(app)
    _EXTENSION_BRIDGE.ensure_installed(app)


def _ensure_bridge() -> None:
    global _BRIDGE, _BRIDGE_APP
    app = QApplication.instance()
    if app is None:
        return
    if _BRIDGE is not None and _BRIDGE_APP is app:
        return
    if _BRIDGE is not None:
        try:
            _BRIDGE_APP.focusChanged.disconnect(_BRIDGE._on_focus_changed)
        except Exception:
            pass
    _BRIDGE = _FocusBridge(app)
    _BRIDGE_APP = app


def _init_bridge_on_import() -> None:
    try:
        _ensure_bridge()
    except Exception:
        pass


_init_bridge_on_import()


def iter_node_controls(node) -> list[tuple[Any, Any]]:
    """``(region, control)`` pairs resolved live for one canonical node."""
    out: list[tuple[Any, Any]] = []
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
            if isinstance(item, (list, tuple)):
                members = list(item)
            else:
                members = [item]
            for member in members:
                if isinstance(member, NavigationControl):
                    out.append((region, member))
                elif isinstance(member, QWidget):
                    out.append((region, NavigationControl(member)))
    return out


def controls_for_container(row: QWidget) -> list[NavigationControl]:
    """Canonical controls for one row container (same focus rules as rows)."""
    if not _valid(row):
        return []
    return [_control_for(w, _Entry(owner=row, tag="row", region_id="row", rows_provider=None)) for w in _row_focusables_in_container(row)]


def _passive_descendant(widget: QWidget) -> bool:
    """Whether *widget* is a non-interactive label/background inside a surface."""
    try:
        if widget.focusPolicy() in (
            Qt.FocusPolicy.StrongFocus,
            Qt.FocusPolicy.ClickFocus,
        ):
            return False
        from sli_ui_toolkit.widgets import Button

        return not isinstance(widget, Button)
    except Exception:
        return False


def _explicit_content_host(owner: QWidget) -> QWidget | None:
    """Content container of a shelf owner; shelf chrome and this host are not region landings.

    Controls inside it (e.g. recents chips) claim via canonical exact control
    matches, while passive sibling labels claim via the explicit entry.
    """
    getter = getattr(owner, "content_host", None)
    if not callable(getter):
        return None
    try:
        host = getter()
    except Exception:
        return None
    return host if isinstance(host, QWidget) else None


def _entry_claiming_region(mgr, widget: QWidget) -> tuple[object, str] | None:
    reg = getattr(mgr, "_host_nav_surface_registry", None)
    if not isinstance(reg, dict):
        return None
    try:
        layers = list(mgr.layers)
    except Exception:
        layers = []
    live_nodes = {id(node) for node in layers}
    explicit_claim = None
    for state in reg.values():
        node = getattr(state, "node", None)
        if node is None or id(node) not in live_nodes:
            continue
        for entry in state.entries.values():
            if entry.mode not in ("containers", "auto", "explicit"):
                continue
            if entry.mode == "explicit" and not _passive_descendant(widget):
                continue
            owner = entry.owner
            try:
                if entry.mode == "explicit":
                    content_host = _explicit_content_host(owner)
                    if owner is widget:
                        matched = content_host is None
                    else:
                        matched = owner.isAncestorOf(widget) and widget is not content_host
                else:
                    matched = owner is widget or owner.isAncestorOf(widget)
                if matched:
                    rid = getattr(entry, "region_id", None) or entry.tag
                    claim = (node, str(rid))
                    if entry.mode != "explicit":
                        return claim
                    if explicit_claim is None:
                        explicit_claim = claim
            except RuntimeError:
                continue
    return explicit_claim


def _canonical_claim(widget: QWidget, layers, reg):
    """Best ``(node, region_id)`` claim for *widget* across canonical layers.

    Exact widget matches outrank ancestor/owner matches regardless of layer
    order. Within a pool, transient/non-base layers rank first, host root
    surfaces second, other base layers third; ties keep topmost layer order.
    """
    host_nodes = {
        getattr(state, "node", None)
        for state in (reg.values() if isinstance(reg, dict) else ())
    }
    best = None
    for order, node in enumerate(reversed(layers)):
        kind = getattr(node, "kind", "base")
        rank = 0 if kind != "base" else (1 if any(node is h for h in host_nodes) else 2)
        regions = getattr(node, "regions", ()) or ()
        for region, control in iter_node_controls(node):
            target = control.widget
            try:
                exact = target is widget
                if exact or target.isAncestorOf(widget):
                    rid = getattr(region, "id", None)
                    candidate = (
                        0 if exact else 1,
                        rank,
                        order,
                        node,
                        str(rid) if rid else None,
                    )
                    if best is None or candidate[:3] < best[:3]:
                        best = candidate
            except RuntimeError:
                continue
        owner = getattr(node, "owner", None)
        if owner is not None and kind != "base":
            try:
                exact = owner is widget
                if exact or owner.isAncestorOf(widget):
                    rid = next((getattr(r, "id", None) for r in regions), None)
                    candidate = (
                        0 if exact else 1,
                        rank,
                        order,
                        node,
                        str(rid) if rid else None,
                    )
                    if best is None or candidate[:3] < best[:3]:
                        best = candidate
            except RuntimeError:
                continue
    return None if best is None else (best[3], best[4])


def widget_owner_node(widget: QWidget | None, manager: NavigationManager | None = None):
    """Canonical node whose declared controls best claim *widget*."""
    if not isinstance(widget, QWidget):
        return None
    mgr = manager if manager is not None else _manager()
    try:
        layers = mgr.layers
    except Exception:
        return None
    reg = getattr(mgr, "_host_nav_surface_registry", None) or {}
    claim = _canonical_claim(widget, layers, reg)
    if claim is not None:
        return claim[0]
    claimed = _entry_claiming_region(mgr, widget)
    if claimed is not None:
        return claimed[0]
    return None


def widget_region_id(widget: QWidget | None, manager: NavigationManager | None = None) -> str | None:
    """Region id of the canonical node that best claims *widget*."""
    if not isinstance(widget, QWidget):
        return None
    mgr = manager if manager is not None else _manager()
    try:
        layers = mgr.layers
    except Exception:
        return None
    reg = getattr(mgr, "_host_nav_surface_registry", None) or {}
    claim = _canonical_claim(widget, layers, reg)
    if claim is not None:
        return claim[1]
    claimed = _entry_claiming_region(mgr, widget)
    if claimed is not None:
        return claimed[1]
    return None

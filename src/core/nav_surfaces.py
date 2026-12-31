# Audit-Meta: pattern=nav-surface-registry reason="one canonical host region registry/rebuilder shared by shell, dialogs, settings, tabs and overlays; splitting it would fork row/edge semantics"
"""Host-side canonical navigation surface declarations.

H1 shell/dialog call sites declare data-only :class:`NavRegion` entries on a
root :class:`NavSurface` via :func:`declare_surface_region`; the toolkit
``NavigationManager`` owns geometry edges, occlusion, refresh signatures,
focus/opener restoration, claim resolution and CSD title-bar focusability.

The legacy helper names (:func:`declare_rows_surface`,
:func:`declare_auto_surface`, :func:`declare_toolbar_navigation`,
:func:`undeclare`, :func:`refresh_surface`, :func:`focus_owner`,
:func:`iter_node_controls`, :func:`undeclare_all_for_root`,
:func:`controls_for_container`, :func:`widget_owner_node`,
:func:`widget_region_id`, :class:`NavigationSurfaceHandle`) stay available as
thin adapters while H2 migrates the remaining ``src/tabs`` callers. They
compose canonical ``NavSurface``/``NavRegion`` data only; priority ordering
is declaration order and no host key-routing, claim-precedence or edge
arithmetic remains.

Transitional shims and deletion owners:
* row-shape adapters (``declare_rows_surface``/``declare_auto_surface``/
  ``declare_toolbar_navigation``, mixed-scroll-scope legacy row segmentation
  in ``_split_legacy_region_rows``, and ``_registry`` for
  ``ui/widgets/unified_list_picker``) — H2, when tabs/overlays declare
  canonical regions directly;
* linked-extension CARET adapter (``_extension_entry_caret``) — H2/H3, when
  linked dialogs/flyouts declare a canonical opener-entry policy;
* legacy explicit-region claim filter (``_legacy_claim_allowed``) and hidden
  region claim (``_hidden_declared_claim``) — H3 after Help/tabs callers use
  canonical visible regions only.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Sequence
import weakref

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

from sli_ui_toolkit.ui.managers import (
    ControlCapability,
    NavClaim,
    NavRegion,
    NavSurface,
    NavigationControl,
    NavigationManager,
    NavigationRegion,
    claim_widget as _toolkit_claim_widget,
    controls_for_container as _toolkit_controls_for_container,
    focus_first_child as _toolkit_focus_first_child,
    titlebar_role,
)
from sli_ui_toolkit.ui.managers.nav_rows import group_visual_rows
from sli_ui_toolkit.ui.managers.navigation_model import (
    _resolve_node_regions,
    widget_inside_node,
)

__all__ = [
    "NavClaim",
    "NavRegion",
    "NavSurface",
    "NavigationSurfaceHandle",
    "claim_widget",
    "container_control_rows",
    "controls_for_container",
    "declare_auto_surface",
    "declare_rows_surface",
    "declare_surface_region",
    "declare_toolbar_navigation",
    "focus_first_child",
    "focus_owner",
    "iter_node_controls",
    "refresh_surface",
    "titlebar_role",
    "undeclare",
    "undeclare_all_for_root",
    "widget_owner_node",
    "widget_region_id",
]


_BLUEPRINT_ATTR = "_canonical_nav_surface_blueprint"
_WATCHER_ATTR = "_canonical_nav_surface_watcher"

_SIDE_BY_KEY = {
    int(Qt.Key.Key_Up): "above",
    int(Qt.Key.Key_Down): "below",
    int(Qt.Key.Key_Left): "left",
    int(Qt.Key.Key_Right): "right",
}


@dataclass
class _DeclaredRegion:
    region: NavRegion
    legacy_mode: str | None = None
    raw_edges: dict[str, str] = field(default_factory=dict)
    rows_adapter: bool = False


@dataclass
class _SurfaceBlueprint:
    root: QWidget
    kind: str = "base"
    opener: QWidget | None = None
    on_escape: Callable[[], object] | None = None
    scroll_containers: list[QWidget] = field(default_factory=list)
    regions: "OrderedDict[int, _DeclaredRegion]" = field(default_factory=OrderedDict)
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
    """Root/owner visibility watcher + canonical base-layer focus bookkeeping.

    The focus hook keeps the canonical host node's ``active_focus`` fresh and
    drops the stale opener on other visible base layers (toolkit preview
    surfaces such as the scroll-value pill) when focus moves to another host
    control. Deletion owner: H2/H3 once the toolkit owns ``active_focus``
    updates on FocusIn and clears stale base-layer openers itself.
    """

    def __init__(self, root: QWidget) -> None:
        super().__init__(root)
        self._root_ref = weakref.ref(root)
        self._refresh_pending = False
        app = QApplication.instance()
        if app is not None and hasattr(app, "focusChanged"):
            try:
                app.focusChanged.connect(self._on_focus_changed)
            except Exception:
                pass

    def watch(self, owner: QWidget) -> None:
        try:
            if getattr(owner, _WATCHER_ATTR, None) is self:
                return
            owner.installEventFilter(self)
            setattr(owner, _WATCHER_ATTR, self)
        except RuntimeError:
            pass

    def _on_focus_changed(self, _old, new) -> None:  # noqa: ANN001
        if not isinstance(new, QWidget) or not _valid(new):
            return
        root = self._root_ref()
        if root is None or not _valid(root):
            return
        try:
            if new is not root and not root.isAncestorOf(new):
                return
        except RuntimeError:
            return
        bp = getattr(root, _BLUEPRINT_ATTR, None)
        if not isinstance(bp, _SurfaceBlueprint):
            return
        try:
            manager = _manager()
            layers = list(manager.layers)
        except Exception:
            return
        base_layers = [
            layer for layer in layers if getattr(layer, "kind", "") == "base"
        ]
        node = next(
            (
                layer
                for layer in base_layers
                if layer.owner is root
                and getattr(layer, "surface", None) is bp.surface
            ),
            None,
        )
        if node is not None:
            try:
                if widget_inside_node(node, new):
                    node.active_focus = new
            except Exception:
                pass
        for layer in base_layers:
            owner = getattr(layer, "owner", None)
            if owner is None or owner is root:
                continue
            try:
                if new is owner or owner.isAncestorOf(new):
                    continue
            except RuntimeError:
                pass
            opener = getattr(layer, "opener", None)
            if opener is not None and opener is not new:
                try:
                    layer.opener = None
                except Exception:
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


def _legacy_control(widget: QWidget, on_escape: Callable[..., object] | None) -> NavigationControl:
    if on_escape is not None:
        return NavigationControl(widget, on_escape=on_escape)
    return NavigationControl(widget)


def _legacy_escape_callback(
    on_escape: Callable[..., object] | None,
) -> Callable[..., object] | None:
    if on_escape is None:
        return None

    def _escape(_control: object = None) -> object:
        return on_escape()

    return _escape


def _manager_has_extension_links(manager: object) -> bool:
    return bool(
        getattr(manager, "_extensions", None)
        or getattr(manager, "_group_extensions", None)
    )


def _extension_entry_caret(control: NavigationControl) -> NavigationControl:
    """Host transitional adapter for the legacy linked-extension entry.

    Canonical pre-action (``CARET`` capability + callback) rather than an
    app-wide key filter. Deletion owner: H2/H3 once linked extensions are
    declared as canonical opener-edge targets on their opener surface.
    """
    if ControlCapability.CARET in control.capabilities:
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

    def _caret(key: int, _widget: QWidget = widget) -> bool:
        side = _SIDE_BY_KEY.get(int(key))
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
            mgr.note_keyboard_input(int(key))
            return bool(enter())
        except Exception:
            return False

    return replace(
        control,
        capabilities=frozenset(control.capabilities)
        | {ControlCapability.CARET},
        on_caret=_caret,
    )


def _rows_source(rows: Any) -> Sequence[Any]:
    if callable(rows):
        try:
            raw = rows()
        except Exception:
            return ()
    else:
        raw = rows
    if raw is None:
        return ()
    if isinstance(raw, (NavigationControl, QWidget)):
        return (raw,)
    try:
        return list(raw)
    except TypeError:
        return ()


def _explicit_rows(
    rows: Any,
    on_escape: Callable[..., object] | None = None,
) -> list[list[NavigationControl]]:
    out: list[list[NavigationControl]] = []
    for item in _rows_source(rows):
        if item is None:
            continue
        if isinstance(item, (list, tuple)):
            controls: list[NavigationControl] = []
            for member in item:
                if isinstance(member, NavigationControl):
                    controls.append(_extension_entry_caret(member))
                elif isinstance(member, QWidget) and _valid(member):
                    controls.append(
                        _extension_entry_caret(
                            _legacy_control(member, on_escape)
                        )
                    )
            if controls:
                out.append(controls)
        elif isinstance(item, NavigationControl):
            out.append([_extension_entry_caret(item)])
        elif isinstance(item, QWidget) and _valid(item):
            out.append(
                [_extension_entry_caret(_legacy_control(item, on_escape))]
            )
    return out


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
        control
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


def _container_bands(
    container: QWidget,
    owner: QWidget | None,
    on_escape: Callable[..., object] | None = None,
) -> list[list[NavigationControl]]:
    rows = container_control_rows(container, owner)
    if not rows:
        return []
    out: list[list[NavigationControl]] = []
    for row in rows:
        built: list[NavigationControl] = []
        for control in row:
            if control.on_escape is None and on_escape is not None:
                control = replace(control, on_escape=on_escape)
            built.append(_extension_entry_caret(control))
        if built:
            out.append(built)
    return out


def _containers_rows(
    rows: Any,
    owner: QWidget | None,
    on_escape: Callable[..., object] | None = None,
) -> list[list[NavigationControl]]:
    out: list[list[NavigationControl]] = []
    for item in _rows_source(rows):
        if item is None:
            continue
        if isinstance(item, NavigationControl):
            out.append([_extension_entry_caret(item)])
            continue
        if isinstance(item, (list, tuple)):
            controls: list[NavigationControl] = []
            for member in item:
                if isinstance(member, NavigationControl):
                    controls.append(_extension_entry_caret(member))
                    continue
                if not isinstance(member, QWidget) or not _valid(member):
                    continue
                if controls:
                    out.append(controls)
                    controls = []
                out.extend(_container_bands(member, owner, on_escape))
            if controls:
                out.append(controls)
            continue
        if isinstance(item, QWidget) and _valid(item):
            out.extend(_container_bands(item, owner, on_escape))
    return out


def _row_is_scroll_scoped(row: Any) -> bool:
    members = list(row) if isinstance(row, (list, tuple)) else [row]
    for member in members:
        widget = member.widget if isinstance(member, NavigationControl) else member
        if not isinstance(widget, QWidget) or not _valid(widget):
            continue
        try:
            current = widget.parentWidget()
        except RuntimeError:
            continue
        while current is not None and _valid(current):
            if isinstance(current, QAbstractScrollArea):
                return True
            try:
                current = current.parentWidget()
            except RuntimeError:
                break
    return False


def _partition_scoped_rows(raw: Any) -> list[tuple[bool, list[Any]]]:
    rows = _rows_source(raw)
    groups: list[tuple[bool, list[Any]]] = []
    for row in rows:
        if row is None:
            continue
        scoped = _row_is_scroll_scoped(row)
        if not groups or groups[-1][0] != scoped:
            groups.append((scoped, []))
        groups[-1][1].append(row)
    return groups


def _split_legacy_region_rows(
    declared: _DeclaredRegion,
) -> list[tuple[str, Callable[[], list[Any]]]] | None:
    """Partition a legacy mixed-scope region into contiguous scroll segments.

    The toolkit canonical runtime resolves a scoped source against its scroll
    scope first and, when an explicit edge override is present, never retries
    the region's own rows. Legacy row declarations expect in-region row movement
    across a scroll boundary before the region edge override applies; separate
    adjacent regions linked up/down preserve that while H2 migrates callers.
    Deletion owner: H2.
    """
    if not declared.rows_adapter:
        return None
    if not any(v == "consume" for v in declared.raw_edges.values()):
        return None
    region = declared.region
    if not callable(region.rows):
        return None
    try:
        groups = _partition_scoped_rows(region.rows())
    except Exception:
        return None
    if len(groups) < 2:
        return None
    if not any(scoped for scoped, _ in groups):
        return None
    if all(scoped for scoped, _ in groups):
        return None
    total = len(groups)
    source = region.rows
    out: list[tuple[str, Callable[[], list[Any]]]] = []
    for index, (scoped, _rows) in enumerate(groups):
        def _segment_rows(
            _source: Any = source, _index: int = index, _total: int = total
        ) -> list[Any]:
            try:
                current = _partition_scoped_rows(_source())
            except Exception:
                return []
            if len(current) == _total:
                return list(current[_index][1])
            return []
        base = declared.region.id or type(region.owner).__name__
        out.append((base if index == 0 else f"{base}-scroll", _segment_rows))
    return out


def _publish_surface(bp: _SurfaceBlueprint, *, force: bool = False) -> None:
    root = bp.root
    if not _valid(root):
        return
    live_entries: list[tuple[_DeclaredRegion, str]] = []
    for key, declared in bp.regions.items():
        owner = declared.region.owner
        if owner is None or not _valid(owner):
            continue
        try:
            if owner.isHidden():
                continue
        except RuntimeError:
            continue
        base = declared.region.id or type(owner).__name__
        live_entries.append((declared, str(base)))
    live_keys = tuple(id(declared) for declared, _ in live_entries)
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
    slots: list[dict[str, Any]] = []
    entry_groups: list[list[int]] = []
    for entry_index, (declared, base) in enumerate(live_entries):
        region = declared.region
        segments = _split_legacy_region_rows(declared)
        group_slots: list[int] = []
        if segments:
            for segment_index, (segment_base, rows_fn) in enumerate(segments):
                slots.append(
                    {
                        "declared": declared,
                        "region": replace(region, rows=rows_fn),
                        "base": segment_base,
                        "entry": entry_index,
                        "seg": segment_index,
                        "seg_total": len(segments),
                    }
                )
                group_slots.append(len(slots) - 1)
        else:
            slots.append(
                {
                    "declared": declared,
                    "region": region,
                    "base": base,
                    "entry": entry_index,
                    "seg": 0,
                    "seg_total": 1,
                }
            )
            group_slots.append(len(slots) - 1)
        entry_groups.append(group_slots)
    used_ids: set[str] = set()
    slot_ids: list[str] = []
    for slot in slots:
        rid = str(slot["base"])
        suffix = 2
        while rid in used_ids:
            rid = f"{slot['base']}-{suffix}"
            suffix += 1
        used_ids.add(rid)
        slot_ids.append(rid)
    built: list[NavRegion] = []
    for slot_index, slot in enumerate(slots):
        declared: _DeclaredRegion = slot["declared"]
        region: NavRegion = slot["region"]
        seg: int = slot["seg"]
        seg_total: int = slot["seg_total"]
        raw_edges = (
            declared.raw_edges
            if declared.legacy_mode is not None
            else dict(region.edges)
        )
        resolved_edges: dict[str, str] = {}
        if seg_total > 1:
            if seg > 0:
                resolved_edges["up"] = slot_ids[slot_index - 1]
            if seg < seg_total - 1:
                resolved_edges["down"] = slot_ids[slot_index + 1]
        if raw_edges:
            prev_entry_slots = (
                entry_groups[slot["entry"] - 1] if slot["entry"] > 0 else []
            )
            next_entry_slots = (
                entry_groups[slot["entry"] + 1]
                if slot["entry"] + 1 < len(entry_groups)
                else []
            )
            for direction, value in raw_edges.items():
                if direction == "up" and seg_total > 1 and seg > 0:
                    continue
                if direction == "down" and seg_total > 1 and seg < seg_total - 1:
                    continue
                if value == "prev":
                    resolved_edges[direction] = (
                        slot_ids[prev_entry_slots[-1]] if prev_entry_slots else "consume"
                    )
                elif value == "next":
                    resolved_edges[direction] = (
                        slot_ids[next_entry_slots[0]] if next_entry_slots else "consume"
                    )
                else:
                    resolved_edges[direction] = value
        if slot_ids[slot_index] != region.id or resolved_edges != dict(region.edges):
            region = replace(region, id=slot_ids[slot_index], edges=resolved_edges)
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
        node = manager.declare_nav_surface(surface)
    except Exception:
        return
    bp.surface = surface
    bp.built_regions = live_keys
    for runtime_region, slot in zip(
        getattr(node, "regions", ()) or (), slots
    ):
        object.__setattr__(
            runtime_region,
            "_host_legacy_mode",
            slot["declared"].legacy_mode,
        )

def declare_surface_region(
    root: QWidget,
    region: NavRegion,
    *,
    kind: str = "base",
    opener: QWidget | None = None,
    on_escape: Callable[[], object] | None = None,
    scroll_containers: Iterable[QWidget] = (),
    claim_mode: str | None = None,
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
    bp.regions[key] = _DeclaredRegion(
        region=region,
        legacy_mode=claim_mode,
        raw_edges=dict(region.edges),
    )
    _watch_owner(bp, region.owner)
    _publish_surface(bp, force=True)
    return NavigationSurfaceHandle(region.owner, region.id, root)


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
    """Legacy row declaration adapter onto canonical ``NavRegion`` data.

    ``priority`` is accepted for H2 caller signature compatibility and
    ignored: canonical surfaces order by declaration/geometry. ``mode``
    selects rows shape (``containers``/``explicit``/``auto``).
    """
    del priority
    if not isinstance(owner, QWidget):
        raise TypeError("declare_rows_surface expects a QWidget owner")
    del surface_owner
    target_root = root if root is not None else owner.window()
    if target_root is None:
        target_root = owner
    mode_norm = str(mode).strip().lower()
    if mode_norm not in ("containers", "explicit", "auto"):
        raise ValueError(
            f"Unknown navigation declaration mode {mode!r}; expected "
            "'containers', 'explicit' or 'auto'"
        )
    raw_edges = dict(edges or {})
    if wrap:
        raw_edges.setdefault("up", "wrap")
        raw_edges.setdefault("down", "wrap")
    escape_cb = _legacy_escape_callback(on_escape)
    if mode_norm == "auto":
        region = NavRegion(
            id=str(tag or "auto"),
            owner=owner,
            rows=(),
            layout=layout,
            edges=raw_edges,
            on_escape=escape_cb,
        )
    elif mode_norm == "explicit":
        source = rows
        region = NavRegion(
            id=str(tag or "rows"),
            owner=owner,
            rows=lambda s=source: _explicit_rows(s, escape_cb),
            layout=layout,
            edges=raw_edges,
            on_escape=escape_cb,
        )
    else:
        source = rows
        region = NavRegion(
            id=str(tag or "rows"),
            owner=owner,
            rows=lambda s=source, o=owner: _containers_rows(s, o, escape_cb),
            layout=layout,
            edges=raw_edges,
            on_escape=escape_cb,
        )
    bp = _blueprint(target_root)
    if kind:
        bp.kind = kind
    key = id(owner)
    bp.regions[key] = _DeclaredRegion(
        region=region,
        legacy_mode=mode_norm,
        raw_edges=raw_edges,
        rows_adapter=True,
    )
    _watch_owner(bp, owner)
    _publish_surface(bp, force=True)
    return NavigationSurfaceHandle(owner, tag, target_root)


def declare_auto_surface(
    owner: QWidget,
    *,
    tag: str = "auto",
    root: QWidget | None = None,
    edges: dict[str, str] | None = None,
    wrap: bool = False,
    on_escape: Callable[..., object] | None = None,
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
    return _toolkit_controls_for_container(container, scroll_containers)


def _raw_legacy_claim(
    widget: QWidget, manager: NavigationManager
) -> NavClaim | None:
    """Exact/ancestor claim over raw declared controls of legacy-row regions.

    Legacy ``declare_rows_surface`` explicit/containers providers may name
    controls that the toolkit's live resolver filters out (hidden/not-yet-shown
    rows); their declared ownership still answers while H2 migrates those
    callers. Deletion owner: H2/H3.
    """
    try:
        layers = list(manager.layers)
    except Exception:
        return None
    best_key: tuple[object, ...] | None = None
    best: NavClaim | None = None
    for layer_order, node in enumerate(reversed(layers)):
        node_rank = 0 if getattr(node, "kind", "base") != "base" else (
            1 if getattr(node, "surface", None) is not None else 2
        )
        for region in getattr(node, "regions", ()) or ():
            if getattr(region, "_host_legacy_mode", None) not in (
                "explicit",
                "containers",
            ):
                continue
            source = getattr(region, "rows", ())
            try:
                raw = source() if callable(source) else source
            except Exception:
                continue
            if not raw:
                continue
            for item in raw:
                if item is None:
                    continue
                members = list(item) if isinstance(item, (list, tuple)) else [item]
                for member in members:
                    target = member.widget if isinstance(member, NavigationControl) else member
                    if not isinstance(target, QWidget) or not _valid(target):
                        continue
                    try:
                        exact = target is widget
                        ancestor = not exact and target.isAncestorOf(widget)
                    except RuntimeError:
                        continue
                    if not exact and not ancestor:
                        continue
                    depth = 0 if exact else 1
                    key: tuple[object, ...] = (
                        0 if exact else 1,
                        node_rank,
                        layer_order,
                        depth,
                        str(getattr(region, "id", "") or ""),
                    )
                    if best_key is None or key < best_key:
                        best_key = key
                        best = NavClaim(
                            widget=widget,
                            node=node,
                            region=region,
                            region_id=getattr(region, "id", None),
                            control=member if isinstance(member, NavigationControl) else None,
                            exact=exact,
                        )
    return best


def claim_widget(
    widget: QWidget, manager: NavigationManager | None = None
) -> NavClaim | None:
    if not isinstance(widget, QWidget):
        return None
    mgr = manager if manager is not None else _manager()
    claim = _toolkit_claim_widget(widget, mgr)
    if (
        claim is not None
        and claim.exact
        and getattr(claim.region, "_host_legacy_mode", None) in ("explicit", "containers")
    ):
        claim = None
    if claim is not None and not _legacy_claim_allowed(claim, widget):
        claim = None
    if claim is not None and claim.region_id is not None:
        return claim
    raw_claim = _raw_legacy_claim(widget, mgr)
    if raw_claim is not None:
        return raw_claim
    hidden = _hidden_declared_claim(widget, mgr)
    if hidden is not None:
        return hidden
    return None


def _hidden_declared_claim(
    widget: QWidget, manager: NavigationManager
) -> NavClaim | None:
    """Compatibility claim for declared regions whose owner is hidden.

    The toolkit canonical model drops hidden-owner regions from live claims;
    legacy callers (e.g. a collapsed Help sidebar) still resolve the region
    id. Deletion owner: H3 when Help's collapsed sidebar declaration no longer
    needs a hidden-region ownership answer.
    """
    current: QWidget | None = widget
    seen: set[int] = set()
    root: QWidget | None = None
    while isinstance(current, QWidget) and id(current) not in seen:
        seen.add(id(current))
        bp = getattr(current, _BLUEPRINT_ATTR, None)
        if isinstance(bp, _SurfaceBlueprint) and any(
            declared.region.owner.isAncestorOf(widget)
            or declared.region.owner is widget
            for declared in bp.regions.values()
            if _valid(declared.region.owner)
        ):
            root = current
            break
        try:
            current = current.parentWidget()
        except RuntimeError:
            break
    if root is None:
        try:
            window = widget.window()
        except RuntimeError:
            return None
        bp = getattr(window, _BLUEPRINT_ATTR, None)
        if not isinstance(bp, _SurfaceBlueprint):
            return None
        root = window
    bp = getattr(root, _BLUEPRINT_ATTR, None)
    if not isinstance(bp, _SurfaceBlueprint):
        return None
    node = None
    try:
        for layer in manager.layers:
            if layer.owner is root:
                node = layer
                break
    except Exception:
        return None
    if node is None:
        return None
    for declared in bp.regions.values():
        region = declared.region
        owner = region.owner
        if not isinstance(owner, QWidget) or not _valid(owner):
            continue
        try:
            if not owner.isHidden():
                continue
            if owner is not widget and not owner.isAncestorOf(widget):
                continue
        except RuntimeError:
            continue
        if declared.legacy_mode == "explicit" and not _legacy_passive(widget):
            continue
        return NavClaim(
            widget=widget,
            node=node,
            region=None,
            region_id=region.id,
            control=None,
            exact=False,
        )
    return None


def _legacy_passive(widget: QWidget) -> bool:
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


def _legacy_claim_allowed(claim: NavClaim, widget: QWidget) -> bool:
    if claim.exact:
        return True
    region = claim.region
    mode = getattr(region, "_host_legacy_mode", None) if region is not None else None
    if mode != "explicit":
        return True
    owner = getattr(region, "owner", None)
    if not isinstance(owner, QWidget):
        return True
    if not _legacy_passive(widget):
        return False
    getter = getattr(owner, "content_host", None)
    content_host = None
    if callable(getter):
        try:
            content_host = getter()
        except Exception:
            content_host = None
    if not isinstance(content_host, QWidget):
        content_host = None
    if owner is widget and content_host is not None:
        return False
    if content_host is not None and widget is content_host:
        return False
    return True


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


def _registry(manager: NavigationManager) -> dict[int, Any]:
    """Read-only compatibility view for H2's ``unified_list_picker`` seam.

    Derived from the toolkit's live canonical layers on each call; no host
    state is stored. Deletion owner: H2 (replaces ``_opener_up_edge`` there).
    """
    view: dict[int, Any] = {}

    class _EntryView:
        def __init__(self, region: NavigationRegion) -> None:
            self.region_id = region.id
            self.alive = lambda: True

    class _StateView:
        def __init__(self, node) -> None:
            self.node = node
            self.entries = {
                index: _EntryView(region)
                for index, region in enumerate(getattr(node, "regions", ()) or ())
            }

    try:
        layers = list(manager.layers)
    except Exception:
        layers = []
    for node in layers:
        surface = getattr(node, "surface", None)
        if surface is None:
            continue
        owner = getattr(node, "owner", None)
        if isinstance(owner, QWidget):
            view[id(owner)] = _StateView(node)
            break
        root = getattr(surface, "root", None)
        if isinstance(root, QWidget):
            view[id(root)] = _StateView(node)
    return view

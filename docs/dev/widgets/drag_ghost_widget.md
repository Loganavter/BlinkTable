# DragGhostWidget

In-window drag ghost for image/session drag & drop: translucent,
mouse-transparent widget that follows the cursor while a drag is in flight.
Host-owned (used by the drag-and-drop event layer, not a toolkit primitive).

Source: `src/ui/widgets/drag_ghost_widget.py`

## Construction

| Param | Meaning |
|---|---|
| `parent` | overlay parent — **required**; `None` raises `ValueError`. Every image ghost (carry/Move, row drag, future flows) uses the shared `image_ghost_center` factory: window overlay host, center cursor hotspot, opacity 1.0, so it can cross the tab strip and hover tabs; `scope="content"` remains an opt-in clamp for non-image callers |

`set_pixmap(pixmap)` sets the ghost image; `setOpacity` controls
translucency; `move(QPoint)` takes **global** coordinates and maps them into
the parent (`mapFromGlobal`), while non-`QPoint` args go to `QWidget.move` as
usual. Image previews and the multi-select count badge come from the single
owner `ui/widgets/image_ghost_center.py` (`image_ghost_for_sources`,
`compose_image_ghost`, `image_ghost_hotspot`, `create_image_ghost_service`,
`set_drag_source_active`), shared by gallery card drags, Image Compare
list-row drags, Multi Compare slot drags and Image Carry/Move.

Delivery and tab interaction are also shared: `events/image_carry.py` drives
the same `WorkspaceTabStrip` hover/dwell and registered drop-target protocol
as `events/drag_drop_handler.py`; the retired `WorkspaceTabCarryHint` wiggle
overlay is gone.

## Inspection

Family `DragGhostWidget` (config auto-derives; transient widget, state
intentionally empty).

Used by: `ui/widgets/drag_ghost_service.py` (`GhostService`, owns the
lifecycle); the flows reach it from `events/image_carry.py` and
`events/drag_drop_handler.py`.

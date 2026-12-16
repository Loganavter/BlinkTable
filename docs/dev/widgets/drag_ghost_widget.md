# DragGhostWidget

In-window drag ghost for image/session drag & drop: translucent,
mouse-transparent widget that follows the cursor while a drag is in flight.
Host-owned (used by the drag-and-drop event layer, not a toolkit primitive).

Source: `src/ui/widgets/drag_ghost_widget.py`

## Construction

| Param | Meaning |
|---|---|
| `parent` | overlay parent — **required**; `None` raises `ValueError`. Image carry parents to the content layer (`get_content_overlay_layer()`); row drag parents to the window overlay host so the ghost can cross the tab strip and hover tabs for cross-tab delivery |

`set_pixmap(pixmap)` sets the ghost image; `setOpacity` controls
translucency; `move(QPoint)` takes **global** coordinates and maps them into
the parent (`mapFromGlobal`), while non-`QPoint` args go to `QWidget.move` as
usual. Image previews and the multi-select count badge come from the single
owner `ui/widgets/image_ghost_center.py` (`image_ghost_for_path(s)`,
`compose_image_ghost`, `set_drag_source_active`), shared by gallery card
drags, Image Compare list-row drags, Multi Compare slot drags and Image Carry.

## Inspection

Family `DragGhostWidget` (config auto-derives; transient widget, state
intentionally empty).

Used by: `ui/widgets/drag_ghost_service.py` (`GhostService`, owns the
lifecycle); the flows reach it from `events/image_carry.py` and
`events/drag_drop_handler.py`.

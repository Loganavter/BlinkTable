# Changelog

## [11.1.0] — 2026-12-21

### Added

- **Export: "Crop to images" and "Save view".** Image Compare's still export can now
  trim the empty margins: **Crop to images** applies the images' effective crop
  windows and removes the comparison padding, and the preview, resolution fields and
  Quick Save follow the selected variant. **Save view** (both tabs) exports exactly
  the region the viewport shows, zoom and pan included, at native resolution (one
  output pixel per canvas pixel); it appears only while the view can report what it
  is showing. **Crop to images** and **Save view** replace each other because both
  decide what the saved picture is a crop of. Fresh installs default **Crop to
  images** on so the file matches the canvas; a remembered off still wins.
- **Magnifier stroke settings.** Image Compare settings now expose loupe outline
  and detection-area ring thickness (0-12 px rows), persisted through the feature's
  own profile funnel; an untouched ring keeps the canvas style width.
- **Multi Compare whole-scene camera.** Ctrl+wheel zooms the whole grid scene
  together with its margins, while a plain wheel still zooms the slot under the
  cursor.
- **Workspace tab chrome and cross-tab dragging.** Painted workspace tabs show icons
  (including the session picker) and close on the first click. Image list rows can
  be dragged across tabs with a live drop overlay, and the context-menu Move plus
  every drag and carry ghost share one centered preview.

### Changed

- **Live zoom is nearest everywhere.** The zoom-interpolation setting is gone: live
  canvas zoom always samples nearest so blocks show source pixels, while export
  keeps LANCZOS. Multi Compare magnification is nearest too, and the hidden
  movement-only magnifier interpolation plumbing was removed so the main
  interpolation method is the only filter.
- **Fresh-install defaults.** Auto-crop of black borders is off by default, so a
  fresh install shows the full pair instead of silently cropping it; an existing
  stored choice still wins. The HUD resolution chip names an active crop
  ("512x512 → 312x512").
- **Settings window footer and labels.** A hairline above Save/OK matches the
  section divider and spans the column; the primary button is "Save" (applies and
  keeps the window open), the secondary is plain "OK", and the video editor's
  Export Video button spans the settings form.
- **Video editor filmstrip.** Timeline thumbnails now render through one strip
  window pass with per-tile plans, exact tiles, cached cover thumbnails and fixed
  cell widths at every zoom level; scrolling uploads only newly entering tiles,
  zooming swaps plans instead of re-planning, the band stays opaque under
  translucent shells, the tabs and Export Video button fit without a horizontal
  scrollbar, and the timeline owns its single horizontal scrollbar.
- **Canvas previews follow the canvas.** Preview tiers are chosen from the live
  canvas size (1024/2048 buckets) and decoded at that size instead of
  full-frame-then-downscale. Load paths keep source envelope dimensions, promote
  visible tiles atomically on replacement, keep plan-owned overlays through store
  flushes and preserve pair residency across swaps.
- **Theme palette completion.** `themes.json` names the toolkit's control-family,
  overlay and surface tokens (including pending input and disabled pairs), so
  toolkit widgets no longer fall back to neutral grey and light surface buttons are
  visible on white pages; palette and Help icons follow the 2026-10-29 reference.
- **Faster startup and workspace switching.** Canvas-feature settings preload and
  the settings plugin defer until after the first frame; tab switching keeps the
  last synced comparison session and skips duplicate session-mode sync, unchanged
  tab icons and redundant chrome refreshes.
- **Control and MCP transport per platform.** The live control channel uses a Unix
  socket on POSIX and a named pipe on Windows with platform-appropriate identity
  checks; MCP stdio pins its streams to UTF-8. `point:<x,y>` targets route pointer
  verbs to the widget under any screen point, including paint-only regions.
- **Toolkit requirement.** Requires `sli-ui-toolkit==2026.12.20` (AUR floor
  `>=2026.12.20`, Flatpak pin `sli_ui_toolkit-2026.12.20.tar.gz`); help surfaces
  use the toolkit's rich text mode.

### Fixed

- **Crop and divider geometry.** The crop box, divider and split mapping share one
  ruler, so the divider no longer drifts from the seam on a cropped pair; a cropped
  pair refits on aspect change; a discrete zoom change schedules the deferred LOD
  settle repaint; and divider and magnifier strokes scale with the zoomed image in
  content pixels with sub-pixel coverage.
- **Canvas and Multi Compare.** Single-tile slots no longer paint black from a
  mipmap-incomplete texture; shared-spill loads show a fresh preview before full
  resolution; the zoom HUD stops re-raising and re-setting identical geometry; the
  glass HUD no longer spins a repaint loop at full CPU while visible; opaque canvas
  painting and label-raster reuse cut zoom frame cost; failed pyramid kicks settle
  their toast; closed pixel stores read as closed; `ViewState.clone` deep-copies
  every canvas widget state value; and the magnifier overlap highlight stays
  visible while dragging.
- **Export and codecs.** JXL encodes through the imagecodecs 2026 dedicated API and
  capability gates ask the same question; `export_crop_to_image` dispatches through
  the settings reducer; guide flyout values refresh when rewritten.
- **Project close safety.** Closing the window while a project save or open worker
  is still running is refused with a message instead of tearing down the worker
  mid-write.
- **Windows.** AI-key storage uses a user-scoped DPAPI store; the gallery digest
  cache keys on content (first and last 4 KiB) instead of NTFS creation time; the
  launcher writes forward-slash paths to requirements, and gallery nav sections
  follow the toolkit's instance `_focusable` hook.

## [11.0.1] — 2026-10-29

- Export no longer warns that a still image above 16384 px is "untested": the warning, its persisted setting, its i18n strings and the module behind it are gone. Export was and stays tiled at any size.
- The repository and the visible identity are BlinkTable; the Flatpak app-id, the AUR package name, MIME and settings keys deliberately stay as they were so installs and preferences carry over.
- README rewritten around the three session types, with three screenshots from a live instance; help pages and docs updated for the export change.

## [11.0.0] — 2026-10-22

### Changed

- **The AI model list maintains itself; the "Refresh list" button and the
  cache-status caption are gone (owner request 2026-10-22).** The discovery
  combo now re-asks the provider on app start / first settings open and on
  every entry to Image Gallery — AI (`SettingsDialog.section_shown` →
  `refresh=True`), and the combo is rebuilt only when the fetched catalog
  differs from the one on screen — an identical re-fetch keeps the current
  selection and scroll (a changed catalog is replaced, restoring the persisted
  model). With the button retired, its width goes to the dropdown
  (model field `2`, discovery combo `3`). When a fetch yields **no models at
  all** (first run offline / rejected key), the failure is reported on the
  dropdown itself as a single row ("no connection — no model list" and the
  other `models_reason_*` texts, translated in en/ru/zh/pt_BR); that row's data
  is `None`, so picking it never writes the message into the model field.
  Tests: `src/tabs/image_gallery/tests/test_settings_ai_providers.py` (23 —
  no refresh control/caption, page entry re-fetches with `refresh=True` and
  other pages do not, identical catalog keeps the combo untouched, changed
  catalog replaces it, an empty failed fetch renders one non-model error row).

- **Image Gallery — ranking now states its provenance.** A series rank is
  produced by one of two backends, and the badge / stats strip say which:
  **Algorithms** (the deterministic metric-fusion floor) or **AI (Jev)** (the
  opt-in, marked, non-deterministic Jev ranking that degrades visibly to the
  Algorithms rank). A user pick reads as **Manual**. Ranked items carry
  `rank_source` (`fusion` / `jev` / `manual`) and the gallery tracks the active
  `rank_domain`; an item with no measured axis shows **no number** (never
  `#0`). New help topic **Ranking: Algorithms and AI**; i18n added for en, ru,
  zh, pt_BR. See `plan-gallery-rank-backends-2026-10-15`.

### Fixed

- **Typing into a focused combo box no longer loses W/A/S/D/Q/E and Space.**
  The global keyboard route sends those keys to the canvas overlay whenever the
  focused widget is not a native text editor; a toolkit `ComboBox` is a
  painted `Button`, so it was not recognised as a text consumer. Measured live
  (control channel + real X keys): typing `deepseek` into the gallery's model
  list delivered only `p` and `k` — d/e/s were consumed as overlay-movement
  keys before the field saw them, and Space never opened the list. The focus
  check now also honours the toolkit's `acceptsTextKeys()` protocol, which the
  `ComboBox` implements (false while typing is disabled or the widget is
  disabled); the decision lives in one place —
  `src/events/app_event/keyboard.py::widget_accepts_text_keys`. Tests:
  `tests/test_global_keyboard_text_keys.py` (5 — overlay keys stay global for a
  plain widget, and are not stolen from a typing combo for letters or Space;
  typing-disabled/disabled combos release the keys; a native editor still
  declines them).

- **The help dialog's frame survives a context menu again (Wayland), and
  resizing stops lagging.** `ContextMenuManager` computed the RMB surface
  policy (`in_window`) and never passed it to `ContextMenu`, so every manager
  menu — including the help text menu — used the toolkit's app-wide default
  `popup` (set by `ui/icon_manager.py`). That made it a native `Qt.Popup`
  parented to the help dialog (the top-level), i.e. the documented Wayland
  compositing break (`inv-2026-10-06-ql-rhi-menu-first`): after the first menu
  the dialog's frame/alpha degraded (an opaque badge at the bottom-right
  corner) and resizing lagged. The manager now passes `surface=surface`, so
  menus are in-window overlay children as its policy intends — no native
  popup surface is created at all. Tests:
  `tests/test_context_menu.py::test_manager_applies_its_surface_policy_over_the_global_popup_default`
  and
  `tests/plugins/test_help_text_context_menu.py::test_help_text_context_menu_stays_in_window_under_the_app_popup_default`
  — both red before the fix (`_surface == "popup"`, `isWindow() is True`).

- **"Copy as Markdown" in the help viewer copies the selected fragment, not the
  whole page.** Selecting two labels (e.g. two list items) and choosing the
  menu row put the entire page on the clipboard: the mapping was a plain-text
  substring search over the page source, and a selection spanning more than one
  block never occurs verbatim there (the text index strips `1.`/`-`/`**` and
  joins blocks with blank lines), so the "best effort" fallback returned the
  full markdown. The toolkit now carries each parsed block's source geometry
  and maps the live selection through it (selected list items / headings /
  paragraphs copy their own source lines, a whole inline span keeps its
  `**`/backticks/link target, a partial span copies plain text, table cells
  keep their ` | ` separators, and Select-all still reproduces the page).
  Toolkit `CHANGELOG.md` has the mechanism; this repo pins the user-facing case
  in `tests/plugins/test_help_text_context_menu.py`
  (`test_help_copy_markdown_copies_only_the_selected_list_items` — red before:
  the clipboard held the whole page).

- **Copy actions drop the selection highlight.** Choosing "Copy" or "Copy as
  Markdown" left the text washed as if the selection were still live. The rule
  is now the toolkit's standard copy behaviour (`Text.copy_selection()` /
  `Text.copy_selection_markdown(source)` — copy, then clear), used by the help
  menu rows instead of setting the clipboard directly; the toolkit routes its
  built-in Ctrl+C paths and the default label (menu row + Ctrl+C) through the
  same rule. Toolkit CHANGELOG has the mechanism; the app test asserts the
  selection is gone after BOTH menu rows
  (`tests/plugins/test_help_text_context_menu.py`).

- **Hover no longer pops the value flyout on scroll-value controls.** The
  divider / magnifier-guide width buttons (Image Compare, Multi Compare) show
  the value **inside** the button on hover; the value pill above the button is
  a keyboard/click-focus affordance only. Hovering used to raise the pill and
  suppress the in-button digit, so the same number appeared twice and hover
  looked like a separate mode.

- **The text context menu keeps the text selection, and stays a visible
  in-window menu.** Two reported symptoms in one menu: opening it wiped the
  text selection (so every copy row came up disabled) and the menu was not a
  "real" top-level popup. The selection half is a **toolkit** bug and is
  fixed there: the document canvas treated *every* mouse press as the start
  of a selection gesture, so the right-press that opens the menu re-anchored
  the selection to a caret; non-left buttons are now ignored (toolkit PR:
  `ui/widgets/text/engine/events.py`). The popup half was tried and
  **reverted**: on Wayland/Mutter a `Qt.Popup`-surface `ContextMenu` gets a
  `wl_surface` with **no compositor role** (neither an `xdg_popup` nor a
  subsurface), so the compositor never composites it — the menu is painted
  (its buffer reaches the server) but nothing appears, and the host window's
  drawing is disturbed. Proof: a `WAYLAND_DEBUG` trace of the live app shows
  the menu's surface created with only a viewport and never given an
  `xdg_surface`, while the dialog and the main window get theirs. Both text
  menus therefore stay on the app-wide RMB surface (`in_window`), i.e. a
  child overlay of the dialog, which is always visible. A top-level-surface
  menu has no focus, so it never sees the Escape key itself — the app-level
  Escape handler now also closes the manager's active menu.

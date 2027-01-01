# Keyboard navigation (host canonical model)

Host-side guide to keyboard navigation in BlinkTable. The toolkit
`sli-ui_toolkit` owns the navigation runtime (`NavigationManager`, the
canonical snapshot and target selection, layers/regions/controls, focus
ring and modality); the host declares layout data and semantic actions
through `src/core/nav_surfaces.py` and the tab/dialog helpers built on it.
The toolkit's own `docs/dev/NAVIGATION.md` documents widget-level
capabilities and the runtime API; this page documents how the app declares
surfaces and which behaviours are pinned.

## 1. One model: layers → regions → controls

`NavigationManager.get_instance()` (re-exported by `src/core/navigation.py`)
owns one stack of `NavigationNode` layers:

- **Layers** have kinds `base`, `popup`, `flyout`, `menu`, `combo`, `modal`.
  A transient/modal layer owns the keyboard while it is the top live layer;
  `popup`/`flyout`/`menu`/`combo` pop on Escape and restore their opener.
  Inline content (hidden/added rows, revealed grids) mutates an existing
  layer's regions instead of pushing a layer.
- **Regions** are layout-only entries on a layer. The host declares
  `NavRegion(id, owner, rows, layout, scope, edges, capabilities,
  on_activate, on_caret, on_escape)`; `owner` is the bounds/claim root,
  `rows` is a sequence or zero-argument provider of `NavigationControl` /
  widget rows (an empty `rows` scans `owner`'s focusable leaves), and
  `edges` holds only semantic overrides (`consume`, `yield`, `wrap`,
  `opener`/`pop`, or another region id).
- **Controls** are `NavigationControl(widget, capabilities, callbacks,
  sub_targets, ...)` focusable leaves. Painted sub-targets (step gutter,
  etc.) share the owner widget so Qt focus stays on one Tab stop.

`NavSurface(root, regions, kind, opener, on_escape, scroll_containers)`
groups the regions of one window/dialog and declares surface-level opener,
Escape and scroll-container policies. The host never installs a second key
filter, never owns a shadow registry, and never orders regions with
integers.

## 2. Public host-facing API (`src/core/nav_surfaces.py`)

The canonical declaration entry is:

```python
from core.nav_surfaces import NavRegion, declare_surface_region

handle = declare_surface_region(
    root,                      # window/dialog root that owns the surface
    NavRegion(
        id="image-compare",
        owner=page,            # bounds / claim root
        rows=lambda: ...,      # provider re-evaluated on every dispatch
        edges={"down": "image-gallery-grid"},  # semantic overrides only
    ),
    kind="base",               # base | popup | flyout | menu | combo | modal
    opener=anchor,             # focus-return target for transient layers
    on_escape=close_action,    # surface-level Escape action
    scroll_containers=(),      # excluded focus/group-row containers
)
```

Declaration helpers and queries:

| Name | Purpose |
|---|---|
| `declare_surface_region(root, region, *, kind, opener, on_escape, scroll_containers) -> NavigationSurfaceHandle` | Add/replace one canonical region on `root`'s `NavSurface` (`handle.unregister()` → `undeclare(owner)`, `handle.refresh()` → `refresh_surface(root)`). |
| `with_linked_extension_entry(control_or_widget) -> NavigationControl` | Declare the canonical `CARET` entry capability for a control whose widget is bound to a transient flyout through the toolkit's retained `bind_flyout` / `bind_group_flyout` / `NavigationManager.link` metadata. Returns the control unchanged when no extension is bound or it already declares `CARET`. |
| `container_control_rows(container, owner=None) -> rows` | Canonical rows of one wrapper container in visual-band order (hidden/disabled/scroll-pane descendants filtered, linked-extension capability declared). |
| `controls_for_container(container, scroll_containers=()) -> controls` | Toolkit-derived focusable leaves of a container, with CSD title-bar roles promoted and linked-extension entry capabilities declared. |
| `undeclare(owner)`, `undeclare_all_for_root(root)`, `refresh_surface(root)` | Drop one region, drop the root's regions, or republish a surface when its node was dropped/stale. |
| `focus_owner(owner, reason=None) -> bool` | Focus the first visible enabled control owned by `owner` (layer owner or declared region owner). |
| `iter_node_controls(node) -> [(region, control)]` | Resolved live controls of one canonical layer (used by devtools, scenarios and coverage tests). |
| `claim_widget(widget, manager=None) -> NavClaim \| None` | Canonical widget → owning layer/region/control claim (toolkit `claim_widget`, returning `None` when no declared region claims the widget; node-only ownership is not a region claim). |
| `widget_owner_node(widget)`, `widget_region_id(widget)` | `claim.node` / `claim.region_id` shorthand. |
| `titlebar_role(widget) -> "min" \| "max" \| "close" \| None`, `focus_first_child(target, manager=None)` | Toolkit re-exports used by dialog/title-bar declarations and focus entry. |

Toolkit-facing names re-exported for host code: `NavSurface`, `NavRegion`,
`NavClaim`, `NavigationSurfaceHandle`, `claim_widget`,
`controls_for_container`, `focus_first_child`, `titlebar_role`.

App-side declaration helpers:

- `tabs.host_helpers.declare_container_navigation(owner, containers, *,
  tag, root=None, edges=None, kind="base", scroll_containers=())` — toolbar/
  grid/tab helper over `container_control_rows`; pair with
  `undeclare_navigation(owner)` on deactivate/dispose.
- `core.navigation_sections.register_tab_strip_surface(tab_strip, *, root)` /
  `register_picker_page_surface(page, *, root)` — app-shell region data
  (`tab-strip`, `session-picker`, `session-recent-header`,
  `session-recent-items`).
- `shared_toolkit.ui.decorate_dialog.register_dialog_title_bar_navigation` /
  `register_dialog_auto_navigation` (implementation in
  `shared_toolkit.ui.dialog_rows_navigation`) — CSD title-bar region and
  explicit visual rows (`rows=[[widget], ...]` or row lists of
  `NavigationControl`s). Explicit rows promote declared `ClickFocus` controls
  to `StrongFocus` leaves so the canonical arrow snapshot can land on and
  leave them.
- `ui.main_window.title_bar_navigation.declare_title_bar_surface(title_bar,
  *, root, tag="title-bar", on_escape=None, edges=None)` — top region of a
  window/dialog surface.

## 3. Target selection: strict directional band

Both cursor/click points and focused-control rectangles use one rule,
`select_target(snapshot, source, direction, *, exclude=..., band_tolerance=0,
region_id=None, scope=None)` in the toolkit's `spatial_map.py`:

1. **Eligibility** — a candidate must lie strictly ahead along the requested
   axis (`gap >= 0`) **and** its perpendicular interval must intersect the
   source's perpendicular interval within `band_tolerance`. A zero-size/point
   source requires the candidate's perpendicular span to contain the point
   coordinate. Touching edges are eligible; overlapping along the direction
   with negative gap is not.
2. **Ranking** — deterministic tuple `(directional gap,
   perpendicular center distance, rect, key, order)`. There is no
   Euclidean fallback and no centre-distance-only winner.
3. **Contained-child pre-pass** — a control source considers strictly
   contained child controls first (nested row buttons/sub-targets).
4. **No fallback** — when no candidate is eligible the result is `None` and
   the caller does not move focus; the key is consumed with no stale
   dispatch and no ring on stale focus.

`scope_entry(snapshot, scope, direction)` resolves the declared entering-edge
row/column of a scroll scope; offscreen layout rectangles never compete with
exterior controls because scroll content lives in its scope and focusing it
scrolls through `ensure_visible`.

Coordinates are window-local logical pixels (no DPR scaling, no global
`mapToGlobal` scoring). The old `|Δy|/|Δx|` centre-distance description of
cross-region edges no longer applies.

## 4. Capabilities, policies and one-step keys

Precedence for one key press is one transition:

1. **Capability pre-actions** on the focused control — `ACTIVATION` (Space/
   Return/Enter, auto-repeat suppressed), `VALUE_EDIT` (Enter begins/commits,
   Escape reverts, arrows adjust only while editing), `CARET` (declared
   caret/selection handler; returning `False` yields to the region walk),
   `IDLE_ARROWS` (exact declared non-Up/Down keys), `PAGE_SCROLL`, and
   painted sub-target routing.
2. **One geometry transition** via `select_target` on the published
   `NavSnapshot` (contained-child pre-pass, then region/surface walk).
3. **Policy post-actions** — `consume` / `yield` / `wrap` / `opener`-`pop` /
   explicit region-id edge filter around the same snapshot. No second scorer
   runs after geometry.

**Click-origin semantics.** A mouse press records the click point and the
clicked layer. Until the first transition the click point is the zero-size
source rectangle; after a transition the focused control's rectangle is the
source. A containing control whose capability owns the key keeps focus for
the capability pre-action; a free click with no in-band target consumes the
key with no focus move. Dismissing/hiding the clicked layer cancels the
pending realign, and a keyboard focus change clears it. A rejected/off-axis
click never continues into stale canonical dispatch from the old focus.

**Focus ring and modality.** Focus arrival is never activation. The ring and
`_keyboard_focus` follow the last input device; a linked-extension entry
notes keyboard input (`NavigationManager.note_keyboard_input`) before moving
focus so the first arrow entry paints the ring.

## 5. Layers, occlusion and claims

- **Active surface / occlusion.** Regions declare `scope="visible"` (default)
  or `scope="overlay_scoop"` / `"modal"`. A live, non-empty scoop region
  suppresses the surface's visible regions for arrow routing and click-origin
  — overlays do not need priority hacks and never leak arrows into a
  background grid/ask surface.
- **Transient layers** (`popup`, `flyout`, `menu`, `combo`, `modal`) sit
  above base surfaces; only the top live layer receives keys. Hidden/destroyed
  owners and failed `alive_check`s prune stale layers.
- **CSD title-bar roles.** Toolkit `titlebar_role(widget)` (`min`/`max`/
  `close`) controls are keyboard-capable by toolkit default
  (`ensure_titlebar_focusable`); host code never flips focus policies for
  title-bar chrome. The title bar is declared as the top region of the same
  surface (`declare_title_bar_surface`).
- **Opener focus return.** `NavSurface.opener` (or `push_layer(..., opener=)`)
  is the focus-return target on pop/hide; a surface hiding while focus is on
  another live widget does not steal focus. Escape order is: `VALUE_EDIT`
  revert → transient pop → focused control `on_escape` → region `on_escape` →
  surface `on_escape` → yield.
- **Linked extensions.** Transient flyouts bound with toolkit
  `bind_flyout` / `bind_group_flyout` / `NavigationManager.link` are entered
  through the canonical `CARET` capability declared by
  `with_linked_extension_entry` (used automatically by
  `container_control_rows` / `controls_for_container`): the bound side key
  calls the extension's `focus_first_child()` and returns `False` for other
  keys so geometry routing continues. A transient canonical layer on top is
  never bypassed.
- **Scroll containers.** `scroll_containers` (and toolkit scroll panes) are
  excluded from focus and group rows and published as coordinate scopes;
  `scope_entry` enters the declared edge row/column and focus scrolls into
  view.
- **Claims.** `claim_widget` resolves through toolkit
  `sli_ui_toolkit.managers.claim_widget`: exact declared-control match first,
  then transient layers, host root surface, other base layers; ancestor
  matches compare owner depth and topmost layer. A host claim requires a
  declared `region_id` (a bare node-owner fallback is not a region claim).
  `NavRegion.owner` is therefore the **claim root** as well as the bounds
  source: declare the narrowest owner that owns the region's controls (e.g.
  the colour picker's region owner is its picker content container so a stray
  widget on the bare dialog is not claimed; a synthetic test region owning
  one target uses that target as owner).

## 6. Host surface shapes

- **App shell** (`core/app_shell_navigation.py` + `core/navigation_sections.py`):
  main-window base surface with regions in declaration order — `title-bar`,
  `tab-strip` (left/right `wrap`), `session-picker`, `session-recent-header`
  (`up` → `session-picker`, `down` → `session-recent-items`), and
  `session-recent-items` (grid rows). Tab strip focus Left/Right wraps in the
  strip and never switches the active tab; Enter/Space activates.
- **Dialogs** (`shared_toolkit/ui/decorate_dialog.py`,
  `dialog_rows_navigation.py`): CSD title bar is the top region; Down from
  the bar enters the first body row, Escape rejects/closes via the declared
  surface action. `Export`, `Image properties`, `Diagnostics`, `Onboarding`,
  `AppMessageDialog`, `AppTextInputDialog`, `Find Action`, `Color picker`,
  `Settings` and `Help` each declare their own rows/regions on the dialog's
  base surface.
- **Settings** (`plugins/settings/{shell_navigation,nav_rows,dialog_shell}.py`):
  `settings-search` → `settings-sidebar` → settings page rows →
  `settings-actions`; scroll containers declared, hidden filtered rows drop
  out live.
- **Help** (`plugins/help/dialog.py`): `title-bar` → `help-backbar` →
  `help-sidebar` (owner = the dialog shell so the region declaration stays
  canonical while the sidebar column collapses; its rows provider lives on
  the sidebar column) ↔ `help-content`. Deferred focus grants never take
  focus out of the live title bar.
- **Tabs, overlays and pickers**: image compare / multi compare / gallery
  toolbars and grid, video editor dialog rows + title-bar Down edge,
  magnifier settings, unified list picker panels (`unified-left` /
  `unified-right`, opener region Up edge), scroll-value pill (non-modal base
  preview layer, Up entry from the anchor, Left/Right value steps, Down/Esc
  return; external focus-out settles without stealing focus), gallery Ask
  flyout/sidebar, Quick Look and Clean Review modal layer regions.

## 7. Legacy seams removed

The canonical host epic deleted the old navigation layer on both sides.
No live code, test double or doc string may reintroduce:

- Host: `declare_rows_surface`, `declare_auto_surface`,
  `declare_toolbar_navigation`, `_extension_entry_caret`,
  `_raw_legacy_claim`, `_legacy_claim_allowed`, `_hidden_declared_claim`,
  `_host_legacy_mode`, `claim_mode=`, `priority=` on navigation
  declarations, `_SurfaceWatcher._on_focus_changed`, the host shadow registry
  (`_Entry`, `_RootState`, `_RootFilter`, `_HostNavSurfaceAnchor`,
  `_reassert_surfaces`, `_schedule_refresh`, `_registry` surface state) and
  the `_FocusBridge` / `_ExtensionBridge` app filters.
- Tests/devtools: `NavigationManager.register` / `unregister` / `section_of`
  / `_sections` doubles, `_NeighbourSection` / `_BehindSection`, tab
  `nav_section.section_of` helpers, `allowed_jumps=` and reverse-axis
  exemptions, and legacy `section`-only test doubles in nav devtools tests.
- Toolkit: old scorers/fallbacks (`anchor_control`, `build_external_map`
  placeholders, `_project_origin_point`, center fallback, priority/prev/next
  edge arithmetic) — see the toolkit's own change log.

`tests/contracts/test_navigation_graph.py`,
`tests/contracts/test_no_implied_widget_lookup.py` and the toolkit AST/seam
guards stay in place as ratchets. The nav coverage contract
(`tests/test_nav_coverage_contract.py`) audits real windows against the live
canonical stack.

## 8. Test surface

Focused host nav tests:

- `tests/test_nav_canonical_host.py` — declaration rows, extension entry,
  click-origin, claim precedence, exactness.
- `tests/test_navigation_manager.py` — canonical layer/region/control
  contract, click-origin, capabilities.
- `tests/test_app_shell_navigation.py`,
  `tests/runtime/test_dialog_title_bar_nav.py`,
  `tests/runtime/test_settings_dialogs_nav.py`,
  `tests/runtime/test_color_picker_navigation.py`,
  `tests/runtime/test_color_picker_recents_nav.py`,
  `tests/runtime/test_dialog_title_bar_nav.py`,
  `tests/runtime/test_unified_picker_nav_edges.py`,
  `tests/runtime/test_unified_list_picker_nav.py`,
  `tests/runtime/test_scroll_value_button_*`,
  `tests/runtime/test_value_control_edit_contract.py`,
  `tests/runtime/test_help_title_bar_focus_restore.py`.
- `tests/devtools/test_control_nav_state.py`,
  `tests/devtools/test_nav_key_window.py`,
  `tests/devtools/test_nav_scenarios.py`.
- `tests/test_nav_coverage_contract.py`,
  `tests/contracts/test_navigation_graph.py`.
- Tab nav suites under `src/tabs/<tab>/tests/` (session picker, video
  editor, gallery grid/ask/Quick Look/Clean Review, multi compare
  registration, image compare scenarios/magnifier).

Live proof (leased Xvfb, supervisor): user repros — New Tab create-card
click + Left/Right stays in the picker band; maximized Image Compare empty
canvas center/right-of-center click + arrows stay off-band or land on
aligned controls, never title-bar Minimize; dialogs/settings/video editor/
scroll-value/unified picker/Quick Look/Clean Review walks; `run_live_sweep`;
`log.txt` clean.

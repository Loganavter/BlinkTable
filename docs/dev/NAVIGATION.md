# Keyboard navigation (host canonical interaction model)

Host-side guide to keyboard navigation in BlinkTable. The toolkit
`sli-ui-toolkit` owns the navigation runtime: `NavigationManager`, the
canonical `NavSnapshot` / `select_target` geometry, the layer stack, focus
ring and modality. Its widget/API reference is the toolkit's own
[NAVIGATION.md](../../../sli-ui-toolkit/docs/dev/NAVIGATION.md) (sibling checkout);
this page documents the host declarations, the interaction policies the app
relies on, and the invariants that keep one key/Escape/focus owner.

The host never installs a navigation key filter, never owns a second Escape
handler, never restores focus on its own, and never gives a widget class its
own base surface.

## 1. One authority: layers → regions → controls

`NavigationManager.get_instance()` (re-exported by `src/core/navigation.py`)
owns one stack of `NavigationNode` layers, every navigation/activation/Escape
key, the focus ring/modality and every focus transition:

- **Layers** have kinds `base`, `popup`, `flyout`, `menu`, `combo`, `modal`.
  Only the top live layer receives keys. Transient kinds pop on Escape, run
  their close action and restore the declared opener; `modal` layers block
  lower layers and own their close policy. Inline content (hidden/added rows,
  revealed grids) mutates the existing layer's rows instead of pushing a new
  layer.
- **Regions** are layout-only entries on a layer: `NavRegion(id, owner, rows,
  layout, scope, edges, capabilities, on_activate, on_caret, on_escape)`.
  `owner` is both the bounds root and the claim root; `rows` is a sequence or
  zero-argument provider of `NavigationControl` / widget rows (an empty `rows`
  scans `owner`'s focusable leaves); `edges` holds only semantic overrides
  (`consume`, `yield`, `wrap`, `opener`/`pop`, or another region id).
- **Controls** are focusable leaves (`NavigationControl(widget, capabilities,
  callbacks, sub_targets, ...)`). Painted sub-targets (step gutters, etc.)
  share the owner widget so Qt focus stays on one Tab stop.

**One base surface per window/root.** Hosts declare the window/dialog's single
base surface (`declare_surface_region` / `NavSurface`); widget classes declare
capabilities and hooks only and are discovered inside that base region. A
widget never calls `declare_surface(..., kind="base")` from `showEvent`, and a
flyout/surface's canonical layer is created by the toolkit `Surface` /
`BaseFlyout` lifecycle — not by a host region workaround.

**Focus is not selection.** Focus movement is geometry/row walking through
`NavigationManager` (`set_navigation_focus` / `clear_navigation_focus`);
selection cursors update a declared `SelectionPolicy` without moving Qt focus
(§4). No host keeps a private `_current_index` while focus stays elsewhere.

## 2. Public host-facing declaration API (`src/core/nav_surfaces.py`)

The canonical declaration entry is:

```python
from core.nav_surfaces import NavRegion, declare_surface_region

handle = declare_surface_region(
    root,                       # window/dialog root owning the base surface
    NavRegion(
        id="image-compare",
        owner=page,             # bounds / claim root
        rows=lambda: ...,       # provider re-evaluated on every dispatch
        edges={"down": "image-gallery-grid"},  # semantic overrides only
    ),
    kind="base",                # base | popup | flyout | menu | combo | modal
    opener=anchor,              # focus-return target for transient layers
    on_escape=close_action,     # surface-level Escape action
    scroll_containers=(),       # excluded focus/group-row containers
)
```

Declaration helpers and live queries:

| Name | Purpose |
|---|---|
| `declare_surface_region(root, region, *, kind="base", opener=None, on_escape=None, scroll_containers=()) -> NavigationSurfaceHandle` | Add/replace one canonical region on `root`'s surface (`handle.unregister()` → `undeclare(owner)`, `handle.refresh()` → `refresh_surface(root)`). |
| `with_linked_extension_entry(control_or_widget) -> NavigationControl` | Declare the `DRILL_IN` capability for a control whose widget is bound to a transient/linked extension through toolkit `bind_flyout` / `bind_group_flyout` / `NavigationManager.link` side metadata. The bound-side key enters the extension's `focus_first_child()` and returns `False` for other keys so geometry routing continues. Controls without a bound extension (or that already declare `DRILL_IN`) are unchanged. |
| `surface_continuation(anchor, *, side="below", enter_from=None, exit_to_anchor=None, key_authority="shared", enter_policy="optional", on_enter=None) -> AttachmentPolicy` | Build the canonical attached-continuation policy (§4). |
| `attach_continuation_surface(surface, anchor, *, side="below", enter_from=None, exit_to_anchor=None, key_authority="shared", enter_policy="optional", on_enter=None, opener=None) -> NavigationNode \| None` | Attach the surface's registered layer to `anchor` as an attached continuation (shares the anchor band, enters without focus steal, restores only on pop). |
| `retarget_continuation_surface(surface, anchor) -> bool` | Point an existing attached continuation at a new opener/anchor. |
| `container_control_rows(container, owner=None) -> rows` | Canonical rows of one wrapper container in visual-band order (hidden/disabled/scroll-pane descendants filtered, `DRILL_IN` extension entry declared). |
| `controls_for_container(container, scroll_containers=()) -> controls` | Toolkit-derived focusable leaves of a container, with CSD title-bar roles promoted and `DRILL_IN` entry declared. |
| `undeclare(owner)`, `undeclare_all_for_root(root)`, `refresh_surface(root)` | Drop one region, drop all root regions, or republish when the live node was dropped/stale. |
| `focus_owner(owner, reason=None) -> bool` | Focus the first visible enabled control owned by `owner` (layer owner or declared region owner). |
| `iter_node_controls(node) -> [(region, control)]` | Resolved live controls of one canonical layer (devtools, scenarios, coverage tests). |
| `claim_widget(widget, manager=None) -> NavClaim \| None` | Canonical widget → owning layer/region/control claim (requires a declared `region_id`; node-only ownership is not a region claim). |
| `widget_owner_node(widget)`, `widget_region_id(widget)` | `claim.node` / `claim.region_id` shorthand. |
| `titlebar_role(widget) -> "min" \| "max" \| "close" \| None`, `focus_first_child(target, manager=None)` | Toolkit re-exports for CSD title-bar declarations and focus entry. |

Toolkit-facing names re-exported for host code: `NavSurface`, `NavRegion`,
`NavClaim`, `NavigationSurfaceHandle`, `claim_widget`,
`controls_for_container`, `focus_first_child`, `titlebar_role`.

App-side declaration helpers built on the same data:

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

Both click points and focused-control rectangles use one rule,
`select_target(snapshot, source, direction, *, exclude=..., band_tolerance=0,
region_id=None, scope=None)` in the toolkit's `spatial_map.py`:

1. **Eligibility** — a candidate must lie strictly ahead along the requested
   axis (`gap >= 0`) **and** its perpendicular interval must intersect the
   source's perpendicular interval within `band_tolerance`. A zero-size/point
   source requires the candidate's perpendicular span to contain the point
   coordinate. Touching edges are eligible; overlapping along the direction
   with negative gap is not.
2. **Ranking** — deterministic tuple `(directional gap,
   perpendicular center distance, rect, key, order)`. There is no Euclidean
   fallback and no centre-distance-only winner.
3. **Contained-child pre-pass** — a control source considers strictly
   contained child controls first (nested row buttons/sub-targets).
4. **No fallback** — when no candidate is eligible the result is `None` and the
   caller does not move focus; the key is consumed with no stale dispatch and no
   ring on stale focus.

`scope_entry(snapshot, scope, direction)` resolves the declared entering-edge
row/column of a scroll scope; offscreen layout rectangles never compete with
exterior controls because scroll content lives in its scope and focusing it
scrolls through `ensure_visible`.

Coordinates are window-local logical pixels (no DPR scaling, no global
`mapToGlobal` scoring). The old `|Δy|/|Δx|` centre-distance description of
cross-region edges no longer applies.

## 4. Capabilities, policies and one-step dispatch

Precedence for one key press is one transition:

1. **Capability pre-actions** on the focused control:
   - `ACTIVATION` — Space/Return/Enter activate (auto-repeat suppressed).
   - `VALUE_EDIT` — Enter begins/commits, Escape reverts the local edit, arrows
     adjust only while editing; focus-out cancels through
     `NavigationManager.cancel_value_edit`.
   - `TEXT_CARET` — Arrow/Home/End delegate to the widget's text-caret hook
     (`navigation_caret_command`); returning `False` yields to geometry
     (single-line left/right boundaries yield, multiline editors may move
     vertically while editing).
   - `SELECTION_CURSOR` — declared `SelectionPolicy` or selection hook moves a
     local selection/roving cursor without moving Qt focus. `SelectionPolicy`
     declares current/anchor/selected, at-edge `yield`/`consume` and
     `moves_focus=False`; Escape clears an active local selection before any
     layer pop.
   - `DRILL_IN` — declared directional hook enters an attached/linked target
     (menu open, linked-extension entry) before the spatial walk.
   - `DECLARED_KEYS` — exact explicit key set (`idle_keys`) routed to
     `handle_idle_key` / `on_idle_key`; Up/Down require `allow_up_down=True`
     and the guard allowlist reason.
   - `PAGE_SCROLL` — PageUp/PageDown/Home/End page commands for read-only/
     terminal surfaces.
   Painted sub-target routing (e.g. the step gutter) runs first among these.
2. **One geometry transition** via `select_target` on the published
   `NavSnapshot` (contained-child pre-pass, then region/surface walk).
3. **Policy post-actions** — `consume` / `yield` / `wrap` / `opener`-`pop` /
   explicit region-id edge filter around the same snapshot. No second scorer
   runs after geometry.

**Local-mode Escape precedence.** Escape is resolved by the canonical model in
this order: active painted sub-target cancel → `VALUE_EDIT` revert → active
`SELECTION_CURSOR` clear → widget local `navigation_escape()` hook → transient
layer pop / `on_close` → focused control `on_escape` → region `on_escape` →
surface `on_escape` → yield. Local modes consume Escape **without** popping or
closing the enclosing layer: a Slider value edit reverts and keeps its flyout
open; the next Escape pops the flyout and returns focus to its opener.

**Attached continuations (`AttachmentPolicy`).** A panel that continues an
anchor's band (magnifier settings/visibility/color flyouts) is attached with
`surface_continuation(...)` / `attach_continuation_surface(...)`:
`anchor`, `side`, `enter_from`, `exit_to_anchor`, `key_authority="shared"`,
`enter_policy="optional"|"auto"|"none"`, `on_enter`. Shared-key continuations
keep Left/Right walking the anchor's toolbar band without hiding, teleporting
or stealing focus; the enter edge drills into the panel; `restore_opener`
returns focus without closing; only `pop` (second Escape / close) hides and
restores the opener. Hover preview may register the same canonical layer
without grabbing focus; FocusOut never cancels it — dismissal is explicit
policy (pointer leave/timer/outside press/Escape), not a FocusOut handler.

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

The overloaded legacy capability names and the dead arrow loophole are gone
from the toolkit enum and from host declarations: use the split capabilities
above, `SelectionPolicy` for linear/roving selection, and `DECLARED_KEYS`
with `allow_up_down=True` for explicit widget Up/Down commands.

## 5. Layers, occlusion, claims and opener focus return

- **Active surface / occlusion.** Regions declare `scope="visible"` (default)
  or `scope="overlay"` / `"overlay_scoop"` / `"modal"`. A live, non-empty
  modal/scoop region suppresses the surface's visible regions for arrow
  routing and click-origin; overlays never leak arrows into a background
  grid/ask surface.
- **Transient layers** (`popup`, `flyout`, `menu`, `combo`, `modal`) sit
  above base surfaces; only the top live layer receives keys. Hidden/destroyed
  owners and failed `alive_check`s prune stale layers.
- **CSD title-bar roles.** Toolkit `titlebar_role(widget)` (`min`/`max`/
  `close`) controls are keyboard-capable by toolkit default; host code never
  flips focus policies for title-bar chrome. The title bar is declared as the
  top region of the same surface (`declare_title_bar_surface`).
- **Opener focus return.** `NavSurface.opener` (or `push_layer(...,
  opener=)`) is the focus-return target on pop/hide: one owner,
  `restore_focus_after_node_removed` + the declared opener/attachment. A
  surface hiding while focus is on another live widget does not steal focus.
- **Linked extensions.** Transient flyouts bound with toolkit `bind_flyout` /
  `bind_group_flyout` / `NavigationManager.link` are entered through the
  canonical `DRILL_IN` capability declared by `with_linked_extension_entry`
  (used automatically by `container_control_rows` / `controls_for_container`):
  the bound side key calls the extension's `focus_first_child()` and returns
  `False` for other keys so geometry routing continues. A transient canonical
  layer on top is never bypassed.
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
  widget on the bare dialog is not claimed; a synthetic test region owning one
  target uses that target as owner).

## 6. Host interaction shapes (current)

- **App shell** (`core/app_shell_navigation.py`, `core/navigation_sections.py`):
  main-window base surface with regions `title-bar` (`down` → `tab-strip`),
  `tab-strip` (left/right `wrap`, `up` → `title-bar`), `session-picker`,
  `session-recent-header` (`up` → `session-picker`, `down` →
  `session-recent-items`), and `session-recent-items` (grid rows). Recent card
  Up reaches the shelf header, header Up reaches a create card, create-card Up
  walks to `tab-strip`; Up from the tab bar or add button reaches the CSD bar
  through the explicit region-id edge, and Down from the bar returns to the
  strip. Reachability no longer depends on strict-band x-overlap with the
  left File/menu strip or right-aligned window controls. Tab bar Left/Right/
  Home/End stay the local selection cursor, add-button Left keeps the tab-bar
  handoff and Down/Right keep `navigateOut`, while Up on both controls is
  canonical region routing. Left/Right in the strip wraps and never switches
  the active tab; Enter/Space activates. For key/click/focus diagnosis, set
  `UI_NAV_DEBUG=1` (`[nav-trace]` lines in the host log), inspect the `nav_key`
  step trace, and query `nav_hit_test` for a global point (measured 2027-01-01).
- **Find Action** (`ui/actions/palette/dialog.py`): one `find-action` base
  region on the dialog root — search field declares `TEXT_CARET` +
  `ACTIVATION`, every materialized result row declares `ACTIVATION` and is a
  focusable `ActionPaletteRow`; Down from the search field moves real focus to
  the first row with the keyboard ring, Up/Down walk rows, Up from row 0
  returns to search, Return activates the focused row, Escape closes the
  dialog via the surface `on_escape`, and typing preserves spaces in the
  query. The dialog keeps no private selection-index authority.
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
- **Image Compare** (`tabs/image_compare/tab.py`, `ui/layout.py`,
  `ui/magnifier_settings_flyout.py`, `ui/transient_magnifier_settings.py`):
  toolbar/footer/save rows declare `image-compare`; the magnifier settings
  flyout is attached with `attach_continuation_surface`/`surface_continuation`
  (region `magnifier-settings`, opener = focused group member, shared toolbar
  band). From the focused group button Left/Right walk the toolbar while the
  flyout stays open; Down enters the panel; Slider Enter→Right→Escape reverts
  the local edit and keeps the flyout open; the second Escape pops the layer
  and returns focus to the group button. Visibility/color flyouts use the same
  attached-continuation policy. Scroll-value pills declare `DECLARED_KEYS`
  Left/Right, canonical `activate()` for Enter and a local
  `navigation_escape()` hook.
- **Unified list picker** (`ui/widgets/unified_list_picker/nav.py`):
  `unified-left` / `unified-right` regions on the host root (opener region Up
  edge, cross-panel Left/Right hand-off); cells declare `SELECTION_CURSOR`
  with a local grid cursor, panels declare canonical `on_escape` (picker
  hides/unregisters). The picker has no `keyPressEvent` Escape handler.
- **Color picker** (`ui/widgets/color/picker_dialog.py`): canonical region
  `color-picker` with `SELECTION_CURSOR` rows (local grid cursor) and
  canonical `VALUE_EDIT` on `_SVSquare`; dialog title bar registered, Escape
  reject via surface action.
- **Image gallery** (`ui/grid_view/nav_section.py`,
  `ui/quick_look/nav_section.py`, `ui/clean_review/nav_section.py`,
  `ui/ask_nav.py`): grid rows declare `DECLARED_KEYS` Home/End plus canonical
  `on_escape` for the gallery's base-layer Escape semantics; the scroll pane
  is a `SELECTION_CURSOR` hook; Quick Look and Clean Review are canonical
  modal/popup layers with their own row regions (Escape pops them, focus
  returns to the opener); Ask flyout/sidebar declare their rows on a canonical
  popup/base region.
- **Toolkits/overlays**: multi-compare toolbar/grid rows and video-editor
  dialog rows + title-bar Down edge declare canonical regions; the video
  editor tab bar uses `SELECTION_CURSOR`; gallery overlays use
  `SelectionPolicy`/`SELECTION_CURSOR` for their strips.
- **HUD chips** (`ui/widgets/glass_hud/`): `InfoHUD` / `ZoomIndicator`
  declare a `SurfacePolicy(focus=SurfaceFocus.NONE, pinned=True)` — no focus
  grab, no canonical navigation layer, never a keyboard target.

## 7. Legacy seams and workarounds removed

The canonical host epic deleted the old navigation layer on both sides. No
live code, test double or doc string may reintroduce:

- Host legacy seam API: `declare_rows_surface`, `declare_auto_surface`,
  `declare_toolbar_navigation`, `_extension_entry_caret`,
  `_raw_legacy_claim`, `_legacy_claim_allowed`, `_hidden_declared_claim`,
  `_host_legacy_mode`, `claim_mode=`, `priority=` on navigation
  declarations, `_SurfaceWatcher._on_focus_changed`, the host shadow registry
  (`_Entry`, `_RootState`, `_RootFilter`, `_HostNavSurfaceAnchor`,
  `_reassert_surfaces`, `_schedule_refresh`, `_registry` surface state) and
  the `_FocusBridge` / `_ExtensionBridge` app filters.
- Host bespoke authority workarounds removed in H1–H3: picker `on_caret`
  header focus/consume fences and legacy `navigate_focus` /
  `focus_last_create_card` / `set_keyboard_handoff` / `TabStripSection`
  helpers; Find Action private `_search_caret`/selection-index model and raw
  eventFilter Return/Escape/FocusIn; magnifier flyout manual base region /
  `register_nav_section=False` / `_on_nav_escape` / `_nav_return_owner` /
  `_restore_focus_policies` / FocusOut cancel / `keyPressEvent(Escape)`;
  unified picker raw Escape `keyPressEvent`; gallery `_CardKeyFilter` Escape
  forwarding and Clean Review raw Escape `keyPressEvent`; glass HUD
  `_skip_nav_register`/`_skip_focus_grab` flag overrides; stale
  `_hide_immediately` controller fallback; legacy `CARET`/`IDLE_ARROWS`
  capability names.
- Generation-specific seams: `NavigationManager.register` / `unregister` /
  `section_of` / `_sections` doubles, `_NeighbourSection` / `_BehindSection`,
  tab `nav_section.section_of` helpers, `allowed_jumps=` and reverse-axis
  exemptions, legacy `section`-only test doubles in nav devtools tests.
- Toolkit old scorers/fallbacks (`anchor_control`, `build_external_map`
  placeholders, `_project_origin_point`, center fallback, priority/prev/next
  edge arithmetic) and widget self-declared base surfaces — see the toolkit
  `NAVIGATION.md`.

Host deletion audits (run before close-out; all must be 0 in migrated
production files):

```bash
rg -n "ControlCapability\.(CARET|IDLE_ARROWS)|\bCARET\b|\bIDLE_ARROWS\b" src --glob '*.py'
rg -n "register_nav_section\s*=\s*False|_skip_nav_register|_declare_nav_region|_panel_nav_rows|_on_nav_escape|_nav_return_owner|_restore_focus_policies|_hide_immediately|_make_caret|_on_caret|_search_caret|focus_last_create_card|navigate_focus|set_keyboard_handoff|_handle_escape_event" src --glob '*.py'
rg -n "Key_Escape" src/ui/widgets/unified_list_picker src/ui/widgets/glass_hud src/ui/widgets/color/picker_dialog.py src/tabs/image_compare/ui/popup_closing.py src/tabs/image_gallery/ui --glob '*.py'
```

`tests/contracts/test_navigation_graph.py`,
`tests/contracts/test_no_implied_widget_lookup.py` and the toolkit AST/seam
guards stay in place as ratchets. Still-unmigrated non-navigation gesture and
legacy dialog fallbacks outside the navigation surface seam (e.g.
multi-compare drag/drop cancel, session-picker shelf selection clear,
app-level DnD router cancel, settings/help/onboarding/lightbox dialog close
fallbacks) are recorded in the H3 audit rather than claimed as canonical
navigation owners.

## 8. Test surface and live sweep

Focused host nav tests:

- `tests/test_nav_canonical_host.py` — declaration rows, title-bar/body
  order, Escape actions, claim precedence, exactness.
- `tests/test_navigation_manager.py` — canonical layer/region/control
  contract, click-origin, capabilities.
- `tests/test_app_shell_navigation.py` — assembled shell order,
  recent→header→create→tab-strip walk, and assembled CSD title-bar ↔ tab-strip
  Up/Down with and without a leading menu-strip button.
- `tests/plugins/test_find_action_palette.py` — Find Action focus rows, ring,
  Return activation, Escape close, space-preserving typing.
- `tests/test_nav_coverage_contract.py` — app-wide ownership contract over
  standalone windows **and** assembled surfaces: `AssembledShellWindow`
  (`register_app_shell_navigation` + SessionPicker recent/create),
  `FindActionDialog`, and `ImageCompareWidget` + magnifier settings flyout;
  every interactive control is owned by a canonical region or named in
  `tests/nav_coverage_allowlist.py` with a written reason.
- `tests/devtools/test_nav_scenarios.py` — real-widget offscreen scenarios
  for the four user-visible regressions (plus negative mutations) and the
  live-sweep control-surface double; `tests/devtools/test_control_nav_state.py`,
  `tests/devtools/test_nav_key_window.py`.
- `tests/runtime/test_dialog_title_bar_nav.py`,
  `tests/runtime/test_settings_dialogs_nav.py`,
  `tests/runtime/test_color_picker_navigation.py`,
  `tests/runtime/test_color_picker_recents_nav.py`,
  `tests/runtime/test_unified_picker_nav_edges.py`,
  `tests/runtime/test_unified_list_picker_nav.py`,
  `tests/runtime/test_scroll_value_button_*`,
  `tests/runtime/test_value_control_edit_contract.py`,
  `tests/runtime/test_glass_hud_nav_layers.py`,
  `tests/runtime/test_help_title_bar_focus_restore.py`.
- Tab nav suites under `src/tabs/<tab>/tests/` and `tests/`: session picker
  (`src/tabs/session_picker/tests/runtime/test_keyboard_navigation.py`),
  video editor (`src/tabs/image_compare/tests/plugins/test_video_editor_keyboard_nav.py`),
  magnifier (`src/tabs/image_compare/tests/runtime/test_magnifier_flyout_nav.py`,
  `test_transient_*`), gallery grid/ask/Quick Look/Clean Review
  (`src/tabs/image_gallery/tests/`), multi compare registration, image
  compare click-navigation.

`src/devtools/nav_scenarios.py` exposes both the offscreen real-widget
scenarios (`run_shell_recent_scenario`, `run_find_action_scenario`,
`run_magnifier_continuation_scenario`, `run_session_picker_scenario`,
`run_image_compare_canvas_scenario`, `run_magnifier_scenario`) and
`run_live_sweep(call)` over the in-app control channel. The live sweep covers
image-compare canvas geometry, magnifier toolbar continuation + Slider edit
Escape precedence, Find Action focus rows/typing/activation/Escape,
Session Picker geometry + recent→header→create→tab-strip, and CSD shell
Up from tab-strip → title-bar / Down → tab-strip with ownership checks.

Live proof (leased Xvfb, supervisor): four user regressions — recent shelf
Up→header→create→tab-strip in the assembled shell; Find Action Down focuses
the first row with ring, Up/Down walks, Return activates, Escape closes,
typing spaces is preserved; magnifier flyout Left/Right walks the toolbar
without hiding/teleport/focus steal and Down enters; Slider Enter→Right→Escape
reverts the value and keeps the flyout visible, second Escape closes and
returns to the group button; existing dialog/settings/video editor/scroll
value/unified picker/Quick Look/Clean Review walks; `run_live_sweep`;
`log.txt` clean.

## 9. Checklists

**Adding/declaring a new page or toolbar:**

- [ ] Declare one base surface per window/root with
      `declare_surface_region(root, NavRegion(...))` (or the
      `declare_container_navigation` helper); never call a removed
      `register`/`declare_graph` API. Widgets must not declare their own base
      surface.
- [ ] Attach state/action callbacks on `NavigationControl` (`on_activate`,
      `on_adjust`, `on_idle_key`, `on_caret` for `TEXT_CARET`/`SELECTION_CURSOR`
      hooks, `on_page_scroll`, `on_escape`, `on_drill_in`, `selection`) or
      implement the named widget hooks; never add a key map to
      `keyPressEvent`.
- [ ] Use `on_escape` (or a widget local `navigation_escape()` hook for a
      local mode) for a base-layer Escape action; transient layers pop and
      restore their opener. Escape is handled only by the navigation model.
- [ ] For a flyout/panel continuing an anchor band, attach it with
      `attach_continuation_surface` / `surface_continuation` (or declare the
      toolkit surface/attachment policy) instead of a host base region,
      consume fences or a FocusOut hide handler.
- [ ] Register new host windows in `tests/test_nav_coverage_contract.py` (and
      keep `tests/nav_coverage_allowlist.py` state stale-free).

**Adding a widget with key behaviour:**

- [ ] Declare a canonical split `ControlCapability` on the widget class
      (`declare_control_capabilities`) plus region/control data on the hosting
      surface. Do not capture arrow, Home/End, Enter/Space activation or Escape
      keys in `keyPressEvent`/`eventFilter`; keep genuine text/typing/IME/
      selection paths only.
- [ ] Value-edit controls implement `beginEdit`/`commitEdit`/`revertEdit`/
      `adjust(direction)` and declare `VALUE_EDIT`; typed fields keep Left/Right
      caret (`TEXT_CARET`) and declare exact `DECLARED_KEYS` PageUp/PageDown
      (never Up/Down without `allow_up_down=True` and the guard allowlist).
- [ ] Roving/selection cursors use `SELECTION_CURSOR` with a
      `SelectionPolicy` (linear) or selection hook (grid/disabled-skipping);
      explicit Up/Down widget commands use `DECLARED_KEYS` +
      `allow_up_down=True` with a reason in the toolkit guard allowlist.
- [ ] No legacy capability aliases (`CARET`, `IDLE_ARROWS`), no widget
      base-surface declarations, no host raw Escape / navigation key filter.

**Adding a transient surface/flyout/overlay:**

- [ ] Push `kind="popup"|"flyout"|"menu"|"combo"|"modal"` through the toolkit
      `Surface` / `BaseFlyout` policy (or `NavigationManager.push_layer`) with
      regions, opener and `on_close`; Escape pops transient kinds and restores
      the opener; `modal` blocks lower layers.
- [ ] Sound/geometry stays in the surface; no parallel key handler, no second
      Escape filter, no focus-guard filter.

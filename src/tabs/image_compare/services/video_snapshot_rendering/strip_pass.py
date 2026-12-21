"""Strip window GPU half: one ``beginPass``/``endPass`` over N tiles.

Phase 1 of ``plan-video-strip-atlas-2026-10-30``. This is the proven phase-0
bench pass (``src/devtools/bench_strip_batch.py``) extracted as production
code: per-tile viewport + scissor (the ``COMPOSITED_SCISSOR`` Y rule for a
bottom-up/never-shown target), per-tile uniform block, per-tile
texture-array layer pair from ``TileTextureService``, the base array draw and
then the per-tile divider — no readback, no per-tile offscreen target, no
QImage on the GPU path beyond the upload copy, no per-tile worker.

``render_window`` (in ``strip_window``) is the public entry; it guards the
window generation and delegates here. The caller owns the command buffer: a
``QRhiWidget``'s ``render(command_buffer)`` is the normal source, because a
QRhi pass cannot be opened without one.

Resources are per RHI object and survive across windows (buffers and SRBs are
recreated only when the tile count changes, the array only when the layer
geometry/capacity changes); ``release_window_resources`` mirrors a widget's
``releaseResources``. One window superseding another does not tear anything
down — the next window uploads only the tiles it does not already have (see
``UploadedSides``): the array and its pixels survive a scroll tick.
"""

# Audit-Meta: pattern=state-machine size=exempt reason="one strip GPU-resource lifecycle (samplers/array/SRBs/per-tile buffers/divider shell/upload) against one target; the upload guard, the capacity sink and the mip deferral share the array state, so splitting threads that state through every helper"

from __future__ import annotations

from pathlib import Path

from tabs.image_compare.services.video_snapshot_rendering.strip_window import (
    UNIFORM_STRIDE,
    StripWindow,
    StripWindowError,
    pack_tile_divider,
    uniform_block_size,
    wants_divider,
)

_TAB_ROOT = Path(__file__).resolve().parents[2]
_SHADER_DIR = _TAB_ROOT / "canvas" / "shaders"
_DIVIDER_SHADER_DIR = _TAB_ROOT / "canvas" / "features" / "divider" / "shaders"


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------

#: Fail-open clear for a strip QRhiWidget under a translucent/CSD shell. A pass
#: that clears with alpha < 255 composites as a see-through desktop hole on
#: Windows/D3D, so an unresolved/transparent color is always forced opaque.
_OPAQUE_CLEAR_FALLBACK_RGBA = (10, 10, 10, 255)


def opaque_clear_color(color=None):
    """Return ``color`` with alpha forced to 255 (or the opaque fallback)."""
    from PySide6.QtGui import QColor

    if isinstance(color, QColor) and color.isValid():
        out = QColor(color)
    else:
        out = QColor(*_OPAQUE_CLEAR_FALLBACK_RGBA)
    out.setAlpha(255)
    return out


def clear_strip_target(target, command_buffer, *, rhi, clear_color=None) -> bool:
    """Record one opaque clear-only pass into a band target.

    A ``QRhiWidget`` with nothing to draw must still record a pass: the
    strip host had no window yet while the editor's snapshots/timeline were
    still initialising (the singleShot(0) bootstrap), so its render callback
    returned without ``beginPass`` and the target was left unpainted. Under
    the translucent CSD shell that is a see-through desktop hole, exactly
    the failure the placeholder tiles and opaque clear fixed once a window
    existed. This covers the no-window / cancelled / failed-window paths.
    """
    if rhi is None or target is None or command_buffer is None:
        return False
    from PySide6.QtGui import QRhiDepthStencilClearValue

    updates = rhi.nextResourceUpdateBatch()
    command_buffer.beginPass(
        target,
        opaque_clear_color(clear_color),
        QRhiDepthStencilClearValue(1.0, 0),
        updates,
    )
    command_buffer.endPass()
    return True


def _load_ic_shader(name: str):
    """The tab's own compiled shader (base_array.vert/.frag) - no copy."""
    from PySide6.QtGui import QShader

    shader = QShader.fromSerialized((_SHADER_DIR / name).read_bytes())
    if not shader.isValid():
        raise RuntimeError(f"Invalid compiled shader: {name}")
    return shader


def _qimage_from_pil(image):
    """RGBA PIL -> ``QImage`` (one copy; the upload description keeps it)."""
    from PySide6.QtGui import QImage

    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, QImage.Format.Format_RGBA8888)
    return qimage.copy()


def _upload_sides(tile):
    """``(side, array layer, image)`` for one tile — the upload's own view."""
    return ((1, int(tile.layer1), tile.image1), (2, int(tile.layer2), tile.image2))


def pad_uniform_block(block: bytes, stride: int = UNIFORM_STRIDE) -> bytes:
    """Pad one packed uniform block to the dynamic-buffer stride."""
    if len(block) > stride:
        raise StripWindowError(
            f"uniform block {len(block)}B exceeds stride {stride}B"
        )
    return bytes(block) + b"\x00" * (stride - len(block))


def placed_tile_rects(window: StripWindow):
    """Per-tile ``(x, y, w, h)`` in DEVICE px, top-down, at 1:1 tile size.

    ``framebuffer_rects`` is this plus the framebuffer's Y rule; a readback grab
    is top-down, so a harness slicing a grab uses this one (one geometry rule,
    never a second rounding).

    A cell is drawn at the size it was planned at (``tile_w`` device px = the
    timeline's cell x DPR) and placed at ``window.origin_x`` — the sub-cell
    phase of the scroll, i.e. how far the first column's left edge sits from
    the band's left edge (<= 0). The band CROPS at its own edges; it never
    rescales the grid.

    Why not stretch (the shipped behaviour until 2026-12-08): the window covers
    "every block the visible span intersects", so its column count changes with
    the scroll's alignment (8 -> 9 when the span crosses a cell boundary), and
    mapping ``target_w`` onto the band's width made the CELL width depend on
    that count. Measured live on the video editor's timeline: 128 px cells
    became 113, 102 and 92 px as the count grew during one zoom gesture — the
    strip visibly narrowed and recovered from frame to frame. An NLE filmstrip
    keeps its cells fixed and clips the partial ones at the viewport edge.

    Rounded EDGES, never widths, so neighbours share an edge exactly (the
    fractional-DPR overlap this file's history documents).
    """
    origin_x = float(getattr(window, "origin_x", 0.0) or 0.0)
    rects = []
    for (x, y, w, h) in window.rects():
        left = int(round(float(x) + origin_x))
        right = int(round(float(x + w) + origin_x))
        rects.append((left, int(y), max(1, right - left), max(1, int(h))))
    return rects


def framebuffer_rects(
    window: StripWindow, target, *, rhi, never_shown: bool = False
):
    """Per-tile ``(x, y, w, h)`` in FRAMEBUFFER pixels, Y-flipped when needed.

    The rects are the window's tile rects in the target's own pixel size
    (never a widget's logical size — a viewport sized in logical px paints into
    1/DPR of the framebuffer per axis) at the window's 1:1 tile size, offset by
    its scroll phase (``placed_tile_rects``). A widget that is never shown
    (``WA_DontShowOnScreen``, the bench/export canvases) skips Qt's
    compositing step, so its framebuffer is bottom-up and a top-down rect must
    be mirrored before it reaches QRhi: the engine's ``COMPOSITED_SCISSOR``
    rule, applied to viewport AND scissor (they live in one framebuffer space).
    The wrong answer does not blank the target — it silently draws each row
    into the mirrored row, which phase 0 mistook for a layer failure.
    """
    from engine.gpu.rt_y_orientation import composited_scissor_needs_y_flip

    pixel_size = target.pixelSize()
    fb_w = max(1, int(pixel_size.width()))
    fb_h = max(1, int(pixel_size.height()))
    rects = placed_tile_rects(window)
    if composited_scissor_needs_y_flip(rhi, never_shown=never_shown):
        rects = [(x, fb_h - (y + h), w, h) for (x, y, w, h) in rects]
    return rects


# ---------------------------------------------------------------------------
# Update batching
# ---------------------------------------------------------------------------


class _Updates:
    """One resource-update cursor, flushed per tile when a command buffer exists.

    The proven shape: separate batches per tile, because a single batch
    carrying every per-tile buffer update loses some of them on the GL
    backend (those tiles draw nothing). Without a command buffer nothing can
    be flushed at all — the pass then refuses to record (see
    ``render_strip_window``).
    """

    def __init__(self, rhi, command_buffer) -> None:
        self._rhi = rhi
        self._command_buffer = command_buffer
        self.batch = rhi.nextResourceUpdateBatch()

    def submit(self) -> None:
        if self._command_buffer is None:
            return
        self._command_buffer.resourceUpdate(self.batch)
        self.batch = self._rhi.nextResourceUpdateBatch()


# ---------------------------------------------------------------------------
# Upload bookkeeping
# ---------------------------------------------------------------------------


class UploadedSides:
    """Which tile sides this pass already has in its array (one RHI generation).

    A scroll tick moves the visible range by a block or two, so nearly every
    tile of the new window is the SAME frame it was a moment ago, in the SAME
    array layer. Re-uploading it was almost the whole tick: 5.2/17.4/32.4 ms of
    render at 8/17/32 blocks against 0.8/1.3/2.4 ms for a draw-only frame of
    the same window (measured 2026-11-04).

    Fail-closed, because the failure it can cause is the worst one this path
    has — a cell showing a neighbour's pixels: a side is skipped ONLY when its
    key, the layer it draws from, the uploaded content size AND the allocator
    that handed that layer out all still match the record. Anything unknown (a
    key never seen, a layer that moved, another key now owning the layer, a
    different ``TileTextureService``, a size change) means UPLOAD. A redundant
    upload is only a cost.
    """

    __slots__ = ("_records", "_layer_owner")

    def __init__(self) -> None:
        #: key -> (service, layer, (content_w, content_h))
        self._records: dict[object, tuple[object, int, tuple[int, int]]] = {}
        #: layer -> the key whose pixels that layer holds right now
        self._layer_owner: dict[int, object] = {}

    def needs_upload(self, key, layer: int, content_size, service) -> bool:
        """Whether this side must be uploaded again (True = upload, fail-closed)."""
        record = self._records.get(key)
        if record is None:
            return True
        recorded_service, recorded_layer, recorded_size = record
        layer = int(layer)
        if recorded_service is not service:
            # A slot number means nothing without the allocator that gave it
            # out: a rebuilt service numbers layers from zero again.
            return True
        if recorded_layer != layer:
            return True
        if tuple(recorded_size) != (int(content_size[0]), int(content_size[1])):
            return True
        # EQUALITY, not identity: ``tile_source_key`` builds a fresh tuple on
        # every call, so an ``is`` test here reported "another key owns this
        # layer" for the very same key and every side re-uploaded (measured on
        # a lease 2026-11-04: 0 of 2N sides skipped, a scroll tick at 32 blocks
        # still 25-30 ms). The key is an immutable tuple of str/int, so ``==``
        # is exactly "the same content identity".
        return self._layer_owner.get(layer) != key

    def mark_uploaded(self, key, layer: int, content_size, service) -> None:
        layer = int(layer)
        self._records[key] = (
            service,
            layer,
            (int(content_size[0]), int(content_size[1])),
        )
        self._layer_owner[layer] = key

    def clear(self) -> None:
        """Forget everything (the array was rebuilt or released)."""
        self._records.clear()
        self._layer_owner.clear()

    def __len__(self) -> int:
        return len(self._records)


# ---------------------------------------------------------------------------
# Per-RHI resources
# ---------------------------------------------------------------------------

_PASSES: dict[int, "StripPassResources"] = {}


def _pass_for(rhi) -> "StripPassResources":
    key = id(rhi)
    resources = _PASSES.get(key)
    if resources is None or resources.rhi is not rhi:
        resources = StripPassResources(rhi)
        _PASSES[key] = resources
    return resources


def release_window_resources(rhi=None) -> None:
    """Destroy the strip pass resources for ``rhi`` (all of them when None)."""
    if rhi is None:
        resources = list(_PASSES.values())
        _PASSES.clear()
    else:
        entry = _PASSES.pop(id(rhi), None)
        resources = [entry] if entry is not None else []
    for entry in resources:
        entry.release()


def forget_uploads(rhi=None) -> None:
    """Force the live window on ``rhi`` to re-upload every tile (all when None).

    The skip rule matches a tile's content key, layer, size and allocator —
    which says nothing about a recording whose CONTENT changed under the same
    identity (a cut/undo re-uses the recording object, the fps and the block
    numbers). The band host calls this whenever it drops its plan cache, so a
    cut is re-uploaded instead of being painted from the pre-cut pixels. It is
    the fail-closed valve of ``UploadedSides``: never skip when identity is
    uncertain.
    """
    if rhi is None:
        resources = list(_PASSES.values())
    else:
        entry = _PASSES.get(id(rhi))
        resources = [entry] if entry is not None else []
    for entry in resources:
        entry._uploaded.clear()
        entry._uploaded_generation = -1


class StripPassResources:
    """Persistent QRhi state for the strip window pass on one RHI object."""

    def __init__(self, rhi) -> None:
        self.rhi = rhi
        self._samplers: dict = {}
        self._array = None
        self._array_layer_px = 0
        self._array_capacity = 0
        self._tile_count = 0
        self._vertex_buffer = None
        self._vertex_bytes: bytes | None = None
        self._uniform_buffers: list = []
        self._instance_buffers: list = []
        self._srbs: list = []
        self._uploaded_generation = -1
        self._uploaded = UploadedSides()
        self._upload_qimages: list = []
        self._divider = None
        self._divider_target = None
        self._divider_staged_generation = -1
        self._divider_slots: dict[int, int] = {}
        self._target = None

    # -- lifecycle -----------------------------------------------------
    def _ensure_samplers(self) -> None:
        from PySide6.QtGui import QRhiSampler

        if self._samplers:
            return
        # NO MIPMAPS on either sampler, deliberately. The strip draws each tile
        # at its own content size (1:1 into its viewport, or a mild off-grid
        # rescale), so a mip chain buys almost nothing — and it costs the whole
        # tick: QRhi's ``generateMips`` is per TEXTURE, so one new tile per tick
        # regenerated the mip chain of every layer in the array. Measured on a
        # lease 2026-11-04 at 32 blocks: 45.0 ms per tick with mips against
        # 3.3 ms without, i.e. the entire remaining interaction cost.
        # Correctness, not only speed: a layer whose pixels are reused across
        # windows would carry the PREVIOUS tile's mip chain, and a shader that
        # samples a mip level would draw that stale content — the identity
        # failure this pass exists to prevent. Level 0 is the uploaded frame
        # itself, so nothing is lost.
        for name, filter_mode, mip_mode in (
            ("nearest", QRhiSampler.Filter.Nearest, QRhiSampler.Filter.None_),
            ("linear", QRhiSampler.Filter.Linear, QRhiSampler.Filter.None_),
        ):
            sampler = self.rhi.newSampler(
                filter_mode,
                filter_mode,
                mip_mode,
                QRhiSampler.AddressMode.ClampToEdge,
                QRhiSampler.AddressMode.ClampToEdge,
            )
            if not sampler.create():
                raise StripWindowError(f"strip: failed to create {name} sampler")
            self._samplers[name] = sampler

    def _ensure_array(self, window: StripWindow, service) -> None:
        from tabs.image_compare.canvas.rhi_renderer.array_resources import (
            ArrayResources,
        )

        # The allocator must follow the array it is drawn into, and the host may
        # hand the band a different one than the previous window used: push the
        # sink on every render, not only when the array is recreated, or a
        # replaced service would keep allocating layers this array cannot
        # address (tests/contracts/test_capacity_agreement.py).
        resize = getattr(service, "set_max_array_size", None)
        sink = resize if callable(resize) else None
        needs_new = (
            self._array is None
            or self._array_layer_px != int(window.layer_px)
            or self._array_capacity != int(window.layer_count)
        )
        if not needs_new:
            self._array.set_capacity_sink(sink)
            return
        if self._array is not None:
            self._array.release()
        self._array = None
        # SRBs bind the array texture, so they die with it.
        self._srbs = []
        # Every layer of the new array is a fresh texture: whatever was
        # uploaded belonged to the array that just died.
        self._uploaded.clear()
        self._uploaded_generation = -1
        self._array = ArrayResources(
            rhi_getter=lambda: self.rhi,
            sampler_getter=lambda name: self._samplers[name],
            load_shader=_load_ic_shader,
            layer_px=int(window.layer_px),
            array_capacity=int(window.layer_count),
            name_prefix="strip-window",
        )
        # The allocator that handed out the layers must follow a capacity the
        # driver refuses (ArrayResources halves it on a failed probe), or the
        # plan keeps sampling layers this array cannot address
        # (tests/contracts/test_capacity_agreement.py).
        self._array.set_capacity_sink(sink)
        self._array._ensure_tile_array(0)
        self._array_layer_px = int(window.layer_px)
        self._array_capacity = int(window.layer_count)

    def _ensure_vertex_buffer(self) -> None:
        from PySide6.QtGui import QRhiBuffer
        from tabs.image_compare.canvas.rhi_renderer.resources import _VERTICES

        if self._vertex_buffer is not None:
            return
        buffer = self.rhi.newBuffer(
            QRhiBuffer.Type.Immutable,
            QRhiBuffer.UsageFlag.VertexBuffer,
            len(_VERTICES),
        )
        if not buffer.create():
            raise StripWindowError("strip: failed to create quad vertex buffer")
        self._vertex_buffer = buffer
        self._vertex_bytes = _VERTICES

    def _ensure_tile_buffers(self, window: StripWindow) -> None:
        from PySide6.QtGui import QRhiBuffer
        from engine.gpu.array_draw import ARRAY_INSTANCE_STRIDE

        count = len(window.tiles)
        if self._tile_count == count and len(self._srbs) == count:
            return
        for buffer in (*self._uniform_buffers, *self._instance_buffers):
            try:
                buffer.destroy()
            except RuntimeError:
                pass
        self._uniform_buffers = []
        self._instance_buffers = []
        self._srbs = []
        for index in range(count):
            uniform_buffer = self.rhi.newBuffer(
                QRhiBuffer.Type.Dynamic,
                QRhiBuffer.UsageFlag.UniformBuffer,
                UNIFORM_STRIDE,
            )
            if not uniform_buffer.create():
                raise StripWindowError(
                    f"strip: failed to create uniform buffer {index}"
                )
            self._uniform_buffers.append(uniform_buffer)
            instance_buffer = self.rhi.newBuffer(
                QRhiBuffer.Type.Dynamic,
                QRhiBuffer.UsageFlag.VertexBuffer,
                ARRAY_INSTANCE_STRIDE,
            )
            if not instance_buffer.create():
                raise StripWindowError(
                    f"strip: failed to create instance buffer {index}"
                )
            self._instance_buffers.append(instance_buffer)
        self._tile_count = count

    def _ensure_srbs(self, window: StripWindow) -> None:
        from PySide6.QtGui import QRhiShaderResourceBinding

        stages = (
            QRhiShaderResourceBinding.StageFlag.VertexStage
            | QRhiShaderResourceBinding.StageFlag.FragmentStage
        )
        fragment = QRhiShaderResourceBinding.StageFlag.FragmentStage
        self._array._ensure_tile_array(0)
        tile_array = self._array.tile_arrays[0]
        sampler = self._samplers["linear"]
        block = uniform_block_size()
        srbs = []
        for index in range(len(window.tiles)):
            srb = self.rhi.newShaderResourceBindings()
            srb.setBindings(
                [
                    QRhiShaderResourceBinding.uniformBuffer(
                        0, stages, self._uniform_buffers[index], 0, block
                    ),
                    QRhiShaderResourceBinding.sampledTexture(
                        1, fragment, tile_array, sampler
                    ),
                ]
            )
            if not srb.create():
                raise StripWindowError(f"strip: failed to create SRB {index}")
            srbs.append(srb)
        self._srbs = srbs

    # -- per-frame work ------------------------------------------------
    def _upload(self, cursor: _Updates, window: StripWindow, service) -> None:
        if self._uploaded_generation == window.generation:
            return
        cursor.batch.uploadStaticBuffer(self._vertex_buffer, self._vertex_bytes)
        cursor.submit()
        # The upload descriptions hold their QImage by reference; a collected
        # source leaves the GPU upload reading freed pixels (observed as
        # blank/garbage tiles in phase 0). Only THIS window's uploads are kept:
        # a skipped tile needs no QImage — its pixels are already in the array,
        # and the planned tile that carries them outlives the window (the band
        # host's ``StripTileCache``).
        self._upload_qimages = []
        dirty_layers: dict[int, set[int]] = {}
        for tile in window.tiles:
            for side, layer, image in _upload_sides(tile):
                key = window.tile_source_key(tile, side)
                size = (int(image.width), int(image.height))
                if not self._uploaded.needs_upload(key, layer, size, service):
                    continue
                qimage = _qimage_from_pil(image)
                self._upload_qimages.append(qimage)
                refused_before = self._array.array_upload_skipped_count
                self._array.upload_tile_to_array(
                    service,
                    key,
                    (0, 0),
                    qimage,
                    cursor.batch,
                    dirty_layers,
                )
                if self._array.array_upload_skipped_count != refused_before:
                    # The bound guard refused the write (a layer or an image the
                    # array cannot hold): nothing reached the GPU, so recording
                    # it as uploaded would make every later frame skip a tile
                    # that was never drawn.
                    continue
                self._uploaded.mark_uploaded(key, layer, size, service)
        cursor.submit()
        # No mip generation: the samplers sample level 0 only (see
        # ``_ensure_samplers``). ``dirty_layers`` is still threaded through
        # ``upload_tile_to_array`` because that call takes it, but nothing
        # consumes it here — regenerating the whole array's mips per tick was
        # 45 ms of a 3.3 ms tick and would also expose a reused layer's stale
        # mip chain.
        self._uploaded_generation = window.generation

    def _stage_dividers(self, cursor: _Updates, window: StripWindow) -> None:
        if not any(wants_divider(tile) for tile in window.tiles):
            self._divider_slots = {}
            return
        if self._divider is not None and self._divider_target is not self._target:
            # The overlay shell owns GPU objects bound to the previous target;
            # re-mount on the new one and repack with its clip matrix.
            try:
                self._divider.teardown()
            except Exception:
                pass
            self._divider = None
            self._divider_staged_generation = -1
        if self._divider is None:
            from engine.overlay import DIVIDER_UNIFORM_SIZE, OverlayShell

            shell = OverlayShell(DIVIDER_UNIFORM_SIZE)
            shell.mount(self.rhi, self._target, _DIVIDER_SHADER_DIR, "divider")
            self._divider = shell
            self._divider_target = self._target
            self._divider_staged_generation = -1
            for tile in window.tiles:
                tile.divider = b""
        if self._divider_staged_generation == window.generation:
            return
        blocks = []
        for tile in window.tiles:
            if not tile.divider:
                tile.divider = pack_tile_divider(tile, self._divider.clip_matrix())
            blocks.append(tile.divider)
        present = [index for index, block in enumerate(blocks) if block]
        self._divider_slots = {tile: slot for slot, tile in enumerate(present)}
        self._divider.stage_packed(cursor.batch, [block for block in blocks if block])
        cursor.submit()
        self._divider_staged_generation = window.generation

    def _stage_tile_uniforms(self, cursor: _Updates, window: StripWindow) -> None:
        for index, tile in enumerate(window.tiles):
            cursor.batch.updateDynamicBuffer(
                self._uniform_buffers[index], 0, pad_uniform_block(tile.uniforms)
            )
            cursor.batch.updateDynamicBuffer(
                self._instance_buffers[index], 0, tile.instance
            )
            cursor.submit()

    def _record(
        self, command_buffer, window: StripWindow, target, never_shown: bool
    ) -> None:
        from PySide6.QtGui import QRhiScissor, QRhiViewport

        # Device pixels come from the target itself, never from a logical size:
        # a viewport sized in logical px paints into 1/DPR of the framebuffer
        # per axis (the DPR failure mode this repo has shipped once already).
        pixel_size = target.pixelSize()
        fb_width = max(1, int(pixel_size.width()))
        fb_height = max(1, int(pixel_size.height()))
        rects = framebuffer_rects(
            window, target, rhi=self.rhi, never_shown=never_shown
        )
        command_buffer.setGraphicsPipeline(self._array.array_pipeline)
        for index, (left_fb, top_fb, width_fb, height_fb) in enumerate(rects):
            if width_fb <= 0 or height_fb <= 0:
                continue
            if left_fb >= fb_width or top_fb >= fb_height:
                continue
            if left_fb + width_fb <= 0 or top_fb + height_fb <= 0:
                continue
            # The VIEWPORT is the cell's FULL rect at its own size: a first or
            # last cell that starts before the band must be CROPPED by the
            # scissor, never squeezed into the visible part (a shrunken
            # viewport stretches the tile's pixels). Scissor = the visible
            # intersection with the target.
            sc_left = max(0, left_fb)
            sc_top = max(0, top_fb)
            sc_right = min(fb_width, left_fb + width_fb)
            sc_bottom = min(fb_height, top_fb + height_fb)
            if sc_right <= sc_left or sc_bottom <= sc_top:
                continue
            command_buffer.setViewport(
                QRhiViewport(
                    float(left_fb), float(top_fb), float(width_fb), float(height_fb)
                )
            )
            # Explicit per-tile scissor: a batched pass may not assume the
            # target's default scissor covers more than the surface Qt painted
            # last (observed: every tile past the top-left quadrant came back
            # clear with viewport alone).
            command_buffer.setScissor(
                QRhiScissor(sc_left, sc_top, sc_right - sc_left, sc_bottom - sc_top)
            )
            command_buffer.setVertexInput(
                0,
                [
                    (self._vertex_buffer, 0),
                    (self._instance_buffers[index], 0),
                ],
            )
            command_buffer.setShaderResources(self._srbs[index])
            command_buffer.draw(4, 1)

        # Divider overlay, per tile, in the SAME open pass and with that tile's
        # viewport/scissor: the reference tile is its own target and the
        # divider shader works in target-relative px, so the tile viewport IS
        # the reference's full-target viewport.
        if self._divider is None or self._divider.pipeline is None:
            return
        for index, (left_fb, top_fb, width_fb, height_fb) in enumerate(rects):
            slot = self._divider_slots.get(index)
            if slot is None:
                continue
            if (
                left_fb >= fb_width
                or top_fb >= fb_height
                or left_fb + width_fb <= 0
                or top_fb + height_fb <= 0
            ):
                continue
            sc_left = max(0, left_fb)
            sc_top = max(0, top_fb)
            sc_right = min(fb_width, left_fb + width_fb)
            sc_bottom = min(fb_height, top_fb + height_fb)
            if sc_right <= sc_left or sc_bottom <= sc_top:
                continue
            command_buffer.setGraphicsPipeline(self._divider.pipeline)
            command_buffer.setViewport(
                QRhiViewport(
                    float(left_fb), float(top_fb), float(width_fb), float(height_fb)
                )
            )
            command_buffer.setScissor(
                QRhiScissor(sc_left, sc_top, sc_right - sc_left, sc_bottom - sc_top)
            )
            command_buffer.setVertexInput(0, [(self._divider.vertex_buffer, 0)])
            command_buffer.setShaderResources(self._divider.slot_bindings[slot])
            command_buffer.draw(4)

    def render(
        self,
        target,
        window: StripWindow,
        tile_service,
        command_buffer,
        never_shown: bool,
        clear_color=None,
    ) -> None:
        from PySide6.QtGui import QRhiDepthStencilClearValue

        self._target = target
        self._ensure_samplers()
        self._ensure_array(window, tile_service)
        self._ensure_vertex_buffer()
        self._ensure_tile_buffers(window)
        self._array.ensure_array_pipeline(target)
        if len(self._srbs) != len(window.tiles):
            self._ensure_srbs(window)
        self._array._ensure_tile_array(0)

        cursor = _Updates(self.rhi, command_buffer)
        self._upload(cursor, window, tile_service)
        self._stage_dividers(cursor, window)
        self._stage_tile_uniforms(cursor, window)

        command_buffer.beginPass(
            target,
            opaque_clear_color(clear_color),
            QRhiDepthStencilClearValue(1.0, 0),
            cursor.batch,
        )
        try:
            self._record(command_buffer, window, target, never_shown)
        finally:
            command_buffer.endPass()

    # -- teardown ------------------------------------------------------
    def release(self) -> None:
        if self._divider is not None:
            try:
                self._divider.teardown()
            except Exception:
                pass
        self._divider = None
        self._divider_target = None
        if self._array is not None:
            try:
                self._array.release()
            except Exception:
                pass
        self._array = None
        self._array_capacity = 0
        self._array_layer_px = 0
        for buffer in (
            self._vertex_buffer,
            *self._uniform_buffers,
            *self._instance_buffers,
        ):
            if buffer is not None:
                try:
                    buffer.destroy()
                except RuntimeError:
                    pass
        self._vertex_buffer = None
        self._vertex_bytes = None
        self._uniform_buffers = []
        self._instance_buffers = []
        self._srbs = []
        self._tile_count = 0
        self._uploaded_generation = -1
        self._uploaded.clear()
        self._upload_qimages = []
        for sampler in self._samplers.values():
            try:
                sampler.destroy()
            except RuntimeError:
                pass
        self._samplers = {}
        self._target = None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def render_strip_window(
    target,
    window: StripWindow,
    *,
    rhi,
    tile_service=None,
    command_buffer=None,
    never_shown: bool = False,
    clear_color=None,
) -> None:
    """Record the window's single pass into ``target``.

    ``command_buffer`` is required: a QRhi pass cannot be opened without one,
    so the caller's ``render(command_buffer)`` supplies it.
    """
    if rhi is None:
        raise StripWindowError("render_window needs a live QRhi")
    if target is None:
        raise StripWindowError("render_window needs a render target")
    if command_buffer is None:
        raise StripWindowError(
            "render_window needs the command buffer of the pass that owns the "
            "target (a QRhiWidget's render(command_buffer))"
        )
    service = tile_service if tile_service is not None else window.tile_service
    if service is None:
        raise StripWindowError("render_window needs the window's TileTextureService")
    if window.tile_service is not None and service is not window.tile_service:
        raise StripWindowError(
            "render_window got a different TileTextureService than the window "
            "was packed against: layers would be read from the wrong allocator"
        )
    resources = _pass_for(rhi)
    resources.render(target, window, service, command_buffer, never_shown, clear_color)


__all__ = [
    "StripPassResources",
    "UploadedSides",
    "clear_strip_target",
    "forget_uploads",
    "framebuffer_rects",
    "opaque_clear_color",
    "pad_uniform_block",
    "placed_tile_rects",
    "release_window_resources",
    "render_strip_window",
]

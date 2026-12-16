"""ImageCompareTab.handle_drop falls back to the presenter's main_controller."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from tabs.image_compare.tab import ImageCompareTab


def test_image_compare_drop_uses_presenter_main_controller_when_window_has_no_direct_controller(tmp_path):
    QApplication.instance() or QApplication([])
    calls = []
    sessions = SimpleNamespace(
        load_images_from_paths=lambda paths, slot: calls.append((paths, slot))
    )
    main_window = SimpleNamespace(
        main_controller=None,
        presenter=SimpleNamespace(main_controller=SimpleNamespace(sessions=sessions)),
    )
    tab = ImageCompareTab()
    tab._widget = SimpleNamespace(_context=SimpleNamespace(main_window=main_window))

    # B1: handle_drop admits only loadable files (accepted suffix and is_file),
    # so the drop must be a real file, not a bare path.
    drop_path = tmp_path / "right.png"
    drop_path.write_bytes(b"\x89PNG\r\n\x1a\n")
    handled = tab.handle_drop([drop_path], hint={"slot": 2})
    QApplication.processEvents()

    assert handled is True
    assert len(calls) == 1
    paths, slot = calls[0]
    assert slot == 2
    # Windows stringifies absolute POSIX-looking Paths with backslashes.
    assert [Path(p) for p in paths] == [drop_path]


def test_image_compare_pending_insert_hint_opens_direction_choice(
    monkeypatch, tmp_path
):
    from services.system import paste_direction_overlay as overlay_mod

    QApplication.instance() or QApplication([])
    calls: list[tuple] = []
    sessions = SimpleNamespace(
        load_images_from_paths=lambda paths, slot: calls.append((list(paths), slot))
    )
    store = SimpleNamespace(
        viewport=SimpleNamespace(
            view_state=SimpleNamespace(is_horizontal=False)
        ),
        settings=SimpleNamespace(current_language="en"),
    )
    main_window = SimpleNamespace(
        main_controller=SimpleNamespace(sessions=sessions),
        presenter=None,
        store=store,
    )
    canvas = SimpleNamespace(window=lambda: SimpleNamespace())
    shown: list[dict] = []

    def _fake_overlay(**kwargs):
        shown.append(kwargs)
        return object()

    monkeypatch.setattr(
        overlay_mod, "show_paste_direction_overlay", _fake_overlay
    )
    tab = ImageCompareTab()
    tab._widget = SimpleNamespace(
        _context=SimpleNamespace(main_window=main_window),
        image_label=canvas,
    )
    drop_path = tmp_path / "shot.png"
    drop_path.write_bytes(b"\x89PNG\r\n\x1a\n")

    assert tab.handle_drop([drop_path], hint={"pending_insert": True}) is True
    assert len(shown) == 1
    assert shown[0]["image_label"] is canvas
    assert shown[0]["is_horizontal"] is False
    assert shown[0]["language"] == "en"
    on_direction = shown[0]["on_direction"]
    on_direction("left")
    on_direction("right")
    assert calls == [([str(drop_path)], 1), ([str(drop_path)], 2)]

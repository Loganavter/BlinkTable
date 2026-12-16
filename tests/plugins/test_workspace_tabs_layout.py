"""Main-window workspace tabs use the public toolkit component."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar, QWidget

from sli_ui_toolkit.widgets import AdaptiveTabStrip
from ui.icon_manager import AppIcon
from ui.main_window.layouts import LayoutComposer
from ui.main_window.ui import Ui_ImageComparisonApp

APP = QApplication.instance() or QApplication([])


def _strip(parent=None) -> AdaptiveTabStrip:
    return AdaptiveTabStrip(
        add_icon=AppIcon.ADD,
        close_icon=AppIcon.CLOSE,
        parent=parent,
    )


def test_workspace_bar_is_toolkit_adaptive_tab_strip():
    window = QWidget()
    strip = _strip(window)
    ui = SimpleNamespace(
        main_window=SimpleNamespace(store=SimpleNamespace()),
        workspace_tabs=strip,
        btn_new_session=strip.add_button,
    )
    composer = LayoutComposer(ui)

    bar = composer._workspace_bar_widget(window)
    composer._configure_workspace_tabs()

    assert bar is strip
    assert ui.workspace_tabs_bar is strip
    assert strip.objectName() == "WorkspaceTabsBar"
    assert strip.tab_bar.objectName() == "WorkspaceTabs"
    assert ui.btn_new_session is strip.add_button


def test_sync_workspace_tabs_populates_toolkit_strip():
    ui = Ui_ImageComparisonApp()
    ui.workspace_tabs = _strip()
    sessions = [
        SimpleNamespace(id="one", title="First", session_type="image_compare"),
        SimpleNamespace(id="two", title="Second", session_type="multi_compare"),
    ]

    ui.sync_workspace_tabs(sessions, "two")

    assert ui.workspace_tabs.count() == 2
    assert ui.workspace_tabs.currentIndex() == 1
    assert ui.workspace_tabs.tabData(0) == "one"
    assert ui.workspace_tabs.tabData(1) == "two"
    assert all(
        ui.workspace_tabs.tabButton(index, QTabBar.ButtonPosition.RightSide)
        is not None
        for index in range(2)
    )


def test_single_workspace_tab_keeps_close_button():
    ui = Ui_ImageComparisonApp()
    ui.workspace_tabs = _strip()
    session = SimpleNamespace(
        id="only",
        title="Only",
        session_type="image_compare",
    )

    ui.sync_workspace_tabs([session], "only")

    assert ui.workspace_tabs.tabButton(
        0, QTabBar.ButtonPosition.RightSide
    ) is not None

def test_workspace_tab_closes_on_first_close_click_without_switching(qapp):
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
    strip.resize(600, 40)
    strip.addTab("First")
    strip.addTab("Second")
    strip.show()
    qapp.processEvents()
    strip.setCurrentIndex(0)
    qapp.processEvents()
    requested: list[int] = []
    strip.tabCloseRequested.connect(requested.append)
    slot = strip.tabButton(1, QTabBar.ButtonPosition.RightSide)
    center = slot.button.geometry().center()
    QTest.mouseClick(strip.tab_bar, Qt.MouseButton.LeftButton, pos=center)
    qapp.processEvents()
    assert requested == [1]
    assert strip.currentIndex() == 0, "closing an inactive tab must not activate it"


def test_sync_workspace_tabs_sets_icons_from_tab_contract():
    pix = QPixmap(16, 16)
    pix.fill(QColor("#ff0000"))
    icon = QIcon(pix)
    ui = Ui_ImageComparisonApp()
    ui.workspace_tabs = _strip()
    ui._tab_registry = SimpleNamespace(
        get_tab=lambda session_type: SimpleNamespace(icon=icon)
    )
    sessions = [
        SimpleNamespace(
            id="one", title="First", session_type="image_compare"
        )
    ]
    ui.sync_workspace_tabs(sessions, "one")
    assert not ui.workspace_tabs.tabIcon(0).isNull()


def test_session_picker_tab_exposes_an_icon():
    from tabs.session_picker.tab import SessionPickerTab

    icon = SessionPickerTab().icon
    assert icon is not None and not icon.isNull()

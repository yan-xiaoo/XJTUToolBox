import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QHelpEvent
from PyQt5.QtWidgets import QApplication, QListWidget, QStyleOptionViewItem, QWidget
from qfluentwidgets import Action, RoundMenu
from qfluentwidgets.components.widgets.tool_tip import ItemViewToolTipDelegate

from app.utils.linux_compat import apply_wayland_menu_tooltip_patch

TEST_DOMAIN = "qt-ui"
TEST_REGRESSION = True

APP = QApplication.instance() or QApplication([])


class WaylandMenuTooltipTest(unittest.TestCase):
    def setUp(self) -> None:
        self.window = QWidget()
        self.addCleanup(self.window.close)
        patcher = patch.object(ItemViewToolTipDelegate, "_createToolTip", ItemViewToolTipDelegate._createToolTip)
        patcher.start()
        self.addCleanup(patcher.stop)

    def create_menu_tooltip(self) -> QWidget:
        menu = RoundMenu(parent=self.window)
        action = Action("选项", menu)
        action.setToolTip("选项说明")
        menu.addAction(action)

        view = menu.view
        delegate = view.itemDelegate()
        event = QHelpEvent(QEvent.ToolTip, QPoint(), QPoint())
        delegate.helpEvent(event, view, QStyleOptionViewItem(), view.model().index(0, 0))
        delegate.tooltipDelegate.timer.stop()
        return delegate.tooltipDelegate._tooltip

    def test_wayland_menu_tooltip_uses_tooltip_window_type(self) -> None:
        original_flags = self.create_menu_tooltip().windowFlags()
        apply_wayland_menu_tooltip_patch("wayland")

        tooltip = self.create_menu_tooltip()

        self.assertEqual(tooltip.windowType(), Qt.ToolTip)
        self.assertEqual(tooltip.windowFlags() & ~Qt.WindowType_Mask, original_flags & ~Qt.WindowType_Mask)
        self.assertEqual(tooltip.text(), "选项说明")

    def test_wayland_leaves_tooltips_in_regular_lists_alone(self) -> None:
        apply_wayland_menu_tooltip_patch("wayland-egl")
        view = QListWidget(self.window)

        tooltip = ItemViewToolTipDelegate(view)._createToolTip()

        self.assertEqual(tooltip.windowType(), Qt.Tool)

    def test_xcb_keeps_the_original_menu_tooltip_type(self) -> None:
        apply_wayland_menu_tooltip_patch("xcb")

        self.assertEqual(self.create_menu_tooltip().windowType(), Qt.Tool)

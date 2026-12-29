"""Native Cocoa UI regression. Run separately from Qt's offscreen test shard."""
import math
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

TEST_DOMAIN = "qt-ui"


@unittest.skipUnless(
    sys.platform == "darwin" and os.environ.get("QT_QPA_PLATFORM") == "cocoa",
    "requires the separate macOS Cocoa UI test step",
)
class TestMacNativeTitlebar(unittest.TestCase):
    def test_native_titlebar_and_window_lifecycle(self):
        # This test runs in a fresh process, with no real account/keyring data.
        with tempfile.TemporaryDirectory(prefix="xjtu-titlebar-") as home, patch.dict(
            os.environ, {"HOME": home, "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
        ):
            import Cocoa
            import objc
            from PyQt5.QtCore import QEvent, Qt, QTimer
            from PyQt5.QtGui import QCloseEvent
            from PyQt5.QtWidgets import QApplication, QWidget
            from qfluentwidgets import Theme, setTheme

            app = QApplication([])
            self.assertEqual(app.platformName(), "cocoa")
            Cocoa.NSApp.setActivationPolicy_(Cocoa.NSApplicationActivationPolicyProhibited)

            from app.main_window import MainWindow, MacReopenFilter
            from app.utils import cfg
            from app.utils.config import TraySetting

            cfg.checkUpdateAtStartTime.value = False
            cfg.noticeAutoSearch.value = False
            cfg.scoreAutoSearch.value = False
            cfg.sessionKeepAliveEnabled.value = False
            cfg.useKeyring.value = False
            cfg.traySetting.value = TraySetting.QUIT

            class HiddenMainWindow(MainWindow):
                def show(self):
                    # Verify native UI while not activating or displaying the window.
                    pass

            def native(widget):
                return objc.objc_object(c_void_p=int(widget.winId())).window()

            button_kinds = (
                Cocoa.NSWindowCloseButton,
                Cocoa.NSWindowMiniaturizeButton,
                Cocoa.NSWindowZoomButton,
            )

            def button_frames(nswindow):
                frames = []
                for kind in button_kinds:
                    button = nswindow.standardWindowButton_(kind)
                    self.assertIsNotNone(button)
                    self.assertFalse(button.isHidden())
                    frame = button.frame()
                    frames.append((frame.origin.x, frame.origin.y, frame.size.width, frame.size.height))
                return frames

            # The reference is another native Qt window on the *same* OS:
            # no assumptions about button points on different macOS releases.
            reference = QWidget()
            reference.setWindowFlags(Qt.Window)
            reference.resize(900, 671)
            standard = native(reference)
            expected = button_frames(standard)

            window = HiddenMainWindow()
            try:
                # MainWindow customizes process exception hooks; restore these
                # for test failures so a modal dialog cannot hang the CI job.
                sys.excepthook = sys.__excepthook__
                threading.excepthook = threading.__excepthook__

                def assert_native_layout():
                    window._updateSystemButtonRect()
                    nswindow = native(window)
                    self.assertTrue(nswindow.titlebarAppearsTransparent())
                    self.assertTrue(nswindow.isMovable())
                    self.assertTrue(nswindow.styleMask() & Cocoa.NSWindowStyleMaskFullSizeContentView)
                    self.assertEqual(nswindow.titleVisibility(), Cocoa.NSWindowTitleHidden)
                    self.assertTrue(window.titleBar.isHidden())
                    actual = button_frames(nswindow)
                    for expected_frame, actual_frame in zip(expected, actual):
                        for expected_value, actual_value in zip(expected_frame, actual_frame):
                            self.assertAlmostEqual(expected_value, actual_value, delta=1)
                    content = nswindow.contentView()
                    full = content.convertRect_toView_(content.bounds(), None)
                    safe = nswindow.contentLayoutRect()
                    expected_top = max(0, math.ceil(Cocoa.NSMaxY(full) - Cocoa.NSMaxY(safe)))
                    self.assertEqual(window.hBoxLayout.contentsMargins().top(), expected_top)

                for width, height in ((900, 671), (1100, 850), (1500, 950)):
                    window.resize(width, height)
                    app.processEvents()
                    assert_native_layout()

                for theme in (Theme.LIGHT, Theme.DARK):
                    setTheme(theme, save=False)
                    app.processEvents()
                    assert_native_layout()

                # The framework itself uses updateFrameless on flag changes.
                flags = window.windowFlags()
                window.setWindowFlags(flags | Qt.WindowStaysOnTopHint)
                window.updateFrameless()
                assert_native_layout()
                window.setWindowFlags(flags)
                window.updateFrameless()
                assert_native_layout()
                window.setSystemTitleBarButtonVisible(False)
                self.assertTrue(native(window).standardWindowButton_(button_kinds[0]).isHidden())
                window.setSystemTitleBarButtonVisible(True)
                assert_native_layout()

                window.setWindowTitle("XJTU Toolbox · 动态标题")
                self.assertEqual(native(window).title(), window.windowTitle())
                window.switchTo(window.tool_box_interface)
                window.tool_box_interface.searchEdit.setText("课表")
                self.assertEqual(window.tool_box_interface.searchEdit.text(), "课表")
                window.tool_box_interface.searchEdit.clear()
                window.switchTo(window.setting_interface)
                self.assertIs(window.stackedWidget.currentWidget(), window.setting_interface)

                # Exercise the real closeEvent policy without showing a tray icon.
                with patch.object(window.tray_interface, "show") as tray_show, patch.object(
                    window.tray_interface, "hide"
                ) as tray_hide:
                    cfg.traySetting.value = TraySetting.MINIMIZE
                    event = QCloseEvent()
                    window.closeEvent(event)
                    self.assertFalse(event.isAccepted())
                    self.assertFalse(app.quitOnLastWindowClosed())
                    tray_show.assert_called_once()
                    cfg.traySetting.value = TraySetting.QUIT
                    event = QCloseEvent()
                    window.closeEvent(event)
                    self.assertTrue(event.isAccepted())
                    self.assertTrue(app.quitOnLastWindowClosed())
                    tray_hide.assert_called_once()

                # Simulate Dock activation; do not raise a real desktop window.
                hidden = Mock()
                hidden.isVisible.return_value = False
                event = QEvent(QEvent.ApplicationActivate)
                self.assertFalse(MacReopenFilter(hidden).eventFilter(None, event))
                hidden.show.assert_called_once()
                hidden.raise_.assert_called_once()
                hidden.activateWindow.assert_called_once()
            finally:
                QTimer.singleShot(0, app.quit)
                app.exec_()


if __name__ == "__main__":
    unittest.main()

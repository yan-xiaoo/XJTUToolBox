"""Tests for cross-platform PyInstaller packaging rules and DMG format."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from unittest.mock import patch

import build
from scripts import sparkle_build

TEST_DOMAIN = "qt-ui"


class TestBuildPackaging(unittest.TestCase):
    def test_app_excludes_per_platform(self) -> None:
        for plat in ("linux", "win32", "darwin"):
            excludes = build.app_excludes(plat)
            self.assertNotIn("distutils", excludes)
            for mod in ("numpy", "PIL", "Cython", "PyQt5.QtQml", "PyQt5.QtQuick"):
                self.assertIn(mod, excludes)

        self.assertNotIn("cryptography", build.app_excludes("linux"))
        self.assertIn("cryptography", build.app_excludes("win32"))
        self.assertIn("cryptography", build.app_excludes("darwin"))
        self.assertIn("win32ui", build.app_excludes("win32"))
        self.assertIn("PyQt5.QtPrintSupport", build.app_excludes("linux"))
        self.assertIn("PyQt5.QtPrintSupport", build.app_excludes("win32"))
        self.assertNotIn("PyQt5.QtPrintSupport", build.app_excludes("darwin"))

    def test_updater_excludes_and_args(self) -> None:
        excludes = build.updater_excludes()
        self.assertNotIn("distutils", excludes)
        for mod in ("cryptography", "PyQt5", "numpy", "PIL", "setuptools"):
            self.assertIn(mod, excludes)
        args = build.build_updater_args()
        self.assertIn("-F", args)
        self.assertIn("--exclude-module=cryptography", args)
        self.assertIn("--exclude-module=PyQt5", args)

    def test_should_keep_binary_linux(self) -> None:
        keep = (
            "PyQt5/Qt5/plugins/platforms/libqxcb.so",
            "PyQt5/Qt5/plugins/platforms/libqwayland-egl.so",
            "PyQt5/Qt5/plugins/platforms/libqoffscreen.so",
            "cryptography/hazmat/bindings/_rust.abi3.so",
            "PyQt5/Qt5/plugins/imageformats/libqjpeg.so",
        )
        drop = (
            "PyQt5/Qt5/plugins/platforms/libqwebgl.so",
            "PyQt5/Qt5/lib/libQt5Quick.so.5",
            "PyQt5/Qt5/lib/libQt5Qml.so.5",
            "PyQt5/Qt5/lib/libQt5QmlModels.so.5",
            "PyQt5/Qt5/lib/libQt5WebSockets.so.5",
            "PyQt5/Qt5/plugins/platforms/libqeglfs.so",
            "PyQt5/Qt5/lib/libQt5EglFSDeviceIntegration.so.5",
            "PyQt5/Qt5/plugins/imageformats/libqicns.so",
            "PyQt5/Qt5/plugins/imageformats/libqtiff.so",
            "lxml/objectify.cpython-312-x86_64-linux-gnu.so",
            "playhouse/_sqlite_ext.cpython-312-x86_64-linux-gnu.so",
            "numpy.libs/libscipy_openblas64.so",
            "pillow.libs/libavif.so",
        )
        for entry in keep:
            with self.subTest(keep=entry):
                self.assertTrue(build.should_keep_binary(entry, "linux"))
        for entry in drop:
            with self.subTest(drop=entry):
                self.assertFalse(build.should_keep_binary(entry, "linux"))

    def test_should_keep_binary_windows(self) -> None:
        keep = (
            r"PyQt5\Qt5\plugins\platforms\qwindows.dll",
            r"PyQt5\Qt5\bin\opengl32sw.dll",
            r"PyQt5\Qt5\bin\d3dcompiler_47.dll",
            r"PyQt5\Qt5\bin\libcrypto-1_1-x64.dll",
            r"PyQt5\Qt5\bin\libssl-1_1-x64.dll",
        )
        drop = (
            r"PyQt5\Qt5\plugins\platforms\qwebgl.dll",
            r"PyQt5\Qt5\plugins\platforms\qminimal.dll",
            r"PyQt5\Qt5\plugins\platforms\qoffscreen.dll",
            r"PyQt5\Qt5\bin\Qt5Quick.dll",
            r"PyQt5\Qt5\bin\Qt5Qml.dll",
            r"Pythonwin\mfc140u.dll",
            r"Pythonwin\win32ui.pyd",
            r"cryptography\hazmat\bindings\_rust.pyd",
            r"PyQt5\Qt5\plugins\imageformats\qicns.dll",
        )
        for entry in keep:
            with self.subTest(keep=entry):
                self.assertTrue(build.should_keep_binary(entry, "win32"))
        for entry in drop:
            with self.subTest(drop=entry):
                self.assertFalse(build.should_keep_binary(entry, "win32"))

    def test_should_keep_binary_macos(self) -> None:
        keep = (
            "PyQt5/Qt5/plugins/platforms/libqcocoa.dylib",
            "PyQt5/Qt5/lib/QtPrintSupport.framework/Versions/5/QtPrintSupport",
            "PyQt5/Qt5/lib/QtDBus.framework/Versions/5/QtDBus",
            "PyQt5/Qt5/plugins/imageformats/libqicns.dylib",
        )
        drop = (
            "PyQt5/Qt5/plugins/platforms/libqwebgl.dylib",
            "PyQt5/Qt5/plugins/platforms/libqminimal.dylib",
            "PyQt5/Qt5/plugins/platforms/libqoffscreen.dylib",
            "PyQt5/Qt5/lib/QtQuick.framework/Versions/5/QtQuick",
            "PyQt5/Qt5/lib/QtQml.framework/Versions/5/QtQml",
            "cryptography/hazmat/bindings/_rust.abi3.so",
            "Cython/Compiler/Code.cpython-312-darwin.so",
        )
        for entry in keep:
            with self.subTest(keep=entry):
                self.assertTrue(build.should_keep_binary(entry, "darwin"))
        for entry in drop:
            with self.subTest(drop=entry):
                self.assertFalse(build.should_keep_binary(entry, "darwin"))

    def test_macos_framework_filter_includes_metadata_and_symlinks(self) -> None:
        for name in ("QtQuick", "QtQml", "QtQmlModels", "QtWebSockets", "QtCore", "QtPrintSupport"):
            with self.subTest(framework=name):
                prefix = f"PyQt5/Qt5/lib/{name}.framework"
                keep = name in ("QtCore", "QtPrintSupport")
                self.assertEqual(build.should_keep_binary(f"{prefix}/Versions/5/{name}", "darwin"), keep)
                for path in (name, f"{prefix}/{name}", f"{prefix}/Resources", f"{prefix}/Versions/Current",
                             f"{prefix}/Versions/5/Resources/Info.plist"):
                    self.assertEqual(build.should_keep_data(path, "darwin"), keep, path)
        self.assertTrue(build.should_keep_data("assets/QtQuick", "darwin"))
        self.assertTrue(build.should_keep_data("QtQuick", "linux"))

    def test_should_keep_data(self) -> None:
        self.assertTrue(build.should_keep_data("PyQt5/Qt5/translations/qtbase_zh_CN.qm", "linux"))
        self.assertTrue(build.should_keep_data("assets/icons/main_icon.ico", "linux"))
        self.assertTrue(build.should_keep_data("notification/sources.json", "linux"))
        self.assertTrue(build.should_keep_data("cryptography-50.0.2.dist-info/METADATA", "linux"))

        self.assertFalse(build.should_keep_data("PyQt5/Qt5/translations/qtbase_de.qm", "linux"))
        self.assertFalse(build.should_keep_data("assets/icons/dmg_background@2x.png", "darwin"))
        self.assertFalse(build.should_keep_data("assets/icons/updater_icon.ico", "win32"))
        self.assertFalse(build.should_keep_data("lxml/isoschematron/resources/xsl/a.xsl", "linux"))
        self.assertFalse(build.should_keep_data("cryptography-50.0.2.dist-info/METADATA", "win32"))
        self.assertFalse(build.should_keep_data("cryptography-50.0.2.dist-info/METADATA", "darwin"))

    def test_render_app_spec_valid_python(self) -> None:
        for plat, strip in (("linux", True), ("linux", False), ("win32", False), ("darwin", False)):
            with self.subTest(plat=plat, strip=strip):
                spec = build.render_app_spec(plat, strip=strip)
                ast.parse(spec)
                self.assertIn(f"strip={strip!r}", spec)
                if plat == "darwin":
                    self.assertIn("BUNDLE(", spec)
                else:
                    self.assertNotIn("BUNDLE(", spec)

    def test_package_dmg_uses_ulfo(self) -> None:
        with patch.object(sparkle_build.subprocess, "run") as run_mock:
            sparkle_build.package_dmg(Path("dist/test.dmg"))
        cmd = run_mock.call_args.args[0]
        self.assertEqual("create-dmg", cmd[0])
        idx = cmd.index("--format")
        self.assertEqual("ULFO", cmd[idx + 1])


if __name__ == "__main__":
    unittest.main()

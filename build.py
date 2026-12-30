from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

from PyInstaller.__main__ import run

ROOT = Path(__file__).resolve().parent

APP_DATAS: tuple[tuple[str, str], ...] = (
    ("assets", "assets"),
    ("jwxt/templates", "jwxt/templates"),
    ("notification/sources.json", "notification"),
)

_COMMON_APP_EXCLUDES: tuple[str, ...] = (
    # 未使用的 PyQt5 模块
    "PyQt5.QtQml",
    "PyQt5.QtQuick",
    "PyQt5.QtQuickWidgets",
    "PyQt5.QtSql",
    "PyQt5.QtBluetooth",
    "PyQt5.QtDesigner",
    "PyQt5.QtHelp",
    "PyQt5.QtLocation",
    "PyQt5.QtNfc",
    "PyQt5.QtPositioning",
    "PyQt5.QtSensors",
    "PyQt5.QtSerialPort",
    "PyQt5.QtTest",
    "PyQt5.QtWebChannel",
    "PyQt5.QtWebSockets",
    "PyQt5.QtXmlPatterns",
    "PyQt5.QtWebEngineWidgets",
    "PyQt5.QtWebEngineCore",
    # 未使用的标准库与构建/开发期依赖（勿排除 distutils，以免与 PyInstaller hook-distutils 别名冲突）
    "tkinter",
    "unittest",
    "pydoc",
    "pydoc_data",
    "doctest",
    "pdb",
    "test",
    "lib2to3",
    "setuptools",
    "pkg_resources",
    "pip",
    "wheel",
    "Cython",
    # 已移除的运行时依赖及主程序未使用的依赖
    "numpy",
    "PIL",
    "psutil",
    # 保留依赖中未使用的子模块
    "pygments.formatters.img",
    "lxml.objectify",
    "lxml.isoschematron",
    "lxml.sax",
    "lxml.builder",
    "lxml.html.diff",
    "lxml.html._difflib",
    "playhouse._sqlite_ext",
    "playhouse.sqlite_ext",
    "playhouse.postgres_ext",
    "playhouse.psycopg3_ext",
    "playhouse.cockroachdb",
    "playhouse.pool",
)

_UPDATER_EXCLUDES: tuple[str, ...] = (
    "cryptography",
    "setuptools",
    "pkg_resources",
    "pip",
    "wheel",
    "unittest",
    "pydoc",
    "pydoc_data",
    "doctest",
    "pdb",
    "test",
    "lib2to3",
    "tkinter",
    "PyQt5",
    "qfluentwidgets",
    "qframelesswindow",
    "lxml",
    "pygments",
    "Crypto",
    "PIL",
    "numpy",
    "keyring",
    "icalendar",
    "peewee",
    "markdown",
    "fake_useragent",
    "pytz",
    "Cython",
)

# PyInstaller 将 framework 可执行文件放在 binaries，将 Info.plist 和软链接放在 datas。
# 两者必须一起过滤，否则 codesign --verify --deep 会遇到缺少可执行文件的 framework。
_MACOS_DROP_QT_FRAMEWORKS = ("QtQuick", "QtQml", "QtQmlModels", "QtWebSockets")
_MACOS_DROP_QT_PATHS = tuple(f"PyQt5/Qt5/lib/{name}.framework/" for name in _MACOS_DROP_QT_FRAMEWORKS)

_COMMON_DROP_BINARY_SUBSTRINGS: tuple[str, ...] = (
    # qwebgl 平台插件会连带拉入 QtQuick/QtQml/QtWebSockets
    "PyQt5/Qt5/plugins/platforms/libqwebgl.",
    "PyQt5/Qt5/plugins/platforms/qwebgl.",
    "PyQt5/Qt5/lib/libQt5Quick.",
    "PyQt5/Qt5/lib/libQt5Qml.",
    "PyQt5/Qt5/lib/libQt5QmlModels.",
    "PyQt5/Qt5/lib/libQt5WebSockets.",
    "PyQt5/Qt5/bin/Qt5Quick.dll",
    "PyQt5/Qt5/bin/Qt5Qml.dll",
    "PyQt5/Qt5/bin/Qt5QmlModels.dll",
    "PyQt5/Qt5/bin/Qt5WebSockets.dll",
    # 未使用的 Qt 图像格式插件（保留 qjpeg、qgif、qico、qsvg、qwebp，macOS 另保留 qicns）
    "PyQt5/Qt5/plugins/imageformats/libqtga.",
    "PyQt5/Qt5/plugins/imageformats/qtga.",
    "PyQt5/Qt5/plugins/imageformats/libqtiff.",
    "PyQt5/Qt5/plugins/imageformats/qtiff.",
    "PyQt5/Qt5/plugins/imageformats/libqwbmp.",
    "PyQt5/Qt5/plugins/imageformats/qwbmp.",
    # 未使用的扩展模块与已移除依赖的原生库
    "lxml/objectify",
    "lxml/sax",
    "lxml/builder",
    "lxml/html/diff",
    "lxml/html/_difflib",
    "playhouse/_sqlite_ext",
)

_COMMON_DROP_BINARY_PREFIXES: tuple[str, ...] = (
    "numpy/",
    "numpy.libs/",
    "PIL/",
    "pillow.libs/",
    "Cython/",
)

_PLATFORM_DROP_BINARIES: dict[str, tuple[str, ...]] = {
    # Linux 保留 libqxcb.so、libqwayland*.so、libqoffscreen.so（供无头冒烟测试）
    "linux": (
        "PyQt5/Qt5/plugins/platforms/libqeglfs.so",
        "PyQt5/Qt5/plugins/platforms/libqlinuxfb.so",
        "PyQt5/Qt5/plugins/platforms/libqminimal.so",
        "PyQt5/Qt5/plugins/platforms/libqminimalegl.so",
        "PyQt5/Qt5/plugins/platforms/libqvnc.so",
        "PyQt5/Qt5/lib/libQt5EglFSDeviceIntegration.so",
    ),
    # Windows 保留 qwindows.dll、opengl32sw.dll、d3dcompiler_47.dll 及 Qt5Network 的 OpenSSL 1.1 DLL
    "win32": (
        "PyQt5/Qt5/plugins/platforms/qminimal.dll",
        "PyQt5/Qt5/plugins/platforms/qoffscreen.dll",
    ),
    # macOS 保留 libqcocoa.dylib、QtPrintSupport.framework、QtDBus.framework
    "darwin": (
        "PyQt5/Qt5/plugins/platforms/libqminimal.dylib",
        "PyQt5/Qt5/plugins/platforms/libqoffscreen.dylib",
    ),
}

_PLATFORM_DROP_BINARY_PREFIXES: dict[str, tuple[str, ...]] = {
    "linux": (),
    "win32": ("Pythonwin/", "cryptography/"),
    "darwin": ("cryptography/",),
}

_COMMON_DROP_DATA_SUBSTRINGS: tuple[str, ...] = (
    "assets/icons/dmg_background@2x.png",
    "assets/icons/updater_icon.ico",
    "lxml/isoschematron",
)

_COMMON_DROP_DIST_INFO_PREFIXES: tuple[str, ...] = (
    "numpy-",
    "pillow-",
)


def _normalize_dest(dest: str) -> str:
    return dest.replace("\\", "/")


def _has_segment_prefix(path: str, prefix: str) -> bool:
    return path.startswith(prefix) or f"/{prefix}" in path


def app_hidden_imports(platform_name: str) -> list[str]:
    """返回平台特定的 hidden-import 列表。"""
    if platform_name == "win32":
        return ["plyer.platforms.win.notification"]
    if platform_name == "darwin":
        return ["plyer.platforms.macosx.notification", "objc", "Foundation", "AppKit"]
    if platform_name == "linux":
        return ["plyer.platforms.linux.notification"]
    return []


def app_excludes(platform_name: str) -> list[str]:
    """返回主程序 PyInstaller 排除模块列表。"""
    excludes = list(_COMMON_APP_EXCLUDES)
    if platform_name != "darwin":
        excludes.append("PyQt5.QtPrintSupport")
    if platform_name == "win32":
        # Windows/macOS 下 cryptography 仅为 dev 依赖，但会被 requests/pyjwt 可选导入带入
        excludes.extend(["cryptography", "win32ui", "Pythonwin"])
    elif platform_name == "darwin":
        excludes.append("cryptography")
    # Linux 必须保留 cryptography（keyring -> secretstorage 依赖）
    return excludes


def should_keep_binary(dest: str, platform_name: str) -> bool:
    """判断主程序 COLLECT 中的二进制条目是否应保留。"""
    path = _normalize_dest(dest)
    if platform_name == "darwin" and path.startswith(_MACOS_DROP_QT_PATHS):
        return False
    name = Path(path).name
    for token in _COMMON_DROP_BINARY_SUBSTRINGS:
        if token in path:
            return False
    # 同时过滤 PyInstaller 在 Linux _internal/ 根目录生成的同名软链
    if name.startswith(("libQt5Quick.", "libQt5Qml.", "libQt5QmlModels.", "libQt5WebSockets.")):
        return False
    if platform_name == "linux" and name.startswith("libQt5EglFSDeviceIntegration."):
        return False
    for prefix in _COMMON_DROP_BINARY_PREFIXES:
        if _has_segment_prefix(path, prefix):
            return False
    if platform_name != "darwin" and (
        "PyQt5/Qt5/plugins/imageformats/libqicns." in path
        or "PyQt5/Qt5/plugins/imageformats/qicns." in path
    ):
        return False
    for token in _PLATFORM_DROP_BINARIES.get(platform_name, ()):
        if token in path:
            return False
    for prefix in _PLATFORM_DROP_BINARY_PREFIXES.get(platform_name, ()):
        if _has_segment_prefix(path, prefix):
            return False
    return True


def should_keep_data(dest: str, platform_name: str) -> bool:
    """判断主程序 COLLECT 中的数据条目是否应保留。"""
    path = _normalize_dest(dest)
    # 同时移除指向这些 framework 的顶层同名软链接。
    if platform_name == "darwin" and (path in _MACOS_DROP_QT_FRAMEWORKS or path.startswith(_MACOS_DROP_QT_PATHS)):
        return False
    name = Path(path).name
    for token in _COMMON_DROP_DATA_SUBSTRINGS:
        if token in path:
            return False
    if "PyQt5/Qt5/translations/" in path:
        return "zh_CN" in name
    if name.startswith(("libQt5Quick.", "libQt5Qml.", "libQt5QmlModels.", "libQt5WebSockets.")):
        return False
    if platform_name == "linux" and name.startswith("libQt5EglFSDeviceIntegration."):
        return False
    for prefix in _COMMON_DROP_DIST_INFO_PREFIXES:
        if _has_segment_prefix(path, prefix):
            return False
    if platform_name in ("win32", "darwin") and _has_segment_prefix(path, "cryptography-"):
        return False
    return True


def should_strip(platform_name: str) -> bool:
    """仅在 Linux 且系统存在 strip 工具时剥离 ELF 调试符号。"""
    return platform_name == "linux" and shutil.which("strip") is not None


def updater_excludes() -> list[str]:
    """返回 Windows 更新程序 PyInstaller 排除模块列表。"""
    return list(_UPDATER_EXCLUDES)


def build_updater_args(root: Path = ROOT) -> list[str]:
    """构造 Windows 单文件更新程序的 PyInstaller 参数。"""
    args = [
        str(root / "updater.py"),
        "-F",
        f"--distpath={root / 'dist' / 'XJTUToolbox'}",
        "--name=XJTUToolbox Updater",
        f"--icon={root / 'assets' / 'icons' / 'updater_icon.ico'}",
        "--noconfirm",
        "--clean",
    ]
    for module in updater_excludes():
        args.append(f"--exclude-module={module}")
    return args


def render_app_spec(platform_name: str, *, strip: bool, root: Path = ROOT) -> str:
    """生成主程序 PyInstaller spec 文本，用于精确过滤二进制、数据与依赖。"""
    build_file = root / "build.py"
    icon_path = str(root / "assets" / "icons" / "main_icon.ico")
    exe_icon = [icon_path] if platform_name in ("win32", "darwin") else None
    datas = [(str(root / src), dst) for src, dst in APP_DATAS]

    spec_lines = [
        "# -*- mode: python ; coding: utf-8 -*-",
        "import importlib.util",
        "from PyInstaller.utils.hooks import collect_data_files",
        "",
        f"_spec = importlib.util.spec_from_file_location('_xjtu_build', {str(build_file)!r})",
        "_xjtu_build = importlib.util.module_from_spec(_spec)",
        "_spec.loader.exec_module(_xjtu_build)",
        "",
        f"_PLATFORM = {platform_name!r}",
        f"datas = {datas!r} + collect_data_files('fake_useragent')",
        "",
        "a = Analysis(",
        f"    [{str(root / 'app.py')!r}],",
        f"    pathex=[{str(root)!r}],",
        "    binaries=[],",
        "    datas=datas,",
        "    hiddenimports=_xjtu_build.app_hidden_imports(_PLATFORM),",
        "    hookspath=[],",
        "    hooksconfig={},",
        "    runtime_hooks=[],",
        "    excludes=_xjtu_build.app_excludes(_PLATFORM),",
        "    noarchive=False,",
        "    optimize=0,",
        ")",
        "",
        "a.binaries = [entry for entry in a.binaries if _xjtu_build.should_keep_binary(entry[0], _PLATFORM)]",
        "a.datas = [entry for entry in a.datas if _xjtu_build.should_keep_data(entry[0], _PLATFORM)]",
        "",
        "pyz = PYZ(a.pure)",
        "",
        "exe = EXE(",
        "    pyz,",
        "    a.scripts,",
        "    [],",
        "    exclude_binaries=True,",
        "    name='XJTUToolbox',",
        "    debug=False,",
        "    bootloader_ignore_signals=False,",
        f"    strip={strip!r},",
        "    upx=False,",
        "    console=False,",
        f"    icon={exe_icon!r},",
        ")",
        "",
        "coll = COLLECT(",
        "    exe,",
        "    a.binaries,",
        "    a.datas,",
        f"    strip={strip!r},",
        "    upx=False,",
        "    name='XJTUToolbox',",
        ")",
    ]

    if platform_name == "darwin":
        spec_lines.extend([
            "",
            "app = BUNDLE(",
            "    coll,",
            "    name='XJTUToolbox.app',",
            f"    icon={icon_path!r},",
            "    bundle_identifier=None,",
            ")",
        ])

    return "\n".join(spec_lines) + "\n"


def main() -> None:
    """按平台打包应用，并为 macOS 配置 Sparkle 与最终签名。"""
    system = sys.platform
    print(f"正在为 {system} 平台打包 XJTUToolBox...")

    if system == "darwin":
        # 提前失败，避免产出没有公钥、无法更新的发行包。
        from scripts.sparkle_common import validate_public_key
        validate_public_key(os.environ["SPARKLE_PUBLIC_KEY"])
        if not os.environ.get("MACOS_BUILD_NUMBER", "").isdecimal():
            raise ValueError("Set MACOS_BUILD_NUMBER to a positive, increasing integer")

    # 1. 打包主程序 app.py
    print(">>> 开始打包主程序...")
    with tempfile.TemporaryDirectory(prefix="xjtutoolbox-spec-") as tmp_dir:
        spec_path = Path(tmp_dir) / "XJTUToolbox.spec"
        spec_path.write_text(
            render_app_spec(system, strip=should_strip(system), root=ROOT),
            encoding="utf-8",
        )
        run([
            str(spec_path),
            "--noconfirm",
            "--clean",
            f"--distpath={ROOT / 'dist'}",
            f"--workpath={ROOT / 'build'}",
        ])

    if system == "darwin":
        from scripts.sparkle_build import configure_bundle
        configure_bundle()

    # 2. (仅 Windows) 打包更新程序 updater.py
    if system == "win32":
        print(">>> 开始打包更新程序 (Windows)...")
        run(build_updater_args(ROOT))

    print("\n所有打包任务已完成！")


if __name__ == "__main__":
    main()

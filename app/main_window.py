from __future__ import annotations

import platform
import threading
from collections.abc import Callable
from traceback import format_exception
from types import TracebackType
from typing import Type, Any, Dict
import sys

from PyQt5.QtCore import pyqtSignal, pyqtSlot, Qt, QSize, QTimer, QObject, QEvent
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication
from qfluentwidgets import MSFluentWindow, MessageBox, InfoBadgePosition, \
    InfoBadge, SplashScreen, ConfigItem
from PyQt5.QtWidgets import QShortcut
from PyQt5.QtGui import QKeySequence
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import NavigationItemPosition, isDarkTheme

from .HomeInterface import HomeInterface
from .AccountInterface import AccountInterface
from .ScheduleInterface import ScheduleInterface
from .ScoreInterface import ScoreInterface
from .SettingInterface import SettingInterface
from .AttendanceInterface import AttendanceInterface
from .ToolBoxInterface import ToolBoxInterface
from .components.feature_navigation import Feature, FeatureNavigation
from .AIInterface import AIInterface
from .TrayInterface import TrayInterface
from .sessions.attendance_session import AttendanceSession
from .sessions.jwxt_session import JWXTSession
from .sessions.js_session import JsSession
from .sessions.gmis_session import GMISSession
from .sessions.gste_session import GSTESession
from .sessions.qms_session import QMSSession
from .sessions.jwapp_session import JwappSession
from .sessions.lms_session import LMSSession
from .sessions.venue_session import VenueSession
from .sessions.library_session import LibrarySession
from .LibraryInterface import LibraryInterface
from .SchoolCourseInterface import SchoolCourseInterface
from .sessions.campus_card_session import CampusCardSession
from .CampusCardInterface import CampusCardInterface
from .sessions.hello_session import HelloSession
from .sessions.fitness_session import FitnessSession
from .ProfileInterface import ProfileInterface
from .FitnessInterface import FitnessInterface
from .sessions.ss_session import SsSession
from .SsActivityInterface import SsActivityInterface
from .SchoolCalendarInterface import SchoolCalendarInterface
from .sub_interfaces import LoginInterface
from .sub_interfaces.QRCodeLoginDialog import QRCodeLoginDialog
from .sub_interfaces.VerifyCodeDialog import VerifyCodeDialog
from .sub_interfaces import AutoJudgeInterface
from .sub_interfaces.EmptyRoomInterface import EmptyRoomInterface
from app.LMSInterface import LMSInterface
from app.VenueInterface import VenueInterface
from .sub_interfaces.NoticeInterface import NoticeInterface
from .sub_interfaces.NoticeSettingInterface import NoticeSettingInterface
from .sub_interfaces.WebVPNConvertInterface import WebVPNConvertInterface
from .threads.SessionKeepAliveThread import SessionKeepAliveThread
from .threads.UpdateThread import UpdateThread, UpdateStatus
from .utils import cfg, accounts, MyFluentIcon, SessionManager, logger, migrate_all, QtMFAProvider, MFAAction, \
    MFAActionType, MFARequest, QtQRCodeLoginProvider, QRCodeLoginAction, QRCodeLoginActionType, QRCodeLoginRequest
from .utils.config import TraySetting


def registerSession():
    """
    注册各个子网站需要使用的 Session 类
    """
    # 教务系统：jwxt.xjtu.edu.cn 所用的 session
    SessionManager.global_register(JWXTSession, "jwxt")
    SessionManager.global_register(AttendanceSession, "attendance")
    SessionManager.global_register(JsSession, "js")
    SessionManager.global_register(JwappSession, "jwapp")
    SessionManager.global_register(GMISSession, "gmis")
    SessionManager.global_register(GSTESession, "gste")
    SessionManager.global_register(QMSSession, "qms")
    SessionManager.global_register(LMSSession, "lms")
    SessionManager.global_register(VenueSession, "venue")
    SessionManager.global_register(CampusCardSession, "campus_card")
    SessionManager.global_register(LibrarySession, "library")
    SessionManager.global_register(HelloSession, "hello")
    SessionManager.global_register(FitnessSession, "fitness")
    SessionManager.global_register(SsSession, "ss")

def _log_uncaught_thread_exception(args) -> None:
    """记录原生 threading.Thread 中未被捕获的异常（同样运行在出错线程，不触碰 Qt）。"""
    if args.exc_type is SystemExit:
        # 与 CPython 默认行为保持一致：线程内的 SystemExit 静默忽略
        return
    logger.error(
        "子线程 %s 发生未经处理的异常",
        getattr(args.thread, "name", "unknown"),
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


class MacReopenFilter(QObject):
    """
    在 MacOS 上，如果启用“最小化到托盘”功能，用户点击 Dock 图标时希望能够重新打开主界面。
    但默认情况下 PyQt5 不会处理点击 Dock 图标的事件，因此需要一个事件过滤器来实现这个功能
    """
    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window

    def eventFilter(self, obj, event):
        if event.type() == QEvent.ApplicationActivate:
            if not self.main_window.isVisible():
                self.main_window.show()
                self.main_window.raise_()
                self.main_window.activateWindow()
        return False


if sys.platform == "darwin":
    import math
    import Cocoa
    import objc

    class _MainWindowBase(MSFluentWindow):
        """Extend content underneath system-managed macOS window controls."""

        def _hideSystemTitleBar(self, showButton=False):
            window = objc.objc_object(c_void_p=int(self.winId())).window()
            window.setStyleMask_(window.styleMask() | Cocoa.NSFullSizeContentViewWindowMask)
            window.setTitlebarAppearsTransparent_(True)
            window.setTitleVisibility_(Cocoa.NSWindowTitleHidden)
            window.setMovable_(True)
            window.setMovableByWindowBackground_(False)
            self.setSystemTitleBarButtonVisible(showButton)

        def _updateSystemButtonRect(self):
            # AppKit owns the traffic-light positions; reserve its titlebar area.
            if not hasattr(self, "hBoxLayout"):
                return
            window = objc.objc_object(c_void_p=int(self.winId())).window()
            content = window.contentView().frame()
            safe = window.contentLayoutRect()
            top = max(0, math.ceil(Cocoa.NSMaxY(content) - Cocoa.NSMaxY(safe)))
            margins = self.hBoxLayout.contentsMargins()
            if margins.top() != top:
                margins.setTop(top)
                self.hBoxLayout.setContentsMargins(margins)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.titleBar.hide()
            self._updateSystemButtonRect()
else:
    _MainWindowBase = MSFluentWindow


class MainWindow(_MainWindowBase):
    # QThread 等子线程里触发的未处理异常，经此信号排队回主线程后再弹窗
    unhandledException = pyqtSignal(str)
    def __init__(self, parent=None):
        super().__init__(parent)

        registerSession()
        if cfg.keepSessionOnExit.value:
            accounts.restore_all_session_state()
        else:
            accounts.clear_all_persisted_session_state()
        self.mfaProvider = QtMFAProvider(self)
        # 线程要求 mfa 验证时，显示 MFA 对话框，并将用户的操作转交给 QtMFAProvider
        self.mfaProvider.requestMFA.connect(self.show_mfa_dialog)
        # 通过 QtMFAProvider 的 sendResult 信号收到验证码发送结果，在对话框中显示给用户  
        self.mfaProvider.sendResult.connect(self.on_mfa_send_result)
        self.qrcodeLoginProvider = QtQRCodeLoginProvider(self)
        self.qrcodeLoginProvider.requestQRCode.connect(self.show_qrcode_login_dialog)
        self.qrcodeLoginProvider.imageReady.connect(self.on_qrcode_image_ready)
        self.qrcodeLoginProvider.statusChanged.connect(self.on_qrcode_status_changed)
        self.qrcodeLoginProvider.finished.connect(self.on_qrcode_login_finished)
        # MFA 验证是要一个个来的，不能并行，因此这里都是单例
        self._current_mfa_dialog: VerifyCodeDialog | None = None
        self._current_mfa_request: MFARequest | None = None
        self._current_qrcode_dialog: QRCodeLoginDialog | None = None
        self._current_qrcode_request: QRCodeLoginRequest | None = None
        # 为当前已知账户安装全局 MFA provider, 这样每个 session 都能找到它来处理 MFA 请求了
        self._install_mfa_provider_for_accounts()
        accounts.accountAdded.connect(self._install_mfa_provider_for_accounts)
        QTimer.singleShot(1500, self._start_access_probe_for_current_account)

        self.light_icon = QIcon("assets/icons/toolbox_light.png")
        self.dark_icon = QIcon("assets/icons/toolbox_dark.png")

        self.on_theme_changed()
        self.initWindow()

        self.splashScreen = SplashScreen(QIcon("assets/icons/main_icon.ico"), self)
        self.splashScreen.setIconSize(QSize(102, 102))
        self.show()
        for _ in range(5):
            # 多 process 几次，保证显示出初始页面
            QApplication.processEvents()

        self.initInterface()
        QApplication.processEvents()
        self.initNavigation()

        cfg.themeChanged.connect(self.on_theme_changed)

        self.unhandledException.connect(self._showUnhandledExceptionDialog)
        sys.excepthook = self.catchExceptions
        threading.excepthook = _log_uncaught_thread_exception
        self.setting_badge = None

        if migrate_all():
            box = MessageBox("需要重启",
                             "数据目录迁移完成，目前程序无法获取任何账户数据，需要重启程序才能生效",
                             parent=self)
            box.yesButton.setText(self.tr("重启"))
            box.cancelButton.setText(self.tr("关闭"))
            box.yesSignal.connect(lambda: sys.exit(0))
            box.exec()

        self.setting_interface.updateClicked.connect(self.on_setting_button_clicked)
        if cfg.checkUpdateAtStartTime.value and not (sys.platform == "darwin" and getattr(sys, "frozen", False)):
            self.update_thread = UpdateThread()
            self.update_thread.updateSignal.connect(self.on_update_check)
            self.update_thread.updateSignal.connect(self.setting_interface.onUpdateCheck)
            self.update_thread.start()

        self.timers: Dict[ConfigItem, Callable[[], Any]] = {}

        # 添加需要定期触发查询（检查）的任务
        # 通知自动查询
        self.addScheduledTask(cfg.noticeAutoSearch, self.notice_interface.onTimerSearch)
        self.addScheduledTask(cfg.scoreAutoSearch, self.score_interface.onTimerSearch)
        self.session_keep_alive_thread: SessionKeepAliveThread | None = None
        self.session_keep_alive_timer = QTimer(self)
        self.session_keep_alive_timer.timeout.connect(self._start_session_keep_alive)
        cfg.sessionKeepAliveEnabled.valueChanged.connect(lambda _: self._restart_session_keep_alive_timer())
        cfg.sessionKeepAliveInterval.valueChanged.connect(lambda _: self._restart_session_keep_alive_timer())
        self._restart_session_keep_alive_timer()

        accounts.currentAccountChanged.connect(self.on_avatar_update)
        accounts.currentAccountChanged.connect(self._start_access_probe_for_current_account)
        self.account_interface.avatarChanged.connect(self.on_avatar_update)
        self.on_avatar_update()

        # 接管 ctrl+w/command+w 事件为关闭窗口（或最小化到托盘）
        shortcut = QShortcut(QKeySequence("Ctrl+W"), self)
        shortcut.activated.connect(self.close)

        self.splashScreen.finish()

    def initWindow(self):
        self.setWindowTitle("仙交百宝箱")
        self.setMinimumSize(900, 671)

    def initInterface(self):
        self.home_interface = HomeInterface(self, self)
        self.login_interface = LoginInterface(self, mfa_provider=self.mfaProvider)
        self.attendance_interface = AttendanceInterface(self, self)
        self.account_interface = AccountInterface(accounts, self, self)
        self.setting_interface = SettingInterface(self, self)
        self.tool_box_interface = ToolBoxInterface(self, self)
        self.ai_interface = AIInterface(self)
        self.schedule_interface = ScheduleInterface(self)
        self.score_interface = ScoreInterface(self)
        self.judge_interface = AutoJudgeInterface(self)
        self.webvpn_convert_interface = WebVPNConvertInterface(self)
        self.notice_interface = NoticeInterface(self, self)
        self.setting_interface.noticeCard.test_button_clicked.connect(lambda: self.notice_interface.startBackgroundSearch(force_push=True))
        self.setting_interface.scoreCard.test_button_clicked.connect(lambda: self.score_interface.startBackgroundSearch(force_push=True))
        QApplication.processEvents()
        self.notice_setting_interface = NoticeSettingInterface(self.notice_interface.noticeManager, self.notice_interface, self)
        self.notice_setting_interface.quit.connect(self.notice_interface.onSettingQuit)
        QApplication.processEvents()
        self.empty_room_interface = EmptyRoomInterface(self)
        QApplication.processEvents()
        self.lms_interface = LMSInterface(self)
        QApplication.processEvents()
        self.venue_interface = VenueInterface(self)
        QApplication.processEvents()
        self.library_interface = LibraryInterface(self)
        self.school_course_interface = SchoolCourseInterface(self)
        self.campus_card_interface = CampusCardInterface(self)
        self.profile_interface = ProfileInterface(self)
        self.fitness_interface = FitnessInterface(self)
        self.ss_activity_interface = SsActivityInterface(self)
        self.school_calendar_interface = SchoolCalendarInterface(self)
        QApplication.processEvents()

        self.tray_interface = TrayInterface(QIcon("assets/icons/main_icon.ico"))
        self.tray_interface.main_interface.connect(lambda: self.show())
        # 为了同时执行两个函数的一些诡异小技巧
        self.tray_interface.schedule_interface.connect(lambda: self.switchTo(self.schedule_interface) or self.show())
        self.tray_interface.attendance_interface.connect(lambda: self.switchTo(self.attendance_interface) or self.show())
        self.tray_interface.score_interface.connect(lambda: self.switchTo(self.score_interface) or self.show())
        self.tray_interface.judge_interface.connect(lambda: self.switchTo(self.judge_interface) or self.show())
        self.tray_interface.notice_interface.connect(lambda: self.switchTo(self.notice_interface) or self.show())
        if cfg.traySetting.value == TraySetting.MINIMIZE:
            self.tray_interface.show()

    def _install_mfa_provider_for_accounts(self) -> None:
        """
        为当前已知账户安装全局 MFA provider。
        """
        for account in accounts:
            account.session_manager.set_mfa_provider(self.mfaProvider)
            account.session_manager.set_qrcode_login_provider(self.qrcodeLoginProvider)

    def _start_access_probe_for_current_account(self) -> None:
        """
        在自动访问模式下为当前账户后台预热校内系统访问方式。
        访问一个校外无法访问的网址，从而猜测是否需要使用 WebVPN 连接。
        """
        if accounts.current is None:
            return
        accounts.current.session_manager.start_background_access_probe()

    @pyqtSlot(object)
    def show_mfa_dialog(self, request: object) -> None:
        """
        显示 MFA 对话框，并将用户动作转交给 QtMFAProvider。
        """
        if not isinstance(request, MFARequest):
            return

        dialog = VerifyCodeDialog(request, self)
        self._current_mfa_dialog = dialog
        self._current_mfa_request = request
        # 用户点击发送验证码后，要求 mfaProvider 完成发送验证码的操作，并将结果通过 sendResult 信号反馈给对话框
        dialog.sendSignal.connect(
            lambda: self.mfaProvider.submit_action(MFAAction(MFAActionType.SEND_CODE))
        )
        # 用户在对话框中输入验证码并点击验证后，要求 mfaProvider 完成验证操作，并将用户输入的验证码和是否信任设备的选项一起提交
        dialog.codeSignal.connect(
            lambda code, trust: self.mfaProvider.submit_action(
                MFAAction(MFAActionType.VERIFY_CODE, code=code, trust_agent=trust)
            )
        )
        # 用户点击取消后，要求 mfaProvider 取消当前的 MFA 验证流程
        dialog.cancelSignal.connect(
            lambda: self.mfaProvider.submit_action(MFAAction(MFAActionType.CANCEL))
        )
        dialog.exec()
        if self._current_mfa_dialog is dialog:
            self._current_mfa_dialog = None
            self._current_mfa_request = None

    @pyqtSlot(object, bool, str)
    def on_mfa_send_result(self, request: object, success: bool, message: str) -> None:
        """
        将验证码发送结果反馈给当前 MFA 对话框。
        """
        if request != self._current_mfa_request or self._current_mfa_dialog is None:
            return
        self._current_mfa_dialog.reportSendResult(success, message)

    @pyqtSlot(object)
    def show_qrcode_login_dialog(self, request: object) -> None:
        """
        显示二维码登录对话框，并将用户动作转交给 QtQRCodeLoginProvider。
        """
        if not isinstance(request, QRCodeLoginRequest):
            return

        dialog = QRCodeLoginDialog(request, self)
        self._current_qrcode_dialog = dialog
        self._current_qrcode_request = request
        dialog.refreshSignal.connect(
            lambda: self.qrcodeLoginProvider.submit_action(QRCodeLoginAction(QRCodeLoginActionType.REFRESH))
        )
        dialog.cancelSignal.connect(
            lambda: self.qrcodeLoginProvider.submit_action(QRCodeLoginAction(QRCodeLoginActionType.CANCEL))
        )
        dialog.exec()
        if self._current_qrcode_dialog is dialog:
            self._current_qrcode_dialog = None
            self._current_qrcode_request = None

    @pyqtSlot(object, object)
    def on_qrcode_image_ready(self, request: object, image: object) -> None:
        """
        将二维码图片反馈给当前二维码登录对话框。
        """
        if request != self._current_qrcode_request or self._current_qrcode_dialog is None:
            return
        self._current_qrcode_dialog.reportImage(image)

    @pyqtSlot(object, str)
    def on_qrcode_status_changed(self, request: object, status: str) -> None:
        """
        将二维码状态反馈给当前二维码登录对话框。
        """
        if request != self._current_qrcode_request or self._current_qrcode_dialog is None:
            return
        self._current_qrcode_dialog.reportStatus(status)

    @pyqtSlot(object)
    def on_qrcode_login_finished(self, request: object) -> None:
        """
        在扫码登录完成后关闭当前二维码登录对话框。
        """
        if request != self._current_qrcode_request or self._current_qrcode_dialog is None:
            return
        self._current_qrcode_dialog.finish()

    def initNavigation(self) -> None:
        """注册固定入口和业务页面，并加载用户自定义的侧栏布局。"""
        self.addSubInterface(self.home_interface, FIF.HOME, self.tr("主页"))
        study = self.tr("学习教务")
        campus = self.tr("校园生活")
        tools = self.tr("辅助工具")
        features = (
            Feature("schedule", self.tr("课表"), self.tr("查看个人课表与课程安排"), study,
                    FIF.CALENDAR, self.schedule_interface),
            Feature("attendance", self.tr("考勤"), self.tr("查看考勤记录与签到情况"), study,
                    MyFluentIcon.ATTENDANCE, self.attendance_interface),
            Feature("score", self.tr("成绩"), self.tr("查询课程成绩与成绩单"), study,
                    FIF.EDUCATION, self.score_interface),
            Feature("lms", self.tr("思源学堂"), self.tr("查看课程、作业与教学资料"), study,
                    FIF.DOCUMENT, self.lms_interface),
            Feature("school_course", self.tr("全校课程"), self.tr("检索全校开课信息"), study,
                    FIF.VIEW, self.school_course_interface),
            Feature("judge", self.tr("一键评教"), self.tr("完成每学期的评教问卷"), study,
                    FIF.BOOK_SHELF, self.judge_interface),
            Feature("profile", self.tr("学籍档案"), self.tr("证件照、书院与辅导员"), study,
                    FIF.INFO, self.profile_interface),
            Feature("school_calendar", self.tr("校历"), self.tr("学期起止与节假日"), study,
                    FIF.DATE_TIME, self.school_calendar_interface),
            Feature("campus_card", self.tr("校园卡"), self.tr("查询校园卡信息与流水"), campus,
                    FIF.FOLDER, self.campus_card_interface),
            Feature("venue", self.tr("体育场馆"), self.tr("查询与预约体育场馆"), campus,
                    FIF.BASKETBALL, self.venue_interface),
            Feature("library", self.tr("图书馆"), self.tr("查询图书馆信息与预约"), campus,
                    FIF.BOOK_SHELF, self.library_interface),
            Feature("empty_room", self.tr("空闲教室"), self.tr("查询当前空闲的教室"), campus,
                    FIF.LAYOUT, self.empty_room_interface),
            Feature("fitness", self.tr("体测查询"), self.tr("查询体测项目分与总评"), campus,
                    FIF.SPEED_HIGH, self.fitness_interface),
            Feature("ss_activity", self.tr("活动报名"), self.tr("智慧社区活动报名与集体活动证明"), campus,
                    FIF.PEOPLE, self.ss_activity_interface),
            Feature("notice", self.tr("通知查询"), self.tr("在一处查询学校网站的新通知"), campus,
                    FIF.DICTIONARY, self.notice_interface),
            Feature("ai", self.tr("问舟"), self.tr("支持多协议的通用 AI 助手"), tools,
                    FIF.ROBOT, self.ai_interface),
            Feature("webvpn", self.tr("WebVPN 网址转换"), self.tr("转换为可直接访问的网址"), tools,
                    FIF.GLOBE, self.webvpn_convert_interface, sidebarTitle=self.tr("网址转换")),
        )
        self.featureNavigation = FeatureNavigation(self, self.tool_box_interface, features)
        self.addSubInterface(self.tool_box_interface, FIF.APPLICATION, self.tr("工具箱"),
                             position=NavigationItemPosition.BOTTOM)
        self.account_item = self.addSubInterface(self.account_interface, FIF.EDUCATION, self.tr("账户"),
                                                 position=NavigationItemPosition.BOTTOM)
        self.settingButton = self.addSubInterface(self.setting_interface, FIF.SETTING, self.tr("设置"),
                                                  position=NavigationItemPosition.BOTTOM)
        # 登录和通知设置保留内部路由，不占用导航布局。
        for interface in (self.login_interface, self.notice_setting_interface):
            interface.setProperty("isStackedTransparent", False)
            self.stackedWidget.addWidget(interface)

    def catchExceptions(self, ty: Type[BaseException], value: BaseException, _traceback: TracebackType):
        """
        全局捕获异常，并弹窗显示
        :param ty: 异常的类型
        :param value: 异常的对象
        :param _traceback: 异常的traceback
        """
        logger.error("未经处理的异常", exc_info=(ty, value, _traceback))
        tracebackString = "".join(format_exception(ty, value, _traceback))
        if threading.current_thread() is threading.main_thread():
            self._showUnhandledExceptionDialog(tracebackString)
        else:
            # PyQt5 会在异常发生的线程调用 sys.excepthook，子线程创建 QWidget 不安全
            self.unhandledException.emit(tracebackString)
        return sys.__excepthook__(ty, value, _traceback)

    @pyqtSlot(str)
    def _showUnhandledExceptionDialog(self, tracebackString: str):
        box = MessageBox(
            self.tr("程序发生未经处理的异常"),
            content=tracebackString,
            parent=self,
        )
        box.contentLabel.setTextInteractionFlags(box.contentLabel.textInteractionFlags() | Qt.TextSelectableByMouse)
        box.yesButton.setText(self.tr("复制到剪切板"))
        box.cancelButton.setText(self.tr("关闭"))
        box.yesSignal.connect(lambda: QApplication.clipboard().setText(tracebackString))
        box.setClosableOnMaskClicked(True)
        box.exec()

    def closeEvent(self, a0):
        """
        重写关闭事件
        """
        if getattr(self, "sparkle_relaunching", False):
            self.tray_interface.hide()
            a0.accept()
            return
        if cfg.traySetting.value == TraySetting.MINIMIZE:
            self.tray_interface.show()
            QApplication.setQuitOnLastWindowClosed(False)
            a0.ignore()
            self.hide()
        elif cfg.traySetting.value == TraySetting.QUIT:
            self.tray_interface.hide()
            QApplication.setQuitOnLastWindowClosed(True)
            a0.accept()
        else:
            box = MessageBox(self.tr("关闭窗口"), self.tr("您想要退出程序，还是最小化到托盘？\n稍后可以在设置-关于中修改您的选择"), parent=self)
            box.yesButton.setText(self.tr("最小化到托盘"))
            box.cancelButton.setText(self.tr("退出"))
            if box.exec():
                cfg.traySetting.value = TraySetting.MINIMIZE
                self.tray_interface.show()
                QApplication.setQuitOnLastWindowClosed(False)
                a0.ignore()
                self.hide()
            else:
                cfg.traySetting.value = TraySetting.QUIT
                self.tray_interface.hide()
                QApplication.setQuitOnLastWindowClosed(True)
                a0.accept()

    def addScheduledTask(self, config: ConfigItem, callback: Callable[[], Any]):
        """
        添加一个定时任务，当对应的配置项被启用时，每分钟检查一次时间，到了设定时间就执行回调函数

        :raises ValueError: 如果传入的配置项已经被添加过，则抛出该异常
        """
        if config in self.timers:
            raise ValueError("该配置项已经被添加过定时任务")

        timer = QTimer(self)
        timer.timeout.connect(lambda: callback() if config.value else None)
        self.timers[config] = callback
        # 监听配置项变化，启用或禁用定时器
        config.valueChanged.connect(lambda _:  timer.start(60 * 1000) if config.value else timer.stop())
        if config.value:
            timer.start(60 * 1000)

    def _session_keep_alive_interval_ms(self) -> int:
        """返回后台 Session 保活计时器的毫秒间隔。"""
        return int(cfg.sessionKeepAliveInterval.value.value) * 60 * 1000

    @pyqtSlot()
    def _restart_session_keep_alive_timer(self) -> None:
        """按照当前设置重启后台 Session 保活计时器。"""
        if not cfg.sessionKeepAliveEnabled.value:
            self.session_keep_alive_timer.stop()
            return
        self.session_keep_alive_timer.start(self._session_keep_alive_interval_ms())

    @pyqtSlot()
    def _start_session_keep_alive(self) -> None:
        """在没有保活线程运行时启动一次后台 Session 保活。"""
        if not cfg.sessionKeepAliveEnabled.value:
            return
        if self.session_keep_alive_thread is not None:
            if self.session_keep_alive_thread.isRunning():
                return
            self.session_keep_alive_thread.deleteLater()
            self.session_keep_alive_thread = None
        if accounts.current is None:
            return

        thread = SessionKeepAliveThread(accounts.current, self)
        self.session_keep_alive_thread = thread
        thread.finished.connect(lambda current_thread=thread: self._on_session_keep_alive_finished(current_thread))
        thread.start()

    @pyqtSlot(object)
    def _on_session_keep_alive_finished(self, thread: SessionKeepAliveThread) -> None:
        """在后台 Session 保活线程结束后清理线程对象。"""
        if self.session_keep_alive_thread is thread:
            self.session_keep_alive_thread = None
        thread.deleteLater()

    @pyqtSlot()
    def on_theme_changed(self):
        if platform.system() == "Darwin":
            if isDarkTheme():
                self.setWindowIcon(self.dark_icon)
            else:
                self.setWindowIcon(self.light_icon)
        else:
            self.setWindowIcon(QIcon("assets/icons/main_icon.ico"))

    @pyqtSlot(UpdateStatus)
    def on_update_check(self, status: UpdateStatus):
        if status == UpdateStatus.UPDATE_EXE_AVAILABLE or status == UpdateStatus.UPDATE_AVAILABLE:
            self.setting_badge = InfoBadge.warning(1, parent=self.settingButton.parent(),
                                                   target=self.settingButton, position=InfoBadgePosition.NAVIGATION_ITEM)

    @pyqtSlot()
    def on_setting_button_clicked(self):
        if self.setting_badge:
            self.setting_badge.close()

    @pyqtSlot()
    def on_avatar_update(self, _=None):
        """
        当当前账户发生变化时，更新托盘图标
        """
        if cfg.showAvatarOnSideBar.value:
            if accounts.current is not None and accounts.current.avatar_exists():
                self.account_item.setIcon(QIcon(accounts.current.avatar_full_path))
            else:
                self.account_item.setIcon(QIcon("assets/icons/default_avatar.png"))
        else:
            self.account_item.setIcon(FIF.EDUCATION)

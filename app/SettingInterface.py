from __future__ import annotations

from typing import TYPE_CHECKING
import sys
import shlex
import threading

import keyring.errors
from PyQt5.QtCore import pyqtSlot, QUrl, pyqtSignal, QTimer, QSignalBlocker
from qfluentwidgets import ScrollArea, ExpandLayout, SettingCardGroup, ComboBoxSettingCard, setTheme, \
    setThemeColor, PrimaryPushSettingCard, PushSettingCard, InfoBar, MessageBox, InfoBadgePosition, \
    InfoBadge, LineEdit, SwitchButton, IndicatorPosition, BodyLabel, HyperlinkLabel
from qfluentwidgets import FluentIcon as FIF
from PyQt5.QtWidgets import QWidget, QApplication, QFileDialog
from PyQt5.QtGui import QColor, QDesktopServices

from .cards.copyable_switch_card import CopyablePushSettingCard
from .cards.custom_switch_card import CustomSwitchSettingCard
from .components.CustomMessageBox import ConfirmBox
from .sub_interfaces.ResetVisitorIdDialog import ResetVisitorIdDialog
from .threads.UpdateThread import checkUpdate, UpdateStatus
from .utils.account_storage import AccountFileKeyMissing, AccountStorageError
from .utils.auto_start import add_to_startup, delete_from_startup
from .utils.config import cfg, TraySetting
from .utils import accounts, LOG_DIRECTORY
from .sessions.session_backend import AccessMode
from .utils.session_manager import SessionManager
from .utils.style_sheet import StyleSheet
from .cards.custom_color_setting_card import CustomColorSettingCard
from .cards.scheduled_notice_card import ScheduledNoticeCard
from .sub_interfaces.EncryptDialog import EncryptDialog, DecryptDialog

if TYPE_CHECKING:
    from .utils.macos_updater import MacOSUpdater


class NoticeSearchCard(ScheduledNoticeCard):
    """
    定时查询通知的设置卡片
    """
    def __init__(self, interface, parent=None):
        super().__init__(icon=FIF.HISTORY, title="定期查询通知", enable_config_item=cfg.noticeAutoSearch,
                         time_config_item=cfg.noticeSearchTime,
                         content="每天自动查询并推送新通知",
                         dialog_parent=interface,
                         parent=parent)


class ScoreSearchCard(ScheduledNoticeCard):
    """
    定时查询成绩的设置卡片
    """
    def __init__(self, interface, parent=None):
        super().__init__(icon=FIF.EDUCATION, title="定期查询成绩", enable_config_item=cfg.scoreAutoSearch,
                         time_config_item=cfg.scoreSearchTime,
                         content="自动查询当前账户成绩并推送",
                         dialog_parent=interface,
                         parent=parent)

        self._interface = interface

        # ===== 自定义命令 Hook UI =====
        self.hookEnableLabel = BodyLabel(self.tr("查询后执行自定义命令"), self)
        self.hookEnableButton = SwitchButton(self.tr("关"), self, IndicatorPosition.RIGHT)
        self.hookEnableButton.setOnText(self.tr("开"))

        self.hookProgramLabel = BodyLabel(self.tr("命令路径"), self)
        self.hookProgramEdit = LineEdit(self)
        self.hookProgramEdit.setPlaceholderText(self.tr("可执行文件路径"))
        self.hookProgramEdit.setClearButtonEnabled(True)

        self.hookArgsLabel = BodyLabel(self.tr("命令参数"), self)
        self.hookArgsEdit = LineEdit(self)
        self.hookArgsEdit.setMinimumWidth(500)
        self.hookArgsEdit.setPlaceholderText(self.tr("参数（空格分隔，可用引号），支持 ${payload} ${event} ${timestamp} ${nickname}"))
        self.hookArgsEdit.setClearButtonEnabled(True)

        self.hookTimeoutLabel = BodyLabel(self.tr("超时（秒）"), self)
        self.hookTimeoutEdit = LineEdit(self)
        self.hookTimeoutEdit.setPlaceholderText(self.tr("例如：15"))
        self.hookTimeoutEdit.setClearButtonEnabled(True)

        self.hookIncludeAllLabel = BodyLabel(self.tr("传出完整成绩"), self)
        self.hookIncludeAllButton = SwitchButton(self.tr("关"), self, IndicatorPosition.RIGHT)
        self.hookIncludeAllButton.setOnText(self.tr("开"))

        self.hookDocLabel = BodyLabel(self.tr("文档"), self)
        self.hookDocLink = HyperlinkLabel(QUrl("https://docs.xjtutoolbox.com/tutorial/scheduled-event.html"), self.tr("查看自定义命令文档"), self)

        # 添加到卡片（位于“立刻推送”行之后）
        self.add(self.hookEnableLabel, self.hookEnableButton)
        self.add(self.hookProgramLabel, self.hookProgramEdit)
        self.add(self.hookArgsLabel, self.hookArgsEdit)
        self.add(self.hookTimeoutLabel, self.hookTimeoutEdit)
        self.add(self.hookIncludeAllLabel, self.hookIncludeAllButton)

        # 在 UI 栏目下方添加文档链接
        self.add(self.hookDocLabel, self.hookDocLink)

        # 初始值
        self.hookEnableButton.setChecked(cfg.scoreHookEnable.value)
        self.hookProgramEdit.setText(cfg.scoreHookProgram.value)
        self.hookArgsEdit.setText(self._format_args(cfg.scoreHookArgs.value))
        self.hookTimeoutEdit.setText(str(cfg.scoreHookTimeoutSec.value))
        self.hookIncludeAllButton.setChecked(cfg.scoreHookIncludeFullScores.value)

        self._refreshHookControlsEnabled()

        # 配置项 -> UI
        cfg.scoreHookEnable.valueChanged.connect(lambda _: self.hookEnableButton.setChecked(cfg.scoreHookEnable.value))
        cfg.scoreHookProgram.valueChanged.connect(lambda _: self.hookProgramEdit.setText(cfg.scoreHookProgram.value))
        cfg.scoreHookArgs.valueChanged.connect(lambda _: self.hookArgsEdit.setText(self._format_args(cfg.scoreHookArgs.value)))
        cfg.scoreHookTimeoutSec.valueChanged.connect(lambda _: self.hookTimeoutEdit.setText(str(cfg.scoreHookTimeoutSec.value)))
        cfg.scoreHookIncludeFullScores.valueChanged.connect(lambda _: self.hookIncludeAllButton.setChecked(cfg.scoreHookIncludeFullScores.value))

        # UI -> 配置项
        self.hookEnableButton.checkedChanged.connect(self._onHookEnableChanged)
        self.hookProgramEdit.editingFinished.connect(self._onHookProgramEdited)
        self.hookArgsEdit.editingFinished.connect(self._onHookArgsEdited)
        self.hookTimeoutEdit.editingFinished.connect(lambda: self._onHookIntEdited(self.hookTimeoutEdit, cfg.scoreHookTimeoutSec, 1, 600))
        self.hookIncludeAllButton.checkedChanged.connect(self._onHookIncludeAllChanged)

    @staticmethod
    def _format_args(args: list) -> str:
        try:
            return shlex.join(args)
        except Exception:
            return " ".join(args) if isinstance(args, list) else ""

    def _refreshHookControlsEnabled(self):
        """
        根据整个自定义命令功能是否启用，刷新其他控件的可用状态
        """
        enabled = bool(cfg.scoreHookEnable.value)
        self.hookProgramEdit.setEnabled(enabled)
        self.hookArgsEdit.setEnabled(enabled)
        self.hookTimeoutEdit.setEnabled(enabled)
        self.hookIncludeAllButton.setEnabled(enabled)

    @pyqtSlot(bool)
    def _onHookEnableChanged(self, checked: bool):
        """
        修改自定义命令功能启用状态时触发
        """
        cfg.scoreHookEnable.value = checked
        self._refreshHookControlsEnabled()

    @pyqtSlot(bool)
    def _onHookIncludeAllChanged(self, checked: bool):
        """
        修改是否包含所有成绩时触发
        """
        cfg.scoreHookIncludeFullScores.value = checked

    @pyqtSlot()
    def _onHookProgramEdited(self):
        cfg.scoreHookProgram.value = self.hookProgramEdit.text().strip()

    @pyqtSlot()
    def _onHookArgsEdited(self):
        text = self.hookArgsEdit.text().strip()
        if not text:
            cfg.scoreHookArgs.value = []
            return
        try:
            cfg.scoreHookArgs.value = shlex.split(text)
        except ValueError as e:
            InfoBar.error(self.tr("参数格式错误"), str(e), parent=self._interface)
            # 恢复为当前配置值
            self.hookArgsEdit.setText(self._format_args(cfg.scoreHookArgs.value))

    def _onHookIntEdited(self, edit: LineEdit, item, minimum: int, maximum: int):
        text = edit.text().strip()
        if not text:
            # 为空时恢复当前值
            edit.setText(str(item.value))
            return
        try:
            value = int(text)
        except ValueError:
            InfoBar.error(self.tr("数值格式错误"), self.tr("请输入整数"), parent=self._interface)
            edit.setText(str(item.value))
            return

        if value < minimum or value > maximum:
            InfoBar.error(self.tr("数值范围错误"), self.tr(f"请输入 {minimum} - {maximum} 之间的整数"), parent=self._interface)
            edit.setText(str(item.value))
            return
        item.value = value


class SettingInterface(ScrollArea):
    """设置界面"""
    # 当自身的「检查更新」按钮被点击时，发出此信号，用于消除主界面的提醒元素
    updateClicked = pyqtSignal()
    _campusAccessProbeFinished = pyqtSignal(str)

    def __init__(self, main_window, parent=None):
        super().__init__(parent)

        self.setObjectName("SettingInterface")
        self.view = QWidget(self)
        self.view.setObjectName("scrollWidget")

        self.main_window = main_window
        self._campusAccessProbeRunning = False
        self._campusAccessProbePending = False

        self.expandLayout = ExpandLayout(self.view)

        self.setWidget(self.view)
        self.setWidgetResizable(True)

        accounts.accountEncryptStateChanged.connect(self._onUpdateEncryptStatus)

        # 添加设置组
        # 账户设置组
        self.accountGroup = SettingCardGroup(self.tr("账户"), self.view)
        self.encryptCard = PrimaryPushSettingCard(self.tr("加密"), FIF.CERTIFICATE,
                                                  self.tr("加密账户"), self.tr("加密本地存储的账户信息，以免泄漏"),
                                                  self.accountGroup)
        self.decryptCard = PushSettingCard(self.tr("不再加密"), FIF.FINGERPRINT,
                                           self.tr("不再加密账户"), self.tr("取消启动时需要输入的账户加密密码"),
                                           self.accountGroup)
        self.clearCard = PushSettingCard(self.tr("清除"), FIF.CLEAR_SELECTION,
                                         self.tr("清除所有账户"), self.tr("清除本地账户信息并重置账户加密密钥"))
        self.showAvatarCard = CustomSwitchSettingCard(
            FIF.EDUCATION,
            self.tr("显示当前账户头像"),
            self.tr("在侧边栏显示当前使用账户的头像"),
            cfg.showAvatarOnSideBar,
            self.accountGroup
        )
        self.saveKeyringCard = CustomSwitchSettingCard(
            FIF.VPN,
            self.tr("使用系统密码管理器"),
            self.tr("加密本地账户文件，并用系统密码管理器保管加密密钥"),
            parent=self.accountGroup
        )
        self.saveKeyringCard.setChecked(cfg.useKeyring.value)
        self.qrcodeLoginCard = CustomSwitchSettingCard(
            FIF.CONNECT,
            self.tr("启用二维码登录"),
            self.tr("手动访问各系统时弹出二维码扫码登录，定时任务仍使用账号密码"),
            cfg.enableQRCodeLogin,
            self.accountGroup
        )
        self.accountGroup.addSettingCard(self.encryptCard)
        self.accountGroup.addSettingCard(self.decryptCard)
        self.accountGroup.addSettingCard(self.clearCard)
        self.accountGroup.addSettingCard(self.showAvatarCard)
        self.accountGroup.addSettingCard(self.saveKeyringCard)
        self.accountGroup.addSettingCard(self.qrcodeLoginCard)

        self.saveKeyringCard.checkedChanged.connect(self._onSaveKeyringChanged)
        self._onUpdateEncryptStatus()

        # 登录状态设置组
        self.sessionGroup = SettingCardGroup(self.tr("登录状态"), self.view)
        self.keepSessionCard = CustomSwitchSettingCard(
            FIF.VPN,
            self.tr("退出时保留登录状态"),
            self.tr("保存系统的访问凭证，下次启动时先尝试复用"),
            cfg.keepSessionOnExit,
            self.sessionGroup
        )
        self.clearSessionCard = PushSettingCard(
            self.tr("清空"),
            FIF.CLEAR_SELECTION,
            self.tr("清空所有登录凭证"),
            self.tr("删除已保存的登录状态，并让当前已登录的校内系统重新认证"),
            self.sessionGroup
        )
        self.sessionKeepAliveEnableCard = CustomSwitchSettingCard(
            FIF.SYNC,
            self.tr("启用后台保活"),
            self.tr("程序运行时定期访问已登录系统，尽量维持后台登录状态"),
            cfg.sessionKeepAliveEnabled,
            self.sessionGroup,
        )
        self.sessionKeepAliveCard = ComboBoxSettingCard(
            cfg.sessionKeepAliveInterval,
            FIF.SYNC,
            self.tr("后台保活间隔"),
            self.tr("设置后台保活请求的触发间隔"),
            texts=[self.tr("5 分钟"), self.tr("10 分钟"), self.tr("15 分钟"), self.tr("30 分钟")],
            parent=self.sessionGroup,
        )
        self.sessionGroup.addSettingCard(self.keepSessionCard)
        self.sessionGroup.addSettingCard(self.sessionKeepAliveEnableCard)
        self.sessionGroup.addSettingCard(self.sessionKeepAliveCard)
        self.sessionGroup.addSettingCard(self.clearSessionCard)

        # 校园网访问设置组
        self.campusAccessGroup = SettingCardGroup(self.tr("校园网访问"), self.view)
        self.campusAccessPolicyCard = ComboBoxSettingCard(cfg.campusAccessPolicy, FIF.GLOBE,
                                                          self.tr("校内系统访问方式"),
                                                          self.tr("自动判断当前网络环境，也可固定通过 WebVPN 或直接连接"),
                                                          texts=[self.tr("自动选择"), self.tr("强制 WebVPN"),
                                                                 self.tr("强制直连")],
                                                          parent=self.campusAccessGroup)
        self.campusAccessGroup.addSettingCard(self.campusAccessPolicyCard)

        # 考勤设置组
        self.attendanceGroup = SettingCardGroup(self.tr("考勤"), self.view)
        self.autoRetryCard = CustomSwitchSettingCard(FIF.ACCEPT, self.tr("自动重试查询"),
                                                     self.tr("在考勤系统查询失败时自动重试"), cfg.autoRetryAttendance, self.attendanceGroup)
        self.attendanceGroup.addSettingCard(self.autoRetryCard)

        # 成绩查询组
        self.scoreGroup = SettingCardGroup(self.tr("成绩查询"), self.view)
        self.ignoreLateCard = CustomSwitchSettingCard(FIF.ERASE_TOOL, self.tr("忽略缓考课程"), self.tr("查询成绩时忽略缓考课程"),
                                                      cfg.ignoreLateCourse, self.scoreGroup)
        self.useReportCard = CustomSwitchSettingCard(FIF.VIEW, self.tr("未评教时查询成绩"), self.tr("查询成绩时，尝试通过请求成绩单绕过评教限制。"
                                                                                                 "可能导致查询时间增加"),
                                                    cfg.useScoreReport, self.scoreGroup)
        self.scoreGroup.addSettingCard(self.ignoreLateCard)
        self.scoreGroup.addSettingCard(self.useReportCard)

        # 思源学堂组
        self.lmsGroup = SettingCardGroup(self.tr("思源学堂"), self.view)
        self.lmsCacheCard = CustomSwitchSettingCard(
            FIF.SYNC,
            self.tr("启用缓存"),
            self.tr("进入思源学堂时优先显示缓存，并在后台刷新课程和作业"),
            cfg.lmsCacheEnable,
            self.lmsGroup
        )
        self.lmsGroup.addSettingCard(self.lmsCacheCard)

        self.lmsConcurrencyCard = ComboBoxSettingCard(
            cfg.lmsBatchDownloadConcurrency,
            FIF.SPEED_HIGH,
            self.tr("批量下载并发数"),
            self.tr("同时下载的文件数量，数字越大下载越快"),
            texts=[str(i) for i in range(1, 7)],
            parent=self.lmsGroup,
        )
        self.lmsGroup.addSettingCard(self.lmsConcurrencyCard)

        # 体育场馆组
        self.venueGroup = SettingCardGroup(self.tr("体育场馆"), self.view)
        self.venueCacheCard = CustomSwitchSettingCard(
            FIF.SYNC,
            self.tr("启用缓存"),
            self.tr("优先显示缓存场馆数据，并在后台刷新"),
            cfg.venueCacheEnable,
            self.venueGroup
        )
        self.venueGroup.addSettingCard(self.venueCacheCard)

        # 通知查询组
        self.noticeGroup = SettingCardGroup(self.tr("定时查询"), self.view)
        self.noticeCard = NoticeSearchCard(self, self.view)
        self.scoreCard = ScoreSearchCard(self, self.view)
        self.noticeGroup.addSettingCard(self.noticeCard)
        self.noticeGroup.addSettingCard(self.scoreCard)

        # 个性化组
        self.personalGroup = SettingCardGroup(self.tr("个性化"), self.view)
        self.themeCard = ComboBoxSettingCard(cfg.themeMode, FIF.BRUSH, self.tr("应用主题"),
                                             self.tr("调整应用程序的外观"),
                                             texts=[self.tr("浅色"), self.tr("深色"), self.tr("自动")],
                                             parent=self.personalGroup)
        self.themeColorCard = CustomColorSettingCard(
            cfg.themeColor,
            FIF.PALETTE,
            self.tr('主题颜色'),
            self.tr('选择应用的主题色'),
            self.personalGroup,
            default_color=QColor("#ff5d74a2")
        )
        self.personalGroup.addSettingCard(self.themeCard)
        self.personalGroup.addSettingCard(self.themeColorCard)

        # 关于组
        self.aboutGroup = SettingCardGroup(self.tr("关于"), self.view)
        self.githubCard = PushSettingCard(
            self.tr("打开仓库"), FIF.GITHUB, self.tr("GitHub 仓库"),
            self.tr("查看源代码、发行版本和项目说明"), self.aboutGroup,
        )
        self.githubCard.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/yan-xiaoo/XJTUToolbox"))
        )

        self.minimizeToTrayCard = ComboBoxSettingCard(
            cfg.traySetting,
            FIF.MINIMIZE,
            self.tr("关闭程序时"),
            self.tr("点击关闭按钮时的行为"),
            texts=[self.tr("询问"), self.tr("直接退出"), self.tr("最小化到托盘")],
            parent=self.aboutGroup
        )
        self.autoStartCard = CustomSwitchSettingCard(
            FIF.POWER_BUTTON,
            self.tr("开机自启动"),
            self.tr("在开机时自动启动 XJTUToolbox"),
            cfg.autoStart,
            self.aboutGroup
        )
        self.updateOnStartCard = CustomSwitchSettingCard(
            FIF.UPDATE,
            self.tr("启动时检查更新"),
            self.tr("新版本将包含更多功能且更加稳定"),
            cfg.checkUpdateAtStartTime,
            self.aboutGroup
        )
        self.updateCard = PrimaryPushSettingCard(
            self.tr("检查更新"),
            FIF.INFO,
            self.tr("关于"),
            f"{self.tr('当前版本')} {cfg.version}",
        )
        self.prereleaseCard = CustomSwitchSettingCard(
            FIF.CLOUD,
            self.tr("获取预发布版本"),
            self.tr("更新到可用的预发布版本"),
            cfg.prereleaseEnable,
            self.aboutGroup
        )
        self.mac_updater: MacOSUpdater | None = None
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            self.prereleaseCard.setSwitchEnabled(False)
            self.prereleaseCard.setContent(self.tr("macOS 自动更新仅提供正式版本；预发布版本请从 GitHub 下载"))
            self.updateCard.button.setEnabled(False)
            self.updateOnStartCard.setTitle(self.tr("自动检查更新"))
            self.updateOnStartCard.setContent(self.tr("启动时及运行期间检查正式版本更新"))
        self.feedbackCard = PrimaryPushSettingCard(
            self.tr("提供反馈"),
            FIF.FEEDBACK,
            self.tr("提供反馈"),
            self.tr("通过提供反馈帮助我们改进 XJTUToolbox"),
            self.aboutGroup
        )
        self.logCard = PushSettingCard(
            self.tr("查看日志"),
            FIF.FOLDER,
            self.tr("查看日志"),
            self.tr("打开应用的日志目录"),
            self.aboutGroup
        )
        self.visitorIdCard = CopyablePushSettingCard(
            self.tr("重置 ID"),
            FIF.CONNECT,
            self.tr("客户端登录 ID"),
            str(cfg.loginId.value),
            self.aboutGroup
        )

        self.aboutGroup.addSettingCard(self.minimizeToTrayCard)
        self.aboutGroup.addSettingCard(self.feedbackCard)
        self.aboutGroup.addSettingCard(self.githubCard)
        self.aboutGroup.addSettingCard(self.logCard)
        self.aboutGroup.addSettingCard(self.autoStartCard)
        self.aboutGroup.addSettingCard(self.updateOnStartCard)
        self.aboutGroup.addSettingCard(self.prereleaseCard)
        self.aboutGroup.addSettingCard(self.visitorIdCard)
        self.aboutGroup.addSettingCard(self.updateCard)

        # 添加设置组到布局
        self.expandLayout.addWidget(self.accountGroup)
        self.expandLayout.addWidget(self.sessionGroup)
        self.expandLayout.addWidget(self.campusAccessGroup)
        self.expandLayout.addWidget(self.attendanceGroup)
        self.expandLayout.addWidget(self.scoreGroup)
        self.expandLayout.addWidget(self.lmsGroup)
        self.expandLayout.addWidget(self.venueGroup)
        self.expandLayout.addWidget(self.noticeGroup)
        self.expandLayout.addWidget(self.personalGroup)
        self.expandLayout.addWidget(self.aboutGroup)

        self.expandLayout.setSpacing(28)
        self.expandLayout.setContentsMargins(36, 15, 36, 15)

        StyleSheet.SETTING_INTERFACE.apply(self)
        # 更新小圆点
        self.update_badge = None

        # 连接信号-槽
        self.themeCard.comboBox.currentIndexChanged.connect(lambda: setTheme(cfg.get(cfg.themeMode), lazy=True))
        self.themeColorCard.colorChanged.connect(lambda c: setThemeColor(c, lazy=True))
        self.campusAccessPolicyCard.comboBox.currentIndexChanged.connect(
            self._onCampusAccessPolicyChanged
        )
        cfg.traySetting.valueChanged.connect(self._onTraySettingChanged)
        accounts.currentAccountChanged.connect(self._onCurrentAccountChanged)
        self._campusAccessProbeFinished.connect(self._onCampusAccessProbeFinished)
        self.encryptCard.clicked.connect(self.onEncryptAccountClicked)
        self.decryptCard.clicked.connect(self._onCancelEncryptClicked)
        self.clearCard.clicked.connect(self._onClearAccountsClicked)
        self.keepSessionCard.checkedChanged.connect(self._onKeepSessionChanged)
        self.sessionKeepAliveEnableCard.checkedChanged.connect(self._onSessionKeepAliveChanged)
        self.clearSessionCard.clicked.connect(self._onClearSessionsClicked)
        self.updateCard.clicked.connect(self.onUpdateClicked)
        self.feedbackCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/yan-xiaoo/XJTUToolbox/issues")))
        self.logCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("file:///" + LOG_DIRECTORY)))
        self.autoStartCard.checkedChanged.connect(self._onAutoStartClicked)
        self.showAvatarCard.checkedChanged.connect(self._showAvatarClicked)
        self.visitorIdCard.clicked.connect(self._onVisitorIdClicked)
        self.visitorIdCard.copied.connect(self._onVisitorIdCopiedClicked)

        if sys.platform == "darwin":
            # macOS 不支持直接设置自动启动
            cfg.autoStart.value = False
            self.autoStartCard.setSwitchEnabled(False)
            self.autoStartCard.showHint(self.tr("请前往设置-通用-登录项与扩展，在登录项中添加本程序，实现开机自启动"))
        if not getattr(sys, "frozen", False):
            # 非打包版本不支持自动启动
            self.autoStartCard.setVisible(False)
            self.aboutGroup.cardLayout.removeWidget(self.autoStartCard)
            self.aboutGroup.adjustSize()
        self._onSessionKeepAliveChanged(cfg.sessionKeepAliveEnabled.value)
        self._updateCampusAccessPolicyContent()
        QTimer.singleShot(1500, self._requestCampusAccessProbe)

    @pyqtSlot()
    def _onTraySettingChanged(self):
        if cfg.traySetting.value != TraySetting.MINIMIZE and cfg.noticeAutoSearch.value:
            cfg.noticeAutoSearch.value = False
            self.noticeCard.enableButton.setChecked(False)
            self.scoreCard.enableButton.setChecked(False)

    @pyqtSlot(bool)
    def _onAutoStartClicked(self, checked: bool):
        """自动启动设置被修改时触发"""
        if checked:
            add_to_startup()
        else:
            delete_from_startup()

    @pyqtSlot()
    def onEncryptAccountClicked(self):
        if len(accounts) == 0:
            if accounts.encrypted:
                w = DecryptDialog(self)
                if not w.exec():
                    InfoBar.error(self.tr("修改密码失败"), self.tr("必须先解密账户才能修改密码"), duration=2000,
                                  parent=self)
                    return
            else:
                InfoBar.error(self.tr("加密失败"), self.tr("需要存在一个账户才可以加密"), duration=2000, parent=self)
                return

        w = EncryptDialog(self)
        w.exec()

    @pyqtSlot(bool)
    def _onSaveKeyringChanged(self, checked: bool):
        previous = cfg.useKeyring.value
        if checked == previous:
            return

        if not checked and not accounts.encrypted:
            box = MessageBox(self.tr("关闭系统密码管理器"),
                             self.tr("关闭后，账户密码将以明文存储在数据文件中。是否确认关闭？"),
                             parent=self)
            box.yesButton.setText(self.tr("确认"))
            box.cancelButton.setText(self.tr("取消"))
            if not box.exec():
                with QSignalBlocker(self.saveKeyringCard.switchButton):
                    self.saveKeyringCard.setChecked(previous)
                return

        try:
            accounts.save_suitable(use_keyring=checked)
        except AccountStorageError as exc:
            with QSignalBlocker(self.saveKeyringCard.switchButton):
                self.saveKeyringCard.setChecked(previous)
            InfoBar.error(self.tr("无法切换账户存储"), str(exc), parent=self)
            return

        try:
            cfg.set(cfg.useKeyring, checked)
        except OSError:
            InfoBar.error(self.tr("设置未能写入磁盘"), self.tr("账户文件已更新，请检查配置目录权限。"), parent=self)

        if cfg.keepSessionOnExit.value:
            try:
                accounts.migrate_all_persisted_session_state()
            except (keyring.errors.KeyringError, OSError):
                InfoBar.error(self.tr("迁移登录状态失败"), self.tr("无法迁移已保存的登录状态"), parent=self)
            else:
                if checked:
                    InfoBar.info(self.tr("登录状态存储设置已更新"), self.tr("登录状态使用加密文件"), parent=self)
                else:
                    InfoBar.warning(self.tr("登录状态存储设置已更新"), self.tr("登录状态将以明文文件保存"), parent=self)

    @pyqtSlot(bool)
    def _onKeepSessionChanged(self, checked: bool):
        """退出时保留 Session 的设置被修改时触发。"""
        if checked:
            if not cfg.useKeyring.value:
                InfoBar.warning(
                    self.tr("已启用登录状态保留"),
                    self.tr("当前未使用系统密码管理器，登录状态会以明文文件保存"),
                    parent=self,
                )
            return

        accounts.clear_all_persisted_session_state()
        InfoBar.success(self.tr("已清空保存的登录状态"), self.tr("当前正在使用的登录状态不会受到影响"), parent=self)

    @pyqtSlot(bool)
    def _onSessionKeepAliveChanged(self, checked: bool):
        """后台保活启用状态被修改时触发。"""
        self.sessionKeepAliveCard.setEnabled(checked)
        if hasattr(self.sessionKeepAliveCard, "comboBox"):
            self.sessionKeepAliveCard.comboBox.setEnabled(checked)

    @pyqtSlot()
    def _onCurrentAccountChanged(self) -> None:
        """当前账号改变时刷新自动访问检测文案。"""
        self._requestCampusAccessProbe()

    def _setCampusAccessPolicyContent(self, content: str) -> None:
        """更新校园网访问方式卡片的说明文案。"""
        self.campusAccessPolicyCard.setContent(content)

    def _campusAccessPolicyContent(self) -> str:
        """根据当前设置和探测缓存生成校园网访问方式文案。"""
        policy = cfg.campusAccessPolicy.value
        if policy == cfg.NetworkAccessPolicy.DIRECT:
            return self.tr("已强制直连：校内系统将优先直连。")
        if policy == cfg.NetworkAccessPolicy.WEBVPN:
            return self.tr("已强制 WebVPN：校内系统将通过 WebVPN 连接。")

        current_account = accounts.current
        if current_account is None:
            return self.tr("自动检测：暂无当前账号，登录后检测网络环境。")

        cached_result = current_account.session_manager.get_cached_access_probe_result()
        if cached_result is None:
            return self.tr("自动检测：正在检测当前网络环境...")
        if cached_result == AccessMode.NORMAL:
            return self.tr("自动检测：当前为校内网络，校内系统将优先直连。")
        return self.tr("自动检测：当前为校外网络，考勤将通过 WebVPN 连接。")

    def _updateCampusAccessPolicyContent(self) -> None:
        """立刻用当前缓存刷新校园网访问方式文案。"""
        self._setCampusAccessPolicyContent(self._campusAccessPolicyContent())

    def _requestCampusAccessProbe(self) -> None:
        """按需在后台刷新自动访问探测结果并更新文案。"""
        self._updateCampusAccessPolicyContent()
        if cfg.campusAccessPolicy.value != cfg.NetworkAccessPolicy.AUTO:
            return

        current_account = accounts.current
        if current_account is None:
            return

        if self._campusAccessProbeRunning:
            self._campusAccessProbePending = True
            return

        self._campusAccessProbeRunning = True
        self._campusAccessProbePending = False
        account_uuid = current_account.uuid
        session_manager = current_account.session_manager

        def worker(manager: SessionManager, target_account_uuid: str) -> None:
            """在后台线程刷新当前账号的网络探测结果。"""
            try:
                manager.refresh_access_probe_result()
            finally:
                self._campusAccessProbeFinished.emit(target_account_uuid)

        thread = threading.Thread(target=worker, args=(session_manager, account_uuid), daemon=True)
        thread.start()

    @pyqtSlot(str)
    def _onCampusAccessProbeFinished(self, account_uuid: str) -> None:
        """后台网络探测结束后刷新文案并处理排队请求。"""
        self._campusAccessProbeRunning = False
        self._updateCampusAccessPolicyContent()

        if self._campusAccessProbePending:
            self._campusAccessProbePending = False
            self._requestCampusAccessProbe()

    @pyqtSlot(int)
    def _onCampusAccessPolicyChanged(self, index: int) -> None:
        """校园网访问策略改变时清理依赖旧访问方式的登录候选态。"""
        policy = cfg.NetworkAccessPolicy(index)
        cfg.set(cfg.campusAccessPolicy, policy)
        preferred_access_mode = None
        if policy == cfg.NetworkAccessPolicy.DIRECT:
            preferred_access_mode = AccessMode.NORMAL
        elif policy == cfg.NetworkAccessPolicy.WEBVPN:
            preferred_access_mode = AccessMode.WEBVPN
        for account in accounts:
            account.session_manager.handle_access_policy_changed(preferred=preferred_access_mode)
        self._requestCampusAccessProbe()

    @pyqtSlot()
    def _onClearSessionsClicked(self):
        """立刻清空所有内存和持久化 Session。"""
        box = MessageBox(
            self.tr("清空所有登录凭证"),
            self.tr("这会删除已保存的登录状态，并让当前已登录的校内系统重新认证。\n正在进行的查询可能失败，需要重新点击查询。"),
            self,
        )
        box.yesButton.setText(self.tr("清空"))
        box.cancelButton.setText(self.tr("取消"))
        if not box.exec():
            return

        accounts.clear_all_session_state(include_persisted=True)
        InfoBar.success(self.tr("清空成功"), self.tr("所有登录凭证已经清空"), parent=self)

    @pyqtSlot()
    def _onUpdateEncryptStatus(self):
        if accounts.encrypted:
            self.encryptCard.button.setText(self.tr("修改密码"))
            self.decryptCard.button.setEnabled(True)
            self.decryptCard.button.setText(self.tr("不再加密"))
        else:
            self.encryptCard.button.setText(self.tr("加密"))
            self.decryptCard.button.setEnabled(False)
            self.decryptCard.button.setText(self.tr("未加密"))

    @pyqtSlot()
    def _onCancelEncryptClicked(self):
        if accounts.encrypted and len(accounts) == 0:
            w = DecryptDialog(self)
            if not w.exec():
                InfoBar.error(self.tr("取消加密失败"), self.tr("必须先解密账户才能取消加密"), duration=2000,
                              parent=self)
                return

        w = MessageBox(self.tr("是否确认不再加密?"),
                       self.tr("取消后，启动时将无需输入账户加密密码。关闭系统密码管理器时，账户信息会以明文保存。"), self)
        w.yesButton.setText(self.tr("不再加密"))
        w.cancelButton.setText(self.tr("取消"))
        if w.exec():
            try:
                accounts.setEncrypted(False, use_keyring=cfg.useKeyring.value)
            except AccountStorageError as exc:
                InfoBar.error(self.tr("取消加密失败"), str(exc), parent=self)

    @pyqtSlot()
    def _onClearAccountsClicked(self):
        self._confirmAccountReset(missing_key_only=False)

    @pyqtSlot()
    def promptMissingAccountKey(self):
        if isinstance(accounts.storage_error, AccountFileKeyMissing):
            self._confirmAccountReset(missing_key_only=True)

    def _confirmAccountReset(self, *, missing_key_only: bool):
        parent = self.window()
        if missing_key_only:
            title = self.tr("账户加密密钥丢失")
            message = self.tr(
                "无法打开现有账户文件。重置会备份原加密文件并清空账户列表，你需要重新登录。\n\n"
                "也可以稍后在「设置 → 账户 → 清除所有账户」中手动重置。"
            )
            action = self.tr("重置")
            cancel = self.tr("稍后处理")
        elif isinstance(accounts.storage_error, AccountFileKeyMissing):
            title = self.tr("清除所有账户")
            message = self.tr("重置密钥并清空账户列表。原加密文件会备份，之后需要重新登录。")
            action = self.tr("清除")
            cancel = self.tr("取消")
        else:
            title = self.tr("清除所有账户")
            message = self.tr("所有本地账户信息将被删除，账户加密密码将解除，加密密钥将重置。此操作不可撤销。")
            action = self.tr("清除")
            cancel = self.tr("取消")

        dialog = ConfirmBox(title, message, action, self.tr("请输入“{action}”以确认").format(action=action), parent)
        dialog.bodyLabel.setWordWrap(True)
        dialog.bodyLabel.setMaximumWidth(440)
        dialog.yesButton.setText(action)
        dialog.cancelButton.setText(cancel)
        if not dialog.exec():
            return

        try:
            result = accounts.clear(missing_key_only=missing_key_only)
        except AccountStorageError as exc:
            InfoBar.error(self.tr("无法重置账户存储"), str(exc), parent=parent)
            return

        details = list(result.warnings)
        if result.backup is not None:
            details.append(self.tr("原加密文件已备份至 {path}，找到原密钥后仍可尝试恢复。").format(path=result.backup))
        if result.warnings:
            InfoBar.warning(self.tr("账户列表已清空"), "\n".join(details), duration=-1, parent=parent)
        elif result.backup is not None:
            InfoBar.success(self.tr("账户存储已重置"), "\n".join(details), duration=-1, parent=parent)
        else:
            InfoBar.success(self.tr("账户列表已清空"), self.tr("账户加密密钥已重置"), parent=parent)

    @pyqtSlot()
    def _showAvatarClicked(self):
        self.main_window.on_avatar_update()

    @pyqtSlot(UpdateStatus)
    def onUpdateCheck(self, status):
        if status == UpdateStatus.UPDATE_EXE_AVAILABLE or status == UpdateStatus.UPDATE_AVAILABLE:
            self.update_badge = InfoBadge.warning(1, parent=self.updateCard, target=self.updateCard.button,
                                                  position=InfoBadgePosition.TOP_RIGHT)

    @pyqtSlot()
    def _onVisitorIdClicked(self):
        w = ResetVisitorIdDialog(self)
        if w.exec():
            self.visitorIdCard.setContent(w.visitorId)
            cfg.loginId.value = w.visitorId
            InfoBar.success(self.tr("重置 ID 成功"), self.tr("新的客户端登录 ID 已经设置"), parent=self)

    @pyqtSlot()
    def _onVisitorIdCopiedClicked(self):
        QApplication.clipboard().setText(cfg.loginId.value)

    @pyqtSlot()
    def onUpdateClicked(self):
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            if self.mac_updater is not None:
                self.mac_updater.check_for_updates()
            return
        if self.update_badge:
            self.update_badge.close()
            self.update_badge = None

        self.bar = InfoBar.info(self.tr("正在检查更新"), self.tr("正在检查更新，请稍候"), parent=self)
        self.bar.show()
        self.updateClicked.emit()
        checkUpdate(self)

    @pyqtSlot(bool, bool)
    def onNativeUpdateState(self, can_check: bool, automatic: bool) -> None:
        """将 Sparkle 持久化偏好与当前检查状态映射到设置卡片。"""
        self.updateCard.button.setEnabled(can_check)
        with QSignalBlocker(self.updateOnStartCard.switchButton):
            self.updateOnStartCard.setValue(automatic)

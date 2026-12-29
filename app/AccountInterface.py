from PyQt5.QtCore import Qt, QPoint, pyqtSlot, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QFrame, QLabel
from qfluentwidgets import ScrollArea, TitleLabel, VBoxLayout, StrongBodyLabel, BodyLabel, SubtitleLabel, LineEdit, \
    CardWidget, IconWidget, CaptionLabel, PushButton, TransparentToolButton, FluentIcon, RoundMenu, Action, MessageBox, \
    MessageBoxBase, InfoBar, isDarkTheme, PrimaryPushButton

from auth.new_login import NewLogin
from .sub_interfaces.AvatarDialog import AvatarDialog
from .sub_interfaces.EncryptDialog import DecryptFrame
from .utils import StyleSheet, cfg, AccountDataManager
from .utils.account import Account, AccountManager
from .utils.account_storage import AccountFileKeyMissing, AccountStorageError


class BadgeLabel(QLabel):
    """账户类型徽章组件"""

    def __init__(self, account_type: Account.AccountType, parent=None):
        super().__init__(parent)
        self.account_type = account_type
        self._setup_ui()
        # 主题切换时，更新自身的样式
        cfg.themeChanged.connect(self._update_style)

    def _setup_ui(self):
        # 设置文本
        if self.account_type == Account.UNDERGRADUATE:
            self.setText("本科生")
        elif self.account_type == Account.POSTGRADUATE:
            self.setText("研究生")

        # 设置样式
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(16)
        self.setMinimumWidth(50)

        # 根据主题设置样式
        self._update_style()

    def _update_style(self):
        """根据当前主题更新样式"""
        if isDarkTheme():
            # 深色主题
            if self.account_type == Account.UNDERGRADUATE:
                # 本科生 - 蓝色系
                background_color = "#1e3a8a"  # 深蓝色背景
                text_color = "#93c5fd"        # 浅蓝色文字
                border_color = "#3b82f6"      # 蓝色边框
            else:
                # 研究生 - 紫色系
                background_color = "#581c87"  # 深紫色背景
                text_color = "#c4b5fd"        # 浅紫色文字
                border_color = "#8b5cf6"      # 紫色边框
        else:
            # 浅色主题
            if self.account_type == Account.UNDERGRADUATE:
                # 本科生 - 蓝色系
                background_color = "#dbeafe"  # 浅蓝色背景
                text_color = "#1e40af"        # 深蓝色文字
                border_color = "#3b82f6"      # 蓝色边框
            else:
                # 研究生 - 紫色系
                background_color = "#ede9fe"  # 浅紫色背景
                text_color = "#6d28d9"        # 深紫色文字
                border_color = "#8b5cf6"      # 紫色边框

        self.setStyleSheet(f"""
            QLabel {{
                background-color: {background_color};
                color: {text_color};
                border: 1px solid {border_color};
                border-radius: 8px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 500;
            }}
        """)

    def updateTheme(self):
        """主题切换时调用此方法更新样式"""
        self._update_style()


class AddAccountCard(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.iconWidget = IconWidget(FluentIcon.ADD, self)
        self.titleLabel = BodyLabel(self.tr("添加账户…"), self)
        self.contentLabel = CaptionLabel(self.tr("点击添加一个新的账户"), self)

        self.hBoxLayout = QHBoxLayout(self)
        self.vBoxLayout = QVBoxLayout()

        self.setFixedHeight(73)
        self.iconWidget.setFixedSize(48, 48)
        self.contentLabel.setTextColor("#606060", "#d2d2d2")

        self.hBoxLayout.setContentsMargins(20, 11, 11, 11)
        self.hBoxLayout.setSpacing(15)
        self.hBoxLayout.addWidget(self.iconWidget)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.addWidget(self.titleLabel, 0, Qt.AlignVCenter)
        self.vBoxLayout.addWidget(self.contentLabel, 0, Qt.AlignVCenter)
        self.vBoxLayout.setAlignment(Qt.AlignVCenter)
        self.hBoxLayout.addLayout(self.vBoxLayout)


class AccountCard(CardWidget):
    accountChanged = pyqtSignal()
    accountDeleted = pyqtSignal(Account)
    accountCurrentChanged = pyqtSignal(Account)
    # 头像变化
    avatarChanged = pyqtSignal(Account)

    default_icon = None

    def __init__(self, account: Account, title, content, type, main_window, parent=None):
        super().__init__(parent)
        self.account = account
        # 获得主窗口的引用，用于切换界面
        self.main_window = main_window
        self.parent_ = parent

        if account.avatar_exists():
            icon = QIcon(account.avatar_full_path)
            if icon.isNull():
                if self.__class__.default_icon is None:
                    self.__class__.default_icon = QIcon("assets/icons/default_avatar.png")
                icon = self.__class__.default_icon
        else:
            if self.__class__.default_icon is None:
                self.__class__.default_icon = QIcon("assets/icons/default_avatar.png")
            icon = self.__class__.default_icon

        self.iconWidget = IconWidget(icon)
        self.iconWidget.mouseReleaseEvent = lambda a0: self._onEditAccountAvatarClicked()
        self.titleLabel = BodyLabel(title, self)
        self.contentLabel = CaptionLabel(content, self)
        self.contentLabel.setMinimumWidth(70)
        # 添加徽章组件
        self.badgeLabel = BadgeLabel(type, self)
        # MFA 验证按钮，在需要验证时才显示
        self.verifyButton = PrimaryPushButton(self.tr("验证账户"), self)
        self.verifyButton.setVisible(False)
        self.openButton = PushButton(self.tr('切换'), self)
        self.moreButton = TransparentToolButton(FluentIcon.MORE, self)

        self.hBoxLayout = QHBoxLayout(self)
        self.vBoxLayout = QVBoxLayout()
        # 创建一个水平布局来放置 contentLabel 和 badgeLabel
        self.contentHBoxLayout = QHBoxLayout()

        self.setFixedHeight(73)
        self.iconWidget.setFixedSize(48, 48)
        self.contentLabel.setTextColor("#606060", "#d2d2d2")
        self.openButton.setFixedWidth(120)

        self.hBoxLayout.setContentsMargins(20, 11, 11, 11)
        self.hBoxLayout.setSpacing(15)
        self.hBoxLayout.addWidget(self.iconWidget)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.addWidget(self.titleLabel, 0, Qt.AlignVCenter)

        # 设置 contentLabel 和 badge 的水平布局
        self.contentHBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.contentHBoxLayout.setSpacing(8)
        self.contentHBoxLayout.addWidget(self.contentLabel, 0, Qt.AlignVCenter)
        self.contentHBoxLayout.addWidget(self.badgeLabel, 0, Qt.AlignVCenter)
        self.contentHBoxLayout.addStretch(1)  # 添加弹性空间推到左侧

        self.vBoxLayout.addLayout(self.contentHBoxLayout)
        self.vBoxLayout.setAlignment(Qt.AlignVCenter)
        self.hBoxLayout.addLayout(self.vBoxLayout)

        self.hBoxLayout.addStretch(1)
        self.hBoxLayout.addWidget(self.verifyButton, 0, Qt.AlignRight)
        self.hBoxLayout.addWidget(self.openButton, 0, Qt.AlignRight)
        self.hBoxLayout.addWidget(self.moreButton, 0, Qt.AlignRight)

        self.editAction = Action(FluentIcon.EDIT, self.tr("编辑名称"), self)
        self.editAvatarAction = Action(FluentIcon.PEOPLE, self.tr("修改头像"), self)
        self.deleteAvatarAction = Action(FluentIcon.DELETE, self.tr("移除头像"), self)
        self.deleteAvatarAction.setEnabled(account.avatar_exists())
        self.editPasswordAction = Action(FluentIcon.LABEL, self.tr('修改密码'), self)
        self.copyUuidAction = Action(FluentIcon.COPY, self.tr("复制账户 UUID（MCP）"), self)
        self.deleteAction = Action(FluentIcon.DELETE, self.tr('删除'), self)

        self.editAction.triggered.connect(self._onEditAccountNameClicked)
        self.editAvatarAction.triggered.connect(self._onEditAccountAvatarClicked)
        self.deleteAvatarAction.triggered.connect(self._onRemoveAvatarClicked)
        self.editPasswordAction.triggered.connect(self._onEditAccountPasswordClicked)
        self.copyUuidAction.triggered.connect(self._copyAccountUuid)
        self.deleteAction.triggered.connect(self._onDeleteAccountClicked)

        self.menu = RoundMenu(parent=self)
        self.menu.addAction(self.editAction)
        self.menu.addAction(self.editAvatarAction)
        self.menu.addAction(self.deleteAvatarAction)
        self.menu.addAction(self.editPasswordAction)
        self.menu.addAction(self.copyUuidAction)
        self.menu.addAction(self.deleteAction)

        self.moreButton.setFixedSize(32, 32)
        self.moreButton.clicked.connect(self.onMoreButtonClicked)
        self.openButton.clicked.connect(self.onOpenButtonClicked)
        self.verifyButton.clicked.connect(self._onVerifyButtonClicked)

        account.MFASignal.connect(self._onShowVerifyButton)

        self.deleted = False

    def setCurrent(self, is_current: bool):
        """设置此账户卡包含的是当前账户与否。账户卡的样式与此有关。"""
        if not self.deleted:
            if is_current:
                self.openButton.setEnabled(False)
                self.openButton.setText(self.tr('当前账户'))
            else:
                self.openButton.setEnabled(True)
                self.openButton.setText(self.tr('切换'))

    def onOpenButtonClicked(self):
        self.accountCurrentChanged.emit(self.account)

    def onMoreButtonClicked(self):
        x = (self.moreButton.width() - self.menu.width()) // 2 + 10
        pos = self.moreButton.mapToGlobal(QPoint(x, self.moreButton.height()))
        self.menu.exec(pos)

    def _onEditAccountNameClicked(self):
        dialog = EditAccountNameBox(self.parent().parent().parent().parent())
        if dialog.exec():
            self.account.nickname = dialog.nameEdit.text()
            self.titleLabel.setText(self.account.nickname)
            self.accountChanged.emit()

    def _onEditAccountAvatarClicked(self):
        if self.account.avatar_exists():
            dialog = AvatarDialog(self.account.origin_avatar_full_path, parent=self.parent().parent().parent().parent())
        else:
            dialog = AvatarDialog(parent=self.parent().parent().parent().parent())
        if dialog.exec():
            avatar_pixmap = dialog.get_avatar_pixmap()
            origin_pixmap = dialog.get_origin_pixmap()
            if avatar_pixmap and origin_pixmap:
                path = self.account.avatar_full_path
                avatar_pixmap.save(path, "PNG")
                origin_path = self.account.origin_avatar_full_path
                origin_pixmap.save(origin_path, "PNG")
                self.iconWidget.setIcon(QIcon(path))
                self.accountChanged.emit()

            self.avatarChanged.emit(self.account)
            self.deleteAvatarAction.setEnabled(self.account.avatar_exists())

    def _onRemoveAvatarClicked(self):
        self.account.remove_avatar()
        if self.__class__.default_icon is None:
            self.__class__.default_icon = QIcon("assets/icons/default_avatar.png")
        self.iconWidget.setIcon(self.__class__.default_icon)
        self.deleteAvatarAction.setEnabled(self.account.avatar_exists())
        self.accountChanged.emit()
        self.avatarChanged.emit(self.account)

    def _onEditAccountPasswordClicked(self):
        self.main_window.switchTo(self.main_window.login_interface)
        # 不显示账户重复提示，否则会错误的提醒用户账户重复
        self.main_window.login_interface.showRepeatHint = False
        self.main_window.login_interface.userNameEdit.setText(self.account.username)
        self.main_window.login_interface.loginSuccess.connect(self._onLoginFinish)
        self.main_window.login_interface.passwordEdit.setFocus()

    def _copyAccountUuid(self):
        QApplication.clipboard().setText(self.account.uuid)
        InfoBar.success(self.tr("已复制账户 UUID"), self.tr("可用于配置本机 MCP 服务"), parent=self.window())

    def _onDeleteAccountClicked(self):
        box = MessageBox(self.tr("删除账户"), self.tr("确定要删除此账户吗？\n账户相关的缓存数据会被一同删除，无法恢复。"),
                         self.parent().parent().parent().parent())
        box.yesButton.setText(self.tr("删除"))
        box.cancelButton.setText(self.tr("取消"))
        if box.exec():
            self.accountDeleted.emit(self.account)

    @pyqtSlot(str, str)
    def _onLoginFinish(self, username, password):
        self.account.username = username
        self.account.password = password
        self.account.session_manager.clear_all_session_state(self.account, include_persisted=True)
        self.titleLabel.setText(self.account.nickname)
        self.main_window.switchTo(self.main_window.account_interface)
        self.accountChanged.emit()
        self.main_window.login_interface.loginSuccess.disconnect()
        self.main_window.login_interface.clearEdits()
        # 隐藏可能存在的 MFA 按钮，因为成功登录后没有 MFA 问题了。
        self._onShowVerifyButton(False)

    @pyqtSlot(bool)
    def _onShowVerifyButton(self, show: bool):
        self.verifyButton.setVisible(show)

    @pyqtSlot()
    def _onVerifyButtonClicked(self):
        self._onEditAccountPasswordClicked()

    def deleteLater(self):
        self.accountChanged.disconnect()
        self.accountDeleted.disconnect()
        self.accountCurrentChanged.disconnect()
        self.deleted = True
        super().deleteLater()


class EditAccountNameBox(MessageBoxBase):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(self.tr('设置账户名称'), self)
        self.bodyLabel = BodyLabel(self.tr('为账户设置一个名称，用于本地显示'), self)
        self.nameEdit = LineEdit()
        self.nameEdit.setPlaceholderText(self.tr('账户名称'))
        self.nameEdit.setClearButtonEnabled(True)

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.bodyLabel)
        self.viewLayout.addWidget(self.nameEdit)
        self.yesButton.setText(self.tr("确定"))
        self.cancelButton.setText(self.tr("取消"))

        # 设置对话框的最小宽度
        self.widget.setMinimumWidth(300)

        self.nameEdit.setFocus()

    def keyReleaseEvent(self, a0):
        if a0.key() == Qt.Key_Return:
            self.yesButton.click()
        else:
            super().keyReleaseEvent(a0)


class AccountInterface(ScrollArea):
    # 某个账户的头像发生变化时发出信号
    avatarChanged = pyqtSignal(Account)

    def __init__(self, accounts: AccountManager, main_window, parent=None):
        super().__init__(parent)
        self.setObjectName("AccountInterface")
        self.main_window = main_window

        self.main_window.login_interface.cancel.connect(self._onLoginCancel)

        self.view = QWidget(self)
        self.vBoxLayout = VBoxLayout(self.view)
        self.vBoxLayout.setSpacing(5)
        self.vBoxLayout.setContentsMargins(10, 15, 10, 30)
        self.view.setObjectName("scrollWidget")

        self.titleLabel = TitleLabel(self.tr("切换账户"), self.view)
        self.titleLabel.setContentsMargins(10, 15, 0, 0)
        self.titleLabel.setObjectName("titleLabel")
        self.vBoxLayout.addWidget(self.titleLabel)

        self.minorLabel = StrongBodyLabel(self.tr("选择要切换的账户或添加一个新账户"), self.view)
        self.minorLabel.setContentsMargins(15, 5, 0, 0)
        self.vBoxLayout.addWidget(self.minorLabel)
        self.vBoxLayout.addSpacing(10)

        self.decryptFrame = DecryptFrame(self, self)
        self.decryptFrame.setMaximumWidth(300)

        self.vBoxLayout.addWidget(self.decryptFrame, alignment=Qt.AlignHCenter)
        if accounts.locked:
            self.decryptFrame.setVisible(True)
        else:
            self.decryptFrame.setVisible(False)

        self.accountArea = QFrame(self.view)
        self.accountArea.setObjectName("accountArea")
        self.accountAreaLayout = VBoxLayout(self.accountArea)

        self.accountAreaLayout.setSpacing(6)
        self.accountAreaLayout.setContentsMargins(30, 60, 30, 30)
        self.accountAreaLayout.setAlignment(Qt.AlignTop)

        self.vBoxLayout.addWidget(self.accountArea, stretch=1)

        self.addAccountWidget = AddAccountCard(self.accountArea)
        self.accountAreaLayout.addWidget(self.addAccountWidget)
        self.addAccountWidget.clicked.connect(self._onAddAccountClicked)

        self.accounts = accounts
        if accounts.locked:
            self.accountClickable = False
        else:
            self.accountClickable = True

        accounts.accountDecrypted.connect(self._onAccountDecrypted)
        accounts.accountCleared.connect(self._onAccountCleared)

        self.account_widgets = {}
        for account in self.accounts:
            self._add_account_widget(account, is_current=account == self.accounts.current)

        if accounts.empty():
            self.minorLabel.setText("你还没有任何账户。点击下方添加一个账户")

        self.setWidget(self.view)
        self.setWidgetResizable(True)

        StyleSheet.ACCOUNT_INTERFACE.apply(self)

    @pyqtSlot()
    def _onAccountCleared(self):
        self.decryptFrame.setVisible(False)
        self.accountClickable = True
        for one in self.account_widgets.values():
            self.accountAreaLayout.removeWidget(one)
            one.deleteLater()
        self.account_widgets.clear()

    @pyqtSlot()
    def _onAccountDecrypted(self):
        self.decryptFrame.setVisible(False)
        self.accountClickable = True
        for account in self.accounts:
            self._add_account_widget(account, is_current=account == self.accounts.current)

    def _onAccountChanged(self):
        try:
            self.accounts.save_suitable()
        except AccountStorageError as exc:
            InfoBar.error(self.tr("账户改动未保存"), str(exc), parent=self)

    @pyqtSlot(Account)
    def _onAccountDeleted(self, account: Account):
        try:
            self.accounts.remove(account)
        except AccountStorageError as exc:
            InfoBar.error(self.tr("无法删除账户"), str(exc), parent=self)
            return

        account.session_manager.clear_all_session_state(account, include_persisted=True)
        AccountDataManager(account).remove_all()
        widget = self.account_widgets.pop(account)
        self.accountAreaLayout.removeWidget(widget)
        widget.deleteLater()
        self._updateCurrentCards()

    @pyqtSlot(Account)
    def _onAvatarChanged(self, account: Account):
        self.avatarChanged.emit(account)

    def _onAddAccountClicked(self):
        if self.accounts.storage_error is not None:
            message = str(self.accounts.storage_error)
            if isinstance(self.accounts.storage_error, AccountFileKeyMissing):
                message += self.tr("请在「设置 → 账户 → 清除所有账户」中重置。")
            InfoBar.error(self.tr("无法添加账户"), message, parent=self)
            return
        if not self.accountClickable:
            InfoBar.error(self.tr("无法添加账户"), self.tr("请先解密账户"), duration=2000, parent=self)
            return
        if not cfg.hasReadLoginTip.value:
            if not self.show_first_time_tip():
                return
        self.main_window.login_interface.loginSuccess.connect(self._onLoginFinish)
        self.main_window.login_interface.showRepeatHint = True
        self.main_window.login_interface.clearEdits()
        self.main_window.login_interface.resetLogin()
        self.main_window.switchTo(self.main_window.login_interface)
        self.main_window.login_interface.userNameEdit.setFocus()

    def _onLoginCancel(self):
        self.main_window.switchTo(self)
        self.main_window.login_interface.clearEdits()
        self.main_window.login_interface.loginSuccess.disconnect()

    def add_account(self, account: Account):
        try:
            self.accounts.append(account)
        except AccountStorageError as exc:
            InfoBar.error(self.tr("无法保存新账户"), str(exc), parent=self)
            return
        self._add_account_widget(account, is_current=account is self.accounts.current)

    def _add_account_widget(self, account: Account, is_current=False):
        """is_current 仅仅影响按钮样式，不会影响账户的切换行为"""
        widget = AccountCard(account, account.nickname, account.username, account.type, self.main_window, self.accountArea)
        widget.accountChanged.connect(self._onAccountChanged)
        widget.accountDeleted.connect(self._onAccountDeleted)
        widget.accountCurrentChanged.connect(self._onCurrentAccountChanged)
        widget.avatarChanged.connect(self._onAvatarChanged)
        self.account_widgets[account] = widget
        self.accountAreaLayout.addWidget(widget)
        widget.setCurrent(is_current)

    @pyqtSlot(Account)
    def _onCurrentAccountChanged(self, account: Account):
        try:
            self.accounts.select(account)
        except AccountStorageError as exc:
            InfoBar.error(self.tr("无法切换账户"), str(exc), parent=self)
            return
        self._updateCurrentCards()

    def _updateCurrentCards(self):
        for a, w in self.account_widgets.items():
            w.setCurrent(a is self.accounts.current)

    @pyqtSlot(str, str, object, str)
    def _onLoginFinish(self, username, password, type_, real_name):
        # NewLogin 和 Account 类处定义的账户类型不是一个类，这里稍微转换一下。
        if type_ == NewLogin.UNDERGRADUATE:
            type_ = Account.UNDERGRADUATE
        elif type_ == NewLogin.POSTGRADUATE:
            type_ = Account.POSTGRADUATE

        account = Account(username, password, real_name, type=type_)
        self.add_account(account)
        self.main_window.switchTo(self)
        self.main_window.login_interface.clearEdits()
        self.main_window.login_interface.loginSuccess.disconnect()

    def show_first_time_tip(self) -> bool:
        """显示第一次使用时的说明"""
        w = MessageBox(self.tr("登录说明"), self.tr("此程序由交大学生个人开发。\n本程序仅会在本地存储用户名和密码信息，并且仅在与西安交通"
                                                    "大学服务器通信时使用这些信息。\n继续使用即代表您已知晓并同意此行为。"),
                       self)
        w.yesButton.setText(self.tr("同意"))
        w.cancelButton.setText(self.tr("不同意"))
        if w.exec():
            cfg.hasReadLoginTip.value = True
            return True
        else:
            return False

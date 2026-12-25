from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QVBoxLayout, QHBoxLayout, QWidget, QFileDialog, QButtonGroup
from qfluentwidgets import MessageBoxBase, BodyLabel, StrongBodyLabel, CaptionLabel, RadioButton, \
    CheckBox, PushButton, FluentIcon, LineEdit

from lms.models import ActivityType


class LMSBatchDownloadDialog(MessageBoxBase):
    """LMS 批量下载确认对话框。"""

    def __init__(
        self,
        activity_type: str,
        selected_activities: list[dict],
        course_name: str,
        total_count: int = 0,
        parent=None,
    ):
        """初始化批量下载确认对话框。

        :param activity_type: 当前活动类型（homework/material/lesson/lecture_live）。
        :param selected_activities: 用户选中的活动字典列表。
        :param course_name: 课程名称。
        :param total_count: 当前类型下的活动总数。
        :param parent: 父级控件。
        """
        super().__init__(parent)

        self.activity_type = activity_type
        self.selected_activities = [dict(a) for a in selected_activities if isinstance(a, dict)]
        self.course_name = course_name

        # 用户选择的结果
        self.layout_mode = "hierarchical"  # "flat" 或 "hierarchical"
        self.target_dir: Optional[str] = None
        self.download_uploads = True
        self.download_submissions = True
        self.download_marked = False
        self.download_encoder = True
        self.download_instructor = True
        self.archive = False

        self.setupUI(total_count)
        self._connectSignals()
        self._updateReplayValidation()

    def setupUI(self, total_count: int):
        """构建对话框内容。"""
        self.contentWidget = QWidget(self)
        self.content_layout = QVBoxLayout(self.contentWidget)
        self.content_layout.setAlignment(Qt.AlignTop)

        # ---- 汇总信息 ----
        self.summaryLabel = BodyLabel(
            self.tr("课程：{0}").format(self.course_name),
            self.contentWidget,
        )

        activity_count = len(self.selected_activities)
        self.countLabel = BodyLabel(
            self.tr("选中活动 {0} 个，共 {1} 个").format(activity_count, total_count),
            self.contentWidget,
        )

        # ---- 下载位置 ----
        self.locationGroup = QButtonGroup(self.contentWidget)
        self.flatRadio = RadioButton(self.tr("统一存放"), self.contentWidget)
        self.hierarchicalRadio = RadioButton(self.tr("按活动存放"), self.contentWidget)
        self.hierarchicalRadio.setChecked(True)
        self.locationGroup.addButton(self.flatRadio)
        self.locationGroup.addButton(self.hierarchicalRadio)

        # ---- 目标目录 ----
        self.dirLayout = QHBoxLayout()
        self.dirEdit = LineEdit(self.contentWidget)
        self.dirEdit.setPlaceholderText(self.tr("选择目标目录..."))
        self.dirEdit.setMinimumWidth(280)
        self.dirEdit.setReadOnly(True)
        self.dirButton = PushButton(FluentIcon.FOLDER, self.tr("浏览..."), self.contentWidget)
        self.dirLayout.addWidget(self.dirEdit, stretch=1)
        self.dirLayout.addWidget(self.dirButton)

        # ---- 下载内容选项 ----
        is_homework = self.activity_type == ActivityType.HOMEWORK.value
        is_lesson = self.activity_type == ActivityType.LESSON.value
        self.optionLabel = StrongBodyLabel(self.tr("下载内容"), self.contentWidget)
        self.optionLabel.setVisible(is_homework or is_lesson)

        self.uploadCheck = CheckBox(self.tr("作业附件"), self.contentWidget)
        self.submissionCheck = CheckBox(self.tr("提交附件"), self.contentWidget)
        self.markedCheck = CheckBox(self.tr("批阅附件"), self.contentWidget)
        self.uploadCheck.setChecked(True)
        self.submissionCheck.setChecked(True)
        self.uploadCheck.setVisible(is_homework)
        self.submissionCheck.setVisible(is_homework)
        self.markedCheck.setVisible(is_homework)

        self.encoderCheck = CheckBox(self.tr("电脑内录"), self.contentWidget)
        self.instructorCheck = CheckBox(self.tr("教室录像"), self.contentWidget)
        self.encoderCheck.setChecked(self.download_encoder)
        self.instructorCheck.setChecked(self.download_instructor)
        self.encoderCheck.setVisible(is_lesson)
        self.instructorCheck.setVisible(is_lesson)
        self.replayHintLabel = CaptionLabel(self.tr("请至少选择一种视频类型"), self.contentWidget)
        self.replayHintLabel.setTextColor(QColor(255, 0, 0), QColor(255, 0, 0))
        self.replayHintLabel.setVisible(False)

        # ---- 组装 ----
        self.content_layout.addWidget(self.summaryLabel)
        self.content_layout.addWidget(self.countLabel)

        self.content_layout.addSpacing(12)
        self.content_layout.addWidget(StrongBodyLabel(self.tr("下载位置"), self.contentWidget))
        self.content_layout.addWidget(self.flatRadio)
        self.content_layout.addWidget(self.hierarchicalRadio)

        self.content_layout.addSpacing(8)
        self.content_layout.addLayout(self.dirLayout)
        self.archiveCheck = CheckBox(self.tr("归档到独立文件夹并生成清单（含校验值）"), self.contentWidget)
        self.archiveCheck.setToolTip(self.tr("仅归档当前选中的活动；清单记录成功、失败和取消，不包含登录凭据或下载链接"))
        self.content_layout.addWidget(self.archiveCheck)

        if is_homework or is_lesson:
            self.content_layout.addSpacing(12)
            self.content_layout.addWidget(self.optionLabel)
        if is_homework:
            self.content_layout.addWidget(self.uploadCheck)
            self.content_layout.addWidget(self.submissionCheck)
            self.content_layout.addWidget(self.markedCheck)
        elif is_lesson:
            self.content_layout.addWidget(self.encoderCheck)
            self.content_layout.addWidget(self.instructorCheck)
            self.content_layout.addWidget(self.replayHintLabel)

        self.viewLayout.addWidget(self.contentWidget)
        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(12, 12, 12, 12)
        self.viewLayout.setSizeConstraint(QVBoxLayout.SetFixedSize)

        self.yesButton.setText(self.tr("开始下载"))
        self.cancelButton.setText(self.tr("取消"))
        self.buttonGroup.setVisible(True)

    def _connectSignals(self):
        """连接信号。"""
        self.flatRadio.toggled.connect(
            lambda checked: self._onLocationChanged("flat" if checked else self.layout_mode)
        )
        self.hierarchicalRadio.toggled.connect(
            lambda checked: self._onLocationChanged("hierarchical" if checked else self.layout_mode)
        )
        self.dirButton.clicked.connect(self._onBrowseDir)
        self.uploadCheck.stateChanged.connect(self._onCheckChanged)
        self.submissionCheck.stateChanged.connect(self._onCheckChanged)
        self.markedCheck.stateChanged.connect(self._onCheckChanged)
        self.encoderCheck.stateChanged.connect(self._onCheckChanged)
        self.instructorCheck.stateChanged.connect(self._onCheckChanged)
        self.archiveCheck.stateChanged.connect(self._onCheckChanged)

    def _updateReplayValidation(self) -> bool:
        if self.activity_type != ActivityType.LESSON.value:
            return True
        has_selection = self.download_encoder or self.download_instructor
        self.replayHintLabel.setVisible(not has_selection)
        self.yesButton.setEnabled(has_selection)
        return has_selection

    def validate(self) -> bool:
        """确认前校验：必须选择目标目录，课程回放至少选择一种视频类型。"""
        if not self.target_dir:
            self.dirEdit.setError(True)
            self.dirEdit.setFocus()
            return False
        return self._updateReplayValidation()

    def _onLocationChanged(self, mode: str):
        self.layout_mode = mode

    def _onBrowseDir(self):
        """打开目录选择对话框。"""
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("选择下载目录"), self.dirEdit.text() or ""
        )
        if directory:
            self.target_dir = directory
            self.dirEdit.setText(directory)
            self.dirEdit.setError(False)

    def _onCheckChanged(self):
        """更新下载选项状态。"""
        self.download_uploads = self.uploadCheck.isChecked()
        self.download_submissions = self.submissionCheck.isChecked()
        self.download_marked = self.markedCheck.isChecked()
        self.download_encoder = self.encoderCheck.isChecked()
        self.download_instructor = self.instructorCheck.isChecked()
        self.archive = self.archiveCheck.isChecked()
        self._updateReplayValidation()

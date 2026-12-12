"""Embedded RTMP room controls, using the host's forms and buttons."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QHeaderView, QMessageBox, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, ElidedLabel, HintLabel
from ddm.sidebar_navigation import NavigationButton


class RtmpPage(QWidget):
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.inputs = getattr(workspace.owner,'inputs',None)
        self.signature = None
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(16)
        self.heading = QHBoxLayout()
        workspace.add_page_back(self.heading, workspace.show_home)
        self.heading.addWidget(QLabel('外部输入', objectName='replayPageTitle'))
        self.heading.addWidget(HintLabel('RTMP'))
        self.heading.addStretch()
        workspace.add_page_actions(self.heading, section='inputs')
        box.addLayout(self.heading)
        self.new_input = ActionButton('＋  添加输入')
        self.new_input.setObjectName('PrimaryButton')
        self.new_input.setCheckable(True)
        self.new_input.setMinimumHeight(36)
        self.heading.addWidget(self.new_input)
        columns = QHBoxLayout()
        columns.setSpacing(16)
        box.addLayout(columns, 1)
        left = QVBoxLayout()
        left.setSpacing(14)
        columns.addLayout(left, 3)
        rooms = QFrame(objectName='replayPanel')
        rooms_box = QVBoxLayout(rooms)
        left.addWidget(rooms)
        self.list = QTreeWidget(objectName='ddInputs')
        self.list.setHeaderLabels(['输入名称', '状态', '端口', '已录时长'])
        self.list.setRootIsDecorated(False)
        self.list.setMinimumWidth(150)
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for index in (1, 2, 3):
            self.list.header().setSectionResizeMode(index, QHeaderView.ResizeToContents)
        self.list.itemSelectionChanged.connect(self.select)
        rooms_box.addWidget(self.list)
        self.empty = HintLabel('暂无外部输入，点击右上角添加。')
        self.empty.setAlignment(Qt.AlignCenter)
        rooms_box.addWidget(self.empty)
        self.details = QFrame(objectName='replayPanel')
        self.details.setMaximumWidth(434)
        columns.addWidget(self.details, 2, Qt.AlignTop)
        form = QVBoxLayout(self.details)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(10)
        heading = QHBoxLayout()
        self.title = ElidedLabel('')
        self.title.setTextFormat(Qt.PlainText)
        self.title.setObjectName('replayPanelHeading')
        heading.addWidget(self.title, 1)
        self.room_actions = {}
        remove = NavigationButton('移除输入', 'clear')
        remove.setFixedSize(30, 30)
        remove.clicked.connect(self.remove)
        self.room_actions['移除输入'] = remove
        heading.addWidget(remove)
        form.addLayout(heading)
        hint = HintLabel('在 OBS 的「推流」中选择自定义服务。每次推流会保存为一份可回看的切片录像，不采集平台弹幕。')
        hint.setWordWrap(True)
        form.addWidget(hint)
        self.address, self.key = QLineEdit(), QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        for label, field in [('服务器地址', self.address), ('推流密钥', self.key)]:
            form.addWidget(QLabel(label))
            row = QHBoxLayout()
            field.setReadOnly(True)
            field.setMinimumHeight(34)
            row.addWidget(field, 1)
            if field is self.key:
                self.reveal = NavigationButton('显示推流密钥', 'eye')
                self.reveal.setCheckable(True)
                self.reveal.setFixedSize(30, 30)
                self.reveal.toggled.connect(self.reveal_key)
                row.addWidget(self.reveal)
            copy = NavigationButton('复制' + label, 'copy')
            copy.setFixedSize(30, 30)
            copy.setAccessibleName('复制' + label)
            copy.setEnabled(False)
            field.textChanged.connect(lambda text, copy=copy: copy.setEnabled(bool(text)))
            copy.clicked.connect(lambda _checked=False, field=field: QApplication.clipboard().setText(field.text()))
            row.addWidget(copy)
            form.addLayout(row)
        form.addWidget(HintLabel('推荐 H.264 / AAC，关键帧间隔 2 秒。'))
        actions = QHBoxLayout()
        for label, method in [('启用', lambda: self.enable(True)), ('停用', lambda: self.enable(False)), ('回看本次推流', self.review)]:
            button = ActionButton(label)
            if label == '回看本次推流':
                button.setObjectName('PrimaryButton')
            button.setMinimumHeight(34)
            self.room_actions[label] = button
            button.clicked.connect(method)
            actions.addWidget(button)
        form.addLayout(actions)
        self.creation = QFrame(objectName='replayPanel')
        create = QVBoxLayout(self.creation)
        create.setContentsMargins(14, 14, 14, 14)
        create.addWidget(QLabel('添加 RTMP 输入', objectName='replayPanelHeading'))
        left.addWidget(self.creation)
        self.creation.hide()
        self.new_input.toggled.connect(self.creation.setVisible)
        self.name = QLineEdit()
        self.new_input.toggled.connect(lambda checked: self.name.setFocus() if checked else None)
        self.name.setPlaceholderText('新输入名称')
        self.port = QSpinBox()
        self.port.setRange(0,65535)
        self.port.setSpecialValueText('自动分配')
        self.lan = QCheckBox('接收局域网推流')
        self.lan.setToolTip('开启后监听所有IPv4网卡，OBS地址需替换为本机局域网IP；系统防火墙由用户管理。')
        row = QHBoxLayout()
        row.addWidget(self.name,1)
        row.addWidget(self.port)
        create.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self.lan, 1)
        add = ActionButton('添加输入')
        add.setObjectName('PrimaryButton')
        add.setProperty('updateAction', True)
        add.setEnabled(False)
        self.name.setMaxLength(80)
        self.name.textChanged.connect(lambda text: add.setEnabled(bool(text.strip())))
        add.clicked.connect(self.add)
        row.addWidget(add)
        create.addLayout(row)
        self.links = getattr(workspace.owner,'links',None)
        browser = QFrame(objectName='replayPanel')
        browser_box = QVBoxLayout(browser)
        browser_box.setContentsMargins(16, 16, 16, 16)
        browser_box.setSpacing(12)
        left.addWidget(browser)
        left.addStretch()
        shortcuts = QHBoxLayout()
        self.link_enabled = QCheckBox('浏览器快捷添加')
        self.link_enabled.setChecked(bool(self.links and self.links.server))
        self.link_enabled.setEnabled(self.links is not None)
        self.link_enabled.setToolTip(self.links.error if self.links and self.links.error else '仅为当前Windows用户注册ddcut://；停用会移除本安装的协议关联。')
        self.link_enabled.toggled.connect(self.enable_links)
        browser_box.addWidget(self.link_enabled)
        self.link = QLineEdit()
        self.link.setPlaceholderText('ddcut://live.bilibili.com/123')
        shortcuts.addWidget(self.link,1)
        open_link = ActionButton('打开添加窗口')
        open_link.setEnabled(self.links is not None)
        open_link.clicked.connect(lambda:workspace.guard(lambda:self.links.request(self.link.text())))
        shortcuts.addWidget(open_link)
        browser_box.addLayout(shortcuts)
        self.new_input.setEnabled(self.inputs is not None)
        self.room_id = ''
        self.select()

    def reveal_key(self, enabled):
        self.key.setEchoMode(QLineEdit.Normal if enabled else QLineEdit.Password)
        self.reveal.setToolTip('隐藏推流密钥' if enabled else '显示推流密钥')
        self.reveal.setAccessibleName(self.reveal.toolTip())

    def hideEvent(self, event):
        self.reveal.setChecked(False)
        super().hideEvent(event)

    def enable_links(self, value):
        self.workspace.guard(lambda:self.links.set_enabled(value))
        self.link_enabled.blockSignals(True)
        self.link_enabled.setChecked(self.links.server is not None)
        self.link_enabled.blockSignals(False)

    def current(self):
        item = self.list.currentItem()
        return item.data(0,Qt.UserRole) if item else ''

    def refresh(self, selected=None):
        if self.inputs is None:
            return
        rows = self.inputs.rows()
        signature = str(rows)
        if signature == self.signature and selected is None:
            return
        self.signature = signature
        selected = self.current() if selected is None else selected
        self.list.blockSignals(True)
        self.list.clear()
        names = dict(starting='启动中',waiting='等待推流',recording='正在录制',disabled='已停用',error='启动失败')
        self.list.setMinimumHeight(40 if not rows else 85)
        self.list.setMaximumHeight(40 + 50 * min(len(rows), 6))
        for definition,state in rows:
            info = state['info']
            detail = state['error'] or (f"{info['duration']:.1f} 秒" if info else '等待首个可读分段' if state['state']=='recording' else '')
            item = QTreeWidgetItem([definition['name'], names[state['state']], str(definition['port']),
                                    '异常' if state['error'] else detail if info else '—'])
            item.setToolTip(0, definition['name'])
            item.setToolTip(3, detail)
            item.setData(0,Qt.UserRole,definition['id'])
            item.setData(1,Qt.UserRole,state['state'])
            item.setData(3,Qt.UserRole,state['state']=='recording' and bool(info))
            self.list.addTopLevelItem(item)
            if definition['id']==selected:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.select()

    def select(self):
        definition = next((row for row in self.inputs.definitions if row['id']==self.current()),None) if self.inputs else None
        item = self.list.currentItem()
        state = item.data(1, Qt.UserRole) if item else ''
        if self.current() != self.room_id:
            self.reveal.setChecked(False)
            self.room_id = self.current()
        self.title.setText(definition['name'] if definition else 'OBS 推流设置')
        self.reveal.setEnabled(bool(definition))
        self.empty.setVisible(not self.list.topLevelItemCount())
        self.room_actions['启用'].setVisible(not definition or not definition['enabled'] or state == 'error')
        self.room_actions['停用'].setVisible(bool(definition and definition['enabled'] and state != 'error'))
        self.room_actions['启用'].setEnabled(bool(definition and (not definition['enabled'] or state == 'error')))
        self.room_actions['停用'].setEnabled(bool(definition and definition['enabled']))
        self.room_actions['移除输入'].setEnabled(bool(definition))
        self.room_actions['回看本次推流'].setEnabled(bool(item and item.data(3, Qt.UserRole)))
        self.address.setText(f"rtmp://127.0.0.1:{definition['port']}/live" if definition else '')
        self.key.setText(definition['key'] if definition else '')

    def add(self):
        definition = self.workspace.guard(lambda:self.inputs.add(self.name.text(),port=self.port.value(),lan=self.lan.isChecked()))
        if definition:
            self.name.clear()
            self.new_input.setChecked(False)
            self.refresh(selected=definition['id'])

    def enable(self, value):
        if self.current():
            self.workspace.guard(lambda:self.inputs.set_enabled(self.current(),value))
            self.refresh()

    def remove(self):
        identity = self.current()
        if identity and QMessageBox.question(self,'移除RTMP输入','停止并移除此输入？已录制的录像文件会保留。') == QMessageBox.Yes:
            self.workspace.guard(lambda:self.inputs.remove(identity))
            self.refresh()

    def review(self):
        source = next((row for row in self.inputs.sources() if row['source_id']=='rtmp:'+self.current()),None)
        if source:
            self.workspace.open_recording(source)
        else:
            self.workspace.report('当前没有可回看的推流，请等待首段封口；历史录像在录像库中。')

"""DD 监控室 CE - VUP 雷达. Native Qt plugin; no browser/web server."""
from ddm import plugins as api
from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, QTimer, QUrl, QSignalBlocker, QEvent
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QDesktopServices
from PySide6.QtWidgets import (QApplication,QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QComboBox,
                              QPushButton,QToolButton,QTableView,QHeaderView,QAbstractItemView,
                              QCheckBox,QProgressBar,QWidget,QSpinBox,QMenu)
import queue
import threading
import time
# CE 1.1.5 loads plugin.py as a standalone module, not a package.
# Load our own sibling with a private, unique module name.
import importlib.util
from pathlib import Path
_theme_spec=importlib.util.spec_from_file_location(__name__+'_ui',Path(__file__).resolve().parent/'src'/'theme_ui.py')
ui=importlib.util.module_from_spec(_theme_spec)
_theme_spec.loader.exec_module(ui)
_check_spec=importlib.util.spec_from_file_location(__name__+'_conditions',Path(__file__).resolve().parent/'src'/'conditions.py')
checks=importlib.util.module_from_spec(_check_spec)
_check_spec.loader.exec_module(checks)
ACCENT=(('#b32460', '#96184e', '#831240', '#ffffff'), ('#f6a4c9', '#ffbddd', '#db82ab', '#32162b'))
_core_spec=importlib.util.spec_from_file_location(__name__+"_catalog_core",Path(__file__).resolve().parent/'src'/"catalog_core.py")
_core=importlib.util.module_from_spec(_core_spec)
_core_spec.loader.exec_module(_core)
load_catalog=_core.load_catalog
roster_path=_core.roster_path
select_batch=_core.select_batch
native_fetch=_core.native_fetch
apply_batch=_core.apply_batch
fresh_live=_core.fresh_live
get_public_catalog=_core.get_public_catalog
save_public_catalog=_core.save_public_catalog
INTERVAL_MS=_core.INTERVAL_MS
FRESH_SECONDS=_core.FRESH_SECONDS
def radar_icon(light=False):
    p=QPixmap(48,48);p.fill(Qt.GlobalColor.transparent)
    painter=QPainter(p);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor('#c62f70' if light else '#ef81ab'));painter.setBrush(QColor('#c62f70' if light else '#ef81ab'));painter.drawEllipse(6,6,36,36)
    painter.setBrush(QColor('#fff0f6' if light else '#442c48'));painter.drawEllipse(11,11,26,26)
    painter.setBrush(QColor('#c62f70' if light else '#ef81ab'));painter.drawEllipse(19,19,10,10)
    painter.setPen(QColor('#c62f70' if light else '#ef81ab'));painter.drawLine(24,24,37,10);painter.end()
    return QIcon(p)

def short_heat(v):
    return f'{v/10000:.1f}万' if abs(v)>=10000 else f'{v:,.0f}'
def trend_display(row,column):
    t=_core.heat_trend(row);state=t['state']
    if state=='offline':return '—'
    if state in ('stale','unknown'):return '数据待核实'
    if column==10 and 'delta' in t:
        vals=t['values'];lo=min(vals);hi=max(vals)
        bars=''.join('▁▂▃▄▅▆▇█'[min(7,int(7*(x-lo)/max(1,hi-lo)))] for x in vals)
        return f"{bars} {t['delta']:+,.0f} ({t['relative']:+.0%})"
    if state!='ready':return f"待观察 {t.get('count',0)}/3"
    direction='↑' if t['gain']>0 else '↓' if t['gain']<0 else '→'
    return f"{direction} 约 {short_heat(t['forecast'])} ({t['gain']/max(1,t['current']):+.0%})"

class Model(QAbstractTableModel):
    COLS=('状态','主播','直播标题','人气','房间号','粉丝数','上次核实','关注','频率','核实来源','人气趋势','预测趋势（5分钟）','同接')
    def __init__(self,parent):
        super().__init__(parent);self.rows=[];self.owner=parent
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.rows)
    def columnCount(self,parent=QModelIndex()):return len(self.COLS)
    def headerData(self,section,orientation,role=Qt.ItemDataRole.DisplayRole):
        if role==Qt.ItemDataRole.DisplayRole and orientation==Qt.Orientation.Horizontal:return self.COLS[section]
    def data(self,index,role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row()>=len(self.rows):return None
        r=self.rows[index.row()]; c=index.column();live=fresh_live(r)
        if role==Qt.ItemDataRole.DisplayRole:
            if c==12:
                value=_core.concurrent(r) if live is True else -1
                return f'{value:,}' if value>=0 else '—'
            if c==10:
                trend=_core.heat_trend(r)
                if 'delta' in trend:return f"{trend['delta']:+,.0f} ({trend['relative']:+.0%})"
                return '—' if trend['state'] in ('offline','stale','unknown') else '观察中'
            if c==11:return trend_display(r,c)
            if c==8:
                tier=_core.group(r,self.owner.followed,candidates=self.owner.candidates)
                if tier=='low' and not r.get('last_live_at'):return '低·历史不足'
                return {'high':'高','medium':'中','low':'低'}[tier]
            if c==9:return r.get('source') or '—'
            return [('直播中' if live is True else '未开播' if live is False else ('历史在播·待核' if r.get('last_known') is True else '历史下播·待核' if r.get('last_known') is False else '待核实') if r['room'] else '无房间'),
                r['name'],r['title'] or '—',r['viewers'] if live is True else '—',r['room'] or '—',
                f"{r['followers']:,}",time.strftime('%m-%d %H:%M:%S',time.localtime(r['checked'])) if r['checked'] else '—',
                '已关注' if r['uid'] in self.owner.followed else '关注' if r['room'] else '—'][c]
        if role==Qt.ItemDataRole.ForegroundRole and c==0:
            if self.owner.light_mode:return QColor('#05734c' if live is True else '#55647b' if live is False else '#915805')
            return QColor('#39be8b' if live is True else '#a0a6b1' if live is False else '#d3a44e')
        if role==Qt.ItemDataRole.ForegroundRole and c==7 and r['uid'] in self.owner.followed:return QColor('#8b5800' if self.owner.light_mode else '#e5b14d')
        if role==Qt.ItemDataRole.ToolTipRole:
            if c==7:return '在 DD 关注列表中管理或取消关注' if r['uid'] in self.owner.followed else '单击加入 DD 默认关注' if r['room'] else '暂无直播间'
            if c==12:return '仅复用 DD 最近 3 分钟返回的同时观看人数，缺少数据时显示横线。'
            if c in (10,11):
                t=_core.heat_trend(r)
                return f"基于实际批量人气采样；{t.get('count',0)}个有效点，跨度{t.get('span',0)/60:.1f}分钟。预测为阻尼趋势外推，非真实在线人数，不保证准确。"
            return f"{r['name']} | UID {r['uid']} | 房间 {r['room'] or '无'}\\n"+r['title']
    def replace(self,rows):
        self.beginResetModel();self.rows=rows;self.endResetModel()

class RadarWindow(QDialog):
    """DD installs the same title bar as on other plugin dialogs."""
    def __init__(self,content):
        host=content.context.window
        super().__init__(host)
        self.setWindowTitle('VUP 雷达 · 全名册状态监控')
        self.setWindowIcon(radar_icon())
        self.setModal(False)
        self.resize(content.size())
        layout=QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.addWidget(content)
        ui.bind_panel(self,host,ACCENT,radar_icon,content.theme_changed)
        self.finished.connect(lambda *_:content.owner.set_checked(False))


class Radar(QWidget):
    def __init__(self,owner,state_path=None):
        super().__init__(owner.context.window)
        self.owner=owner
        self.context=owner.context
        # Only the content is needed while monitoring in the background.
        self.hide()
        self.dialog=None
        self.light_mode=ui.is_light(self.context.window)
        self.resize(1080,740)
        self.followed=set();self.follow_due=0.
        self.wall_next=0.;self.wall_note='';self.wall_report=0.;self.recent_wall=None;self.removed_wall={}
        self.entries={}
        for source in (roster_path(),_core.ROOT/'catalog.json'):
            try:self.entries=load_catalog(source)
            except (OSError,ValueError,TypeError,KeyError):continue
            if self.entries:break
        self.scan=False;self.busy=False;self.stop_event=threading.Event();self.results=queue.Queue()
        self.worker=None;self.priority=[];self.cooldown_until=0.;self.next_due=0.;self.closing=False
        self.state_path=state_path or _core.ROOT/'radar_state.json'
        previous=_core.restore_state(self.entries,self.state_path)
        self._saves=queue.SimpleQueue()
        self._writer=None
        self._dirty_table=False
        self._rank_cache=None
        self.index_rooms()
        def remaining(key,maximum):
            try:return max(0.,min(maximum,float(previous.get(key) or 0)-time.time()))
            except (ValueError,TypeError):return 0.
        self.next_due=time.monotonic()+remaining('gate',60)
        self.cooldown_until=time.monotonic()+remaining('cooldown',86400)
        self.feed_due=time.monotonic()+remaining('feed_due',_core.FEED_BACKOFF)
        self.previous_feed=None
        self.blocked=previous.get('blocked') is True
        self.priority=[str(x) for x in (previous.get('priority') or []) if _core.safe_id(x)][:100]
        self.candidates={str(x) for x in (previous.get('candidates') or []) if _core.safe_id(x)}
        self.feed_message='共享名单尚未验证'
        self.catalog_requested=False;self.event_queue=queue.Queue();self.cache_error=False
        self.signals=_core.LiveSignals(self.event_queue)
        self.native_worker=None
        self.link_due=0.
        self.status_started=0.
        self.first_open=True;self.last_error='';self.last_update=0.;self.last_catalog_update=0.
        root=QVBoxLayout(self);root.setContentsMargins(18,16,18,12);root.setSpacing(9)
        head=QLabel('VUP 雷达');head.setProperty('role','heading')
        heading=QHBoxLayout();heading.addWidget(head,1);root.addLayout(heading)
        self.toggle=QPushButton('开始监控');self.toggle.clicked.connect(self.toggle_scan)
        heading.addWidget(self.toggle)
        self.settings_btn,self.settings_box,settings=ui.preferences(heading,'监控设置')
        self.settings_btn.setToolTip('更新主播名册、设置智能补墙、声音预录和墙外弹幕订阅')
        self.summary=QLabel();self.summary.setWordWrap(True);root.addWidget(self.summary)
        self.progress=QProgressBar();self.progress.setTextVisible(False);self.progress.setFixedHeight(6);root.addWidget(self.progress)
        self.message=QLabel('已恢复本地进度。');self.message.setWordWrap(True);self.message.setProperty('role','hint')
        root.addWidget(self.settings_box)
        roster=QHBoxLayout();settings.addLayout(roster)
        roster.addWidget(ui.section('主播名册'))
        self.feed_status_label=QLabel();self.feed_status_label.setWordWrap(True)
        roster.addWidget(self.feed_status_label,1)
        self.roster_btn=QPushButton('更新名单');self.roster_btn.clicked.connect(self.refresh_catalog);roster.addWidget(self.roster_btn)
        tools=QHBoxLayout();root.addLayout(tools)
        self.search=QLineEdit();self.search.setPlaceholderText('主播名、UID、房间号、直播标题');tools.addWidget(self.search,1)
        self.search_timer=QTimer(self);self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.apply_search)
        self.clear_search=QPushButton('清空');self.clear_search.setEnabled(False);self.clear_search.setAutoDefault(False)
        self.clear_search.clicked.connect(self.search.clear);tools.addWidget(self.clear_search)
        self.search.textChanged.connect(self.queue_search)
        self.search.returnPressed.connect(self.apply_search)
        self.filter=QComboBox();self.filter.addItems(['全部','直播中','未开播','待核实','关注','无直播间','已选中']);self.filter.currentIndexChanged.connect(self.render);tools.addWidget(QLabel('状态'));tools.addWidget(self.filter)
        self.sort=QComboBox();self.sort.addItems(['开播优先','粉丝数','名称','核实时间','实时人气','人气飙升','同时观看人数']);tools.addWidget(QLabel('排序'));tools.addWidget(self.sort)
        self.sort.setToolTip('同接仅复用 DD 已有的 3 分钟内统计。未知排后，按人气排序，不额外查房。')
        mode=self.context.setting('list_sort',0)
        if isinstance(mode,int) and 0<=mode<self.sort.count():self.sort.setCurrentIndex(mode)
        self.sort.currentIndexChanged.connect(self.render)
        self.sort.currentIndexChanged.connect(lambda index:self.context.set_setting('list_sort',index))
        wallbar=QHBoxLayout();settings.addLayout(wallbar)
        wallbar.addWidget(ui.section('画面墙设置'))
        self.auto_wall=QCheckBox('智能补墙')
        self.auto_wall.setChecked(bool(self.context.setting('auto_wall',True)))
        self.auto_wall.toggled.connect(self.toggle_auto_wall);wallbar.addWidget(self.auto_wall)
        self.wall_rank=QComboBox()
        self.wall_rank.addItem('按实时人气','heat')
        self.wall_rank.addItem('按粉丝数量','followers')
        self.wall_rank.addItem('按人气飙升','surge')
        self.wall_rank.addItem('按同时观看人数','concurrent')
        self.wall_rank.setToolTip('只影响空位和已确认下播的未受保护房间；不替换正在播放的房间。人气是B站人气值，不是真实在线人数。粉丝来自已有主播目录。')
        rank=self.context.setting('wall_rank','heat')
        self.wall_rank.setCurrentIndex(max(0,self.wall_rank.findData(rank)))
        self.wall_rank.currentIndexChanged.connect(self.change_wall_rank)
        wallbar.addWidget(self.wall_rank)
        self.auto_replay=QCheckBox('回放自动跟随画面墙')
        self.auto_replay.setToolTip('只显示原有即时回放内存缓存；不额外拉流、不录制、不自动保存。')
        self.auto_replay.setChecked(bool(self.context.setting('auto_replay',True)))
        self.auto_replay.toggled.connect(lambda on:self.context.set_setting('auto_replay',bool(on)))
        wallbar.addWidget(self.auto_replay)
        self.toggle.setProperty('role','primary')
        self.wall_label=QLabel('仅补空格及确认下播的未受保护房间');self.wall_label.setWordWrap(True);wallbar.addWidget(self.wall_label,1)
        self.columns_btn=QPushButton('显示列')
        self.columns_btn.clicked.connect(lambda:self.columns_menu(self.columns_btn.mapToGlobal(self.columns_btn.rect().bottomLeft())))
        tools.addWidget(self.columns_btn)
        self.health=checks.NoticeBar(self,self.context.window)
        self.pause_audio=QPushButton('暂停预录')
        self.pause_audio.setAutoDefault(False)
        self.pause_audio.clicked.connect(lambda:self.toggle_audio(False))
        self.health.layout().addWidget(self.pause_audio)
        self.setup_monitor(settings)
        root.addWidget(self.health)
        self.model=Model(self);self.table=QTableView();self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True);self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(False)
        self.setup_columns()
        self.table.clicked.connect(self.follow_clicked)
        self.table.doubleClicked.connect(self.double_click)
        root.addWidget(self.table,1)
        self.details=QLabel()
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True);self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.details.setProperty("role","hint")
        root.addWidget(self.details)
        self.table.selectionModel().selectionChanged.connect(self.update_detail)
        self.table.selectionModel().currentChanged.connect(self.update_detail)
        bottom=QHBoxLayout();root.addLayout(bottom)
        self.count=QLabel();bottom.addWidget(self.count,1)
        self.row_actions={}
        for label,fn in [('清空选择',self.clear_selection),('优先刷新开播状态',self.prioritize),
                         ('复制房号',self.copy_rooms),('打开 B 站',self.open_room),
                         ('关注选中',self.follow_selected),('批量上墙',self.add_wall)]:
            button=QPushButton(label);button.setAutoDefault(False)
            button.setProperty('role','primary' if label=='批量上墙' else 'action')
            button.clicked.connect(fn);bottom.addWidget(button)
            self.row_actions[label]=button
        self.row_actions['关注选中'].setToolTip('加入 DD 默认关注，已有关注保留原分组。')
        self.row_actions['优先刷新开播状态'].setToolTip('优先查询所选房间，每次最多 100 个，仍遵守请求限速。')
        self.row_actions['打开 B 站'].setToolTip('选择一位主播后打开直播间或个人主页。')
        self.tick=QTimer(self);self.tick.setInterval(350);self.tick.timeout.connect(self.poll);self.tick.start()
        self.render()
    def setup_monitor(self,root):
        row=QHBoxLayout();root.addLayout(row)
        title=ui.section('墙外监控');row.addWidget(title)
        self.audio_toggle=QCheckBox('声音预录')
        self.routes=QSpinBox();self.routes.setRange(1,32);self.routes.setSuffix(' 路')
        self.routes.setKeyboardTracking(False)
        self.routes.setToolTip('按当前雷达排序预录，关闭后保留上次路数')
        self.routes.setMinimumWidth(88)
        self.routes.lineEdit().setFrame(False)
        self.chat_toggle=QCheckBox('弹幕订阅')
        self.chat_mode=QComboBox();self.chat_mode.addItems(['跟随预录路数','独立订阅 32 路'])
        for widget in (self.audio_toggle,self.routes,self.chat_toggle,self.chat_mode):row.addWidget(widget)
        self.monitor_label=QLabel();self.monitor_label.setWordWrap(False)
        self.monitor_label.setProperty('role','hint')
        self.monitor_label.setToolTip('声音为最近 5 秒有数据的路数。带宽是预录媒体流的近期平均接收速率，不含协议开销。弹幕只统计额外建立的连接。')
        row.addStretch(1)
        status=QHBoxLayout()
        status.addWidget(self.message,1)
        status.addWidget(self.monitor_label,0,Qt.AlignRight)
        self.layout().insertLayout(2,status)
        self.audio_toggle.toggled.connect(self.toggle_audio)
        self.routes.valueChanged.connect(self.change_routes)
        self.chat_toggle.toggled.connect(self.toggle_chat)
        self.chat_mode.activated.connect(self.change_chat_mode)
        self.monitor_due=0
        self.refresh_monitor()

    def refresh_monitor(self):
        self.monitor_due=time.monotonic()+1
        host=self.context.window
        audio=getattr(host,'_ddm_audio_v1',None)
        history=getattr(host,'_ddm_history_v1',None)
        can_audio=callable(getattr(audio,'set_channels',None))
        can_chat=all(callable(getattr(history,k,None)) for k in ('set_follow','set_offwall','states'))
        enabled=can_audio and bool(audio.limit)
        chat_ready=can_chat and history.enabled
        self.audio_toggle.setEnabled(can_audio)
        self.routes.setEnabled(enabled)
        self.chat_toggle.setEnabled(chat_ready)
        self.chat_mode.setEnabled(chat_ready and history.offwall and can_audio and hasattr(history,'follow_audio'))
        item=self.chat_mode.model().item(0)
        if item.isEnabled()!=can_audio:item.setEnabled(can_audio)
        with QSignalBlocker(self.audio_toggle):self.audio_toggle.setChecked(enabled)
        with QSignalBlocker(self.chat_toggle):self.chat_toggle.setChecked(can_chat and history.offwall)
        if not self.routes.hasFocus() or not enabled:
            with QSignalBlocker(self.routes):
                self.routes.setValue((audio.limit or getattr(audio,'last_limit',32)) if can_audio else 32)
        self.chat_mode.setCurrentIndex(0 if can_audio and can_chat and getattr(history,'follow_audio',False) else 1)
        status=[];size=0
        if not can_audio:status.append('需启用声音预录')
        elif not enabled:status.append('预录已关')
        elif callable(getattr(audio,'monitor_stats',None)):
            count,speed,window,size=audio.monitor_stats()
            status.extend([f'声音 {count}/{audio.limit}',f'{speed*8/1e6:.2f} Mbps'])
            self.routes.setToolTip(f'跟随 DD 回放时长，目标 {window//60} 分钟。当前 {size/1048576:.1f} / 192 MiB，达到上限时先覆盖最早的缓存。')
        else:status.append('请更新声音预录')
        if not can_chat:status.append('需启用弹幕历史')
        elif not chat_ready:status.append('请启用历史补入')
        elif not history.offwall:status.append('弹幕已关')
        else:
            count=sum(state[1] for state in history.states().values())
            limit=history.subscription_limit() if hasattr(history,'subscription_limit') else 32
            status.append(f'弹幕 {count}/{limit}')
        if not self.scan and (enabled or (chat_ready and history.offwall)):status.insert(0,'监控暂停')
        self.monitor_label.setText('  ·  '.join(status))

        self.check_conditions(audio,history,size)
    def check_conditions(self,audio,history,size):
        host=self.context.window
        items=[]
        issue=getattr(history,'subscription_issue',None)
        if callable(issue) and (warning:=issue()):items.append((1,warning,'danmaku'))
        block=checks.follow_block(host)
        enabled=bool(getattr(audio,'enabled',False))
        follow=self.auto_replay.isChecked()
        self.auto_replay.setEnabled(not block)
        if not hasattr(self,'follow_tip'):self.follow_tip=self.auto_replay.toolTip()
        self.auto_replay.setToolTip(block or self.follow_tip)
        if block:
            text=block
            if enabled:text+='。预录仍占用带宽，可导出，但上墙后可能无法回听'
            items.append((0,text,'recording'))
        if enabled or follow:
            if not block and checks.replay_scope(host)=='recorded':
                items.append((1,'即时回放仅跟随录制，未录制的直播格无法自动回看。可在录制设置改为所有格子','recording'))
            n=checks.max_tiles(host)
            rooms=checks.wall_rooms(host)
            if not block and n and len(rooms)>n and checks.replay_scope(host)=='all':
                items.append((1,f'墙内有 {len(rooms)} 个候选房间，即时回放最多覆盖 {n} 格。请检查录制设置','recording'))
            if not block and checks.options(host).get('recording_replay_fullscreen') is False:
                items.append((2,'全屏即时回放未开启，部分直播格可能没有全屏回放入口','recording'))
        if enabled:
            if not follow and not block:
                items.append((1,'回放自动跟随已关，上墙后需手动启用对应房间的回放',''))
            if not getattr(history,'enabled',False) or not getattr(history,'offwall',False):
                items.append((1,'需要同步墙外弹幕时，请启用弹幕历史和墙外订阅。声音仍可缓存',''))
            else:
                hidden=checks.hidden_comments(host)
                if hidden:items.append((1,hidden,'danmaku'))
                if getattr(audio,'window_seconds',lambda:180)()>180:
                    items.append((2,'弹幕历史仅保留 3 分钟，更早的回听片段可能只有声音','recording'))
            warn=getattr(audio,'capture_warning',lambda:'')()
            if warn:items.append((1,warn,''))
            if size>=190*1048576:items.append((1,'声音缓存接近 192 MiB 上限，可能提前覆盖。可减少预录路数',''))
        self.pause_audio.setVisible(bool(enabled and block))
        self.health.display(items)

    def toggle_audio(self,on):
        audio=getattr(self.context.window,'_ddm_audio_v1',None)
        if callable(getattr(audio,'set_channels',None)):
            audio.set_channels(self.routes.value() if on else 0)
        self.refresh_monitor()

    def change_routes(self,value):
        if self.audio_toggle.isChecked():self.toggle_audio(True)

    def toggle_chat(self,on):
        history=getattr(self.context.window,'_ddm_history_v1',None)
        if callable(getattr(history,'set_offwall',None)):history.set_offwall(on)
        self.refresh_monitor()

    def change_chat_mode(self,index):
        history=getattr(self.context.window,'_ddm_history_v1',None)
        if callable(getattr(history,'set_follow',None)):history.set_follow(index==0)
        self.refresh_monitor()

    DEFAULT_ORDER=(0,1,2,3,12,5,10,7,4,6,8,9,11)
    DEFAULT_WIDTHS=(90,132,190,78,104,86,152,72,98,110,118,160,70)

    def setup_columns(self):
        h=self.table.horizontalHeader()
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        h.setMinimumSectionSize(44)
        h.setSectionsMovable(True);h.setSectionsClickable(True)
        h.setResizeContentsPrecision(150)
        h.setContextMenuPolicy(Qt.CustomContextMenu)
        h.customContextMenuRequested.connect(lambda pos:self.columns_menu(h.mapToGlobal(pos)))
        h.sectionDoubleClicked.connect(self.fit_column)
        self.layout_timer=QTimer(self);self.layout_timer.setSingleShot(True)
        self.layout_timer.timeout.connect(self.save_columns)
        self.load_columns(self.context.setting('table_layout_v1',{}))
        h.sectionMoved.connect(self.layout_changed)
        h.sectionResized.connect(self.column_resized)
        self.table.viewport().installEventFilter(self)
        self.table.setMinimumWidth(340)

    def load_columns(self,data):
        if not isinstance(data,dict):data={}
        self.custom_title=data.get('custom_title') is True
        # Remove the old checkbox and pin columns without shifting saved widths.
        order=data.get('order')
        if isinstance(order,list) and len(order)==15 and all(type(i)==int for i in order) and sorted(order)==list(range(15)):
            keep=[i for i in range(15) if i not in (8,11)]
            remap={old:new for new,old in enumerate(keep)}
            order=[remap[i] for i in order if i in remap]
            data=dict(data)
            if isinstance(data.get('visible'),list):
                data['visible']=[remap[i] for i in data['visible'] if type(i)==int and i in remap]
            if isinstance(data.get('widths'),list) and len(data['widths'])==15:
                data['widths']=[data['widths'][i] for i in keep]
        if not isinstance(order,list) or not all(type(c)==int for c in order) or sorted(order)!=list(range(len(Model.COLS))):
            order=self.DEFAULT_ORDER
        visible=data.get('visible')
        if not isinstance(visible,list) or not any(c in visible for c in order):visible=self.DEFAULT_ORDER[:8]
        widths=data.get('widths')
        if not isinstance(widths,list) or len(widths)!=len(order):widths=self.DEFAULT_WIDTHS
        self.widths=[max(44,min(1200,n)) if type(n)==int else self.DEFAULT_WIDTHS[i] for i,n in enumerate(widths)]
        h=self.table.horizontalHeader()
        self.adjusting=True
        try:
            for visual,col in enumerate(order):
                h.moveSection(h.visualIndex(col),visual)
                h.setSectionHidden(col,col not in visible)
                if col in visible:h.resizeSection(col,self.widths[col])
        finally:self.adjusting=False
        self.fit_title()

    def theme_changed(self,light,*_):
        self.light_mode=light
        self.table.viewport().update()
        self.health.display(self.health.issues)

    def show(self):
        if self.dialog is None:
            self.dialog=RadarWindow(self)
        super().show()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def hide_panel(self):
        if self.dialog is not None:self.dialog.hide()
        self.owner.set_checked(False)

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Resize and hasattr(self,'widths') and obj is self.table.viewport():
            self.fit_title()
        return super().eventFilter(obj,event)

    def fit_title(self):
        if self.adjusting or self.table.isColumnHidden(2):return
        width=self.table.viewport().width()
        if width<100:return
        h=self.table.horizontalHeader()
        other=sum(h.sectionSize(c) for c in range(h.count()) if c!=2 and not h.isSectionHidden(c))
        self.adjusting=True
        try:h.resizeSection(2,max(80,min(self.widths[2],width-other)) if self.custom_title else max(80,width-other))
        finally:self.adjusting=False

    def layout_changed(self,*_):
        if not self.adjusting:self.layout_timer.start(300)

    def column_resized(self,c,old,new):
        if self.adjusting or new<=0:return
        self.widths[c]=new
        if c==2:self.custom_title=True
        else:self.fit_title()
        self.layout_changed()

    def save_columns(self):
        self.layout_timer.stop()
        h=self.table.horizontalHeader()
        self.context.set_setting('table_layout_v1',dict(order=[h.logicalIndex(i) for i in range(h.count())],
            visible=[i for i in range(h.count()) if not h.isSectionHidden(i)],widths=list(self.widths),custom_title=self.custom_title))

    def fit_column(self,c):
        self.table.resizeColumnToContents(c)
        h=self.table.horizontalHeader()
        if h.sectionSize(c)>620:h.resizeSection(c,620)
        self.layout_changed()

    def toggle_column(self,c,show):
        h=self.table.horizontalHeader()
        if not show and h.hiddenSectionCount()>=h.count()-1:return
        self.adjusting=True
        try:
            h.setSectionHidden(c,not show)
            if show:h.resizeSection(c,self.widths[c])
        finally:self.adjusting=False
        self.fit_title();self.layout_changed()

    def reset_columns(self):
        self.load_columns({});self.save_columns()

    def columns_menu(self,pos):
        h=self.table.horizontalHeader()
        menu=QMenu(self)
        for i in range(h.count()):
            c=h.logicalIndex(i)
            action=menu.addAction(Model.COLS[c])
            action.setCheckable(True);action.setChecked(not h.isSectionHidden(c))
            action.setEnabled(not action.isChecked() or h.hiddenSectionCount()<h.count()-1)
            action.triggered.connect(lambda checked,col=c:self.toggle_column(col,checked))
        menu.addSeparator();menu.addAction('恢复默认列',self.reset_columns)
        menu.exec(pos);menu.deleteLater()

    def update_detail(self,*_):
        indices=self.table.selectionModel().selectedRows()
        self.selection_count(indices)
        if not indices:
            self.details.setText('选择主播查看详情，按住 Ctrl 或 Shift 可多选。')
            return
        index=self.table.currentIndex()
        row=index.row() if index.isValid() and self.table.selectionModel().isSelected(index) else indices[0].row()
        if not 0<=row<len(self.model.rows):return
        r=self.model.rows[row]
        def cell(col):return self.model.data(self.model.index(row,col))
        self.details.setText(f"{r['name']}   ·   UID {r['uid']}   ·   房间 {cell(4)}   ·   频率 {cell(8)}   ·   核实 {cell(6)}   ·   {cell(9)}\n"
                             f"人气趋势   {trend_display(r,10)}       未来 5 分钟预测   {cell(11)}")

    def selected(self):
        return [self.model.rows[i.row()] for i in self.table.selectionModel().selectedRows() if i.row()<len(self.model.rows)]
    def clear_selection(self):
        self.table.clearSelection()
        if self.filter.currentIndex()==6:self.filter.setCurrentIndex(0)
    def selection_count(self,indices):
        n=len(indices)
        self.count.setText(f'显示 {len(self.model.rows):,} 位 · 已选 {n:,}')
        has_room=any(self.model.rows[i.row()]['room'] for i in indices if i.row()<len(self.model.rows))
        for name,button in self.row_actions.items():
            button.setEnabled(bool(n) if name=='清空选择' else n==1 if name=='打开 B 站' else has_room)
        self.filter.model().item(6).setEnabled(bool(n) or self.filter.currentIndex()==6)
    def show_panel(self):
        self.sync_follows()
        self.refresh_monitor()
        if self._dirty_table:self.render()
        self.show()
        if self.first_open:
            self.first_open=False
            if not self.blocked:self.set_scan(True)
            else:self.message.setText('上次遇到平台限制。请确认官方验证完成后手动开始。')
    def set_scan(self,on):
        self.scan=on
        if on and not self.entries:self.catalog_requested=True
        self.toggle.setText('暂停监控' if on else '开始监控')
        if on:
            self.next_due=max(self.next_due,time.monotonic(),self.cooldown_until)
            self.link_due=0.
            self.message.setText('监控中，优先接收开播推送，定时补查。')
        else:
            self.disconnect_status()
            self.message.setText('监控已暂停，保留上次查询结果。')
        self.owner.set_running(on)
    def index_rooms(self):
        self._rooms={}
        self._saved_rows=None
        self._changed_rooms=set()
        for uid,row in self.entries.items():
            if row['room']:self._rooms.setdefault(row['room'],{})[uid]=row
        self.sync_follows()
        self._rank_cache=None

    def disconnect_status(self):
        self.signals.close()
        self.set_native_worker(None)

    def set_native_worker(self,worker):
        if worker is self.native_worker:return
        if self.native_worker is not None:
            try:self.native_worker.updated.disconnect(self.accept_room_status)
            except (AttributeError,RuntimeError,TypeError):pass
            self.native_worker=None
        if worker is not None:
            try:
                worker.updated.connect(self.accept_room_status,Qt.ConnectionType.QueuedConnection)
                self.native_worker=worker
            except (AttributeError,RuntimeError,TypeError):pass

    def sync_status_sources(self):
        host=self.context.window
        if getattr(host,'_closing',False):return
        attached=self.signals.sync(host,self._rooms)
        # A reconnect can miss a transition. Fold stale rooms into the next
        # ordinary batch; do not start a separate request from the callback.
        now=time.time()
        for rid in attached:
            row=next(iter(self._rooms[rid].values()))
            if now-row.get('checked',0)>180 and rid not in self.priority and len(self.priority)<100:
                self.priority.append(rid)
        # A reusable worker can be idle between two CE refreshes.
        worker=getattr(host,'_poller',None)
        if worker is None:
            worker=getattr(getattr(host,'room_status',None),'_status_worker',None)
        if worker is not None:self.set_native_worker(worker)

    def accept_room_status(self,data):
        if self.closing or not self.scan or not isinstance(data,dict):return
        now=time.time()
        rows=_core.normalize_status({k:v for k,v in data.items() if str(k) in self._rooms})
        for rid,info in rows.items():
            if info['live'] is None:continue
            # CE can emit a second copy after fetching avatars.
            row=next(iter(self._rooms[rid].values()))
            if row.get('live') is info['live'] and now-row.get('checked',0)<15:continue
            info['native_status']=True
            self.event_queue.put((rid,info['live'],info,now))

    def accept_stats(self,stats):
        if self.closing:return
        now=time.time()
        for rid,info in stats.items():
            if not isinstance(info,dict):continue
            value=info.get('online',info.get('onlineNum'))
            if value is None:
                text=str(info.get('online_text','')).strip().replace(',','')
                if text.isdecimal() and len(text)<12:value=int(text)
            if type(value)!=int or value<0:continue
            for row in self._rooms.get(str(rid),{}).values():
                if row.get('live') is False:continue
                row.update(concurrent=value,online_at=now)
                self._rank_cache=None
                self._stats_until=now+185
    def data_changed(self):
        self._rank_cache=None
        if self.isVisible():self.render()
        else:self._dirty_table=True

    def write_states(self):
        while True:
            job=self._saves.get()
            if job is None:return
            rows,options,done=job
            try:
                _core.save_state(rows,self.state_path,**options)
                self.cache_error=False
            except (OSError,ValueError,TypeError):
                self.cache_error=True
            finally:done.set()

    def persist(self):
        now=time.time();mono=time.monotonic()
        options=dict(gate=now+max(0,self.next_due-mono),
            feed_due=now+max(0,self.feed_due-mono),cooldown=now+max(0,self.cooldown_until-mono),
            blocked=self.blocked,priority=tuple(self.priority),candidates=tuple(self.candidates))
        # Updates replace starts and heat_samples instead of mutating their lists.
        if self._saved_rows is None or self.closing:
            self._saved_rows={uid:r.copy() for uid,r in self.entries.items() if r.get('checked') or r.get('attempted')}
        else:
            for room in self._changed_rooms:
                for uid,r in self._rooms.get(room,{}).items():self._saved_rows[uid]=r.copy()
        self._changed_rooms.clear()
        rows=self._saved_rows.copy()
        done=threading.Event()
        if self._writer is None:
            self._writer=threading.Thread(target=self.write_states,name='VUPStateWriter',daemon=True)
            self._writer.start()
        self._saves.put((rows,options,done))
        return done

    def toggle_scan(self):
        if not self.scan:
            if time.monotonic()<self.cooldown_until:
                self.message.setText('平台冷却中，请稍后再试。');return
            self.blocked=False
        self.set_scan(not self.scan);self.persist()
    def prioritize(self):
        ids=list(dict.fromkeys(r['room'] for r in self.selected() if r['room']))
        if not ids:
            self.message.setText('请选择有房间号的主播。');return
        self.priority=ids[:100]
        if not self.blocked:self.set_scan(True)
        self.persist()
        self.message.setText(f'已优先安排 {len(self.priority)} 个房间刷新开播状态。'+('每次最多 100 个房间。' if len(ids)>100 else ''))
    def refresh_catalog(self):
        if self.busy:return
        if time.monotonic()-self.last_catalog_update<300 and self.last_catalog_update:
            self.message.setText('避免频繁请求，名单更新间隔至少5分钟。');return
        self.last_catalog_update=time.monotonic();self.catalog_requested=True
        self.message.setText('名册更新已排队，等待下一次安全请求间隔。')
    def start_worker(self,kind,arg):
        if self.busy or self.closing or self.blocked or time.monotonic()<max(self.next_due,self.cooldown_until):return False
        if kind=='status':self.status_started=time.time()
        self.next_due=time.monotonic()+(INTERVAL_MS/1000 if kind=='status' else 8)+15
        saved=self.persist()
        self.busy=True;self.roster_btn.setEnabled(False)
        def run():
            saved.wait()
            if self.stop_event.is_set():return
            try:
                data=native_fetch(arg) if kind=='status' else _core.fetch_living() if kind=='feed' else get_public_catalog()
                self.results.put((kind,arg,data,None))
            except Exception as e:
                # Do not log credentials, raw URLs, or response payloads.
                remain=float(getattr(e,'remaining',0) or 0)
                verification=bool(getattr(e,'verification',False))
                self.results.put((kind,arg,None,(type(e).__name__,remain,verification,str(e)[:130])))
        self.worker=threading.Thread(target=run,name='VUPRadarStatus',daemon=True);self.worker.start();return True
    def poll(self):
        if self.closing:return
        if self.scan and time.monotonic()>=self.link_due:
            self.link_due=time.monotonic()+1
            self.sync_status_sources()
        if time.monotonic()>=self.follow_due:self.sync_follows()
        if self.isVisible() and time.monotonic()>=self.monitor_due:self.refresh_monitor()
        if self.isVisible() and time.time()<getattr(self,'_stats_until',0) and time.monotonic()>=getattr(self,'_stats_due',0):
            self._stats_due=time.monotonic()+5
            if self.sort.currentIndex()==6:self.render()
            elif self.model.rows:self.model.dataChanged.emit(self.model.index(0,12),self.model.index(len(self.model.rows)-1,12))
        changed=False
        known_rooms=self._rooms
        for _ in range(100):
            try:room,live,info,when=self.event_queue.get_nowait()
            except queue.Empty:break
            if room not in known_rooms:continue
            row=next(iter(known_rooms[room].values()))
            if row.get('checked',0)>when:continue
            source='弹幕推送' if info.get('signal') else 'DD 状态' if info.get('native_status') else 'CE实时事件'
            # A status poll begun before LIVE/PREPARING may still arrive afterwards.
            if source!='弹幕推送' and row.get('source')=='弹幕推送' and when-row['checked']<30:continue
            _core.apply_batch(known_rooms[room],[room],{room:dict(info,live=live)},when,source=source)
            self._changed_rooms.add(room)
            self.candidates.discard(room)
            if room in self.priority:self.priority.remove(room)
            changed=True
        if changed:self.persist();self.data_changed()
        try:kind,arg,data,err=self.results.get_nowait()
        except queue.Empty:kind=None
        if kind:
            self.busy=False;self.roster_btn.setEnabled(True)
            self.next_due=time.monotonic()+(INTERVAL_MS/1000 if kind=='status' else 8)
            if err:
                typ,rem,verify,_=err
                if kind=='status':
                    # A denied request never turns a room into offline.
                    self.cooldown_until=time.monotonic()+max(120,rem)
                    self.blocked=True
                    self.set_scan(False)
                    self.message.setText('B站要求网页验证，监控暂停。请在官方界面处理验证后再开始。' if verify else
                        f'本体直播状态请求失败（{typ}）。监控已暂停，至少等待{int(max(120,rem))}秒，可手动重新开始。')
                elif kind=='feed':
                    self.feed_message=f'共享名单不可用（{typ}），继续接收推送和低频核实'
                    self.feed_due=time.monotonic()+_core.FEED_BACKOFF
                    self.previous_feed=None
                elif self.entries:self.message.setText(f'更新主播名册失败（{typ}），继续使用本地名册。')
                else:
                    self.set_scan(False)
                    self.message.setText(f'首次获取名册失败（{typ}），请检查网络后重新开始监控。')
            elif kind=='status':
                self.last_update=time.time()
                self._changed_rooms.update(arg)
                batch={uid:r for room in arg for uid,r in self._rooms.get(room,{}).items()
                       if r.get('checked',0)<=self.status_started}
                # Timestamp the observation at request start. A queued transition
                # from the middle of this request must still take precedence.
                apply_batch(batch,arg,data,self.status_started)
                self.candidates.difference_update(arg)
                self.priority=[rid for rid in self.priority if rid not in arg]
                self.message.setText(f'本批请求 {len(arg)} 个房间，确认 {sum(type(v.get("live")) is bool for v in data.values())} 个。')
            elif kind=='feed':
                valid,self.feed_message=_core.evaluate_feed(self.entries,data)
                if valid:
                    self.candidates=_core.feed_changes(self.entries,valid,self.previous_feed,self.candidates)
                    self.previous_feed=valid
                else:
                    self.previous_feed=None
                    self.feed_due=time.monotonic()+_core.FEED_BACKOFF
                self.message.setText(self.feed_message)
            else:
                try:new=save_public_catalog(data)
                except (OSError,ValueError,TypeError):
                    if not self.entries:self.set_scan(False)
                    self.message.setText('名册保存失败，请检查插件目录的写入权限。')
                    return
                for uid,r in new.items():
                    prev=self.entries.get(uid)
                    if prev and prev['room']==r['room']:
                        for k in _core.STATE_KEYS:
                            if k in prev:r[k]=prev[k]
                self.entries.update(new)
                self.index_rooms()
                self.message.setText(f'公开名单更新完成 · {len(self.entries):,} 个账号')
            self.persist();self.data_changed()
        now=time.monotonic()
        self.wall_tick(now)
        if not self.busy and not self.blocked and now>=max(self.cooldown_until,self.next_due):
            if self.catalog_requested:
                if self.start_worker('catalog',None):self.catalog_requested=False
                return
            if self.scan:
                if now>=self.feed_due:
                    self.feed_due=now+_core.FEED_SECONDS
                    self.start_worker('feed',None)
                    return
                tracked=()
                if getattr(self.context.window,'wall',None) is not None:
                    tracked=[row['room'] for row in self.offwall(32)]
                ids=select_batch(self.entries,self.priority,favorites=self.followed,candidates=self.candidates,tracked=tracked)
                if not ids:
                    self.next_due=now+10
                    if self.isVisible():self.refresh_summary()
                    return
                if self.start_worker('status',ids):self.message.setText(f'正在通过原生接口核实 {len(ids)} 个直播间…')
    def change_wall_rank(self,*_):
        self.context.set_setting('wall_rank',self.wall_rank.currentData() or 'heat')
        self.wall_label.setText('补位规则已切换；仅影响下次补位')
    def toggle_auto_wall(self,on):
        self.context.set_setting('auto_wall',bool(on))
        self.wall_next=0.
        if on and not self.blocked:self.set_scan(True)
        if not on:self.wall_label.setText('智能补墙已关闭，不移动已上墙房间')
    def wall_tick(self,now):
        if now<self.wall_next:return
        # One placement at most per eight seconds; no additional status request.
        self.wall_next=now+8
        rid=None
        try:
            current={_core.room_id(tile.room) for tile in self.context.window.wall.tiles};current.discard('')
            if self.recent_wall is not None:
                for gone in self.recent_wall-current:self.removed_wall[gone]=now+600
            self.recent_wall=current
        except (AttributeError,RuntimeError,TypeError):pass
        self.removed_wall={r:until for r,until in self.removed_wall.items() if until>now}
        if not self.auto_wall.isChecked():note='智能补墙已关闭'
        elif self.blocked:note='平台限制，智能补墙暂停'
        elif not self.scan:note='监控暂停，智能补墙暂停'
        else:rid,note=_core.auto_wall_step(self.context.window,self.entries,self.followed,excluded=self.removed_wall,rank_by=self.wall_rank.currentData() or 'heat')
        self.wall_label.setText(note)
        self.wall_label.setToolTip('正在播放、受保护或状态未确认的格子不会被替换。' if note=='暂无可替换格' else note)
        if rid and self.recent_wall is not None:self.recent_wall.add(rid)
        # Local diagnostic reports only aggregate state, not room identifiers or tokens.
        if note!=self.wall_note or now-self.wall_report>=60:
            self.wall_note=note;self.wall_report=now
            try:
                import json
                p=self.state_path.with_name('radar_wall_status.json')
                tmp=p.with_suffix('.tmp')
                tmp.write_text(json.dumps({'enabled':self.auto_wall.isChecked(),'rank_by':self.wall_rank.currentData() or 'heat','scan':self.scan,'blocked':self.blocked,'placed':bool(rid),'reason':note if rid is None else '已补墙','time':time.time()},ensure_ascii=False),encoding='utf-8')
                tmp.replace(p)
            except OSError:pass
    def refresh_summary(self):
        n=len(self.entries);rooms=sum(bool(r['room']) for r in self.entries.values())
        now=time.time()
        live=off=0
        for row in self.entries.values():
            status=fresh_live(row,now)
            if status is True:live+=1
            elif status is False:off+=1
        known=live+off
        self.summary.setText(f'收录 {n:,}  ·  有房间 {rooms:,}  ·  直播中 {live:,}  ·  未开播 {off:,}  ·  待核实 {rooms-known:,}  ·  关注 {len(self.followed):,}')
        self.progress.setMaximum(max(1,rooms));self.progress.setValue(known)
        groups={name:0 for name in ('high','medium','low')}
        for row in self.entries.values():
            if row['room']:groups[_core.group(row,self.followed,now,candidates=self.candidates)]+=1
        self.progress.setFormat(f'25分钟内核实 {known:,}/{rooms:,} 个房间 | 高频 {groups["high"]} 中频 {groups["medium"]} 低频 {groups["low"]} | %p%')
        self.feed_status_label.setText(self.feed_message+(' · 缓存写入失败' if self.cache_error else f' · 复用 {len(self.signals.links)} 路推送 · 待核实变化 {len(self.candidates)} 间'))
        self.summary.setText(self.summary.text()+f'  ·  已核实 {known/max(rooms,1):.0%}')
        self.progress.setToolTip(self.progress.format().replace('%p%',f'{self.progress.value()*100//max(rooms,1)}%')+
            f'。优先使用开播推送和 DD 已有结果。雷达每批最多 {_core.BATCH} 间，补查间隔至少 {INTERVAL_MS//1000} 秒。')
    def sort_rows(self,rows):
        sort=self.sort.currentIndex()
        if sort==1:rows.sort(key=lambda r:(-r['followers'],r['name']))
        elif sort==2:rows.sort(key=lambda r:r['name'].casefold())
        elif sort==3:rows.sort(key=lambda r:(-r['checked'],-r['followers']))
        elif sort==4:rows.sort(key=lambda r:(fresh_live(r) is not True,-_core.heat_value(r.get('viewers')),-r['checked']))
        elif sort==6:
            now=time.time()
            rows.sort(key=lambda r:(fresh_live(r,now) is not True,-_core.concurrent(r,now),-_core.heat_value(r.get('viewers'))))
        elif sort==5:rows.sort(key=lambda r:(fresh_live(r) is not True,-_core.heat_trend(r)['score'],-_core.heat_value(r.get('viewers'))))
        else:rows.sort(key=lambda r:(0 if fresh_live(r) is True else 1 if fresh_live(r) is False else 2,-r['followers'],r['name']))

    def offwall(self,limit=32):
        limit=max(0,min(int(limit),32))
        if not limit:return []
        if self.closing or self.blocked or not self.scan:return []
        host=self.context.window
        pip=getattr(host,'picture_in_picture',None)
        tiles=list(host.wall.tiles)+list(getattr(pip,'parallel_tiles',[]))+list(getattr(pip,'moved_tiles',[]))
        seen={str((getattr(t,'room',None) or {}).get('room_id') or '') for t in tiles}
        now=time.time()
        mode=self.sort.currentIndex()
        cache=getattr(self,'_rank_cache',None)
        if cache is None or cache[0]!=mode or not 0<=now-cache[1]<5:
            rows=[r for r in self.entries.values() if r.get('live') is True and str(r['room']).isdigit()]
            self.sort_rows(rows)
            self._rank_cache=(mode,now,rows)
        result=[]
        for r in self._rank_cache[2]:
            if fresh_live(r,now) is not True:continue
            rid=str(r['room'])
            if rid in seen:continue
            seen.add(rid)
            value=_core.concurrent(r,now)
            result.append(dict(room=rid,name=r['name'],viewers=r.get('viewers',''),online=value if value>=0 else None))
            if len(result)==limit:break
        return result

    def queue_search(self,text):
        self.clear_search.setEnabled(bool(text))
        if text:self.search_timer.start(110)
        else:self.apply_search()
    def apply_search(self):
        self.search_timer.stop()
        self.render(search_only=not self._dirty_table)
    def render(self,*_,search_only=False):
        if self.closing:return
        self._dirty_table=False
        selected={r['uid'] for r in self.selected()} if hasattr(self,'table') else set()
        self.search_timer.stop()
        mode=self.filter.currentIndex();terms=self.search.text().casefold().split()
        now=time.time()
        rows=[]
        for r in self.entries.values():
            if terms:
                text=' '.join((r['name'],r['uid'],r['room'],r['title'])).casefold()
                if any(term not in text for term in terms):continue
            l=fresh_live(r,now) if 1<=mode<=3 else None
            if mode==1 and l is not True:continue
            if mode==2 and l is not False:continue
            if mode==3 and (l is not None or not r['room']):continue
            if mode==4 and r['uid'] not in self.followed:continue
            if mode==5 and r['room']:continue
            if mode==6 and r['uid'] not in selected:continue
            rows.append(r)
        self.sort_rows(rows)
        from PySide6.QtCore import QItemSelection,QItemSelectionModel
        selection=self.table.selectionModel()
        with QSignalBlocker(selection):
            self.model.replace(rows)
            if selected:
                ranges=QItemSelection()
                start=None
                for i in range(len(rows)+1):
                    if i<len(rows) and rows[i]['uid'] in selected:
                        if start is None:start=i
                    elif start is not None:
                        ranges.select(self.model.index(start,0),self.model.index(i-1,len(Model.COLS)-1))
                        start=None
                selection.select(ranges,QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.update_detail()
        if not search_only:self.refresh_summary()
    def sync_follows(self):
        shared=getattr(self.owner,'follows_token',None) is not None
        self.follow_due=float('inf') if shared else time.monotonic()+2
        if self.closing:return
        sidebar=getattr(self.context.window,'sidebar',None)
        try:
            rows=self.context.rooms.follows() if shared else sidebar.rooms()
            uids={uid for r in rows if r and r.get('platform','bilibili')=='bilibili'
                  for uid in self._rooms.get(str(r.get('room_id')),())}
        except (AttributeError,RuntimeError,TypeError):return
        if uids!=self.followed:
            self.followed=uids
            if hasattr(self,'table'):self.data_changed()
    def follow_clicked(self,index):
        if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):return
        if index.isValid() and index.column()==7:self.follow_selected(rows=[self.model.rows[index.row()]])
    def follow_selected(self,*_,rows=None):
        if rows is None:rows=self.selected()
        if not rows:self.message.setText('请先选中要关注的主播');return
        try:
            msg=self.follow_new(rows)
        except (AttributeError,RuntimeError,TypeError,ValueError,KeyError):
            msg='DD 导入未确认，请检查默认关注列表'
        self.message.setText(msg)
    def follow_new(self,rows):
        host=self.context.window
        sidebar=getattr(host,'sidebar',None)
        submit=getattr(host,'_import_selected_follows',None)
        if not callable(submit) or not callable(getattr(sidebar,'default_folder',None)):
            return '当前 DD 缺少默认关注接口'
        self.sync_follows()
        rooms={}
        for r in rows:
            rid=str(r['room'] or '')
            if not rid or r['uid'] in self.followed:continue
            rooms[rid]=dict(room_id=rid,uid=r['uid'],uname=r['name'],title=r['title'],
                            platform='bilibili',live=fresh_live(r))
        missing=sum(not r['room'] for r in rows)
        extra=f' · {missing} 位暂无房间，已跳过' if missing else ''
        if not rooms:return '暂无直播间，无法关注' if len(rows)==missing else '已关注，请在 DD 关注列表中管理'+extra
        if getattr(host,'_follow_import_timer',None) is not None:
            return 'DD 正在导入关注，请稍后重试'
        folder=sidebar.default_folder()
        if not folder or not folder.get('id'):return '未找到 DD 默认关注分组'
        submit(list(rooms.values()),folder_id=folder['id'],pending_count=0,on_complete=lambda *_:self.sync_follows())
        return f'已提交 {len(rooms)} 个房间到 DD 默认关注'+extra
    def copy_rooms(self):
        rooms=list(dict.fromkeys(r['room'] for r in self.selected() if r['room']))
        if rooms:QApplication.clipboard().setText(' '.join(rooms));self.message.setText(f'已复制 {len(rooms)} 个房间号。')
    def open_room(self):
        rows=self.selected()
        if rows:
            r=rows[0];url='https://live.bilibili.com/'+r['room'] if r['room'] else 'https://space.bilibili.com/'+r['uid']
            QDesktopServices.openUrl(QUrl(url))
    def double_click(self,index):
        if index.column() not in (7,10,11):self.open_room()
    def add_wall(self):
        rows=self.selected()
        by_room={r['room']:r for r in rows if r['room']}
        if not by_room:
            self.message.setText('请选择要上墙的主播。');return
        if len(by_room)>16:
            self.message.setText('DD 监控室最多支持16路；请将本次选择缩减到16位以内。');return
        host=self.context.window
        place=getattr(host,'_place_live_notice_rooms',None)
        rooms=[{'room_id':r['room'],'uname':r['name'],'title':r['title'],'live':fresh_live(r),'platform':'bilibili'} for r in by_room.values()]
        if callable(place):
            # Host's standard placement protocol: fill visible vacancies first;
            # if insufficient, let the user choose replacement targets or Esc.
            self.hide_panel()
            place(rooms)
            self.message.setText(f'已提交 {len(rooms)} 个房间，空位不足时请点击画面指定替换位置，Esc取消。')
        else:
            add=getattr(host,'add_to_wall',None)
            if not callable(add):self.copy_rooms();self.message.setText('本体接口不可用，已复制房号。');return
            count=0
            for room in rooms:
                rid=room['room_id'];find=getattr(host,'_tile_of',lambda _:None)
                if find(rid) is None:add(room,empty_only=True)
                if find(rid) is not None:count+=1
            self.message.setText(f'{count}/{len(rooms)} 个房间已在画面墙；其余未放入，不覆盖正在看的直播。')
    def shutdown(self):
        if self.layout_timer.isActive():self.save_columns()
        self.closing=True;self.scan=False;self.stop_event.set();self.tick.stop()
        self.disconnect_status()
        self.persist()
        self._saves.put(None)
        self._writer.join()
        if self.worker and self.worker.is_alive():self.worker.join(timeout=0.5)
        if self.dialog is not None:
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog=None
        else:self.deleteLater()


class ExistingReplayBridge:
    """Expose the host's ALREADY active instant RAM buffers in wall history.
    Never start, configure, export or fetch a media stream. Auto sources are
    absent during the native capture planner, so they cannot initiate a tap.
    """
    def __init__(self, context, wall):
        from ddm.wall_replay import _ReplaySource
        from ddm.wall_replay_settings import cache_minutes, use_memory
        self.context=context;self.wall=wall;self.memory=wall.memory;self.auto={}
        self.source_type=_ReplaySource;self.cache_minutes=cache_minutes;self.use_memory=use_memory
        self.original_sync=self.memory.sync
        self.original_storage=wall.sync_storage
        self.original_configure=wall.configure
        self.memory.sync=self.sync
        wall.sync_storage=self.storage
        wall.configure=self.configure
    def enabled(self):
        return bool(self.context.setting('auto_replay',True)) and bool(self.wall._ram)
    def storage(self):
        # Never let automatically exposed RAM sources turn into disk recorders.
        if not self.enabled() or not self.use_memory(self.wall.host.settings):
            self.clear()
        return self.original_storage()
    def configure(self,durations,**kw):
        # A deliberate native picker confirmation remains a manual selection.
        # Do not discard its choices or change its selected duration.
        for rid in list(self.auto):
            if rid in durations:self.auto.pop(rid,None)
        return self.original_configure(durations,**kw)
    def clear(self):
        for rid,source in tuple(self.auto.items()):
            if self.wall.sources.get(rid) is source:self.wall._remove(rid)
        self.auto.clear()
    def sync(self,rooms):
        # Strip ONLY our sources while the real native planner runs.
        old={}
        for rid,source in tuple(self.auto.items()):
            if self.wall.sources.get(rid) is source:
                old[rid]=self.wall.sources.pop(rid)
        self.auto.clear()
        try:
            pending=self.original_sync(rooms)
        except Exception:
            for rid in old:self.wall._close_review(rid)
            raise
        # Native instant caches already exist by the time we add a UI source.
        # No source is added for unbuffered, nonplaying, disk or off-wall rooms.
        if self.enabled():
            default=self.cache_minutes(self.wall.host.settings.get('recording_replay_minutes'))
            duration=getattr(self.wall,'instant_minutes',None)
            for rid,tile in rooms.items():
                if rid not in self.memory.instant or rid in self.wall.sources:continue
                cache=self.memory.caches.get(rid)
                if cache is None or not tile.room.get('live'):continue
                attached=(cache.player is not None and self.wall.host.players.get(tile) is cache.player
                          and getattr(cache.player,'play_session',None)==cache.session)
                # CE retains the published cache when detaching an input for
                # a smooth quality switch. Keep only an already exposed source.
                if not attached and not (rid in old and callable(duration) and cache.player is None
                                         and getattr(cache,'capture',None) is not None):continue
                minutes=duration(rid) if callable(duration) else default
                source=old.pop(rid,None)
                if source is None:source=self.source_type(dict(tile.room),minutes)
                if source.minutes!=minutes:
                    view=getattr(self.wall,'_reviews',{}).get(rid)
                    if view is not None:view.set_limit(minutes*60)
                source.minutes=minutes
                self.wall.sources[rid]=source;self.auto[rid]=source
        for rid in old:
            self.wall._close_review(rid)
        return pending
    def close(self):
        self.clear()
        self.memory.sync=self.original_sync
        self.wall.sync_storage=self.original_storage
        self.wall.configure=self.original_configure

class VupRadarPlugin(api.Plugin):
    def on_load(self, context):
        self.context=context;self.panel=None;self.button=None;self.pending_events=[];self.replay_bridge=None;self.replay_timer=None
        if context.window is None:context.log('VUP 雷达：无界面宿主');return
        self.button=QToolButton(context.window);self.button.setText('VUP 雷达')
        ui.bind_icon(self.button,self.context.window,radar_icon);self.button.setToolTip('虚拟主播开播状态监控')
        self.button.setCheckable(True);self.button.clicked.connect(self.toggle_panel)
        if not context.register_workspace_control('vup_radar',self.button,priority=30):
            self.button.deleteLater();self.button=None
            context.log('VUP 雷达：本体无功能中心入口')
        else:
            context.log('VUP 雷达装载完成')
            # Some CE startup paths don't publish app.started; use an owned delayed start as well.
            QTimer.singleShot(1500,self.start_background_if_enabled)
            self.feed=lambda limit=32:self.panel.offwall(limit) if self.panel else []
            self.feed.audio_controls=True
            self.feed.status=self.feed_status
            self.feed.open_panel=self.open_radar
            self.feed.plan=self.plan
            self.feed.start_if_needed=self.start_background_if_enabled
            context.window._ddm_offwall_v1=self.feed
            self.follows_token=None
            if getattr(context,'supports',lambda _:False)('rooms'):
                try:self.follows_token=context.subscribe('follows.changed',self.on_event)
                except (RuntimeError,ValueError,AttributeError):pass
            original=getattr(context.window,'_on_stats_updated',None)
            if callable(original):
                def observe(*args,**kwargs):
                    result=original(*args,**kwargs)
                    stats=args[0] if args else kwargs.get('stats')
                    if self.panel and isinstance(stats,dict):self.panel.accept_stats(stats)
                    return result
                self.stats_hook=(original,observe)
                context.window._on_stats_updated=observe
            self.replay_timer=QTimer(context.window)
            self.replay_timer.setInterval(1000)
            self.replay_timer.timeout.connect(self.ensure_replay_bridge)
            self.replay_timer.start()
    def feed_status(self):
        if self.panel and self.panel.blocked:return '平台限制，请先在 VUP 雷达处理'
        if not self.panel or not self.panel.scan:return 'VUP 雷达监控未开启'
        return ''
    def open_radar(self):
        if self.panel:self.panel.show_panel()
        else:self.toggle_panel(True)
        self.set_checked(True)
    def plan(self,service):
        host=self.context.window
        audio=getattr(host,'_ddm_audio_v1',None)
        history=getattr(host,'_ddm_history_v1',None)
        cap=getattr(audio,'limit',None)
        if service=='history' and (cap is None or not getattr(history,'follow_audio',True)):cap=32
        if cap is None:cap=0
        return self.feed(cap)
    def ensure_replay_bridge(self):
        if self.button is None or getattr(self.context.window,'_closing',False):return
        if self.replay_bridge is not None:return
        wall=getattr(self.context.window,'wall_replay',None)
        if wall is None:return
        try:
            self.replay_bridge=ExistingReplayBridge(self.context,wall)
        except (ImportError,AttributeError,TypeError):
            self.context.log('VUP 雷达：回放桥接口不兼容，保留原生回放')
        if self.replay_timer is not None:self.replay_timer.stop()

    def toggle_panel(self,checked):
        if self.panel is None:
            self.panel=Radar(self)
            for event in self.pending_events:self.panel.event_queue.put(event)
            self.pending_events.clear()
        if self.panel.isVisible():self.panel.hide_panel()
        else:self.panel.show_panel();self.set_checked(True)
    def set_checked(self,on):
        if self.button:self.button.setChecked(on)
    def set_running(self,on):
        if self.button:
            self.button.setProperty('workspaceRunning',bool(on));self.button.update()
    def start_background_if_enabled(self):
        if self.panel is not None or self.button is None:return
        host=self.context.window
        history=getattr(host,'_ddm_history_v1',None)
        audio=getattr(host,'_ddm_audio_v1',None)
        needs_history=(getattr(history,'enabled',False) and getattr(history,'offwall',False)
                       and (not audio or not getattr(history,'follow_audio',True)))
        if not (self.context.setting('auto_wall',True) or getattr(audio,'enabled',False) or needs_history):return
        if getattr(self.context.window,'_closing',False):return
        self.panel=Radar(self)
        for event in self.pending_events:self.panel.event_queue.put(event)
        self.pending_events.clear()
        if not self.panel.blocked:self.panel.set_scan(True)
        self.panel.first_open=False
    def on_event(self,event,payload):
        # Only confirmed host transitions. A stopped player is not an offline room.
        if event=='follows.changed':
            if self.panel:self.panel.sync_follows()
            return
        if event=='settings.changed' and self.panel:
            self.panel.refresh_monitor()
            return
        if event=='app.started':
            self.start_background_if_enabled()
            return
        if event not in ('room.live','room.offline') or not isinstance(payload,dict):return
        room=payload.get('room')
        if not isinstance(room,dict):return
        rid=_core.safe_id(room.get('room_id'))
        if not rid:return
        info={'name':str(room.get('uname') or ''),'title':str(room.get('title') or ''),'start':room.get('live_start_ts',0)}
        record=(rid,event=='room.live',info,time.time())
        if self.panel:self.panel.event_queue.put(record)
        else:
            self.pending_events.append(record)
            self.pending_events=self.pending_events[-256:]
    def on_unload(self):
        if getattr(self,'follows_token',None) is not None:
            self.context.unsubscribe(self.follows_token)
            self.follows_token=None
        if hasattr(self,'stats_hook') and getattr(self.context.window,'_on_stats_updated',None) is self.stats_hook[1]:
            self.context.window._on_stats_updated=self.stats_hook[0]
        if hasattr(self,'feed') and getattr(self.context.window,'_ddm_offwall_v1',None) is self.feed:
            del self.context.window._ddm_offwall_v1
        if getattr(self,'replay_timer',None) is not None:
            self.replay_timer.stop();self.replay_timer.deleteLater();self.replay_timer=None
        if getattr(self,'replay_bridge',None) is not None:
            self.replay_bridge.close();self.replay_bridge=None
        if self.panel:self.panel.shutdown();self.panel=None
        if self.button:self.context.unregister_workspace_control('vup_radar');self.button=None
plugin=VupRadarPlugin()

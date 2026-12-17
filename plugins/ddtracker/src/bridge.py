"""CE 主线程适配器。只传递侧栏快照与当前登录代次，工作进程拥有采集连接。"""
from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import time

from PySide6.QtCore import QObject, QEvent, QTimer, QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QToolButton
from ddm import plugins as api
from .rooms import host_rooms


def root_path(entry):
    # CE 将 plugins_user 随数据目录迁移；下划线目录不被当作插件代码加载。
    return str(Path(entry).resolve().parent.parent / "_ddtracker")


class Tracker(api.Plugin):
    def __init__(self, entry):
        super().__init__()
        self.entry = entry
        self.bridge = None

    def on_load(self, context):
        if not callable(getattr(api, "worker_command", None)) or not hasattr(context, "show_workspace"):
            raise RuntimeError("请使用 DD监控室CE 1.1.2 或更新版本")
        self.bridge = Bridge(context, self.entry)
        self.bridge.install()

    def on_event(self, event, payload):
        if self.bridge is None:
            return
        if event == "app.started":
            self.bridge.start()
        elif event == "app.closing":
            self.bridge.stop()
        elif event in ("account.changed", "account.credentials_updated") and payload.get("platform") == "bilibili":
            self.bridge.sync()

    def on_unload(self):
        if self.bridge is not None:
            self.bridge.dispose()
            self.bridge = None

    def tile_actions(self, tile):
        bridge = self.bridge
        if not bridge:
            return []
        valid = host_rooms([dict(getattr(tile, "room", {}) or {})])
        if not valid:
            return []
        rid = next(iter(valid))
        if rid not in bridge.rooms:
            return []
        return [("DD轨迹 · 查看我的互动", lambda: bridge.open(rid))]


class Bridge(QObject):
    def __init__(self, context, entry):
        super().__init__(context.window)
        self.ctx = context
        self.entry = entry
        self.button = QToolButton()
        self.button.setText("DD轨迹")
        self.button.setToolTip("DD轨迹 · 互动记录与消费报告")
        self.button.setIcon(QIcon(str(Path(entry).with_name("icon.png"))))
        self.button.setCheckable(True)
        self.button.clicked.connect(self.toggle)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.sync)
        self.page = None
        self.proc = None
        self.running = False
        self.paused = False
        self.rooms = {}
        self.key = None
        self.retry_at = self.last_seen = self.ping_at = 0
        self.failures = 0
        self.blocked = False
        self.root = root_path(entry)
        self.options = dict(split=64, refresh=3)
        data = context.setting("options", {})
        if isinstance(data, dict):
            for key, maximum in (("split", 1024), ("refresh", 60)):
                if isinstance(data.get(key), int) and 1 <= data[key] <= maximum:
                    self.options[key] = data[key]
        self.logs = deque(maxlen=180)
        self.seq = 0
        self.reset("等待监控室启动")

    def install(self):
        if not self.ctx.register_workspace_control("ddtracker", self.button, priority=25):
            raise RuntimeError("无法注册 DD轨迹功能入口")
        self.ctx.window.installEventFilter(self)

    def start(self):
        if os.environ.get("DDM_NO_SAVE"):
            self.reset("监控室处于无保存模式，未启动采集")
            return
        if not self.running:
            self.running = True
            self.timer.start()
            self.sync()

    def eventFilter(self, obj, ev):
        if self.running and obj is self.ctx.window:
            if ev.type() == QEvent.Hide and obj.isHidden():
                self.shutdown()
                self.key = None
                self.reset("已隐藏到托盘，采集已停止")
            elif ev.type() == QEvent.Show:
                QTimer.singleShot(0, self.sync)
        return False

    def toggle(self, checked):
        if checked:
            self.open()
        elif self.page is not None:
            self.page.close()

    def open(self, rid=0):
        if self.page is None:
            from .panel import Dashboard
            self.page = Dashboard(self)
        if not self.ctx.show_workspace(self.page, pause_wall_playback=False):
            self.button.setChecked(False)
            self.ctx.notify("请先关闭当前功能页，再打开 DD轨迹")
            return
        self.button.setChecked(True)
        self.sync()
        self.page.update_view()
        self.page.select_room(rid)
        self.query()

    def logging(self, msg):
        self.logs.append(datetime.now().strftime("%H:%M:%S") + "    " + msg)
        if self.page is not None and self.page.isVisible():
            self.page.show_logs()

    def reset(self, message):
        self.message = message
        self.account = {}
        self.directory = ""
        self.states = {}
        self.logs.clear()
        self.seq += 1
        self.previous_version = -1
        self.next_query = 0
        self.exporting = False
        self.blocked = False
        self.retry_at = self.failures = 0
        if self.page is not None:
            self.page.reset()
        self.update_view()

    def update_view(self):
        connected = list(self.states.values()).count("采集中")
        self.button.setProperty("workspaceRunning", bool(connected))
        self.button.update()
        if self.page is not None and self.page.isVisible():
            self.page.update_view()

    def sync(self):
        if not self.running or self.ctx.window.isHidden():
            return
        try:
            current = host_rooms(self.ctx.window.sidebar.rooms())
            snap = self.ctx.credentials("bilibili")
            creds = {k: snap.values.get(k, "") for k in ("SESSDATA", "buvid3")} if snap else {}
            key = (snap.generation, bool(creds["SESSDATA"])) if snap else (0, False)
        except Exception:
            self.shutdown()
            self.rooms = {}
            self.key = None
            self.reset("无法读取监控室房间或账号，已停止采集")
            return
        changed = current != self.rooms
        self.rooms = current
        if key != self.key:
            self.shutdown()
            self.key = key
            self.reset("正在验证 B 站账号…" if key[1] else "请先在监控室登录 B 站")
        if not key[1] or self.blocked:
            if changed:
                self.update_view()
            return
        now = time.monotonic()
        if self.proc is None:
            if now >= self.retry_at:
                self.launch(creds)
        else:
            if changed:
                self.push_rooms()
                self.update_view()
                self.query()
            if now-self.last_seen > 35:
                self.shutdown()
                self.retry("采集进程无响应")
            elif now-self.ping_at >= 8:
                self.send("ping")
                self.ping_at = now
            if now >= self.next_query and self.page is not None and self.page.isVisible():
                if self.page.version != self.previous_version or self.page.day != datetime.now().date():
                    self.query()

    def launch(self, creds):
        self.inbox = bytearray()
        self.message = "正在连接采集进程…"
        self.update_view()
        self.ping_at = self.last_seen = time.monotonic()
        cmd, args = api.worker_command(self.entry, "plugin")
        p = QProcess(self)
        self.proc = p
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONDONTWRITEBYTECODE", "1")
        p.setProcessEnvironment(env)
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(lambda: self.read(p))
        p.finished.connect(lambda *_: self.finished(p))
        p.errorOccurred.connect(lambda err: self.finished(p) if err == QProcess.FailedToStart else None)
        p.start(cmd, args)
        self.send("init", parent=os.getpid(), credentials=creds, rooms=list(self.rooms.values()),
                  paused=self.paused, root=self.root, split=self.options["split"])

    def retry(self, msg):
        self.failures += 1
        delay = min(120, 2 ** min(self.failures + 1, 7))
        self.retry_at = time.monotonic()+delay
        self.message = "%s，%s 秒后重试" % (msg, delay)
        self.logging(self.message)
        self.states = {}
        self.account = {}
        self.directory = ""
        self.seq += 1
        if self.page is not None:
            self.page.reset()
        self.exporting = False
        self.update_view()

    def finished(self, p):
        if self.proc is not p:
            return
        self.read(p)
        if self.proc is not p:
            return
        self.proc = None
        p.deleteLater()
        if self.running and not self.blocked:
            self.retry("采集进程已停止")

    def shutdown(self):
        p = self.proc
        if p is None:
            return
        self.send("stop")
        self.proc = None
        p.closeWriteChannel()
        if p.state() != QProcess.NotRunning and not p.waitForFinished(650):
            p.kill()
            p.waitForFinished(800)
        p.deleteLater()

    def stop(self):
        self.running = False
        self.timer.stop()
        self.shutdown()
        self.key = None

    def dispose(self):
        self.stop()
        self.ctx.window.removeEventFilter(self)
        if self.page is not None:
            self.page.close()
            self.page.deleteLater()
        self.ctx.unregister_workspace_control("ddtracker")
        self.deleteLater()

    def send(self, op, **data):
        if self.proc is not None:
            self.proc.write((json.dumps(dict(data, op=op), ensure_ascii=False) + "\n").encode("utf-8"))

    def query(self):
        if self.page is not None and self.account and self.page.isVisible():
            self.seq += 1
            self.next_query = time.monotonic() + self.options["refresh"]
            self.send("query", seq=self.seq, **self.page.filters())

    def push_rooms(self):
        self.send("sync", rooms=list(self.rooms.values()), paused=self.paused)

    def pause(self):
        self.paused = not self.paused
        self.push_rooms()
        self.update_view()

    def apply_settings(self, values):
        self.ctx.set_setting("options", values)
        restart = values["split"] != self.options["split"]
        self.options = values
        if restart or self.blocked:
            self.key = None
            self.sync()

    def refresh(self):
        if self.blocked or not self.proc:
            self.key = None
            self.sync()
        else:
            self.send("refresh")
            self.query()

    def read(self, p):
        if p is not self.proc:
            return
        self.inbox.extend(bytes(p.readAllStandardOutput()))
        while b"\n" in self.inbox and self.proc is p:
            raw, _, self.inbox = self.inbox.partition(b"\n")
            try:
                msg = json.loads(raw)
            except (UnicodeError, ValueError):
                continue
            if not isinstance(msg, dict) or "event" not in msg:
                continue
            self.last_seen = time.monotonic()
            self.handle(msg)

    def handle(self, msg):
        event = msg["event"]
        if event == "pong":
            return
        if event == "account":
            self.account = msg["account"]
            self.directory = msg["directory"]
            self.message = ""
            self.failures = 0
            self.query()
        elif event == "status":
            self.states = {int(k): v for k, v in msg["states"].items()}
            self.previous_version = msg["version"]
            self.paused = msg["paused"]
        elif event in ("expired", "blocked"):
            self.reset(msg["message"])
            self.blocked = True
            self.logging(self.message)
        elif event == "notice":
            self.message = msg["message"]
            self.logging(self.message)
        elif event == "rows":
            if self.page is not None and msg["seq"] == self.seq:
                self.page.results(msg["data"])
            return
        elif event == "duplicate":
            if self.page is not None:
                self.page.duplicate(msg["data"], msg["count"])
            return
        elif event == "report":
            self.exporting = False
            path = msg.get("path")
            if path and self.directory and Path(path).resolve().is_relative_to(
                    (Path(self.directory)/"reports").resolve()) and Path(path).suffix == ".html":
                self.logging("报告已生成 · " + path)
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                    self.ctx.notify("报告已生成，请在数据目录的 reports 中打开")
            else:
                self.ctx.notify(msg.get("message", "报告生成失败"))
        elif event in ("saved", "error", "log"):
            self.logging(msg["message"])
            if event != "log":
                self.ctx.notify(msg["message"])
                self.query()
            return
        self.update_view()

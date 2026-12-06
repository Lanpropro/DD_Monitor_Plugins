# -*- coding: utf-8 -*-
"""防息屏插件

DD监控室运行期间阻止 Windows 自动关闭显示器或进入睡眠，
软件退出后自动恢复系统原有的电源行为，不修改系统电源计划。

实现：在 GUI 线程调用 Windows API SetThreadExecutionState 申请
ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED 唤醒锁，主线程 QTimer 每分钟重申。
唤醒锁属于调用线程，宿主退出、线程结束时系统会自动释放；on_unload 中显式释放兜底。
非 Windows 平台只记录日志并跳过，不影响宿主运行。

线程边界：on_load / on_unload 由宿主在 GUI 线程调用；on_event 在事件派发线程
同步执行。因此关闭事件只做标记，定时器停止与锁释放留在 GUI 线程的 on_unload
完成，避免跨线程操作 QTimer，也避免释放到错误线程的唤醒锁。
"""
import ctypes

from PySide6.QtCore import QTimer

from ddm import plugins as api

ES_CONTINUOUS = 0x80000000
ES_DISPLAY_REQUIRED = 0x00000002
ES_SYSTEM_REQUIRED = 0x00000001
HOLD_FLAGS = ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED


class WakeGuardPlugin(api.Plugin):
    def __init__(self):
        super().__init__()
        self.name = "防息屏"
        self.description = "DD监控室运行期间阻止 Windows 自动息屏或睡眠，退出后自动恢复，不改系统电源设置"
        self.version = "1.0"
        self._context = None
        self._timer = None
        self._held = False
        self._closing = False

    @staticmethod
    def _supported():
        return hasattr(ctypes, "windll")

    def on_load(self, context):
        self._context = context
        self._closing = False
        if not self._supported():
            context.log("防息屏插件仅在 Windows 上生效，当前平台已跳过")
            return
        host = getattr(context, "window", None)
        if host is not None:
            self._timer = QTimer(host)
            self._timer.setInterval(60 * 1000)
            self._timer.timeout.connect(self._hold)
            self._timer.start()
        self._hold()
        context.log("防息屏插件已装载：运行期间将阻止系统自动息屏/睡眠")

    def _hold(self):
        if not self._supported() or self._closing:
            return
        try:
            prev = ctypes.windll.kernel32.SetThreadExecutionState(HOLD_FLAGS)
            if not prev:
                raise OSError("SetThreadExecutionState 返回 0")
            if not self._held:
                self._held = True
                if self._context is not None:
                    self._context.log("防息屏：已向系统申请保持唤醒")
        except Exception as exc:
            if self._context is not None:
                self._context.log("防息屏：申请保持唤醒失败 " + repr(exc))

    def _release(self):
        if not self._supported():
            self._held = False
            return
        if not self._held:
            return
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            if self._context is not None:
                self._context.log("防息屏：已恢复系统默认息屏行为")
        except Exception as exc:
            if self._context is not None:
                self._context.log("防息屏：恢复失败 " + repr(exc))
        finally:
            self._held = False

    def on_event(self, event, payload):
        if event == api.EVENT_CLOSING:
            # 事件派发线程：只做标记。定时器停止与释放留在 GUI 线程的 on_unload。
            self._closing = True

    def on_unload(self):
        self._closing = True
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
        self._release()


plugin = WakeGuardPlugin()

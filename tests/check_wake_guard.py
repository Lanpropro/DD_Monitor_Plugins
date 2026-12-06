# -*- coding: utf-8 -*-
"""防熄屏插件离线替身测试。

不依赖真实 PySide6、宿主或 Windows API：注入替身模块后加载 plugin.py，
检查装载申请、定时重申、关闭事件线程边界、卸载释放与幂等、非 Windows 跳过。

用法：
    python tests/check_wake_guard.py --plugin plugins/wake_guard/plugin.py
"""
import argparse
import ctypes
import importlib.util
import sys
import types
from pathlib import Path

ES_CONTINUOUS = 0x80000000
HOLD_FLAGS = ES_CONTINUOUS | 0x00000002 | 0x00000001
CLOSING = "app.closing"


class FakeSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self):
        for callback in list(self.callbacks):
            callback()


class FakeTimer:
    instances = []

    def __init__(self, parent=None):
        self.parent = parent
        self.interval = None
        self.timeout = FakeSignal()
        self.started = False
        self.stop_count = 0
        FakeTimer.instances.append(self)

    def setInterval(self, milliseconds):
        self.interval = milliseconds

    def start(self):
        self.started = True

    def stop(self):
        self.started = False
        self.stop_count += 1


class FakeKernel32:
    def __init__(self):
        self.calls = []
        self.result = 1

    def SetThreadExecutionState(self, flags):
        self.calls.append(flags)
        return self.result


class FakeContext:
    def __init__(self):
        self.logs = []
        self.window = object()

    def log(self, text):
        self.logs.append(text)


def install_stubs():
    """注入 PySide6 与 ddm.plugins 替身，返回需要恢复的模块表。"""
    pyside6 = types.ModuleType("PySide6")
    qtcore = types.ModuleType("PySide6.QtCore")
    qtcore.QTimer = FakeTimer
    pyside6.QtCore = qtcore

    ddm = types.ModuleType("ddm")
    plugins = types.ModuleType("ddm.plugins")

    class Plugin:
        def __init__(self):
            pass

    plugins.Plugin = Plugin
    plugins.PluginContext = object
    plugins.EVENT_CLOSING = CLOSING
    ddm.plugins = plugins

    names = ("PySide6", "PySide6.QtCore", "ddm", "ddm.plugins")
    saved = {name: sys.modules.get(name) for name in names}
    sys.modules["PySide6"] = pyside6
    sys.modules["PySide6.QtCore"] = qtcore
    sys.modules["ddm"] = ddm
    sys.modules["ddm.plugins"] = plugins
    return saved


def restore_stubs(saved):
    for name, value in saved.items():
        if value is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = value


def load_plugin(path):
    spec = importlib.util.spec_from_file_location("wake_guard_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plugin",
        default=str(Path(__file__).resolve().parents[1] / "plugins" / "wake_guard" / "plugin.py"),
        help="plugin.py 路径",
    )
    args = parser.parse_args()
    path = Path(args.plugin)
    check(path.is_file(), "plugin.py 存在: " + str(path))

    saved = install_stubs()
    try:
        kernel = FakeKernel32()
        had_windll = hasattr(ctypes, "windll")
        old_windll = getattr(ctypes, "windll", None)
        ctypes.windll = types.SimpleNamespace(kernel32=kernel)
        try:
            FakeTimer.instances.clear()
            module = load_plugin(path)
            check(module.plugin is not None, "模块级 plugin 实例存在")

            context = FakeContext()
            module.plugin.on_load(context)
            check(kernel.calls == [HOLD_FLAGS], "装载时申请显示与系统唤醒锁")
            timer = FakeTimer.instances[-1]
            check(timer.interval == 60000 and timer.started, "主线程定时器已启动")

            timer.timeout.emit()
            check(kernel.calls == [HOLD_FLAGS, HOLD_FLAGS], "定时器重申唤醒锁")

            before_calls = len(kernel.calls)
            before_stops = timer.stop_count
            module.plugin.on_event(CLOSING, None)
            check(
                len(kernel.calls) == before_calls and timer.stop_count == before_stops,
                "关闭事件只做标记，不在派发线程调用 API 或停止定时器",
            )

            module.plugin.on_unload()
            check(kernel.calls[-1] == ES_CONTINUOUS, "on_unload 在 GUI 线程释放唤醒锁")
            check(timer.stop_count == before_stops + 1, "on_unload 停止定时器")
            after_calls = len(kernel.calls)
            module.plugin.on_unload()
            check(len(kernel.calls) == after_calls, "重复卸载幂等")
        finally:
            if had_windll:
                ctypes.windll = old_windll
            else:
                del ctypes.windll

        if hasattr(ctypes, "windll"):
            del ctypes.windll
        other_module = load_plugin(path)
        other_context = FakeContext()
        other_module.plugin.on_load(other_context)
        check(
            any("当前平台已跳过" in line for line in other_context.logs),
            "非 Windows 平台安全跳过",
        )
    finally:
        restore_stubs(saved)

    print("ALL PASS")


if __name__ == "__main__":
    main()

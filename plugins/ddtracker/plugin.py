"""DD监控室CE 入口。GUI 加载和 --plugin-worker 两条路径互斥。"""
import os

if __package__:
    # CE 以独立相对导入包调用工作模块的 run()，不加载窗口及其他插件。
    def run():
        from .src.worker import run as start
        return start()
else:
    # PluginManager 按单文件导入，将本插件设为独立包，避免改动宿主 sys.path。
    __path__ = [os.path.dirname(os.path.abspath(__file__))]
    __package__ = __name__
    from .src.bridge import Tracker
    plugin = Tracker(__file__)

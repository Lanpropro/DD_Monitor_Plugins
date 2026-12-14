"""Chrome 式滚轮滚动：间隔扫描 + 滚动量累计（需求 3）。

QAbstractScrollArea 的原生滚轮处理是「一个 Wheel 事件 → 一次 setValue + 一次
布局/重绘」。滚轮惯性滚动时系统会以很高频率投递 Wheel，于是每个事件都要走
一遍 QScrollArea 的滚动、可见行测量、分页判定，GUI 线程被布局测量占满，肉眼
就是「滚一下卡一下」。

Wheel 先把滚动量累加进 ``_pending``。选片窗口按经过时间平滑移动，侧栏按输入节奏分步，
触控板像素输入、精细滚轮和关闭系统动画时直接应用本帧累计量。
Wheel 被 ``accept()`` + ``return True`` 吞掉，QAbstractScrollArea 内部装在
viewport 上的原生过滤器不会再执行一次，避免双重滚动。

与 ``MiddleDragScroller`` 共存：Qt 的事件过滤器按「后装先执行」调用。本模块
由 ``page._build_ui`` 在 ``MiddleDragScroller`` **之前**安装，因此调用顺序是
MiddleDragScroller → WheelScrollAccumulator → QAbstractScrollArea 内部过滤器：
中键 autoscroll 先收到 Wheel 并 ``_end()``（它返回 False，不吞事件），随后
本模块才累计并吞掉。另外 ``on_wheel`` 回调（page._cancel_autoscroll）作为
第二重保险，即使将来安装顺序被改动，滚轮也一定能结束中键 autoscroll。

动画开关使用宿主设置。
"""
from __future__ import annotations

from time import perf_counter
from typing import Callable

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QInputDevice, QWheelEvent
from PySide6.QtWidgets import QAbstractScrollArea, QApplication
from ddm import motion

#: 扫描间隔：约一帧（60fps ≈ 16.7ms）。
SCAN_INTERVAL_MS = 16
# 首次立即移动，普通一格在随后三个定时周期内到位。
NOTCH_FRAMES = 4
#: 单帧位移上限（像素）：一次猛甩的累计量超过它才分批，避免一帧跳一大段。
MAX_STEP_PER_FRAME = 240
#: 一个 notch（angleDelta=120）至少对应的像素数（Windows 默认 3 行×~20px）。
DEFAULT_NOTCH_PIXELS = 60.0
#: ``QApplication.wheelScrollLines()`` 不可用 / 为 0 时的行数。
DEFAULT_WHEEL_LINES = 3
#: 取不到 QFontMetrics 时的单行像素兜底。
DEFAULT_LINE_HEIGHT = 20
#: 不超过半个像素就收敛，避免尾数反复取整造成来回移动。
CONVERGE_EPSILON = 0.5


class WheelScrollAccumulator(QObject):
    """把 Wheel 事件累计成像素滚动量，按固定间隔扫描应用。

    :param area: 目标 ``QAbstractScrollArea``（过滤器装在它的 viewport 上）。
    :param on_wheel: 每次收到有效 Wheel 时调用的回调，用来结束中键 autoscroll。
    :param parent: QObject 父对象，缺省用 viewport（页面销毁时一起析构）。
    """

    _interval_ms = SCAN_INTERVAL_MS

    def __init__(
        self,
        area: QAbstractScrollArea,
        on_wheel: Callable[[], None] | None = None,
        parent: QObject | None = None,
        *,
        wheel_speed: Callable[[], int] | None = None,
        loading_more: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(parent if parent is not None else area.viewport())
        self._area = area
        self._viewport = area.viewport()
        self._on_wheel = on_wheel
        self._wheel_speed = wheel_speed
        self._loading_more = loading_more
        self._pending = 0.0
        self._frames_left = 1
        self._enabled = True
        self._installed = False
        self._frame = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._scan)
        # 装在 viewport 上：Qt 会把未被子控件接受的 Wheel 沿父链上溯，
        # 因此卡片上的滚轮同样会到达这里（Qt 平滑滚动的通行做法）。
        self._viewport.installEventFilter(self)
        area.verticalScrollBar().sliderPressed.connect(self.cancel)
        self._installed = True

    # ------------------------------------------------------------------ API
    def is_enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """关掉后 Wheel 直接放行（退回宿主原生滚动），并把累计量清零。"""
        self._enabled = bool(enabled)
        if not self._enabled:
            self.cancel()

    def cancel(self) -> None:
        """拖动滚动条或回到顶部时，立即让出滚动位置。"""
        self._timer.stop()
        self._pending = 0.0
        self._frames_left = 1

    def pending(self) -> float:
        """当前尚未应用的滚动量（像素，带符号）；测试/诊断可读取。"""
        return self._pending

    def is_scanning(self) -> bool:
        return self._timer.isActive()

    def flush(self) -> None:
        """页面隐藏 / 关闭 / 切视图前把剩余累计量一次性落定，不残留漂移。"""
        self._timer.stop()
        if not self._pending:
            return
        try:
            bar = self._area.verticalScrollBar()
        except RuntimeError:
            self._pending = 0.0
            return
        remaining = int(round(self._pending))
        self._pending = 0.0
        self._apply(bar, remaining)

    def shutdown(self) -> None:
        """摘掉过滤器、停表、丢弃累计量（页面销毁前调用，幂等）。"""
        self.cancel()
        if self._installed:
            self._installed = False
            try:
                self._viewport.removeEventFilter(self)
                self._area.verticalScrollBar().sliderPressed.disconnect(self.cancel)
            except (RuntimeError, TypeError):
                pass

    # ------------------------------------------------------------- wheel math
    @staticmethod
    def _notch_pixels() -> float:
        """一个 notch（120 度）对应多少像素：wheelScrollLines × 字体行高。"""
        getter = getattr(QApplication, "wheelScrollLines", None)
        lines = 0
        if callable(getter):
            try:
                lines = int(getter())
            except (TypeError, ValueError, RuntimeError):
                lines = 0
        if lines <= 0:
            lines = DEFAULT_WHEEL_LINES
        try:
            line_height = int(QApplication.fontMetrics().height())
        except (AttributeError, TypeError, ValueError, RuntimeError):
            line_height = DEFAULT_LINE_HEIGHT
        if line_height <= 0:
            line_height = DEFAULT_LINE_HEIGHT
        return max(DEFAULT_NOTCH_PIXELS, float(lines) * float(line_height))

    @classmethod
    def value_delta(cls, event: QWheelEvent) -> float:
        """Wheel → verticalScrollBar.value 的增量（像素，带符号）。

        Qt 约定：``angleDelta().y() > 0`` 是滚轮向上（远离用户），内容向上
        滚，scrollbar.value 应**减小**，故取负号。高分辨率触控板的
        ``pixelDelta()`` 用来给出更细的幅度，但方向一律以 angleDelta 为准
        （angleDelta 恒有且符号定义明确），避免个别平台 pixelDelta 反号时
        滚动方向颠倒；只有 angleDelta 缺失时才退回 ``-pixelDelta().y()``。
        """
        try:
            angle = int(event.angleDelta().y())
        except (AttributeError, TypeError, ValueError):
            angle = 0
        try:
            pixel = int(event.pixelDelta().y())
        except (AttributeError, TypeError, ValueError):
            pixel = 0
        if angle == 0 and pixel == 0:
            return 0.0
        if angle:
            sign = -1.0 if angle > 0 else 1.0
            if pixel:
                magnitude = abs(float(pixel))
            else:
                magnitude = abs(angle) / 120.0 * cls._notch_pixels()
            return sign * magnitude
        return -float(pixel)

    # -------------------------------------------------------------- internals
    @staticmethod
    def _apply(bar, step: int) -> int:
        """把 ``step`` 夹到滚动范围内应用，返回**实际生效**的 value 增量。"""
        if not step:
            return 0
        old = bar.value()
        target = max(bar.minimum(), min(bar.maximum(), old + step))
        if target == old:
            return 0
        bar.setValue(target)
        return bar.value() - old

    def _next_step(self, pending: float) -> int:
        step = pending / self._frames_left
        if self._frames_left > 1:
            # 125% / 150% / 175% 下半个物理像素的位移会使 Qt 整屏重绘。
            # 只对齐滚轮动画的中间帧，余量由末帧补齐，触控板仍按原值移动。
            unit = self._viewport.devicePixelRatioF().as_integer_ratio()[1]
            if 1 < unit <= 4 and abs(step) >= unit:
                step = round(step / unit) * unit
        self._frames_left = max(1, self._frames_left - 1)
        if abs(step) < 1.0:
            # 收尾：不足 1px 时一次补完，避免无限残留 0.x 像素。
            step = pending
        amount = int(round(step))
        return amount or (1 if pending > 0 else -1)

    def _scan(self) -> None:
        if not self._pending:
            self._timer.stop()
            return
        self._frame.start()
        try:
            bar = self._area.verticalScrollBar()
        except RuntimeError:
            self._pending = 0.0
            self._timer.stop()
            return
        amount = max(-MAX_STEP_PER_FRAME, min(MAX_STEP_PER_FRAME, self._next_step(self._pending)))
        applied = self._apply(bar, amount)
        self._pending -= applied
        if applied != amount and not (amount > 0 and self._loading_more and self._loading_more()):
            # 已到真正的边界。分页正在补卡时保留未走完的距离，下一帧继续。
            self._pending = 0.0
        if abs(self._pending) <= CONVERGE_EPSILON:
            self._pending = 0.0
        if not self._pending:
            self._timer.stop()
        elif not self._timer.isActive() or self._timer.interval() != self._interval_ms:
            self._timer.start(self._interval_ms)

    # --------------------------------------------------------------- filter
    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if not self._enabled:
            return False
        if event.type() != QEvent.Wheel or watched is not self._viewport:
            return False
        delta = self.value_delta(event)
        if not delta:
            # 纯横向滚轮 / 无有效增量：放行给宿主原生处理，不吞。
            return False
        if self._wheel_speed is not None and not event.pixelDelta().y():
            delta *= self._wheel_speed()
        # 滚轮出现即结束中键 autoscroll（见模块 docstring 的顺序说明）。
        if self._on_wheel is not None:
            try:
                self._on_wheel()
            except Exception:
                pass
        notch = not event.pixelDelta().y() and abs(event.angleDelta().y()) >= 120
        return self._queue(event, delta, NOTCH_FRAMES if notch and motion.enabled() else 1)

    def _queue(self, event, delta, frames):
        # 反向滚轮立即取消残余惯性（Chrome 语义）；同向则继续累计。
        if self._pending and ((delta > 0) != (self._pending > 0)):
            self._pending = 0.0
        self._pending += delta
        self._frames_left = frames
        if not self._timer.isActive():
            # 建卡和绘制可能已耗尽这一帧。只等剩余时间，空闲后的首批
            # 也排到下一轮事件循环，保留同批 Wheel 合并和反向取消。
            elapsed = self._frame.elapsed() if self._frame.isValid() else self._interval_ms
            self._timer.start(max(0, self._interval_ms - elapsed))
        try:
            event.accept()
        except (AttributeError, RuntimeError):
            pass
        # 返回 True：事件到此为止，QAbstractScrollArea 不会再 setValue 一次。
        return True


class GalleryWheelScroll(WheelScrollAccumulator):
    """选片窗口按时间叠加每格的位移，连滚时不重置前一个刻度的速度。"""

    _duration = .192

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._timer.setSingleShot(False)
        self._notches: list[tuple[float, float]] = []

    def _queue(self, event, delta, frames):
        if not self._timer.isActive():
            hz = self._viewport.screen().refreshRate()
            self._interval_ms = max(4, round(1000 / max(60, hz)))
        if frames == 1 or self._pending * delta <= 0:
            self._notches.clear()
        if frames > 1:
            self._notches.append((perf_counter(), delta))
        # 位移由时间曲线决定。超过单步上限或等候分页的余量无需再分四帧。
        return super()._queue(event, delta, 1)

    def _next_step(self, pending):
        if not self._notches:
            return super()._next_step(pending)
        # 首次即给出约半个 60 Hz 帧的反馈。累加每个刻度尚未到期的距离，
        # 再从实际余量扣除，绘制迟到和分数 DPI 取整都不会改变最终落点。
        now = perf_counter() + .008
        while self._notches and now - self._notches[0][0] >= self._duration:
            self._notches.pop(0)
        # 剩余量在起止点的斜率均为零，前段提速，后段缓慢收尾。
        remaining = 0.
        for start, distance in self._notches:
            t = (now - start) / self._duration
            remaining += distance * (1 - t) ** 4 * (1 + 4 * t)
        unit = self._viewport.devicePixelRatioF().as_integer_ratio()[1]
        if unit > 4:
            unit = 1
        if abs(remaining) <= unit / 2:
            return round(pending)
        return round((pending - remaining) / unit) * unit


class OrderWheelScroll(WheelScrollAccumulator):
    """关注栏只平滑无修饰键的竖直整格输入，其余交回 QListView。"""

    def __init__(self, view):
        super().__init__(view)
        # 在同一次滚动中保持计时节奏，避免每步绘制后重新计时产生额外等待。
        self._timer.setSingleShot(False)
        self._last_notch = QElapsedTimer()
        self._last_direction = 0

    def cancel(self):
        self._last_notch.invalidate()
        super().cancel()

    def eventFilter(self, watched, event):
        if not self._enabled or watched is not self._viewport or event.type() != QEvent.Wheel:
            return False
        angle = event.angleDelta()
        if (not event.pixelDelta().isNull() or angle.x() or not angle.y() or angle.y() % 120
                or event.phase() != Qt.NoScrollPhase or event.inverted()
                or event.device().type() == QInputDevice.DeviceType.TouchPad
                or event.source() != Qt.MouseEventNotSynthesized
                or event.modifiers() != Qt.NoModifier or event.buttons() != Qt.NoButton
                or self._area.feedback.dragging or not motion.enabled()):
            self.cancel()
            return False

        bar = self._area.verticalScrollBar()
        direction = -1 if angle.y() > 0 else 1
        distance = min(bar.pageStep(), abs(angle.y()) // 120 * bar.singleStep() * QApplication.wheelScrollLines())
        if (distance <= 0 or bar.isSliderDown()
                or bar.value() == (bar.maximum() if direction > 0 else bar.minimum())):
            self.cancel()
            return False
        # 首格及时到位。连续慢滚按两次输入的间隔分步，最多约 120 ms，避免停手后长距离滑行。
        frames = NOTCH_FRAMES
        if self._last_notch.isValid() and self._last_direction == direction:
            elapsed = self._last_notch.elapsed()
            if elapsed <= 160:
                frames = max(frames, min(8, round(elapsed / SCAN_INTERVAL_MS)))
        self._last_notch.start()
        self._last_direction = direction
        return self._queue(event, direction * distance, frames)

"""一个宿主会话、一个账号、一个 DD轨迹进程。仅使用继承的匿名管道。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import json
import os
import sqlite3
import threading
import time

from . import events as E, watch
from .library import Library
from .rooms import host_rooms


def send(kind, **data):
    packet = memoryview((json.dumps(dict(data, event=kind), ensure_ascii=False,
                                    allow_nan=False) + "\n").encode("utf-8"))
    while packet:
        try:
            n = os.write(1, packet[:32768])
            if not n:
                os._exit(0)
            packet = packet[n:]
        except OSError:
            os._exit(0)


def commands(loop, queue):
    # 不用 sys.stdin 缓冲锁，避免关闭时后台读线程阻塞解释器退出。
    buf = bytearray()
    try:
        while True:
            chunk = os.read(0, 32768)
            if not chunk:
                break
            buf.extend(chunk)
            while b"\n" in buf:
                raw, _, buf = buf.partition(b"\n")
                msg = json.loads(raw)
                loop.call_soon_threadsafe(queue.put_nowait, msg)
                if msg.get("op") == "stop":
                    return
            if len(buf) > 8*1024*1024:
                break
    except (OSError, ValueError, RuntimeError, AttributeError):
        pass
    finally:
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(queue.put_nowait, {"op": "stop"})
        # 即使分析线程正生成大报告，失去宿主也不允许变成常驻服务。
        time.sleep(2)
        os._exit(0)


def watch_parent(pid):
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    kernel.WaitForSingleObject.restype = w.DWORD
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        if kernel.WaitForSingleObject(handle, 0xffffffff) == 0:
            os._exit(0)


class Session:
    def __init__(self, init, output=send):
        self.options = init
        self.output = output
        self.library = None
        self.account = init["account"]
        self.rooms = {}
        self.background = set()
        self.active = True
        self.analysis = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tracker")
        self.query_task = None
        self.last_query = None
        self.exporting = False
        self.dirty = False

    def start(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        def done(future):
            self.background.discard(future)
            if not future.cancelled() and future.exception() is not None:
                self.output("error", message="后台任务异常 · " + type(future.exception()).__name__)
        task.add_done_callback(done)
        return task

    async def compute(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.analysis, fn, *args)

    def names(self):
        return {**self.library.names, **{rid: r["uname"] for rid, r in self.rooms.items()}}

    def record(self, data, receipt=None):
        try:
            event = E.local_event(data, self.account)
            if receipt:
                event["receipt"] = receipt
            room = self.rooms.get(event["room"], {})
            self.library.append(event, room.get("uname") or str(event["room"]))
            self.dirty = True
            if receipt:
                self.output("recorded", receipt=receipt)
        except (ValueError, KeyError, TypeError, OSError):
            self.output("error", message="写入失败，请检查账号、目录和磁盘空间")

    async def query(self):
        # 跳页和输入搜索期间只保留最后一个请求。
        while self.last_query is not None and self.active:
            request, self.last_query = self.last_query, None
            data = await self.compute(self.library.query, request, self.names())
            if self.last_query is None:
                self.output("rows", seq=request.get("seq"), data=data)

    async def export(self, msg):
        try:
            page = await self.compute(self.library.export, dict(self.account), self.names(),
                                      msg.get("period"), msg.get("value"))
            self.output("report", **page)
        except Exception as exc:
            self.output("report", message="生成报告失败 · " + type(exc).__name__)
        finally:
            self.exporting = False

    async def manual(self, msg):
        try:
            account = self.account
            event = E.manual_event(msg["data"], self.library.uid, account["uname"])
            rid = event["room"]
            if rid not in self.rooms:
                raise ValueError("只能补录关注列表或画面墙中的 B 站房间")
            if not msg.get("confirmed"):
                found = await self.compute(lambda: E.find_manual_duplicates(event, self.library.snapshot()))
                if found:
                    self.output("duplicate", data=msg["data"], count=len(found))
                    return
            if rid not in self.rooms or not self.active:
                raise ValueError("房间或账号已变更，未写入")
            self.library.append(event, self.rooms[rid]["uname"])
            self.output("status", version=len(self.library.raw))
            self.output("saved", message="已保存补录")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            self.output("error", message=str(exc) if isinstance(exc, ValueError) else "补录信息无效")
        except OSError:
            self.output("error", message="补录失败，请检查磁盘空间与目录权限")

    def handle(self, msg):
        op = msg.get("op")
        if op == "sync":
            self.rooms = host_rooms(msg["rooms"])
        elif self.library and op == "watch":
            try:
                watch.save(self.library.directory, msg["rows"])
            except (sqlite3.Error, OSError, OverflowError):
                self.output("error", message="观看时长写入失败，请检查数据目录和磁盘空间")
        elif op == "local":
            self.record(msg["data"], msg.get("receipt"))
        elif op == "ping":
            self.output("pong")
        elif self.library and op == "query":
            self.last_query = msg
            if not self.query_task or self.query_task.done():
                self.query_task = self.start(self.query())
        elif self.library and op == "manual":
            self.start(self.manual(msg))
        elif self.library and op == "report" and not self.exporting:
            self.exporting = True
            self.start(self.export(msg))

    async def serve(self, queue):
        self.rooms = host_rooms(self.options["rooms"])
        try:
            self.library = await self.compute(Library, self.options["root"], self.account["uid"],
                                              self.options.get("split", 64))
        except (ValueError, OSError, RuntimeError) as exc:
            self.output("blocked", message=str(exc) if isinstance(exc, RuntimeError)
                        else "无法打开数据目录，请检查路径、权限及磁盘空间")
            return
        if self.library.bad_lines:
            self.output("log", message="忽略 %d 条不完整记录，原文件已保留" % self.library.bad_lines)
        # A crash between append and acknowledgement must not duplicate a payment.
        pending = set(self.options.get("pending", ()))
        stored = pending.intersection(row.get("receipt") for row in self.library.raw) if pending else set()
        self.output("account", account=self.account, directory=str(self.library.directory), stored=list(stored))
        self.output("status", version=len(self.library.raw))
        while True:
            msg = await queue.get()
            if msg.get("op") == "stop":
                break
            self.handle(msg)
            if self.dirty:
                self.dirty = False
                self.output("status", version=len(self.library.raw))

    async def close(self):
        self.active = False
        tasks = list(self.background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.library:
            self.library.close()
        self.analysis.shutdown(wait=False, cancel_futures=True)


async def main():
    queue = asyncio.Queue()
    threading.Thread(target=commands, args=(asyncio.get_running_loop(), queue), daemon=True).start()
    init = await asyncio.wait_for(queue.get(), 15)
    if init.get("op") != "init" or init.get("parent") != os.getppid():
        return
    threading.Thread(target=watch_parent, args=(init["parent"],), daemon=True).start()
    if not init.get("account", {}).get("uid"):
        send("expired", message="请先登录监控室的 B 站账号")
        return
    session = Session(init)
    try:
        await session.serve(queue)
    finally:
        await session.close()


def run():
    try:
        asyncio.run(main())
    except Exception as exc:
        send("error", message="采集进程异常 · " + type(exc).__name__)
        return 1
    return 0

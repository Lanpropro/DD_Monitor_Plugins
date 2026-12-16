"""一个宿主会话、一个账号、一个 DD轨迹进程。仅使用继承的匿名管道。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import json
import os
import threading
import time

from . import collector as C
from . import events as E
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
    def __init__(self, init, bili, output=send):
        self.options = init
        self.bili = bili
        self.output = output
        self.library = None
        self.account = {}
        self.rooms = {}
        self.states = {}
        self.watchers = {}
        self.background = set()
        self.active = True
        self.paused = bool(init.get("paused"))
        self.expires = asyncio.Event()
        self.refresh = asyncio.Event()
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

    def update(self, rows, paused=False):
        self.paused = paused
        self.rooms = host_rooms(rows)
        self.reconcile()
        self.dirty = True

    def reconcile(self):
        wanted = {rid for rid, r in self.rooms.items() if r["live"] is True or
                  (r["live"] is None and rid in self.watchers)}
        if not self.active or self.paused or not self.library or self.expires.is_set():
            wanted.clear()
        for rid in set(self.watchers) - wanted:
            self.watchers.pop(rid).cancel()
            self.states.pop(rid, None)
            self.output("log", message="房间 %d 已停止采集" % rid)
        for rid in sorted(wanted - set(self.watchers)):
            self.states[rid] = "等待连接"
            self.watchers[rid] = self.start(self.subscribe(rid))
        self.publish_status()

    def publish_status(self):
        self.output("status", states=self.states.copy(), paused=self.paused,
                    version=len(self.library.raw) if self.library else 0)

    async def subscribe(self, rid):
        owner = asyncio.current_task()
        def valid():
            return (self.active and not self.paused and not self.expires.is_set()
                    and rid in self.rooms and self.watchers.get(rid) is owner)

        def status(message):
            if valid():
                self.states[rid] = message
                self.output("log", message="房间 %d · %s" % (rid, message))
                self.publish_status()

        def accept(e):
            if (not valid() or e.get("uid") != self.library.uid or e.get("room") != rid
                    or not e.get("cmd") or e["cmd"] == "GIFT_POPUP" or E._entry_dup(e)):
                return
            try:
                self.library.append(e, self.rooms[rid]["uname"])
                self.dirty = True
            except OSError:
                self.paused = True
                self.reconcile()
                self.output("error", message="无法追加记录，已暂停。请检查磁盘空间与目录权限。")
        await C.watch(self.bili, rid, status, accept, self.expires.set)

    async def verify(self):
        while self.active and not self.expires.is_set():
            self.refresh.clear()
            try:
                account = await self.bili.identity()
            except C.LoginExpired:
                self.expires.set()
                return
            except Exception as exc:
                delay = 300 if isinstance(exc, C.RetryLater) else 30
                self.output("notice", message="暂时无法验证账号，%d 秒后重试" % delay)
            else:
                avatar = account.pop("avatar", "")
                if self.library is None:
                    try:
                        self.library = await self.compute(Library, self.options["root"], account["uid"],
                                                          self.options.get("split", 64))
                    except (ValueError, OSError, RuntimeError) as exc:
                        self.output("blocked", message=str(exc) if isinstance(exc, RuntimeError)
                                    else "无法打开数据目录，请检查路径、权限及磁盘空间")
                        return
                    if self.library.bad_lines:
                        self.output("log", message="忽略 %d 条不完整记录，原文件已保留" % self.library.bad_lines)
                self.account.update(account)
                self.output("account", account=self.account, directory=str(self.library.directory))
                self.reconcile()
                try:
                    self.account.update(await self.bili.assets())
                except C.LoginExpired:
                    self.expires.set()
                    return
                except Exception:
                    self.output("log", message="未取得直播资产，采集不受影响")
                if avatar and not self.account.get("_avatar_data_uri"):
                    with suppress(Exception):
                        self.account["_avatar_data_uri"] = await self.bili.avatar(avatar)
                self.output("account", account=self.account, directory=str(self.library.directory))
                delay = 300
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.refresh.wait(), delay)

    async def query(self):
        # 跳页和输入搜索期间只保留最后一个请求。
        while self.last_query is not None and self.active:
            request, self.last_query = self.last_query, None
            data = await self.compute(self.library.query, request, self.names())
            if self.last_query is None:
                self.output("rows", seq=request.get("seq"), data=data)

    async def export(self, msg):
        try:
            path = await self.compute(self.library.export, dict(self.account), self.names(), msg.get("period"))
            self.output("report", path=path)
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
                raise ValueError("只能补录监控室已添加的 B 站房间")
            if not msg.get("confirmed"):
                found = await self.compute(lambda: E.find_manual_duplicates(event, self.library.snapshot()))
                if found:
                    self.output("duplicate", data=msg["data"], count=len(found))
                    return
            if rid not in self.rooms or self.expires.is_set() or not self.active:
                raise ValueError("房间或账号已变更，未写入")
            self.library.append(event, self.rooms[rid]["uname"])
            self.output("saved", message="已保存补录")
            self.dirty = True
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            self.output("error", message=str(exc) if isinstance(exc, ValueError) else "补录信息无效")
        except OSError:
            self.output("error", message="补录失败，请检查磁盘空间与目录权限")

    def handle(self, msg):
        op = msg.get("op")
        if op == "sync":
            self.update(msg["rooms"], bool(msg.get("paused")))
        elif op == "refresh":
            self.refresh.set()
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
        self.update(self.options["rooms"], self.paused)
        self.start(self.verify())
        while not self.expires.is_set():
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=0.45)
            except asyncio.TimeoutError:
                msg = {}
            if self.expires.is_set() or msg.get("op") == "stop":
                break
            self.handle(msg)
            if self.dirty and self.library:
                self.dirty = False
                self.publish_status()
        if self.expires.is_set():
            self.output("expired", message="B 站登录已失效，请在监控室重新登录")

    async def close(self):
        self.active = False
        tasks = list(self.background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.bili.close()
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
    if not init.get("credentials", {}).get("SESSDATA"):
        send("expired", message="请先登录监控室的 B 站账号")
        return
    session = Session(init, C.Bili(init.pop("credentials")))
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

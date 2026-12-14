# SPDX-License-Identifier: GPL-3.0-or-later
"""Kinoklip 的本地控制连接（src/app/live/LiveProtocol.h 的行式 JSON 协议）。

打轴台永远不读 Kinoklip 的播放头：它只用命令层（`title.add`、`clip.list` 之类）。
连不上时（Local Control 没开 / 没开窗口）一切照常，只是不能发布。

两端传输出口一致（行式 JSON），底层不同：

    Linux/macOS  AF_UNIX 套接字（`$XDG_RUNTIME_DIR` 或临时目录下的 .sock）
    Windows      Qt 的本地套接字就是命名管道（`\\\\.\\pipe\\<路径>`）
"""

from __future__ import annotations

from .i18n import T

import base64
import json
import os
import socket
import tempfile
import threading

PIPE_PREFIX = "\\\\.\\pipe\\"

# Windows 下 Kinoklip 用 Qt 的 QLocalServer：它把传入的名字直接挂到 \\.\pipe\ 后面，
# 名字里带的是 temp 目录的完整路径，因此要按候选逐个试。


def _windows() -> bool:
    return os.name == "nt"


def _user_id() -> int:
    """Kinoklip 的 socket 名里带用户 id；Windows 没有 getuid，那边固定是 0。"""
    if _windows():
        return 0
    return os.getuid()


def control_name() -> str:
    return "kinoklip-control-%d.sock" % _user_id()


def socket_path() -> str:
    """要显示的套接字地址：环境变量优先，其次是运行目录/临时目录。"""
    override = os.environ.get("KK_CONTROL_SOCKET")
    if override:
        return override
    if _windows():
        return os.path.join(tempfile.gettempdir(), control_name())
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = runtime if runtime and os.path.isdir(runtime) else tempfile.gettempdir()
    return os.path.join(base, control_name())


def socket_candidates(path: str | None = None) -> list:
    """逐个尝试的连接地址；Windows 是命名管道全名，其它平台只有一个。

    Qt 在 Windows 上把 `listen(name)` 的名字拼到 `\\\\.\\pipe\\` 后面，名字里的
    `/` 原样保留，所以既可能是带 temp 目录的全路径，也可能只是文件名（不同版本
    的 QStandardPaths 给的空目录不一样）。四种写法都试一遍，成本只是一次 open。
    """
    path = path or socket_path()
    if not _windows():
        return [path]
    slash = path.replace("\\", "/")
    if slash.startswith("//./pipe/") or path.startswith("\\\\"):
        return [path]                       # 已经带了管道前缀，不用再猜

    stem = slash.rsplit("/", 1)[-1]
    temp = tempfile.gettempdir().replace("\\", "/").rstrip("/")
    names = []
    for name in (slash, temp + "/" + stem, stem, stem.rsplit(".", 1)[0]):
        if name and name not in names:
            names.append(name)
    pipes = []
    for name in names:
        for variant in (name, name.replace("/", "\\")):
            pipe = PIPE_PREFIX + variant
            if pipe not in pipes:
                pipes.append(pipe)
    return pipes


class KinoError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.message = message


class _PipeFile:
    """命名管道上的行式读写（和 socket.makefile('rwb') 一个用法）。

    管道只能顺序读写，所以自己攒缓冲：读到换行为止，多出来的留给下一次。
    """

    READ_SIZE = 65536

    def __init__(self, path: str):
        self.path = path
        self._handle = open(path, "r+b", buffering=0)
        self._pending = b""

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = self._handle.write(view)
            if not written:
                raise OSError(T("写入失败"))
            view = view[written:]

    def flush(self) -> None:
        """无缓冲：write 已经进了管道，不用再刷。"""

    def readline(self) -> bytes:
        while b"\n" not in self._pending:
            chunk = self._handle.read(self.READ_SIZE)
            if not chunk:
                line, self._pending = self._pending, b""
                return line
            self._pending += chunk
        line, _, rest = self._pending.partition(b"\n")
        self._pending = rest
        return line + b"\n"

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass


class Kino:
    def __init__(self, path: str | None = None):
        self.path = path or socket_path()
        self._sock = None       # POSIX：socket 本体；Windows 一直是 None
        self._file = None       # 行读写对象（两端都有）
        self._next_id = 0
        self._lock = threading.RLock()
        self.hello: dict = {}

    # ---- 连接 ----
    def connect(self) -> tuple[bool, str]:
        if self._file is not None:
            return True, T("已连接")
        if _windows():
            return self._connect_pipe()
        return self._connect_unix()

    def _connect_unix(self) -> tuple[bool, str]:
        if not os.path.exists(self.path):
            return False, (T("找不到 Kinoklip 的控制套接字：%s\n"
                           "请在 Kinoklip 里打开 Preferences > System > Local Control，"
                           "并保持窗口开着。") % self.path)
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(20.0)
            sock.connect(self.path)
            file = sock.makefile("rwb")
        except OSError as error:
            return False, T("连接失败：%s") % error
        self._sock, self._file = sock, file
        ok, message = self._handshake()
        if not ok:
            self.close()
        return ok, message

    def _connect_pipe(self) -> tuple[bool, str]:
        tried = []
        for pipe in socket_candidates(self.path):
            try:
                file = _PipeFile(pipe)
            except OSError as error:
                tried.append("%s（%s）" % (pipe, error.strerror or error))
                continue
            self._file = file
            ok, message = self._handshake()
            if ok:
                return True, message
            tried.append("%s（%s）" % (pipe, message))
            self.close()
        return False, (T("连不上 Kinoklip 的控制管道。试过：\n%s\n"
                       "请在 Kinoklip 里打开 Preferences > System > Local Control，"
                       "并保持窗口开着；必要时用 KK_CONTROL_SOCKET 指定地址。")
                     % "\n".join("  " + item for item in tried))

    def _handshake(self) -> tuple[bool, str]:
        try:
            self._send({"op": "hello"})
            reply = self._read()
        except (OSError, ValueError) as error:
            return False, T("握手失败：%s") % error
        if reply.get("op") != "hello":
            return False, T("协议不对（不是 Kinoklip 的控制套接字）")
        self.hello = reply
        return True, T("已连接 %s %s（%s）") % (reply.get("app", "Kinoklip"),
                                          reply.get("version", ""),
                                          reply.get("name") or reply.get("project") or T("未命名工程"))

    def close(self) -> None:
        try:
            if self._file:
                self._file.close()
            if self._sock:
                self._sock.close()
        finally:
            self._file = self._sock = None

    @property
    def connected(self) -> bool:
        return self._file is not None

    # ---- 调用 ----
    def call(self, command: str, _args=None, _progress=None, **arguments) -> dict:
        return self._request(command, _args, _progress, arguments)[0]

    def call_with_image(self, command: str, _args=None, _progress=None, **arguments):
        """同 call，但把结果里的图片（PNG 字节）一起返回：(data, png|None)。"""
        return self._request(command, _args, _progress, arguments)

    def _request(self, command: str, _args, progress, arguments: dict):
        args = dict(_args or {})
        args.update(arguments)
        with self._lock:
            self._next_id += 1
            request = {"op": "call", "id": self._next_id, "command": command,
                       "arguments": args}
            try:
                self._send(request)
                while True:
                    reply = self._read()
                    if reply.get("op") == "progress":
                        if progress is not None:
                            progress(reply)
                        continue
                    if reply.get("op") != "result" or reply.get("id") != request["id"]:
                        raise KinoError("protocol", T("收到意外的消息：%r") % (reply.get("op"),))
                    if not reply.get("ok"):
                        raise KinoError(reply.get("errorCode") or "error",
                                        reply.get("error") or T("失败"))
                    image = None
                    raw = reply.get("image")
                    if raw:
                        try:
                            image = base64.b64decode(raw)
                        except (ValueError, TypeError):
                            image = None
                    return reply.get("data") or {}, image
            except (OSError, ValueError) as error:
                self.close()
                raise KinoError("connection", T("与 Kinoklip 的连接断了：%s") % error)

    # ---- 便捷 ----
    def version(self) -> dict:
        return self.call("version")

    def session_info(self) -> dict:
        return self.call("session.info")

    def frame(self, at: int, width: int = 640):
        """时间线某一帧的画面：(data, PNG 字节)。会走 background 渲染。"""
        return self.call_with_image("frame.view", at=int(at), width=int(width))

    def project_info(self) -> dict:
        return self.call("project.info")

    def track_list(self) -> list:
        return self.call("track.list").get("tracks", [])

    def video_tracks(self) -> list:
        return [t.get("track") for t in self.track_list() if t.get("type") == "video"]

    def clip_list(self, track: str | None = None) -> list:
        arguments = {"track": track} if track else {}
        return self.call("clip.list", **arguments).get("clips", [])

    def media_list(self) -> list:
        return self.call("media.list").get("media", [])

    # ---- 内部 ----
    def _send(self, message: dict) -> None:
        self._file.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        self._file.flush()

    def _read(self) -> dict:
        line = self._file.readline()
        if not line:
            raise ValueError(T("连接被对方关闭"))
        return json.loads(line.decode("utf-8"))

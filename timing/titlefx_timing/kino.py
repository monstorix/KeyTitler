# SPDX-License-Identifier: GPL-3.0-or-later
"""Kinoklip 的本地控制连接（src/app/live/LiveProtocol.h 的行式 JSON 协议）。

打轴台永远不读 Kinoklip 的播放头：它只用命令层（`title.add`、`clip.list` 之类）。
连不上时（Local Control 没开 / 没开窗口）一切照常，只是不能发布。
"""

from __future__ import annotations

from .i18n import T

import base64
import json
import os
import socket
import tempfile
import threading


class KinoError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.message = message


def socket_path() -> str:
    override = os.environ.get("KK_CONTROL_SOCKET")
    if override:
        return override
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = runtime if runtime and os.path.isdir(runtime) else tempfile.gettempdir()
    return os.path.join(base, "kinoklip-control-%d.sock" % os.getuid())


class Kino:
    def __init__(self, path: str | None = None):
        self.path = path or socket_path()
        self._sock = None
        self._file = None
        self._next_id = 0
        self._lock = threading.RLock()
        self.hello: dict = {}

    # ---- 连接 ----
    def connect(self) -> tuple[bool, str]:
        if self._sock is not None:
            return True, T("已连接")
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
        try:
            self._send({"op": "hello"})
            reply = self._read()
        except (OSError, ValueError) as error:
            self.close()
            return False, T("握手失败：%s") % error
        if reply.get("op") != "hello":
            self.close()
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
        return self._sock is not None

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

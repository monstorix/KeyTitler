# SPDX-License-Identifier: GPL-3.0-or-later
"""静帧预览：向 Kinoklip 要某一帧的画面（`frame.view`），在面板上显示。

`frame.view` 在 live 模式下是 background 命令（在工程快照上渲染，不挡窗口），
但一次调用仍要几十到几百毫秒，所以放在工作线程里跑；界面只收 PNG 字节。
"""

from __future__ import annotations

from .i18n import T

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy

from .kino import KinoError


class PreviewLabel(QLabel):
    """按面板大小等比缩放的画面（图片本身比面板大）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(180)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background:#181a1e;color:#8a8a92;border:1px solid #2a2d33;")
        self._image: QImage | None = None
        self.setText(T("预览：暂停或点击波形时取一帧"))

    def set_image(self, image: QImage) -> None:
        if image is None or image.isNull():
            return
        self._image = image
        self.setText("")
        self._rescale()

    def set_message(self, text: str) -> None:
        self._image = None
        self.setText(text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._image is None or self._image.isNull():
            return
        size = self.size()
        if size.width() < 8 or size.height() < 8:
            return
        pixmap = QPixmap.fromImage(
            self._image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        super().setPixmap(pixmap)


class Previewer(QObject):
    """一次只跑一个请求；期间来的新请求只保留最后一个。"""

    ready = Signal(int, bytes)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._kino = None
        self._busy = False
        self._pending: tuple | None = None
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True
        self._pending = None

    def request(self, kino, frame: int, width: int = 640) -> None:
        if self._stopped or kino is None:
            return
        self._kino = kino
        if self._busy:
            self._pending = (frame, width)
            return
        self._start(frame, width)

    def _start(self, frame: int, width: int) -> None:
        self._busy = True
        threading.Thread(target=self._work, args=(frame, width), daemon=True).start()

    def _work(self, frame: int, width: int) -> None:
        try:
            _data, png = self._kino.frame(frame, width)
            if not self._stopped:
                if png:
                    self.ready.emit(frame, png)
                else:
                    self.failed.emit(T("这一帧没有画面"))
        except KinoError as error:
            if not self._stopped:
                self.failed.emit(error.message)
        except Exception as error:  # 线程里不能把异常漏出去
            if not self._stopped:
                self.failed.emit(str(error))
        finally:
            pending, self._pending = self._pending, None
            self._busy = False
            if pending and not self._stopped:
                self._start(*pending)

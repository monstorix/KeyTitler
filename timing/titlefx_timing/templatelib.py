# SPDX-License-Identifier: GPL-3.0-or-later
"""模板库：缩略图网格 + 套用 / 另存 / 重命名 / 删除 / 导入导出。

缩略图不是截图，而是用与画布同一套绘制函数把模板渲染成图，
所以“库里看到的”和“套用后画布看到的”是同一份代码。
"""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout)

from . import doc as docmod
from . import template as tplmod
from .canvas import paint_element

THUMB = (176, 99)


def render_style(style_id: str, size: tuple = THUMB) -> QImage:
    """把样式渲染成缩略图：取字幕剪辑，按 16:9 画一层示例文字。"""
    width, height = size
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(Qt.black)
    template = tplmod.normalize(docmod.load_style(style_id))
    clip = tplmod.clip_by_role(template, "subtitle") or {}
    elements = tplmod.clip_elements(template, clip, only_enabled=False)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    scale = width / 1920.0
    # 底板先画：与画布、发布层序一致，不能让缩略图里底板盖住文字
    for element in sorted(elements, key=lambda item: item.get("role") != "plate"):
        paint_element(painter, (0, 0, width, height), scale, element)
    painter.end()
    return image


class TemplateLibrary(QDialog):
    def __init__(self, parent=None, current: str = ""):
        super().__init__(parent)
        self.setWindowTitle("模板库")
        self.setMinimumSize(720, 520)
        self.chosen = ""
        self.saved_template = ""
        self.note = ""
        self.current = current

        outer = QVBoxLayout(self)
        hint = QLabel("双击套用；用户模板可重命名/删除/导出。内置模板只读，可“另存为”副本再改。")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        self.grid = QListWidget(self)
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(*THUMB))
        self.grid.setGridSize(QSize(THUMB[0] + 28, THUMB[1] + 54))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setSpacing(10)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.itemDoubleClicked.connect(lambda _item: self._apply())
        outer.addWidget(self.grid, 1)

        row = QDialogButtonBox()
        apply_button = row.addButton("套用", QDialogButtonBox.AcceptRole)
        self.save_button = row.addButton("另存为…", QDialogButtonBox.ActionRole)
        self.rename_button = row.addButton("重命名", QDialogButtonBox.ActionRole)
        self.delete_button = row.addButton("删除", QDialogButtonBox.ActionRole)
        self.export_button = row.addButton("导出…", QDialogButtonBox.ActionRole)
        self.import_button = row.addButton("导入…", QDialogButtonBox.ActionRole)
        row.addButton("关闭", QDialogButtonBox.RejectRole)
        row.accepted.connect(self._apply)
        row.rejected.connect(self.reject)
        self.save_button.clicked.connect(self._save_current)
        self.rename_button.clicked.connect(self._rename)
        self.delete_button.clicked.connect(self._delete)
        self.export_button.clicked.connect(self._export)
        self.import_button.clicked.connect(self._import)
        outer.addWidget(row)
        self.grid.currentItemChanged.connect(self._refresh_buttons)
        self.reload()

    # ---- 列表 ----
    def reload(self, select: str = "") -> None:
        self.grid.clear()
        for style_id in docmod.style_ids():
            template = docmod.load_style(style_id)
            label = str(template.get("name") or style_id)
            builtin = not docmod.is_user_template(style_id)
            item = QListWidgetItem(QIcon(QPixmap.fromImage(render_style(style_id))),
                                   "%s%s" % (label, "" if builtin else " · 用户"))
            item.setData(Qt.UserRole, style_id)
            item.setData(Qt.UserRole + 1, builtin)
            item.setToolTip("%s（%s）" % (style_id, "内置" if builtin else "用户模板"))
            self.grid.addItem(item)
            if style_id == (select or self.current):
                self.grid.setCurrentItem(item)
        if self.grid.currentRow() < 0 and self.grid.count():
            self.grid.setCurrentRow(0)
        self._refresh_buttons()

    def _selected(self) -> str:
        item = self.grid.currentItem()
        return str(item.data(Qt.UserRole)) if item is not None else ""

    def _is_builtin(self) -> bool:
        item = self.grid.currentItem()
        return bool(item.data(Qt.UserRole + 1)) if item is not None else True

    def _refresh_buttons(self, *_args) -> None:
        builtin = self._is_builtin()
        self.rename_button.setEnabled(not builtin)
        self.delete_button.setEnabled(not builtin)

    # ---- 动作 ----
    def _apply(self) -> None:
        style_id = self._selected()
        if not style_id:
            return
        self.chosen = style_id
        self.accept()

    def _save_current(self) -> None:
        item = self.grid.currentItem()
        if item is None:
            return
        style_id = str(item.data(Qt.UserRole))
        name, ok = QInputDialog.getText(self, "另存为模板", "名称：",
                                        text="%s 副本" % item.text())
        if not ok or not name.strip():
            return
        template = docmod.load_style(style_id)
        new_id = docmod.unique_template_id(name.strip())
        docmod.save_template(template, new_id, name.strip())
        self.saved_template = new_id
        self.note = "已存为模板「%s」" % name.strip()
        self.reload(select=new_id)

    def _rename(self) -> None:
        style_id = self._selected()
        if not style_id or self._is_builtin():
            return
        template = docmod.load_style(style_id)
        name, ok = QInputDialog.getText(self, "重命名模板", "名称：",
                                        text=str(template.get("name") or style_id))
        if not ok or not name.strip():
            return
        docmod.rename_template(style_id, name.strip())
        self.note = "已重命名为「%s」" % name.strip()
        self.reload(select=style_id)

    def _delete(self) -> None:
        style_id = self._selected()
        if not style_id or self._is_builtin():
            return
        if QMessageBox.question(self, "删除模板", "删除「%s」？" % style_id) != QMessageBox.Yes:
            return
        docmod.delete_template(style_id)
        self.note = "已删除模板「%s」" % style_id
        self.reload()

    def _export(self) -> None:
        style_id = self._selected()
        if not style_id:
            return
        path, _filter = QFileDialog.getSaveFileName(self, "导出模板", "%s.json" % style_id,
                                                    "JSON (*.json)")
        if not path:
            return
        docmod.export_template(style_id, path)
        self.note = "已导出到 %s" % path

    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "导入模板", "", "JSON (*.json)")
        if not path or not os.path.isfile(path):
            return
        style_id = docmod.import_template(path)
        if not style_id:
            QMessageBox.warning(self, "导入失败", "这个文件不是有效的模板 JSON。")
            return
        self.note = "已导入模板「%s」" % style_id
        self.reload(select=style_id)

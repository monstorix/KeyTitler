# SPDX-License-Identifier: GPL-3.0-or-later
"""模板库：字幕样式与图文卡模板的统一入口。

缩略图不是截图，而是用与画布同一套绘制函数把模板渲染成图，
所以“库里看到的”和“套用后画布看到的”是同一份代码。

字幕模板双击套用到文档；图文卡模板双击新建一张卡；字幕模板还可以
“派生为图文卡”，继承版式、配色与底板，避免两套视觉各做一遍。
"""

from __future__ import annotations

from .i18n import T

import copy
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QVBoxLayout)

from . import doc as docmod
from . import template as tplmod
from .canvas import CanvasEditor, paint_element

THUMB = (176, 99)

USAGE_LABEL = {"subtitle": T("字幕"), "card": T("图文卡"), "nameplate": T("人名条")}
USAGE_CHOICES = (("subtitle", T("字幕模板")), ("card", T("图文卡模板")),
                 ("nameplate", T("人名条模板")))
DRIVER_LABEL = {"sequence": T("连续"), "single": T("单条"), "merged": T("合并")}

# 卡片预览的示例内容：库里的缩略图不该是一片空白。
CARD_SAMPLES = {
    "name": T("张三"),
    "reporter": T("记者：李四"),
    "title": T("标题示例"),
    "body": T("正文示例"),
    "credits": T("感谢收看\n制作名单"),
    "page_label": "1 / 3",
    "np-text": T("张三"),
}


def _sample_text(element: dict) -> str:
    name = str(element.get("id") or "")
    if name in CARD_SAMPLES:
        return CARD_SAMPLES[name]
    bind = str(element.get("bind") or "")
    if bind.endswith("speaker.name"):
        return CARD_SAMPLES["name"]
    if bind.endswith("speaker.title"):
        return T("职务")
    if bind == "cue.text":
        return CARD_SAMPLES["title"]
    return str(element.get("text") or "")


def render_style(style_id: str, size: tuple = THUMB) -> QImage:
    """把字幕样式渲染成缩略图：取字幕剪辑，按 16:9 画一层示例文字。"""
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


def render_card(card_id: str, size: tuple = THUMB) -> QImage:
    """把图文卡模板渲染成缩略图；文本元素用示例内容填充。"""
    width, height = size
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(Qt.black)
    template = docmod.load_card_template(card_id)
    clip = (tplmod.clip_by_role(template, "card") or
            (tplmod.clips(template) or [{}])[0])
    resolved = {element.get("id"): element for element in tplmod.resolve(template)}
    elements = []
    for source in tplmod.clip_elements(template, clip, only_enabled=False):
        element = dict(resolved.get(source.get("id"), source))
        if element.get("kind") == "text":
            element["text"] = _sample_text(element)
        elements.append(element)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    scale = width / 1920.0
    for element in sorted(elements, key=lambda item: item.get("role") != "plate"):
        paint_element(painter, (0, 0, width, height), scale, element)
    painter.end()
    return image


def render_template(entry: dict, size: tuple = THUMB) -> QImage:
    if entry.get("usage") == "card":
        return render_card(str(entry.get("id") or ""), size)
    return render_style(str(entry.get("id") or ""), size)


class NameplatePreviewDialog(QDialog):
    """独立预览一条人名条模板，确认后再套用到当前文档。"""

    def __init__(self, template: dict, name: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(T("人名条预览 · %s") % (name or T("模板")))
        self.setMinimumSize(720, 460)
        outer = QVBoxLayout(self)
        self.canvas = CanvasEditor(self)
        self.canvas.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.canvas.setFocusPolicy(Qt.NoFocus)
        self.canvas.set_lines([T("张三"), T("记者")])
        draft, clip_id = _preview_draft(template, "nameplate")
        self.canvas.set_template(draft, clip_id)
        outer.addWidget(self.canvas, 1)
        self.caption = QLabel(T("示例：张三 · 记者"), self)
        outer.addWidget(self.caption)
        row = QDialogButtonBox(self)
        row.addButton(T("套用"), QDialogButtonBox.AcceptRole)
        row.addButton(T("关闭"), QDialogButtonBox.RejectRole)
        row.accepted.connect(self.accept)
        row.rejected.connect(self.reject)
        outer.addWidget(row)


def _preview_draft(template: dict, role: str) -> tuple[dict, str]:
    """解析模板坐标并填入示例文字，供只读画布预览。"""
    draft = copy.deepcopy(template)
    resolved = {element.get("id"): element for element in tplmod.resolve(template)}
    clip = (tplmod.clip_by_role(draft, role) or
            (tplmod.clips(draft) or [{}])[0])
    elements = []
    for source in tplmod.clip_elements(draft, clip, only_enabled=False):
        element = dict(resolved.get(source.get("id"), source))
        if element.get("kind") == "text":
            element["text"] = _nameplate_sample(element)
        elements.append(element)
    draft["elements"] = elements
    return draft, str(clip.get("id") or "")


def _nameplate_sample(element: dict) -> str:
    bind = str(element.get("bind") or "")
    slot = element.get("slot")
    if isinstance(slot, dict):
        bind = str(slot.get("source") or bind)
    rid = ("%s %s" % (element.get("id") or "", element.get("role") or "")).lower()
    if bind.endswith(".title") or "title" in rid:
        return T("记者")
    if bind.endswith(".name") or bind.endswith("speaker") or "name" in rid:
        return T("张三")
    return str(element.get("text") or T("示例"))


class TemplateLibrary(QDialog):
    def __init__(self, parent=None, current: str = "", document=None, editor=None):
        super().__init__(parent)
        self.setWindowTitle(T("模板库"))
        self.setMinimumSize(760, 560)
        self.chosen = ""
        self.chosen_card = ""
        self.chosen_nameplate = ""
        self.saved_template = ""
        self.note = ""
        self.current = current
        self.document = document
        self.editor = editor

        outer = QVBoxLayout(self)
        self.usage_box = QComboBox()
        self.usage_box.addItem(T("全部模板"), "")
        self.usage_box.addItem(T("字幕模板"), "subtitle")
        self.usage_box.addItem(T("图文卡模板"), "card")
        self.usage_box.addItem(T("人名条模板"), "nameplate")
        self.usage_box.currentIndexChanged.connect(lambda _index: self.reload())
        self.driver_box = QComboBox()
        self.driver_box.addItem(T("全部驱动"), "")
        for key, label in DRIVER_LABEL.items():
            self.driver_box.addItem(label, key)
        self.driver_box.setToolTip(T("按模板的发布驱动筛选"))
        self.driver_box.currentIndexChanged.connect(lambda _index: self.reload())
        self.asset_box = QComboBox()
        self.asset_box.addItem(T("全部资产"), "")
        self.asset_box.addItem(T("程序化模板"), "procedural")
        self.asset_box.addItem(T("合成引用"), "composition")
        self.asset_box.currentIndexChanged.connect(lambda _index: self.reload())
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(T("用途：")))
        filter_row.addWidget(self.usage_box)
        filter_row.addWidget(QLabel(T("驱动：")))
        filter_row.addWidget(self.driver_box)
        filter_row.addWidget(QLabel(T("资产：")))
        filter_row.addWidget(self.asset_box)
        filter_row.addStretch(1)
        outer.addLayout(filter_row)

        self.grid = QListWidget(self)
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(*THUMB))
        self.grid.setGridSize(QSize(THUMB[0] + 28, THUMB[1] + 62))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setSpacing(10)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.itemDoubleClicked.connect(lambda _item: self._double_click())
        outer.addWidget(self.grid, 1)

        row = QDialogButtonBox()
        self.new_button = row.addButton(T("新建…"), QDialogButtonBox.ActionRole)
        self.preview_button = row.addButton(T("预览…"), QDialogButtonBox.ActionRole)
        self.apply_button = row.addButton(T("套用"), QDialogButtonBox.AcceptRole)
        self.edit_button = row.addButton(T("编辑…"), QDialogButtonBox.ActionRole)
        self.rename_button = row.addButton(T("重命名"), QDialogButtonBox.ActionRole)
        self.delete_button = row.addButton(T("删除"), QDialogButtonBox.ActionRole)
        self.convert_button = row.addButton(T("改为其他用途…"), QDialogButtonBox.ActionRole)
        self.export_button = row.addButton(T("导出…"), QDialogButtonBox.ActionRole)
        self.import_button = row.addButton(T("导入…"), QDialogButtonBox.ActionRole)
        row.addButton(T("关闭"), QDialogButtonBox.RejectRole)
        row.accepted.connect(self._apply)
        row.rejected.connect(self.reject)
        self.new_button.clicked.connect(self._new)
        self.preview_button.clicked.connect(self._preview)
        self.edit_button.clicked.connect(self._edit)
        self.rename_button.clicked.connect(self._rename)
        self.delete_button.clicked.connect(self._delete)
        self.convert_button.clicked.connect(self._convert)
        self.export_button.clicked.connect(self._export)
        self.import_button.clicked.connect(self._import)
        outer.addWidget(row)
        self.grid.currentItemChanged.connect(self._refresh_buttons)
        self.usage_box.setCurrentIndex(0)
        self.reload()

    # ---- 列表 ----
    def _usage_filter(self) -> str:
        return str(self.usage_box.currentData() or "")

    def _asset_filter(self) -> str:
        return str(self.asset_box.currentData() or "")

    def _driver_filter(self) -> str:
        return str(self.driver_box.currentData() or "")

    def reload(self, select: str = "") -> None:
        self.grid.clear()
        entries = docmod.template_entries(self._usage_filter() or None)
        driver = self._driver_filter()
        if driver:
            entries = [entry for entry in entries
                       if driver in (entry.get("driver") or [])]
        asset = self._asset_filter()
        if asset:
            entries = [entry for entry in entries if entry.get("asset") == asset]
        for entry in entries:
            drivers = "/".join(DRIVER_LABEL.get(key, key)
                               for key in (entry.get("driver") or []))
            label = "%s  [%s%s]" % (
                entry["name"], USAGE_LABEL.get(entry["usage"], entry["usage"]),
                " · " + drivers if drivers else "")
            if entry.get("asset") == "composition":
                label += T(" · 合成")
            if not entry["builtin"]:
                label += T(" · 用户")
            item = QListWidgetItem(
                QIcon(QPixmap.fromImage(render_template(entry))), label)
            item.setData(Qt.UserRole, entry["id"])
            item.setData(Qt.UserRole + 1, entry["builtin"])
            item.setData(Qt.UserRole + 2, entry["usage"])
            item.setData(Qt.UserRole + 3, entry.get("asset") or "procedural")
            item.setData(Qt.UserRole + 4, entry.get("driver") or [])
            item.setToolTip("%s（%s%s%s）" % (
                entry["id"], USAGE_LABEL.get(entry["usage"], entry["usage"]),
                T("，内置") if entry["builtin"] else T("，用户模板"),
                T("，合成引用") if entry.get("asset") == "composition" else T("，程序化")))
            self.grid.addItem(item)
            if entry["id"] == (select or self.current) and (
                    not select or entry["usage"] == self._selected_usage(select)):
                self.grid.setCurrentItem(item)
        if self.grid.currentRow() < 0 and self.grid.count():
            self.grid.setCurrentRow(0)
        self._refresh_buttons()

    def _selected_usage(self, template_id: str = "") -> str:
        item = self.grid.currentItem()
        if item is not None and not template_id:
            return str(item.data(Qt.UserRole + 2) or "subtitle")
        for entry in docmod.template_entries():
            if entry["id"] == template_id:
                return entry["usage"]
        return "subtitle"

    def _entry(self):
        item = self.grid.currentItem()
        if item is None:
            return None
        return {"id": str(item.data(Qt.UserRole)),
                "builtin": bool(item.data(Qt.UserRole + 1)),
                "usage": str(item.data(Qt.UserRole + 2) or "subtitle"),
                "asset": str(item.data(Qt.UserRole + 3) or "procedural")}

    def _selected(self) -> str:
        entry = self._entry()
        return entry["id"] if entry else ""

    def _is_builtin(self) -> bool:
        entry = self._entry()
        return bool(entry and entry["builtin"])

    def _refresh_buttons(self, *_args) -> None:
        entry = self._entry()
        builtin = bool(entry and entry["builtin"]) if entry else True
        usage = entry["usage"] if entry else "subtitle"
        self.rename_button.setEnabled(not builtin)
        self.delete_button.setEnabled(not builtin)
        if usage == "card":
            self.apply_button.setText(T("新建卡片"))
        elif usage == "nameplate":
            self.apply_button.setText(T("套用人名条"))
        else:
            self.apply_button.setText(T("套用"))
        self.edit_button.setEnabled(entry is not None)
        self.convert_button.setEnabled(entry is not None)
        self.preview_button.setEnabled(bool(entry and usage == "nameplate"))
        self.export_button.setEnabled(entry is not None and usage != "nameplate")
        self.import_button.setEnabled(usage != "nameplate")

    # ---- 动作 ----
    def _new(self) -> None:
        """新建模板：内置默认、复制当前、或从当前字幕派生图文卡。"""
        entry = self._entry()
        sources = [T("内置默认模板")]
        source_kinds = ["default"]
        if entry is not None:
            sources.append(T("复制当前模板"))
            source_kinds.append("copy")
        if entry is not None and entry["usage"] == "subtitle":
            sources.append(T("从当前字幕派生图文卡"))
            source_kinds.append("derive")
        source, ok = QInputDialog.getItem(self, T("新建模板"), T("来源："), sources, 0, False)
        if not ok or not source:
            return
        source_kind = source_kinds[sources.index(source)] if source in sources else "default"
        template = None
        if source_kind == "copy":
            usage = entry["usage"]
            template = self._load_entry(entry)
        elif source_kind == "derive":
            usage = "card"
        else:
            labels = [label for _usage, label in USAGE_CHOICES]
            label, ok = QInputDialog.getItem(self, T("新建模板"), T("用途："), labels, 0, False)
            if not ok or not label:
                return
            usage = USAGE_CHOICES[labels.index(label)][0]
        default = T("%s 副本") % (entry["id"] if entry else USAGE_LABEL[usage])
        if source_kind == "derive":
            default = T("%s 图文卡") % entry["id"]
        name, ok = QInputDialog.getText(self, T("新建模板"), T("模板名字："), text=default)
        if not ok or not name.strip():
            return
        name = name.strip()
        if source_kind == "derive":
            new_id = docmod.unique_card_template_id(name)
            docmod.derive_card_template(entry["id"], new_id, name)
        elif template is not None:
            new_id = self._save_as(usage, template, name)
        else:
            new_id = self._save_as(usage, self._default_template(usage), name)
        self.saved_template = new_id
        self.usage_box.setCurrentIndex(self.usage_box.findData(usage))
        self.reload(select=new_id)
        if self.editor is not None:
            self.editor({"id": new_id, "builtin": False, "usage": usage})
            self.reload(select=new_id)
        self.note = T("已新建%s模板「%s」") % (USAGE_LABEL[usage], name)

    def _load_entry(self, entry: dict) -> dict:
        loaded = docmod.load_template(entry["id"], entry["usage"])
        return loaded[0] if loaded else {}

    def _default_template(self, usage: str) -> dict:
        if usage == "card":
            return docmod.load_card_template("lower_third")
        if usage == "nameplate":
            return docmod.load_nameplate_template("default")
        return docmod.load_style("broadcast")

    def _save_as(self, usage: str, template: dict, name: str) -> str:
        if usage == "card":
            new_id = docmod.unique_card_template_id(name)
            docmod.save_card_template(new_id, template, name)
        elif usage == "nameplate":
            new_id = docmod.unique_nameplate_template_id(name)
            docmod.save_nameplate_template(new_id, template, name)
        else:
            new_id = docmod.unique_template_id(name)
            docmod.save_template(template, new_id, name)
        return new_id

    def _edit(self) -> None:
        entry = self._entry()
        if entry is None or self.editor is None:
            return
        saved = self.editor(entry)
        if saved:
            self.note = T("模板已保存：%s") % saved
            self.reload(select=saved)

    def _apply(self) -> None:
        entry = self._entry()
        if not entry:
            return
        if entry["usage"] == "card":
            self.chosen_card = entry["id"]
            self.chosen = ""
            self.chosen_nameplate = ""
        elif entry["usage"] == "nameplate":
            self.chosen_nameplate = entry["id"]
            self.chosen = ""
            self.chosen_card = ""
        else:
            self.chosen = entry["id"]
            self.chosen_card = ""
            self.chosen_nameplate = ""
        self.accept()

    def _double_click(self) -> None:
        entry = self._entry()
        if entry and entry["usage"] == "nameplate":
            self._preview()
        else:
            self._apply()

    def _preview(self) -> None:
        entry = self._entry()
        if not entry or entry["usage"] != "nameplate":
            return
        if not self._preview_nameplate(entry):
            return
        self.chosen_nameplate = entry["id"]
        self.chosen = ""
        self.chosen_card = ""
        self.accept()

    def _preview_nameplate(self, entry: dict) -> bool:
        template = docmod.load_nameplate_template(entry["id"])
        dialog = NameplatePreviewDialog(template, entry.get("name") or entry["id"], self)
        return dialog.exec() == QDialog.Accepted

    def _rename(self) -> None:
        entry = self._entry()
        if not entry or entry["builtin"]:
            return
        if entry["usage"] == "card":
            template = docmod.load_card_template(entry["id"])
        elif entry["usage"] == "nameplate":
            template = docmod.load_nameplate_template(entry["id"])
        else:
            template = docmod.load_style(entry["id"])
        name, ok = QInputDialog.getText(self, T("重命名模板"), T("名称："),
                                        text=str(template.get("name") or entry["id"]))
        if not ok or not name.strip():
            return
        if entry["usage"] == "card":
            docmod.rename_card_template(entry["id"], name.strip())
        elif entry["usage"] == "nameplate":
            docmod.rename_nameplate_template(entry["id"], name.strip())
        else:
            docmod.rename_template(entry["id"], name.strip())
        self.note = T("已重命名为「%s」") % name.strip()
        self.reload(select=entry["id"])

    def _delete(self) -> None:
        entry = self._entry()
        if not entry or entry["builtin"]:
            return
        if QMessageBox.question(self, T("删除模板"), T("删除「%s」？") % entry["id"]) != QMessageBox.Yes:
            return
        if entry["usage"] == "card":
            docmod.delete_card_template(entry["id"])
        elif entry["usage"] == "nameplate":
            docmod.delete_nameplate_template(entry["id"])
        else:
            docmod.delete_template(entry["id"])
        self.note = T("已删除模板「%s」") % entry["id"]
        self.reload()

    def _convert(self) -> None:
        """复制成另一种用途；元素原样保留，只改用 copies/bind/track 与元数据。"""
        entry = self._entry()
        if entry is None:
            return
        choices = [(usage, label) for usage, label in USAGE_CHOICES
                   if usage != entry["usage"]]
        labels = [label for _usage, label in choices]
        label, ok = QInputDialog.getItem(
            self, T("另存为其他用途"), T("目标用途："), labels, 0, False)
        if not ok or not label:
            return
        target_usage = choices[labels.index(label)][0]
        template = self._load_entry(entry)
        if not template:
            return
        name, ok = QInputDialog.getText(
            self, T("另存为其他用途"), T("新模板名称："),
            text=T("%s 副本") % (template.get("name") or entry["id"]))
        if not ok or not name.strip():
            return
        name = name.strip()
        converted = docmod.convert_template_usage(template, target_usage)
        new_id = self._save_as(target_usage, converted, name)
        self.saved_template = new_id
        self.note = T("已另存为%s模板「%s」") % (USAGE_LABEL.get(target_usage, ""), name)
        self.usage_box.setCurrentIndex(self.usage_box.findData(target_usage))
        self.reload(select=new_id)

    def _export(self) -> None:
        entry = self._entry()
        if not entry:
            return
        path, _filter = QFileDialog.getSaveFileName(self, T("导出模板"), "%s.json" % entry["id"],
                                                    "JSON (*.json)")
        if not path:
            return
        if entry["usage"] == "card":
            docmod.export_card_template(entry["id"], path)
        else:
            docmod.export_template(entry["id"], path)
        self.note = T("已导出到 %s") % path

    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, T("导入模板"), "", "JSON (*.json)")
        if not path or not os.path.isfile(path):
            return
        template_id, usage = docmod.import_any_template(path)
        if not template_id:
            QMessageBox.warning(self, T("导入失败"), T("这个文件不是有效的模板 JSON。"))
            return
        self.note = T("已导入%s模板「%s」") % (USAGE_LABEL.get(usage, ""), template_id)
        self.usage_box.setCurrentIndex(self.usage_box.findData(usage))
        self.reload(select=template_id)

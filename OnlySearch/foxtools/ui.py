from __future__ import annotations

import logging
import re
from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QMenu,
    QPushButton,
    QComboBox,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .catalog import Catalog, Tool
from .config import AppConfig
from .launcher import ToolLauncher
from .user_data import UserData
from core.tool_context_actions import TOOL_CONTEXT_ACTIONS, run_location_action


class SearchWindow(QWidget):
    settings_requested = pyqtSignal()
    command_requested = pyqtSignal(str)
    process_issue = pyqtSignal(str, int)
    user_config_changed = pyqtSignal()
    main_action_requested = pyqtSignal(str, object)

    def __init__(
        self,
        catalog: Catalog,
        launcher: ToolLauncher,
        config: AppConfig,
        user_data: UserData,
    ):
        super().__init__()
        self.catalog = catalog
        self.launcher = launcher
        self.config = config
        self.user_data = user_data
        self.results: list[Tool] = []
        self.logger = logging.getLogger("foxtools")
        self.target_height = 100
        self.user_position: QPoint | None = None
        self.drag_start_global: QPoint | None = None
        self.drag_start_window: QPoint | None = None
        self.dragging = False
        self.setObjectName("shell")
        self.setWindowTitle("OnlySearch")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(640)
        self._build()
        self._style()
        self.refresh_results()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        self.panel = QFrame()
        self.panel.setObjectName("panel")
        self.panel.installEventFilter(self)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 145))
        self.panel.setGraphicsEffect(shadow)
        outer.addWidget(self.panel)

        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索 OnlyTools 工具")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_results)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setObjectName("results")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.result_delegate = HighlightDelegate(self.list)
        self.list.setItemDelegate(self.result_delegate)
        self.list.itemActivated.connect(lambda _: self.launch_selected())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.show_tool_context_menu)
        self.list.installEventFilter(self)
        self.list.hide()
        layout.addWidget(self.list)

    def show_tool_context_menu(self, pos: QPoint) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict) or data.get("kind") != "tool":
            return
        tool = self.catalog.by_key(str(data.get("key", "")))
        if tool is None:
            return
        self.list.setCurrentItem(item)
        menu = QMenu(self)
        actions = {}
        for entry in TOOL_CONTEXT_ACTIONS:
            if entry is None:
                menu.addSeparator()
            else:
                key, label = entry
                actions[menu.addAction(label)] = key
        selected = menu.exec(self.list.viewport().mapToGlobal(pos))
        action = actions.get(selected)
        self._dispatch_tool_context_action(action, tool)

    def _dispatch_tool_context_action(self, action: str | None, tool: Tool) -> None:
        if action == "run":
            self._launch_tool(tool, None, False)
        elif action in {"detail", "edit", "delete"}:
            self.main_action_requested.emit(action, dict(tool.raw))
            self.hide()
        elif action in {"folder", "cmd", "powershell"}:
            run_location_action(action, tool.raw, self.launcher)

    def apply_theme(self, theme: str) -> None:
        resolved = resolve_theme(theme)
        if resolved == "light":
            panel = "#F5F3EE"
            border = "#D5D1C8"
            text = "#202224"
            focus = "#ECE9E2"
            result = "#34373A"
            divider = "#DDD9D1"
            selected_bg = "#E2DED5"
            selected_text = "#151719"
            shadow = QColor(41, 36, 28, 70)
            result_normal = QColor("#626A6D")
            result_selected = QColor("#25292B")
            result_match = QColor("#C84F20")
        else:
            panel = "#151719"
            border = "#303438"
            text = "#F2F2F0"
            focus = "#1B1E20"
            result = "#D8DAD8"
            divider = "#292D30"
            selected_bg = "#2A2E31"
            selected_text = "#FFFFFF"
            shadow = QColor(0, 0, 0, 145)
            result_normal = QColor("#929EA2")
            result_selected = QColor("#D8DDDE")
            result_match = QColor("#FF7844")
        self.result_delegate.set_colors(
            result_normal, result_selected, result_match
        )
        effect = self.panel.graphicsEffect()
        if isinstance(effect, QGraphicsDropShadowEffect):
            effect.setColor(shadow)
        self.setStyleSheet(
            f"""
            QFrame#panel {{
                background: {panel};
                border: 1px solid {border};
                border-radius: 14px;
            }}
            QLineEdit#search {{
                color: {text}; background: transparent; border: none;
                placeholder-text-color: #70787B;
                border-radius: 9px; padding: 13px 15px;
                font-family: "Microsoft YaHei UI"; font-size: 17px;
                selection-background-color: #D65A2B;
            }}
            QLineEdit#search:focus {{ background: {focus}; }}
            QListWidget#results {{
                color: {result}; background: transparent; border: none;
                border-top: 1px solid {divider}; outline: none;
                font-family: "Microsoft YaHei UI"; font-size: 13px;
            }}
            QListWidget#results::item {{
                padding: 9px 14px; margin: 1px 0; border-radius: 7px;
            }}
            QListWidget#results::item:selected {{
                color: {selected_text}; background: {selected_bg};
            }}
            """
        )

    def _style(self) -> None:
        self.apply_theme(self.config.theme)

    def refresh_results(self) -> None:
        raw_text = self.search.text()
        query, _extra_params = split_search_and_params(raw_text)
        self.result_delegate.set_query("" if query.startswith(">") else query)
        self.list.clear()
        if not query:
            self.results = []
            self.list.setFixedHeight(0)
            self.list.hide()
            self._resize_to(100)
            return

        normalized = query.lower()
        if normalized in {">recent", ">r"}:
            self.results = self.catalog.recent(self.config.max_results)
            if not self.results:
                self._add_empty_item("暂无最近启动记录")
        elif normalized in {">favorites", ">favorite", ">fav", ">f"}:
            self.results = self.catalog.favorites(self.config.max_results)
            if not self.results:
                self._add_empty_item("暂无收藏 · 搜索工具后按 Ctrl+D")
        elif normalized.startswith(">"):
            self.results = []
            for command, description in COMMANDS.items():
                if command.startswith(normalized):
                    item = QListWidgetItem(f"{command}    {description}")
                    item.setData(Qt.ItemDataRole.UserRole, command)
                    self.list.addItem(item)
        else:
            self.results = self.catalog.search(query, self.config.max_results)
        for tool in self.results:
            favorite = "★  " if self.user_data.is_favorite(tool.key) else ""
            slot = self.user_data.slot_for(tool.key)
            pinned = f"[{slot}]  " if slot else ""
            missing = not self._tool_available(tool)
            health = "⚠  " if missing else ""
            suffix = f"    {tool.category}" if tool.category else ""
            text = f"{health}{pinned}{favorite}{tool.name}{suffix}"
            item = QListWidgetItem(text)
            item.setData(
                Qt.ItemDataRole.UserRole,
                {"kind": "tool", "key": tool.key},
            )
            tooltip = tool.description or tool.path
            if missing:
                tooltip = f"工具文件不存在\n{self.launcher.resolve_path(tool.path)}"
            item.setToolTip(tooltip)
            self.list.addItem(item)
        if (
            raw_text.endswith(" ")
            and len(self.results) == 1
            and self.results[0].name.lower() == query.lower()
        ):
            self._add_command_suggestions(self.results[0])
        if self.list.count():
            first_enabled = next(
                (
                    row
                    for row in range(self.list.count())
                    if self.list.item(row).flags() & Qt.ItemFlag.ItemIsEnabled
                ),
                -1,
            )
            if first_enabled >= 0:
                self.list.setCurrentRow(first_enabled)
            self.list.show()
        else:
            self.list.hide()
        rows = min(self.list.count(), self.config.max_results)
        self.list.setFixedHeight(rows * 43)
        self._resize_to(100 + rows * 43 + (6 if rows else 0))

    def _add_command_suggestions(self, tool: Tool) -> None:
        executable = (
            tool.url
            if tool.tool_type == "网页"
            else self.launcher.resolve_path(tool.path).name
        )
        suggestions: list[tuple[str, str]] = [("默认", tool.params)]
        suggestions.extend(
            (f"模板 · {name}", params)
            for name, params in self.user_data.templates_for(tool.key).items()
        )
        suggestions.extend(
            ("最近", params)
            for params in self.user_data.parameter_history(tool.key)
        )
        seen: set[str] = set()
        for label, params in suggestions:
            signature = params.strip()
            if signature in seen:
                continue
            seen.add(signature)
            command = f"{executable} {signature}".strip()
            item = QListWidgetItem(f"↳  {label}    {command}")
            item.setData(
                Qt.ItemDataRole.UserRole,
                {
                    "kind": "parameters",
                    "key": tool.key,
                    "params": signature,
                },
            )
            self.list.addItem(item)
            if len(seen) >= 6:
                break

    def _resize_to(self, height: int) -> None:
        self.target_height = height
        if not self.isVisible():
            self.setFixedHeight(height)
            return
        if hasattr(self, "resize_animation"):
            self.resize_animation.stop()
        self.setMinimumHeight(0)
        self.setMaximumHeight(16_777_215)
        self.resize_animation = QPropertyAnimation(self, b"size", self)
        self.resize_animation.setDuration(115)
        self.resize_animation.setStartValue(self.size())
        self.resize_animation.setEndValue(QSize(self.width(), height))
        self.resize_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.resize_animation.finished.connect(
            lambda: self.setFixedHeight(self.target_height)
        )
        self.resize_animation.start()

    def _add_empty_item(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.list.addItem(item)

    def _tool_available(self, tool: Tool) -> bool:
        if tool.tool_type == "网页":
            return bool(tool.url)
        return self.launcher.resolve_path(tool.path).exists()

    def toggle(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self.hide()
        else:
            self.show_palette()

    def show_palette(self) -> None:
        self.search.clear()
        if self.user_position is not None:
            saved_center = self.user_position + QPoint(self.width() // 2, 50)
            screen = QApplication.screenAt(saved_center)
        else:
            screen = QApplication.screenAt(self.cursor().pos())
        screen = screen or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.adjustSize()
        if self.user_position is None:
            target = QPoint(
                area.center().x() - self.width() // 2,
                area.top() + max(70, area.height() // 5),
            )
        else:
            target = QPoint(
                max(area.left(), min(self.user_position.x(), area.right() - self.width() + 1)),
                max(area.top(), min(self.user_position.y(), area.bottom() - self.height() + 1)),
            )
        self.move(target)
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()
        self.setWindowOpacity(0.0)
        self.animation = QPropertyAnimation(self, b"windowOpacity", self)
        self.animation.setDuration(120)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.start()

    def launch_selected(self, admin: bool = False) -> None:
        row = self.list.currentRow()
        if row >= 0:
            item_data = self.list.item(row).data(Qt.ItemDataRole.UserRole)
            if isinstance(item_data, str):
                if item_data in {">recent", ">favorites"}:
                    self.search.setText(item_data)
                else:
                    self.command_requested.emit(item_data)
                return
            if isinstance(item_data, dict):
                tool = self.catalog.by_key(str(item_data.get("key", "")))
                if not tool:
                    return
                if item_data.get("kind") == "parameters":
                    self._launch_tool(
                        tool,
                        str(item_data.get("params", "")),
                        admin,
                    )
                    return
        if row < 0 or row >= len(self.results):
            return
        self._launch_tool(self.results[row], None, admin)

    def _launch_tool(
        self,
        tool: Tool,
        supplied_params: str | None,
        admin: bool,
    ) -> None:
        try:
            if supplied_params is None:
                _query, extra_params = split_search_and_params(self.search.text())
            else:
                extra_params = supplied_params
            if extra_params.startswith("@"):
                template_name = extra_params[1:].strip()
                resolved = self.user_data.template_params(tool.key, template_name)
                if not resolved:
                    raise ValueError(f"工具 {tool.name} 没有参数模板：{template_name}")
                extra_params = resolved
            process = self.launcher.launch(tool, extra_params=extra_params, admin=admin)
            self.user_data.record_launch(tool.key)
            self.user_data.record_parameters(tool.key, extra_params)
            self.logger.info(
                "launched tool=%s type=%s admin=%s params=%r",
                tool.name,
                tool.tool_type,
                admin,
                extra_params,
            )
            if process is not None:
                QTimer.singleShot(
                    1500,
                    lambda launched=process, name=tool.name: self._check_process(
                        launched, name
                    ),
                )
            self.hide()
        except Exception as exc:
            self.logger.exception("launch failed")
            QMessageBox.warning(self, "OnlySearch · 启动失败", str(exc))

    def complete_selected(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        item_data = self.list.item(row).data(Qt.ItemDataRole.UserRole)
        if not isinstance(item_data, dict) or item_data.get("kind") != "tool":
            return
        tool = self.catalog.by_key(str(item_data.get("key", "")))
        if not tool:
            return
        self.search.setText(f"{tool.name} ")
        self.search.setCursorPosition(len(self.search.text()))

    def _check_process(self, process, tool_name: str) -> None:
        return_code = process.poll()
        if return_code is not None and return_code != 0:
            self.logger.warning(
                "tool exited early tool=%s code=%d", tool_name, return_code
            )
            self.process_issue.emit(tool_name, return_code)

    def toggle_selected_favorite(self) -> None:
        row = self.list.currentRow()
        if row < 0 or row >= len(self.results):
            return
        self.user_data.toggle_favorite(self.results[row].key)
        self.user_config_changed.emit()
        self.refresh_results()
        self.list.setCurrentRow(min(row, self.list.count() - 1))

    def pin_selected(self, slot: int) -> None:
        row = self.list.currentRow()
        if row < 0 or row >= len(self.results):
            return
        self.user_data.pin(slot, self.results[row].key)
        self.user_config_changed.emit()
        self.refresh_results()
        self.list.setCurrentRow(min(row, self.list.count() - 1))

    def launch_pin(self, slot: int) -> None:
        tool = self.catalog.by_key(self.user_data.pinned_key(slot))
        if not tool:
            return
        try:
            self.launcher.launch(tool)
            self.user_data.record_launch(tool.key)
            self.logger.info("launched pinned tool=%s slot=%d", tool.name, slot)
            self.hide()
        except Exception:
            self.logger.exception("pinned launch failed slot=%d", slot)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self.drag_start_global = event.globalPosition().toPoint()
                self.drag_start_window = self.pos()
                self.dragging = False
        elif event.type() == QEvent.Type.MouseMove:
            if (
                event.buttons() & Qt.MouseButton.LeftButton
                and self.drag_start_global is not None
                and self.drag_start_window is not None
            ):
                delta = event.globalPosition().toPoint() - self.drag_start_global
                if delta.manhattanLength() >= 4:
                    self.dragging = True
                if self.dragging:
                    self.move(self.drag_start_window + delta)
                    self.user_position = self.pos()
                    return True
        elif event.type() == QEvent.Type.MouseButtonRelease:
            was_dragging = self.dragging
            self.drag_start_global = None
            self.drag_start_window = None
            self.dragging = False
            if was_dragging:
                return True
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            number_keys = {
                Qt.Key.Key_1: 1,
                Qt.Key.Key_2: 2,
                Qt.Key.Key_3: 3,
                Qt.Key.Key_4: 4,
                Qt.Key.Key_5: 5,
                Qt.Key.Key_6: 6,
                Qt.Key.Key_7: 7,
                Qt.Key.Key_8: 8,
                Qt.Key.Key_9: 9,
            }
            slot = number_keys.get(key)
            modifiers = event.modifiers()
            if slot and modifiers & Qt.KeyboardModifier.AltModifier:
                if modifiers & Qt.KeyboardModifier.ControlModifier:
                    self.pin_selected(slot)
                else:
                    self.launch_pin(slot)
                return True
            if key == Qt.Key.Key_Escape:
                self.hide()
                return True
            if key == Qt.Key.Key_Tab:
                self.complete_selected()
                return True
            if watched is self.search and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                current = self.list.currentRow()
                step = 1 if key == Qt.Key.Key_Down else -1
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, current + step)))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                admin = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self.launch_selected(admin=admin)
                return True
            if (
                key == Qt.Key.Key_D
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self.toggle_selected_favorite()
                return True
        return super().eventFilter(watched, event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible():
            # Behave like a launcher palette: clicking the desktop or another
            # application dismisses the window without terminating FoxTools.
            self.hide()
        return super().event(event)


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, effective_root: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("OnlySearch 设置")
        self.setMinimumWidth(510)
        form = QFormLayout(self)

        root_row = QHBoxLayout()
        self.root_edit = QLineEdit(str(effective_root))
        browse = QPushButton("浏览")
        browse.clicked.connect(self._browse)
        root_row.addWidget(self.root_edit)
        root_row.addWidget(browse)
        form.addRow("OnlyTools 目录", root_row)

        self.hotkey_edit = QLineEdit(config.hotkey)
        self.hotkey_edit.setPlaceholderText("例如 Alt+Space 或 Ctrl+Shift+F")
        form.addRow("全局快捷键", self.hotkey_edit)

        self.count = QSpinBox()
        self.count.setRange(5, 16)
        self.count.setValue(config.max_results)
        form.addRow("最大结果数", self.count)

        self.theme = QComboBox()
        self.theme.addItem("跟随系统", "system")
        self.theme.addItem("黑夜", "dark")
        self.theme.addItem("白天", "light")
        index = self.theme.findData(config.theme)
        self.theme.setCurrentIndex(max(0, index))
        form.addRow("界面主题", self.theme)

        self.terminal = QComboBox()
        self.terminal.addItem("CMD", "cmd")
        self.terminal.addItem("PowerShell", "powershell")
        self.terminal.addItem("Windows Terminal", "windows_terminal")
        terminal_index = self.terminal.findData(config.terminal)
        self.terminal.setCurrentIndex(max(0, terminal_index))
        form.addRow("命令行终端", self.terminal)

        buttons = QHBoxLayout()
        cancel = QPushButton("取消")
        save = QPushButton("保存")
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        form.addRow(buttons)

    def _browse(self):
        selected = QFileDialog.getExistingDirectory(self, "选择 OnlyTools 目录", self.root_edit.text())
        if selected:
            self.root_edit.setText(selected)

    def values(self) -> AppConfig:
        return AppConfig(
            onefox_root=self.root_edit.text().strip(),
            hotkey=self.hotkey_edit.text().strip(),
            max_results=self.count.value(),
            theme=str(self.theme.currentData()),
            terminal=str(self.terminal.currentData()),
        )


class AliasDialog(QDialog):
    def __init__(self, catalog: Catalog, user_data: UserData, parent=None):
        super().__init__(parent)
        self.catalog = catalog
        self.user_data = user_data
        self.setWindowTitle("OnlySearch 别名管理")
        self.setMinimumWidth(540)
        layout = QFormLayout(self)
        self.tools = QComboBox()
        self.tools.setEditable(True)
        self.tools.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for tool in sorted(catalog.tools, key=lambda item: item.name.lower()):
            self.tools.addItem(f"{tool.name}  ·  {tool.category}", tool.name)
        self.tools.currentIndexChanged.connect(self._load_aliases)
        layout.addRow("工具", self.tools)
        self.aliases = QLineEdit()
        self.aliases.setPlaceholderText("多个别名使用逗号分隔")
        layout.addRow("搜索别名", self.aliases)
        buttons = QHBoxLayout()
        cancel = QPushButton("取消")
        save = QPushButton("保存")
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addRow(buttons)
        self._load_aliases()

    def _load_aliases(self) -> None:
        name = str(self.tools.currentData() or "")
        self.aliases.setText("，".join(self.user_data.aliases_for(name)))

    def _save(self) -> None:
        name = str(self.tools.currentData() or "")
        values = re.split(r"[,，]", self.aliases.text())
        self.user_data.set_aliases(name, values)
        self.catalog.load()
        self.accept()


class ParameterDialog(QDialog):
    def __init__(self, catalog: Catalog, user_data: UserData, parent=None):
        super().__init__(parent)
        self.catalog = catalog
        self.user_data = user_data
        self.setWindowTitle("OnlySearch 参数模板")
        self.setMinimumWidth(590)
        layout = QFormLayout(self)
        self.tools = QComboBox()
        self.tools.setEditable(True)
        for tool in sorted(catalog.tools, key=lambda item: item.name.lower()):
            self.tools.addItem(f"{tool.name}  ·  {tool.category}", tool.key)
        self.tools.currentIndexChanged.connect(self._reload)
        layout.addRow("工具", self.tools)

        self.templates = QComboBox()
        self.templates.currentIndexChanged.connect(self._load_template)
        layout.addRow("已有模板", self.templates)
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：内网扫描")
        layout.addRow("模板名称", self.name)
        self.params = QLineEdit()
        self.params.setPlaceholderText("例如：-h 10.0.0.0/24")
        layout.addRow("参数", self.params)
        self.history = QComboBox()
        self.history.currentTextChanged.connect(
            lambda value: self.params.setText(value) if value else None
        )
        layout.addRow("最近参数", self.history)

        buttons = QHBoxLayout()
        delete = QPushButton("删除模板")
        cancel = QPushButton("关闭")
        save = QPushButton("保存模板")
        save.setDefault(True)
        delete.clicked.connect(self._delete)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save)
        buttons.addWidget(delete)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addRow(buttons)
        self._reload()

    def _tool_key(self) -> str:
        return str(self.tools.currentData() or "")

    def _reload(self) -> None:
        self.templates.blockSignals(True)
        self.templates.clear()
        self.templates.addItem("新建模板", "")
        for name in self.user_data.templates_for(self._tool_key()):
            self.templates.addItem(name, name)
        self.templates.blockSignals(False)
        self.history.clear()
        self.history.addItem("")
        self.history.addItems(self.user_data.parameter_history(self._tool_key()))
        self.name.clear()
        self.params.clear()

    def _load_template(self) -> None:
        name = str(self.templates.currentData() or "")
        self.name.setText(name)
        self.params.setText(self.user_data.template_params(self._tool_key(), name))

    def _save(self) -> None:
        if not self.name.text().strip() or not self.params.text().strip():
            QMessageBox.warning(self, "OnlySearch", "模板名称和参数不能为空")
            return
        self.user_data.save_template(
            self._tool_key(), self.name.text(), self.params.text()
        )
        self.accept()

    def _delete(self) -> None:
        name = str(self.templates.currentData() or "")
        if name:
            self.user_data.delete_template(self._tool_key(), name)
            self._reload()


def resolve_theme(theme: str) -> str:
    if theme in {"dark", "light"}:
        return theme
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if value else "dark"
    except OSError:
        return "dark"


def split_search_and_params(text: str) -> tuple[str, str]:
    text = text.strip()
    template = re.match(r"^(.*?)\s+@(.+)$", text)
    if template:
        return template.group(1).strip(), f"@{template.group(2).strip()}"
    explicit = re.match(r"^(.*?)\s+::\s*(.+)$", text)
    if explicit:
        return explicit.group(1).strip(), explicit.group(2).strip()
    option = re.search(r"\s+(?=-{1,2}[A-Za-z0-9?])", text)
    if option:
        return text[: option.start()].strip(), text[option.end() :].strip()
    return text, ""


COMMANDS = {
    ">recent": "最近启动",
    ">favorites": "收藏工具",
    ">reload": "重新载入工具索引",
    ">settings": "打开设置",
    ">logs": "打开日志目录",
    ">aliases": "管理工具搜索别名",
    ">parameters": "管理参数模板与历史",
    ">backups": "打开配置备份目录",
    ">backup": "立即创建配置备份",
    ">restore": "恢复最近一次配置备份",
    ">theme dark": "切换黑夜主题",
    ">theme light": "切换白天主题",
    ">theme system": "跟随系统主题",
}


class HighlightDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.query = ""
        self.normal_color = QColor("#929EA2")
        self.selected_color = QColor("#D8DDDE")
        self.match_color = QColor("#FF7844")

    def set_query(self, query: str) -> None:
        self.query = query.lower().strip()

    def set_colors(
        self,
        normal: QColor,
        selected: QColor,
        match: QColor,
    ) -> None:
        self.normal_color = normal
        self.selected_color = selected
        self.match_color = match
        if self.parent():
            self.parent().viewport().update()

    def paint(self, painter, option, index):
        prepared = QStyleOptionViewItem(option)
        self.initStyleOption(prepared, index)
        text = prepared.text
        prepared.text = ""
        style = prepared.widget.style() if prepared.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, prepared, painter, prepared.widget)

        painter.save()
        painter.setFont(option.font)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        normal_color = self.selected_color if selected else self.normal_color
        match = text.lower().find(self.query) if self.query else -1
        rect = option.rect.adjusted(14, 0, -12, 0)
        metrics = painter.fontMetrics()
        baseline = rect.center().y() + (metrics.ascent() - metrics.descent()) // 2
        if match < 0:
            painter.setPen(normal_color)
            painter.drawText(rect.left(), baseline, metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
        else:
            before = text[:match]
            hit = text[match : match + len(self.query)]
            after = text[match + len(self.query) :]
            x = rect.left()
            painter.setPen(normal_color)
            painter.drawText(x, baseline, before)
            x += metrics.horizontalAdvance(before)
            painter.setPen(self.match_color)
            bold = QFont(option.font)
            bold.setWeight(QFont.Weight.DemiBold)
            painter.setFont(bold)
            painter.drawText(x, baseline, hit)
            x += painter.fontMetrics().horizontalAdvance(hit)
            painter.setFont(option.font)
            painter.setPen(normal_color)
            painter.drawText(x, baseline, after)
        painter.restore()


def command_description(command: str) -> str:
    return COMMANDS.get(command, "")


def create_tray_icon(icon_path: Path | None = None) -> QIcon:
    if icon_path and icon_path.exists():
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#FF6B35"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(5, 5, 54, 54, 14, 14)
    painter.setPen(QColor("#0B0F12"))
    painter.setFont(QFont("Bahnschrift", 25, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "F")
    painter.end()
    return QIcon(pixmap)

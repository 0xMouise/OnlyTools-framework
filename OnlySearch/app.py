from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
VENDOR_ROOT = PROJECT_ROOT / "vendor"
ONEFOX_PACKAGE_ROOT = PROJECT_ROOT.parent
if str(VENDOR_ROOT) not in sys.path:
    sys.path.insert(0, str(VENDOR_ROOT))
if str(ONEFOX_PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(ONEFOX_PACKAGE_ROOT))

from PyQt6.QtGui import QAction, QActionGroup, QIcon
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from foxtools.catalog import Catalog
from foxtools.backup import BackupManager
from foxtools.config import ConfigStore
from foxtools.hotkey import GlobalHotkey
from foxtools.instance import SingleInstance
from foxtools.launcher import ToolLauncher
from foxtools.ui import (
    AliasDialog,
    ParameterDialog,
    SearchWindow,
    SettingsDialog,
    create_tray_icon,
)
from foxtools.user_data import UserData
from foxtools.watcher import CatalogWatcher
from core.search_action_bridge import SearchActionBridge


class OnlySearchApp:
    def __init__(self):
        self.instance = SingleInstance()
        if self.instance.is_duplicate:
            raise SystemExit(0)
        self.qt = QApplication(sys.argv)
        self.qt.setApplicationName("OnlySearch")
        self.qt.setQuitOnLastWindowClosed(False)
        self.project_root = PROJECT_ROOT
        self.session_marker = self.project_root.parent / ".onlytools-session"
        self._ensure_onlytools_running()
        self.icon_path = self.project_root / "assets" / "foxtools.png"
        self.app_icon = QIcon(str(self.icon_path))
        self.qt.setWindowIcon(self.app_icon)
        self.store = ConfigStore(self.project_root / "config.json")
        self.config = self.store.load()
        self.onefox_root = self._discover_onefox_root()
        self.user_data = UserData(
            self.onefox_root / "config" / "user_data",
            legacy_dir=self.project_root / "data",
        )
        self.backups = BackupManager(self.project_root)
        self.backups.create_if_changed()
        self.logger = configure_logging(self.project_root / "logs")
        self.logger.info("OnlySearch starting root=%s", self.onefox_root)

        try:
            self.catalog = Catalog(self.onefox_root, self.user_data)
            self.catalog.load()
        except Exception as exc:
            QMessageBox.critical(None, "OnlySearch · 无法读取 OnlyTools", str(exc))
            raise SystemExit(1) from exc

        self.launcher = ToolLauncher(self.onefox_root, self.config.terminal)
        self.window = SearchWindow(self.catalog, self.launcher, self.config, self.user_data)
        self.action_bridge = SearchActionBridge(
            self.onefox_root / "config" / "onlysearch-action.json"
        )
        self.window.main_action_requested.connect(self.action_bridge.submit)
        self.window.settings_requested.connect(self.open_settings)
        self.window.command_requested.connect(self.execute_command)
        self.window.process_issue.connect(self._show_process_issue)
        self.window.user_config_changed.connect(
            lambda: self.backups.create_if_changed()
        )
        self.catalog_watcher = CatalogWatcher(self.onefox_root, self.qt)
        self.catalog_watcher.changed.connect(self._auto_reload_catalog)
        self.reload_retry = QTimer(self.qt)
        self.reload_retry.setSingleShot(True)
        self.reload_retry.timeout.connect(self._auto_reload_catalog)
        self.reload_attempt = 0

        self.hotkey = GlobalHotkey(self.qt, self.config.hotkey)
        self.hotkey.activated.connect(self.window.toggle)
        ok, error = self.hotkey.register()

        self.tray = QSystemTrayIcon(
            create_tray_icon(self.icon_path),
            self.qt,
        )
        menu = QMenu()
        show_action = QAction("打开 OnlySearch", menu)
        settings_action = QAction("设置", menu)
        aliases_action = QAction("别名管理", menu)
        parameters_action = QAction("参数模板", menu)
        reload_action = QAction("重新载入工具", menu)
        quit_action = QAction("退出", menu)
        show_action.triggered.connect(self.window.show_palette)
        settings_action.triggered.connect(self.open_settings)
        aliases_action.triggered.connect(self.open_aliases)
        parameters_action.triggered.connect(self.open_parameters)
        reload_action.triggered.connect(lambda: self.reload_catalog())
        quit_action.triggered.connect(self.shutdown)
        menu.addAction(show_action)
        theme_menu = menu.addMenu("主题")
        theme_group = QActionGroup(theme_menu)
        theme_group.setExclusive(True)
        for label, value in (("跟随系统", "system"), ("黑夜", "dark"), ("白天", "light")):
            action = QAction(label, theme_menu)
            action.setCheckable(True)
            action.setData(value)
            action.setChecked(self.config.theme == value)
            action.triggered.connect(lambda checked, selected=value: self.set_theme(selected))
            theme_group.addAction(action)
            theme_menu.addAction(action)
        menu.addAction(settings_action)
        menu.addAction(aliases_action)
        menu.addAction(parameters_action)
        menu.addAction(reload_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        # OnlyTools is the single tray host. OnlySearch keeps its hotkey and
        # palette but does not create a second tray icon.
        self.tray.hide()
        self.session_watch = QTimer(self.qt)
        self.session_watch.setInterval(2000)
        self.session_watch.timeout.connect(self._watch_onlytools_session)
        self.session_watch.start()

        if not ok:
            self.tray.showMessage("OnlySearch 快捷键注册失败", error, QSystemTrayIcon.MessageIcon.Warning)
        else:
            self.tray.showMessage(
                "OnlySearch 已就绪",
                f"按 {self.config.hotkey} 唤出，已索引 {len(self.catalog.tools)} 个工具",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )

    def run(self) -> int:
        return self.qt.exec()

    def _ensure_onlytools_running(self) -> None:
        if self.session_marker.exists():
            return
        script = self.project_root.parent / "启动OnlyTools.vbs"
        if not script.exists():
            return
        try:
            subprocess.Popen(
                ["wscript.exe", str(script)],
                cwd=str(self.project_root.parent),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            logging.getLogger("foxtools").warning(
                "无法自动启动 OnlyTools: %s", exc
            )

    def _watch_onlytools_session(self) -> None:
        if not self.session_marker.exists():
            self.shutdown()

    def _discover_onefox_root(self) -> Path:
        candidates = [self.project_root.parent, self.project_root]
        if self.config.onefox_root:
            candidates.append(Path(self.config.onefox_root))
        for candidate in candidates:
            if (candidate / "config" / "tools.json").exists():
                return candidate.resolve()
        raise FileNotFoundError("无法定位 OnlyTools：OnlySearch 应放在 OnlyTools\\OnlySearch 内")

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.window.toggle()

    def _show_process_issue(self, tool_name: str, return_code: int) -> None:
        self.tray.showMessage(
            "OnlySearch · 工具异常退出",
            f"{tool_name} 启动后快速退出，错误码：{return_code}",
            QSystemTrayIcon.MessageIcon.Warning,
            5000,
        )

    def reload_catalog(self, show_feedback: bool = True) -> bool:
        try:
            self.catalog.load()
            self.window.refresh_results()
            if show_feedback:
                self.tray.showMessage("OnlySearch", f"已重新载入 {len(self.catalog.tools)} 个工具")
            self.logger.info("catalog loaded tools=%d", len(self.catalog.tools))
            return True
        except Exception as exc:
            self.logger.warning("catalog reload failed: %s", exc)
            if show_feedback:
                QMessageBox.warning(self.window, "OnlySearch · 载入失败", str(exc))
            return False

    def _auto_reload_catalog(self) -> None:
        if self.reload_catalog(show_feedback=False):
            self.reload_attempt = 0
            return
        self.reload_attempt += 1
        if self.reload_attempt <= 5:
            self.reload_retry.start(min(3000, 400 * self.reload_attempt))

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.config, self.onefox_root, self.window)
        if not dialog.exec():
            return
        proposed = dialog.values()
        root = Path(proposed.onefox_root)
        if not (root / "config" / "tools.json").exists():
            QMessageBox.warning(dialog, "OnlySearch", "所选目录中没有 config\\tools.json")
            return
        ok, error = self.hotkey.update(proposed.hotkey)
        if not ok:
            QMessageBox.warning(dialog, "OnlySearch · 快捷键不可用", error)
            return

        root_changed = root.resolve() != self.onefox_root
        automatic_root = self.project_root.parent.resolve()
        self.config.onefox_root = "" if root.resolve() == automatic_root else str(root.resolve())
        self.config.hotkey = proposed.hotkey
        self.config.max_results = proposed.max_results
        self.config.theme = proposed.theme
        self.config.terminal = proposed.terminal
        self.store.save(self.config)
        self.backups.create_if_changed()
        if root_changed:
            self.onefox_root = root.resolve()
            self.catalog.root = root
            self.launcher = ToolLauncher(root, self.config.terminal)
            self.window.launcher = self.launcher
            self.catalog_watcher.set_root(root)
            self.reload_catalog()
        else:
            self.launcher.terminal = self.config.terminal
        self.window.apply_theme(self.config.theme)
        self.window.refresh_results()

    def open_aliases(self) -> None:
        dialog = AliasDialog(self.catalog, self.user_data, self.window)
        if dialog.exec():
            self.window.refresh_results()
            self.backups.create_if_changed()
            self.logger.info("aliases updated")

    def open_parameters(self) -> None:
        dialog = ParameterDialog(self.catalog, self.user_data, self.window)
        if dialog.exec():
            self.backups.create_if_changed()
            self.logger.info("parameter template updated")

    def set_theme(self, theme: str) -> None:
        self.config.theme = theme
        self.store.save(self.config)
        self.backups.create_if_changed()
        self.window.apply_theme(theme)

    def execute_command(self, command: str) -> None:
        self.logger.info("command=%s", command)
        if command == ">reload":
            self.reload_catalog()
            self.window.hide()
        elif command == ">settings":
            self.window.hide()
            self.open_settings()
        elif command == ">logs":
            os.startfile(self.project_root / "logs")
            self.window.hide()
        elif command == ">aliases":
            self.window.hide()
            self.open_aliases()
        elif command == ">parameters":
            self.window.hide()
            self.open_parameters()
        elif command == ">backups":
            self.backups.backup_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(self.backups.backup_dir)
            self.window.hide()
        elif command == ">backup":
            backup = self.backups.create_if_changed(force=True)
            self.tray.showMessage("OnlySearch", f"配置已备份：{backup.name}")
            self.window.hide()
        elif command == ">restore":
            self.window.hide()
            answer = QMessageBox.question(
                None,
                "OnlySearch · 恢复配置",
                "确定恢复最近一次配置备份吗？当前配置会被覆盖。",
            )
            if answer == QMessageBox.StandardButton.Yes:
                restored = self.backups.restore_latest()
                self._reload_restored_configuration()
                self.tray.showMessage("OnlySearch", f"已恢复：{restored.name}")
        elif command.startswith(">theme "):
            theme = command.split(maxsplit=1)[1]
            if theme in {"dark", "light", "system"}:
                self.set_theme(theme)
                self.window.hide()

    def _reload_restored_configuration(self) -> None:
        restored = self.store.load()
        ok, error = self.hotkey.update(restored.hotkey)
        if not ok:
            self.logger.warning("restored hotkey unavailable: %s", error)
            restored.hotkey = self.config.hotkey
        self.config = restored
        self.window.config = restored
        self.launcher.terminal = restored.terminal
        self.user_data.load()
        self.catalog.load()
        self.window.apply_theme(restored.theme)
        self.window.refresh_results()

    def shutdown(self) -> None:
        self.hotkey.unregister()
        self.instance.close()
        self.tray.hide()
        self.qt.quit()


def configure_logging(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("foxtools")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            log_dir / "foxtools.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    return logger


if __name__ == "__main__":
    raise SystemExit(OnlySearchApp().run())

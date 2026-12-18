# ~/Desktop/acropdf/main.py
import sys
import os
import json
from pathlib import Path

APP_NAME = "AcroPDF"
APP_VERSION = "1.2.3"
APP_PUBLISHER = "WhaleChao"

# 無視窗操作模式（MAGI 子程序呼叫）：必須最先分派，全程不載入 PyQt6。
if "--headless-op" in sys.argv or any(a.startswith("--headless-op=") for a in sys.argv):
    from core.headless_op import run_headless
    raise SystemExit(run_headless(sys.argv[1:], APP_VERSION))

if "--verify-window-geometry" in sys.argv:
    import argparse
    parser = argparse.ArgumentParser(description="Isolated native window geometry verification")
    parser.add_argument("--verify-window-geometry", required=True)
    args = parser.parse_args()
    from ui.geometry_check import run_geometry_cli
    raise SystemExit(run_geometry_cli(args.verify_window_geometry, APP_VERSION))

# OpenDesk 整合命令必須在載入 Qt 前執行，才能用於快速健康檢查與無介面 LIVE 驗證。
from core.integration_bridge import dispatch_integration_cli

_integration_exit = dispatch_integration_cli(sys.argv[1:], APP_VERSION)
if _integration_exit is not None:
    raise SystemExit(_integration_exit)

if "--opendesk" in sys.argv:
    os.environ["ACROPDF_OPENDESK"] = "1"
    sys.argv.remove("--opendesk")
if "--opendesk-tool" in sys.argv:
    _tool_index = sys.argv.index("--opendesk-tool")
    if _tool_index + 1 < len(sys.argv):
        os.environ["ACROPDF_OPENDESK_TOOL"] = sys.argv[_tool_index + 1]
        del sys.argv[_tool_index:_tool_index + 2]

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt, QLocale, QTranslator, QLibraryInfo, QEvent, QTimer
from PyQt6.QtGui import QIcon, QFileOpenEvent

def _state_file_path() -> Path:
    """回傳 loader 狀態檔位置；正式 app 不可寫入已簽章的 bundle。"""
    env_path = os.environ.get("ACROPDF_STATE_FILE")
    if env_path:
        return Path(env_path)
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support" / APP_NAME
        elif sys.platform == "win32":
            base = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
        else:
            base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / APP_NAME
        return base / ".loader_state"
    return Path(__file__).parent / ".loader_state"


# loader.py 透過此檔與子程序溝通當前開啟的 PDF
_STATE_FILE = _state_file_path()


def _write_state(pdf_path: str | None):
    """把當前開啟的 PDF 路徑寫給 loader，供熱重載後還原。"""
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(
            json.dumps({"current_file": pdf_path or ""})
        )
    except Exception:
        pass


class _AcroPDFApp(QApplication):
    """自訂 QApplication：攔截 macOS Finder 傳入的檔案開啟事件。"""

    def __init__(self, argv):
        super().__init__(argv)
        self._main_window = None
        self._opening = False
        self._pending_files: list[str] = []  # 視窗尚未建立時暫存

    def set_main_window(self, w):
        self._main_window = w

    def _drain_files(self):
        if self._opening or self._main_window is None:
            return
        self._opening = True
        try:
            while self._pending_files:
                self._open_file_safe(self._pending_files.pop(0))
        finally:
            self._opening = False

    def event(self, event: QEvent) -> bool:
        if isinstance(event, QFileOpenEvent):
            path = event.file()
            if path and path not in self._pending_files:
                self._pending_files.append(path)
                # Return control to Finder before any filesystem I/O.
                QTimer.singleShot(0, self._drain_files)
            return True
        return super().event(event)

    def _open_file_safe(self, path: str):
        try:
            self._main_window.open_file(path)
        except Exception:
            # Finder/command-line opens must leave evidence when UI setup fails.
            from core.diagnostics import record_exception
            record_exception(*sys.exc_info(), APP_VERSION)


def main():
    from core.diagnostics import cleanup_old_logs, install_excepthook, write_runtime_event
    cleanup_old_logs()
    install_excepthook(APP_VERSION)
    write_runtime_event("app_start", version=APP_VERSION)

    # HiDPI 設定（必須在 QApplication 之前）
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _cleanup_temp_files()
    app = _AcroPDFApp(sys.argv)
    QLocale.setDefault(QLocale(QLocale.Language.Chinese, QLocale.Country.Taiwan))
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_PUBLISHER)
    app.setApplicationVersion(APP_VERSION)
    from ui.widget_style import install_widget_style
    install_widget_style(app)

    # 載入 Qt 繁體中文翻譯（列印對話框等原生 UI 元件）
    app._translators = []  # 保留參照，避免 QTranslator 被 GC 後翻譯失效
    qt_tr_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    for prefix in ("qtbase_zh_TW", "qt_zh_TW"):
        translator = QTranslator(app)
        if translator.load(prefix, qt_tr_path):
            app.installTranslator(translator)
            app._translators.append(translator)

    # 應用程式圖示
    _set_app_icon(app)

    # 載入樣式表
    _load_stylesheet(app)

    from ui.main_window import MainWindow
    window = MainWindow()

    # ── 與 loader 溝通：追蹤當前開啟的 PDF ──────────────
    _orig_open = window.open_file
    def _patched_open(path, *a, **kw):
        result = _orig_open(path, *a, **kw)
        if result:
            _write_state(os.path.abspath(path))
        return result
    window.open_file = _patched_open  # type: ignore[method-assign]

    window.show()
    write_runtime_event("window_ready", version=APP_VERSION)

    # 讓 app 知道視窗已就緒，處理待開檔案
    app.set_main_window(window)

    def startup():
        window.offer_recovery()
        for arg in sys.argv[1:]:
            if not arg.startswith("-") and arg not in app._pending_files:
                app._pending_files.append(arg)
        app._drain_files()
        integration_tool = os.environ.pop("ACROPDF_OPENDESK_TOOL", "")
        if integration_tool:
            window.open_integration_tool(integration_tool)

    # Launch Services must receive a responsive application before opening PDFs.
    QTimer.singleShot(0, startup)
    code = app.exec()
    write_runtime_event("app_exit", code=code, version=APP_VERSION)
    _write_state(None)   # 正常退出時清空狀態
    sys.exit(code)

def _is_dark_mode() -> bool:
    """偵測系統是否為深色模式（macOS / Windows 通用）。"""
    try:
        if sys.platform == "darwin":
            import subprocess
            result = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True
            )
            return result.stdout.strip().lower() == "dark"
        elif sys.platform == "win32":
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return value == 0
    except Exception:
        pass
    return False


def _load_stylesheet(app: QApplication):
    from ui.theme import theme_manager
    theme_manager()


def _set_app_icon(app: QApplication):
    """設定應用程式圖示（Dock、工作列、視窗標題欄）。"""
    base = Path(__file__).parent / "resources" / "icons"
    # 優先使用平台原生格式
    if sys.platform == "darwin":
        icon_path = base / "acropdf.icns"
    else:
        icon_path = base / "acropdf.ico"
    # fallback 到 PNG
    if not icon_path.exists():
        icon_path = base / "acropdf_1024.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))


def _cleanup_temp_files():
    try:
        from core.temp_manager import cleanup_temp_files
        cleanup_temp_files()
    except Exception:
        pass

if __name__ == "__main__":
    main()

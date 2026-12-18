import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from main import _AcroPDFApp


def test_command_line_open_failure_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("ACROPDF_APP_DATA_DIR", str(tmp_path))

    class FailedWindow:
        def open_file(self, path):
            raise RuntimeError("packaged dependency unavailable")

    # Exercise the callback without constructing a second QApplication.
    _AcroPDFApp._open_file_safe(SimpleNamespace(_main_window=FailedWindow()), "sample.pdf")
    record = json.loads((tmp_path / "Logs" / "crash.log").read_text())
    assert record["exception"] == "RuntimeError"
    assert record["message"] == "packaged dependency unavailable"
    assert "FailedWindow" not in record["message"]


@pytest.mark.skipif(sys.platform != "darwin", reason="native Cocoa image conversion")
def test_native_macos_app_icon():
    # Offscreen Qt skips the Cocoa conversion that triggered the startup SIGTRAP.
    result = subprocess.run(
        [sys.executable, "-c", """
from PyQt6.QtCore import qVersion
from PyQt6.QtWidgets import QApplication
from main import _set_app_icon
assert tuple(map(int, qVersion().split('.'))) >= (6, 11, 2), qVersion()
app = QApplication([])
_set_app_icon(app)
app.processEvents()
assert not app.windowIcon().isNull()
"""],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "cocoa"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"exit={result.returncode}\n{result.stdout}\n{result.stderr}"


def test_startup_defers_recent_files_and_case_folder_io(qapp, tmp_path, monkeypatch):
    from unittest.mock import Mock, call
    from app.config import Config
    from ui.main_window import MainWindow

    root = str(tmp_path / "cases")
    recent = str(tmp_path / "unavailable.pdf")
    Config().set("file_browser_root", root)
    Config().set("recent_files", [recent])
    isdir = Mock(wraps=os.path.isdir)
    isfile = Mock(wraps=os.path.isfile)
    monkeypatch.setattr(os.path, "isdir", isdir)
    monkeypatch.setattr(os.path, "isfile", isfile)
    window = MainWindow()
    try:
        window.show()
        qapp.processEvents()
        assert call(root) not in isdir.call_args_list
        assert call(recent) not in isfile.call_args_list
        assert window._welcome_panel._recent_grid.itemAt(0).widget().toolTip() == recent
        window._set_side_page(0)
        isdir.assert_any_call(root)
    finally:
        window.close()

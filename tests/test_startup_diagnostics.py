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


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX unlink semantics")
def test_mounted_pdf_stages_once_and_keeps_original_save_target(qapp, sample_pdf, monkeypatch):
    from threading import Event, get_ident
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QWidget
    from core.document import PDFDocument
    from ui import open_pdf

    tick = Event()
    original = open_pdf._copy_pdf
    gui = get_ident()
    parent = QWidget()

    def slow_read(*args):
        assert get_ident() != gui
        assert tick.wait(3)
        return original(*args)

    monkeypatch.setattr(open_pdf, "_copy_pdf", slow_read)
    QTimer.singleShot(50, tick.set)
    doc = PDFDocument()
    before = sample_pdf.read_bytes()
    with open_pdf.read_mounted_pdf(parent, str(sample_pdf)) as local:
        assert Path(local.name).stat().st_mode & 0o077 == 0
        assert doc.open(str(sample_pdf), snapshot_path=local.name)
    assert not Path(local.name).exists()
    assert doc.page_count == 3 and doc.render_path is None
    assert doc.path == str(sample_pdf)
    doc.pages.rotate([0], 90)
    assert doc.fitz_doc[0].rotation == 90
    assert sample_pdf.read_bytes() == before
    assert doc.save(incremental=True)
    doc.close()
    assert doc.open(str(sample_pdf)) and doc.fitz_doc[0].rotation == 90
    doc.close()
    parent.close()


def test_cancel_mounted_open_drops_late_result(qapp, sample_pdf, monkeypatch):
    from threading import Event
    from PyQt6.QtCore import QThreadPool, QTimer
    from PyQt6.QtWidgets import QProgressDialog, QWidget
    from ui import open_pdf

    parent = QWidget()
    resume = Event()
    original = open_pdf._copy_pdf

    def slow_read(*args):
        resume.wait(3)
        return original(*args)

    monkeypatch.setattr(open_pdf, "_copy_pdf", slow_read)
    QTimer.singleShot(50, lambda: parent.findChild(QProgressDialog).reject())
    try:
        assert open_pdf.read_mounted_pdf(parent, str(sample_pdf)) is None
    finally:
        resume.set()
        assert QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    parent.close()


def test_failed_open_does_not_claim_success_and_password_can_retry(qapp, sample_pdf, tmp_path, monkeypatch):
    import fitz
    from PyQt6.QtWidgets import QMessageBox, QInputDialog
    from ui.main_window import MainWindow

    locked = tmp_path / "locked.pdf"
    with fitz.open(sample_pdf) as pdf:
        pdf.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    answers = iter([("bad", True), ("secret", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: next(answers))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Retry)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    window = MainWindow()
    try:
        assert not window.open_file(str(tmp_path / "missing.pdf"))
        assert window.open_file(str(locked))
        assert window._current_doc().page_count == 3
        assert window.open_file(str(locked))
        assert len(window._docs) == 1
    finally:
        window.close()


def test_queued_finder_opens_are_serial_even_during_a_modal_dialog():
    opened = []
    app = SimpleNamespace(_main_window=object(), _opening=False, _pending_files=["first.pdf"])

    def open_file(path):
        opened.append(path)
        if path == "first.pdf":
            app._pending_files.append("second.pdf")
            _AcroPDFApp._drain_files(app)
            assert opened == ["first.pdf"]

    app._open_file_safe = open_file
    _AcroPDFApp._drain_files(app)
    assert opened == ["first.pdf", "second.pdf"]
    assert not app._opening

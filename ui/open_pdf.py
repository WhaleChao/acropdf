"""Stage PDFs on mounted volumes without blocking the macOS event loop."""
import os
from pathlib import Path
import tempfile
from threading import Event

from PyQt6.QtCore import QObject, QThreadPool, Qt, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QProgressDialog


class _ReadSignals(QObject):
    progress = pyqtSignal(int)
    finished = pyqtSignal()


def _copy_pdf(path, signals, cancelled):
    # NamedTemporaryFile is private (0600). Close removes the directory entry.
    if cancelled.is_set():
        return None
    with open(path, "rb") as source:
        before = os.fstat(source.fileno())
        local = tempfile.NamedTemporaryFile(prefix="acropdf_", suffix=".pdf")
        try:
            previous = -1
            while not cancelled.is_set():
                chunk = source.read(1024 * 1024)
                if not chunk:
                    after = os.stat(path)
                    if (local.tell() != before.st_size or not os.path.samestat(before, after)
                            or before.st_mtime_ns != after.st_mtime_ns):
                        raise OSError("讀取期間檔案已變更，請重新開啟。")
                    local.flush()
                    return local
                local.write(chunk)
                percent = min(99, local.tell() * 100 // max(1, before.st_size))
                if percent != previous:
                    signals.progress.emit(percent)
                    previous = percent
        except Exception:
            local.close()
            raise
        local.close()
        return None


def read_mounted_pdf(parent, path: str):
    progress = QProgressDialog(f"正在讀取「{Path(path).name}」…", "取消", 0, 100, parent)
    progress.setWindowTitle("開啟 PDF")
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.canceled.connect(progress.reject)
    signals = _ReadSignals()
    signals.progress.connect(progress.setValue, Qt.ConnectionType.QueuedConnection)
    signals.finished.connect(progress.accept, Qt.ConnectionType.QueuedConnection)
    cancelled = Event()
    local = error = None

    def read():
        nonlocal local, error
        try:
            local = _copy_pdf(path, signals, cancelled)
        except Exception as exc:
            error = str(exc)
        finally:
            signals.finished.emit()

    QThreadPool.globalInstance().start(read)
    try:
        if not progress.exec():
            cancelled.set()
            return None
        if error is not None:
            QMessageBox.warning(parent, "讀取失敗", error)
            return None
        return local
    finally:
        progress.deleteLater()

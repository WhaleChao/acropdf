import pytest
from PyQt6.QtCore import QPoint

from app.constants import LayoutMode
from core.document import PDFDocument
from ui.viewer.pdf_view import PDFView


@pytest.fixture
def view(qapp):
    viewer = PDFView()
    viewer.resize(960, 800)
    viewer.show()
    doc = PDFDocument()
    doc.new()
    try:
        yield viewer, doc
    finally:
        viewer.unload_document()
        viewer.close()
        doc.close()


@pytest.mark.parametrize("mode", [LayoutMode.CONTINUOUS, LayoutMode.DOUBLE])
def test_tall_document_keeps_full_page_height_and_spacing(view, mode, monkeypatch, qapp):
    viewer, doc = view
    # Exceed Qt's 524287-pixel aligned layout limit even with paired pages.
    for _ in range(160):
        doc.fitz_doc.new_page(width=480, height=850)
    monkeypatch.setattr(viewer, "_render_visible_pages", lambda: None)
    viewer.set_layout_mode(mode)
    viewer.set_zoom(8)
    viewer.load_document(doc)
    qapp.processEvents()

    pages = viewer._page_widgets
    rows = pages if mode == LayoutMode.CONTINUOUS else [pages[0], *pages[1::2]]
    tops = [p.mapTo(viewer.widget(), QPoint()).y() for p in rows]
    assert tops[0] == 16
    for top, page, following in zip(tops, rows, tops[1:]):
        assert following == top + page.height() + 8
    assert tops[-1] + rows[-1].height() + 16 == viewer.widget().height()
    if mode == LayoutMode.CONTINUOUS:
        assert pages[0].geometry().center().x() == pages[1].geometry().center().x()
    viewer.go_to_page(len(pages) - 1)
    assert pages[-1].mapTo(viewer.viewport(), QPoint()).y() == 0


@pytest.mark.parametrize("mode", [LayoutMode.CONTINUOUS, LayoutMode.DOUBLE])
def test_zoomed_out_navigation_renders_entire_viewport(view, mode, qapp):
    viewer, doc = view
    for _ in range(35):
        doc.fitz_doc.new_page()
    viewer.set_layout_mode(mode)
    viewer.load_document(doc)
    viewer.set_zoom(.1)
    qapp.processEvents()
    viewer.go_to_page(10)
    viewer.resize(960, 1100)
    qapp.processEvents()
    assert viewer.current_page() == 10
    for page in viewer._page_widgets:
        y = page.mapTo(viewer.viewport(), QPoint()).y()
        if -page.height() < y < viewer.viewport().height():
            assert page._pixmap is not None, page.page_num
    viewer.go_to_page(35)
    assert viewer.current_page() == 35


def test_fractional_zoom_does_not_reflow_after_render(view, qapp):
    viewer, doc = view
    viewer.set_zoom(1.79)
    viewer.load_document(doc)
    page = viewer._page_widgets[0]
    size = page.size()
    qapp.processEvents()
    assert page._pixmap is not None
    assert page.size() == size


def test_single_page_navigation_starts_at_top(view, qapp):
    viewer, doc = view
    doc.fitz_doc.new_page()
    viewer.set_layout_mode(LayoutMode.SINGLE)
    viewer.set_zoom(1.79)
    viewer.load_document(doc)
    qapp.processEvents()
    viewer.verticalScrollBar().setValue(550)
    viewer.go_to_page(1)
    qapp.processEvents()
    assert viewer._page_widgets[0].mapTo(viewer.viewport(), QPoint()).y() == 0


def test_rapid_navigation_cancels_obsolete_work(view, monkeypatch, tmp_path, qapp):
    from PyQt6.QtGui import QImage
    from rendering.renderer import PageRenderer, RenderWorker

    viewer, doc = view
    for _ in range(48):
        doc.fitz_doc.new_page()
    assert doc.save(str(tmp_path / "long.pdf"))
    requests = []
    monkeypatch.setattr(PageRenderer, "start_worker", lambda *args: requests.append(args))
    viewer.load_document(doc)
    qapp.processEvents()
    for page in (10, 20, 30, 40):
        viewer.go_to_page(page)
    assert len(viewer._pending_signals) <= 7
    path, index, zoom, signal = requests[0]
    assert signal.cancelled
    opened = []
    monkeypatch.setattr("rendering.renderer.fitz.open", lambda path: opened.append(path))
    RenderWorker(path, index, zoom, signals=signal).run()
    assert not opened
    signal.done.emit(index, zoom, QImage(10, 10, QImage.Format.Format_RGB32))
    assert viewer._page_widgets[index]._pixmap is None
    viewer.unload_document()
    assert all(args[-1].cancelled for args in requests)


def test_single_page_wheel_scrolls_to_edges_before_changing_pages(view, qapp):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QWheelEvent

    viewer, doc = view
    doc.fitz_doc.new_page()
    viewer.set_layout_mode(LayoutMode.SINGLE)
    viewer.set_zoom(1.5)
    viewer.load_document(doc)
    qapp.processEvents()
    bar = viewer.verticalScrollBar()

    def wheel(delta):
        event = QWheelEvent(QPointF(), QPointF(), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        viewer.wheelEvent(event)

    wheel(-120)
    assert viewer.current_page() == 0 and bar.value() > 0
    bar.setValue(bar.maximum())
    wheel(-120)
    assert viewer.current_page() == 1
    wheel(120)
    assert viewer.current_page() == 0 and bar.value() == bar.maximum()


@pytest.mark.parametrize("operation", ["fit_page", "fit_width"])
def test_mixed_double_spread_fits_actual_pair(view, qapp, operation):
    viewer, doc = view
    doc.fitz_doc.new_page(width=300, height=450)
    doc.fitz_doc.new_page(width=800, height=680)
    viewer.set_layout_mode(LayoutMode.DOUBLE)
    viewer.load_document(doc)
    qapp.processEvents()
    viewer.go_to_page(1)
    getattr(viewer, operation)()
    qapp.processEvents()
    left, right = viewer._page_widgets[1:3]
    width = left.width() + right.width() + 12
    assert viewer.viewport().width() - 34 <= width <= viewer.viewport().width() - 32
    assert viewer.horizontalScrollBar().maximum() == 0
    assert viewer.current_page() == 1


def test_refresh_and_edit_preserve_reading_position(view, qapp):
    viewer, doc = view
    viewer.set_zoom(2)
    viewer.load_document(doc)
    qapp.processEvents()
    viewer.verticalScrollBar().setValue(530)
    doc.document_modified.emit()
    viewer.refresh()
    qapp.processEvents()
    assert viewer.verticalScrollBar().value() == 530


@pytest.mark.parametrize("mode", [LayoutMode.CONTINUOUS, LayoutMode.DOUBLE])
def test_scroll_extremes_select_first_and_last_at_low_zoom(view, qapp, mode):
    viewer, doc = view
    for _ in range(39):
        doc.fitz_doc.new_page()
    viewer.set_layout_mode(mode)
    viewer.load_document(doc)
    viewer.set_zoom(.1)
    qapp.processEvents()
    bar = viewer.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert viewer.current_page() == 39
    bar.setValue(0)
    assert viewer.current_page() == 0
    viewer.set_zoom(1.9)
    qapp.processEvents()
    viewer.set_zoom(.1)
    viewer.go_to_page(39)
    qapp.processEvents()
    assert viewer.current_page() == 39

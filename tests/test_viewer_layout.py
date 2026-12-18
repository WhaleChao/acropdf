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

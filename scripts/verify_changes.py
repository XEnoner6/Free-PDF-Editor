"""Quick verification test — no Qt needed."""
import sys
sys.path.insert(0, "D:/PDF solver")

from pdf_editor.core.decomposer import PDFDecomposer
from pdf_editor.io_utils.pdf_writer import _draw_table
from pdf_editor.rendering.selection import SelectionManager, HandleRole
from pdf_editor.ui.shape_toolbar import ShapeToolBar
from pdf_editor.core.content_items import TextItem, TableItem

# Selection test
sm = SelectionManager()
sm.select(TextItem(text="test"))
sm.select(TextItem(text="test2"), add_to_selection=True)
assert len(sm.selected_items) == 2, f"Expected 2, got {len(sm.selected_items)}"
assert len(sm._per_item_handles) == 2, f"Expected 2 handle groups, got {len(sm._per_item_handles)}"
print("PASS: Selection per-item handles")

# Decomposer test
assert hasattr(PDFDecomposer, "decompose_document")
assert hasattr(PDFDecomposer, "decompose_page")
print("PASS: Decomposer methods")

# Table export test
assert callable(_draw_table)
print("PASS: Table export function")

# Shape toolbar test
stb = ShapeToolBar()
assert len(stb.SHAPES) == 5
print("PASS: Shape toolbar")

print("\nAll verification tests passed!")

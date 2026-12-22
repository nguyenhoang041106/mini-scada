"""docs/register-map.md must match the code it describes."""

from pathlib import Path

from tools import gen_register_doc

PATH = Path(__file__).resolve().parents[1] / "docs" / "register-map.md"


def test_register_map_document_is_up_to_date():
    assert PATH.read_text(encoding="utf-8") == gen_register_doc.render()


def test_every_point_is_listed():
    from miniscada.plant import registers as R

    text = gen_register_doc.render()
    assert all(f"`{name}`" in text for name in R.POINTS)

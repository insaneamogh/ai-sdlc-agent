import pytest

from server.notebook import Notebook
from server.store import Store


@pytest.fixture
def notebook(tmp_path):
    return Notebook(Store(str(tmp_path / "test.db")))


def test_a_note_is_kept_without_spaces_around_it(notebook):
    notebook.add("  buy milk ")
    assert [n["text"] for n in notebook.find("")] == ["buy milk"]


def test_an_empty_note_is_refused(notebook):
    with pytest.raises(ValueError):
        notebook.add("   ")

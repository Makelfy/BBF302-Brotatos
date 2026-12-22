"""Every message a user can see is Turkish (the pages have lang="tr")."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app import app

ROOT = Path(__file__).resolve().parent.parent
ENGLISH = re.compile(
    r"\b(the|this|your|you|please|must|cannot|could not|is not|was not|not found|only|already|invalid|"
    r"required|created|added|updated|deleted|saved|signed)\b", re.IGNORECASE)
SHOWN_ERRORS = ("PurchaseError", "EventUpdateError")  # crud errors whose text is flashed


def strings(node: ast.AST) -> list[str]:
    """All string literals below a node, including the fixed parts of f-strings."""
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def called_name(node: ast.AST) -> str:
    return getattr(node.func, "id", "") if isinstance(node, ast.Call) else ""


def message_strings(tree: ast.Module) -> list[str]:
    """Texts given to flash() or a shown error, and every other literal with a space in it
    (message constants, form errors), except docstrings."""
    docstrings = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    found = [n.value for n in ast.walk(tree)
             if isinstance(n, ast.Constant) and isinstance(n.value, str)
             and " " in n.value.strip() and id(n) not in docstrings]
    for node in ast.walk(tree):
        if called_name(node) in ("flash", *SHOWN_ERRORS):
            found += strings(node)
    return found


@pytest.mark.parametrize("path", sorted((ROOT / "routes").glob("*.py")), ids=lambda p: p.name)
def test_route_messages_have_no_english(path):
    texts = message_strings(ast.parse(path.read_text(encoding="utf-8")))
    assert [t for t in texts if ENGLISH.search(t)] == []


def test_crud_errors_shown_to_users_have_no_english():
    texts = []
    for path in (ROOT / "crud").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if called_name(node) in SHOWN_ERRORS:
                texts += strings(node)
    assert len(texts) >= 10  # the errors were really collected
    assert [t for t in texts if ENGLISH.search(t)] == []


def test_the_check_finds_english_messages():
    tree = ast.parse('ERROR = "Name is required."\nflash(f"Venue #{x} deleted.")\nflash("Mekân silindi.")')
    assert {t for t in message_strings(tree) if ENGLISH.search(t)} == {"Name is required.", " deleted."}


def test_flash_and_error_page_are_turkish():
    app.config.update(TESTING=True)
    with app.test_client() as client:
        page = client.get("/profile", follow_redirects=True).get_data(as_text=True)
        assert re.search(r'<div class="flash flash-error" role="alert">Bu sayfayı görmek için giriş yap\.</div>', page)
        assert 'data-error-title="Sayfa bulunamadı"' in client.get("/no-such-page").get_data(as_text=True)
    assert 'lang="en"' not in (ROOT / "templates/base.html").read_text(encoding="utf-8")

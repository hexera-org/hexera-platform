# Responsibility: The browser the page tests start leaves nothing behind: not its own folder, nor the one Chrome makes beside it.
# Boundaries: tests/ui/_chrome.Browser alone, on a blank page.
from __future__ import annotations

import os
from pathlib import Path

import pytest
from _chrome import Browser, find_chrome

pytestmark = pytest.mark.ui


def test_a_closed_browser_leaves_no_folder():
    browser = Browser(find_chrome())
    assert browser.new_page().evaluate("1 + 1") == 2
    own = browser._profile
    beside = Path(os.readlink(own / "SingletonSocket")).parent
    assert own.is_dir() and beside.is_dir()
    browser.close()
    assert not own.exists() and not beside.exists()

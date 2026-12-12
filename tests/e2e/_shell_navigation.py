"""Navigate the responsive shell through the same controls as the reader."""

from __future__ import annotations


def open_pages(page) -> None:
    """Reach the arranged menu from either the chat list or a closed drawer."""
    page.wait_for_function("() => !!document.querySelector('.sidebar')?._x_dataStack")
    if page.locator(".hamburger-btn").is_visible():
        if not page.locator(".sidebar.mobile-open").count():
            page.locator(".hamburger-btn").click()
        page.wait_for_function("""() => {
            const r = document.querySelector('.sidebar.mobile-open')?.getBoundingClientRect();
            return r && r.left >= 0 && r.right <= innerWidth;
        }""")
        assert page.locator("aside.mobile-open").count() == 1
    elif page.locator(".chat-sidebar").count() and not page.locator(".sidebar.collapsed").count():
        page.locator(".shell-views button").first.click()
    page.locator(".sidebar .nav-links").wait_for(state="visible")

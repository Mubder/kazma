## Unused dependencies removed; the MCP page's Remove asks first (2026-12-14)

**Install** · An install carries 23 fewer Python packages and every page loads 50 KB less, and removing an MCP server now asks first and says when it failed.

The `ocr` extra no longer installs pytesseract or pdf2image (Kazma runs the Tesseract program itself), and the `test` extra no longer installs fakeredis. The `dev` extra drops locust, and the load tests that used it are gone, with the security minimums only locust's packages needed (werkzeug and msgpack). Settings → Packages lists the extras without them. Packages an existing install already has stay until you remove them.

The htmx browser library served one button: Remove on the MCP page, which removed a server without asking and said "Server removed" even when the removal failed. Remove now asks, in English or Arabic, and shows the server's error when it does not remove it.

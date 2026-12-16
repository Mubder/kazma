## A scraping proxy gets the address Kazma checked (2026-12-16)

**Security** · When pages are fetched through a scraping proxy, Kazma now asks the proxy for the exact public address it checked. It used to pass the site's name, and the proxy looked it up again, so a name with two answers could lead into the proxy's own network.

The proxy must allow tunnels to port 443, and to port 80 for plain `http` pages.

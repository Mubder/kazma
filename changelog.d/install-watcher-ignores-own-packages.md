## Installing a package for your own work no longer pages a change to Kazma (2026-12-18)

**Install** · The install watcher no longer watches the base Python's package and scripts folders when Kazma's environment never loads from them.

Kazma's `.venv` leaves the system's packages out, so a `pip install` into that Python for other work changes nothing Kazma runs. It was still reported as "Kazma's install was changed outside a deploy". A change to Python's own standard library is still reported.

## Scheduled works on every visit through the side menu (2026-12-15)

**Web UI** · Opening Scheduled a second time from the side menu no longer stops its page with an error.

The side menu runs a page's script again on each visit; Scheduled declared three names in a way that cannot be declared twice, so its second visit failed. A check now keeps every page script safe to run again.

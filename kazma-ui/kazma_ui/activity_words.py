"""The Activity page's words for what each logged route did.

The Activity page listed raw routes ("POST /api/chat/stream", "PUT
/api/memory/v2/chats/{chat_id}/memory": live, 6 Dec 2026). Each row now
reads as plain words from the catalog (``activity.action.<slug>``, English
and Arabic), and the route stays beside them as a detail.

:data:`RULES` is read in order; the first that matches a row's method and
route names its words. A pattern is the route template, alone with a
trailing ``$``, or a prefix that ends at a path segment (``/api/x`` matches
``/api/x/post``, never ``/api/xyz``). A method of ``*`` is any. Every route
the app serves that changes something (``POST``, ``PUT``, ``PATCH``,
``DELETE``: what the activity records) has words here
(``tests/test_activity_words.py``); a route with none reads
``activity.action.other``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

__all__ = ["OTHER", "RULES", "words_for"]

#: A route no rule names (the gate keeps this to none).
OTHER = "other"

#: (method or "*", pattern, slug), most specific first.
RULES: tuple[tuple[str, str, str], ...] = (
    # ── Chats ───────────────────────────────────────────────────────────
    ("POST", "/api/chat/stream$", "sent_message"),
    ("POST", "/api/chat/upload$", "attached_file"),
    ("POST", "/api/chat/abort$", "stopped_reply"),
    ("POST", "/api/chat/stop$", "stopped_reply"),
    ("POST", "/api/chat/steer$", "steered_reply"),
    ("POST", "/api/chat/sessions$", "started_chat"),
    ("DELETE", "/api/chat/sessions/{session_id}$", "deleted_chat"),
    ("PATCH", "/api/chat/sessions/{session_id}$", "renamed_chat"),
    ("POST", "/api/chat/sessions/{session_id}/archive$", "archived_chat"),
    ("POST", "/api/chat/sessions/{session_id}/unarchive$", "unarchived_chat"),
    ("POST", "/api/chat/sessions/{session_id}/pin$", "pinned_chat"),
    ("POST", "/api/chat/sessions/{session_id}/unpin$", "unpinned_chat"),
    ("POST", "/api/chat/sessions/{session_id}/move$", "moved_chat"),
    ("POST", "/api/chat/threads/{thread_id}/unknown-outcomes$", "settled_outcome"),
    ("PUT", "/api/memory/v2/chats/{chat_id}/memory$", "chat_memory"),
    ("*", "/api/sessions", "cleared_history"),
    ("*", "/api/replay", "chat_steps"),
    # ── Approvals ───────────────────────────────────────────────────────
    ("POST", "/api/approve/{thread_id}$", "answered_card"),
    ("POST", "/api/swarm/approvals/{approval_id}/decide$", "answered_card"),
    ("POST", "/api/pending-approvals/clear$", "cleared_cards"),
    ("*", "/api/divisions", "answered_request"),
    ("*", "/api/commitment", "answered_request"),
    # ── Documents and files ─────────────────────────────────────────────
    ("POST", "/api/documents$", "uploaded_document"),
    ("POST", "/api/documents/import$", "uploaded_document"),
    ("DELETE", "/api/documents/{document_id}$", "deleted_document"),
    ("POST", "/api/documents/{document_id}/delete$", "deleted_document"),
    ("POST", "/api/documents/jobs/{job_id}/retry$", "retried_document"),
    ("*", "/api/documents", "worked_documents"),
    ("*", "/api/space-files", "moved_file"),
    ("*", "/api/kb", "knowledge"),
    # ── Memory ──────────────────────────────────────────────────────────
    ("POST", "/api/memory/v2/episodes/{episode_id}/forget$", "forgot_memory"),
    ("POST", "/api/memory/v2/summaries/{summary_id}/forget$", "forgot_memory"),
    ("POST", "/api/memory/v2/beliefs/{belief_id}/invalidate$", "forgot_memory"),
    ("POST", "/api/memory/v2/beliefs/invalidate-batch$", "forgot_memory"),
    ("*", "/api/memory", "changed_memory"),
    # ── The person's own account ────────────────────────────────────────
    ("POST", "/api/auth/login$", "signed_in"),
    ("POST", "/api/auth/logout$", "signed_out"),
    ("PUT", "/api/settings/account/password$", "changed_password"),
    ("*", "/api/settings/account/tokens", "api_tokens"),
    ("*", "/api/account/photo", "changed_photo"),
    ("PUT", "/api/account/language$", "changed_language"),
    ("*", "/api/account/second-factor", "second_factor"),
    ("*", "/api/account", "changed_account"),
    ("*", "/api/settings/appearance", "changed_account"),
    ("*", "/api/settings/shortcuts", "changed_account"),
    ("*", "/api/nav-menu", "arranged_menu"),
    ("*", "/api/bookmarks", "bookmarks"),
    ("*", "/api/push", "notifications"),
    # ── People and spaces ───────────────────────────────────────────────
    ("*", "/api/people", "managed_people"),
    ("*", "/api/spaces", "changed_space"),
    ("*", "/api/invitations", "invitation"),
    ("*", "/api/saas", "managed_people"),
    # ── Work ────────────────────────────────────────────────────────────
    ("POST", "/api/x/post$", "posted_on_x"),
    ("*", "/api/x", "x_account"),
    ("*", "/api/swarm", "swarm"),
    ("POST", "/api/council$", "started_council"),
    ("DELETE", "/api/council/{council_id}$", "deleted_council"),
    ("*", "/api/council", "council"),
    ("*", "/api/research", "research"),
    ("*", "/api/scheduled", "scheduled"),
    ("*", "/api/ide", "code"),
    ("*", "/api/workspaces", "workspace"),
    ("*", "/api/workspace", "workspace"),
    ("*", "/api/github", "github"),
    ("*", "/api/email", "mail_calendar"),
    ("*", "/api/calendar", "mail_calendar"),
    ("*", "/api/voice", "voice"),
    ("*", "/api/import", "imported_history"),
    ("*", "/api/a2a", "another_agent"),
    ("*", "/api/pipelines", "pipelines"),
    # ── Models, tools and the install ───────────────────────────────────
    ("*", "/api/providers", "models"),
    ("*", "/api/provider", "models"),
    ("*", "/api/models", "models"),
    ("*", "/api/ollama", "models"),
    ("*", "/api/settings/model-details", "models"),
    ("*", "/api/settings/active_model", "models"),
    ("*", "/api/settings/models", "models"),
    ("*", "/api/settings/test-model", "models"),
    ("*", "/api/mcp", "tools"),
    ("*", "/api/settings/mcp", "tools"),
    ("*", "/api/settings/tools", "tools"),
    ("*", "/api/connectors", "tools"),
    ("*", "/api/skills", "tools"),
    ("*", "/api/settings/backup", "backup"),
    ("*", "/api/backup", "backup"),
    ("POST", "/api/settings/system/restart$", "restarted"),
    ("*", "/api/settings/system/restore", "restored_settings"),
    ("*", "/api/settings", "changed_settings"),
    ("*", "/api/system", "system"),
    ("*", "/api/setup", "setup"),
    ("*", "/api/gateway", "chat_apps"),
    ("*", "/api/webhooks", "chat_apps"),
    ("*", "/api/problems", "notices"),
    ("*", "/api/alerts", "notices"),
    ("*", "/api/runs", "notices"),
    ("*", "/api/support", "support"),
    ("POST", "/api/guide/ask$", "asked_guide"),
    ("POST", "/api/guide/check/{topic_id}$", "ran_guide_check"),
    ("*", "/api/security", "security"),
)


def _matches(pattern: str, route: str) -> bool:
    if pattern.endswith("$"):
        return route == pattern[:-1]
    return route == pattern or route.startswith(pattern.rstrip("/") + "/")


def _slug_for(action: str) -> str:
    """The words' slug for a logged action (``"<METHOD> <route template>"``):
    the first rule that matches, else :data:`OTHER`."""
    method, _, route = str(action or "").partition(" ")
    for rule_method, pattern, slug in RULES:
        if rule_method in ("*", method) and _matches(pattern, route):
            return slug
    return OTHER


def words_for(action: str, lang: str) -> str:
    """The plain words for *action* in *lang*, from the catalog."""
    from kazma_ui.i18n import t

    return t(f"activity.action.{_slug_for(action)}", lang)

"""Cross-platform interactive control builders.

Telegram uses inline keyboards; Discord uses message components; Slack uses
Block Kit.  Action *IDs* are shared (see :mod:`platform_callbacks`) so HITL
and model pickers behave the same on every platform.
"""

from __future__ import annotations

from typing import Any

from kazma_gateway.adapters.callback_store import encode_callback_data

__all__ = [
    "discord_approval_components",
    "discord_model_components",
    "discord_personality_components",
    "discord_provider_components",
    "slack_approval_blocks",
    "slack_model_blocks",
    "slack_personality_blocks",
    "slack_provider_blocks",
]


# ── Discord components (v2 action rows) ───────────────────────────────────


def discord_approval_components(
    request_id: str, *, approve_label: str = "", task: bool = True,
    approve: bool = True, deny_label: str = "", task_label: str = "", prompt_label: str = "",
) -> list[dict[str, Any]]:
    """HITL Approve / Deny / Approve-for-task buttons for Discord.

    A public action names itself on the approving button (*approve_label*)
    and has no task approval (``task=False``): one-time only (2026-10-16).
    *deny_label* and *task_label* are the other buttons' words in the card's
    language (``agent_handler.hitl_words.button_labels``).
    """
    del prompt_label
    deny = {
        "type": 2,
        "style": 4,
        "label": deny_label or "Deny",
        "custom_id": encode_callback_data(f"hitl:deny:{request_id}", max_bytes=100),
    }
    if not approve:
        return [{"type": 1, "components": [deny]}]
    rows: list[dict[str, Any]] = [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 3,
                    "label": approve_label or "Approve",
                    "custom_id": encode_callback_data(f"hitl:approve:{request_id}", max_bytes=100),
                },
                deny,
            ],
        },
    ]
    if task:
        rows.append({
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 1,
                    "label": task_label or "Approve for task",
                    "custom_id": encode_callback_data(f"hitl:approve_task:{request_id}", max_bytes=100),
                },
            ],
        })
    return rows


def discord_personality_components(personalities: list[str]) -> list[dict[str, Any]]:
    """Personality picker (up to 5 buttons, one row each if needed)."""
    rows: list[dict[str, Any]] = []
    row: list[dict[str, Any]] = []
    for name in personalities[:5]:
        row.append(
            {
                "type": 2,
                "style": 2,
                "label": name[:80],
                "custom_id": f"personality:{name}"[:100],
            }
        )
        if len(row) == 2:
            rows.append({"type": 1, "components": row})
            row = []
    if row:
        rows.append({"type": 1, "components": row})
    return rows


def discord_provider_components(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    row: list[dict[str, Any]] = []
    for p in providers[:10]:
        name = p.get("name", p.get("display_name", "?"))
        display = str(p.get("display_name", name))[:80]
        row.append(
            {
                "type": 2,
                "style": 1,
                "label": display,
                "custom_id": f"model_provider:{name}"[:100],
            }
        )
        if len(row) == 2:
            rows.append({"type": 1, "components": row})
            row = []
    if row:
        rows.append({"type": 1, "components": row})
    return rows


def discord_model_components(provider_name: str, models: list[str]) -> list[dict[str, Any]]:
    del provider_name
    rows: list[dict[str, Any]] = []
    for model_id in models[:15]:
        display = model_id.split("/")[-1] if "/" in model_id else model_id
        rows.append(
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": display[:80],
                        "custom_id": f"model_select:{model_id}"[:100],
                    }
                ],
            }
        )
    return rows


# ── Slack Block Kit ───────────────────────────────────────────────────────


def slack_approval_blocks(
    request_id: str, text: str = "Approval required", *, details: str | None = None,
    approve_label: str = "", task: bool = True, approve: bool = True,
    deny_label: str = "", task_label: str = "", prompt_label: str = "",
) -> list[dict[str, Any]]:
    """Keep the redacted decision visible when Slack renders blocks over text.

    A public action names itself on the approving button (*approve_label*)
    and has no task approval (``task=False``): one-time only (2026-10-16).
    *deny_label* and *task_label* are the other buttons' words in the card's
    language (``agent_handler.hitl_words.button_labels``).
    """
    del prompt_label
    elements: list[dict[str, Any]] = []
    if approve:
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": approve_label or "Approve"},
            "style": "primary",
            "value": f"hitl:approve:{request_id}",
            "action_id": f"hitl_approve_{request_id}",
        })
    elements.append({
        "type": "button",
        "text": {"type": "plain_text", "text": deny_label or "Deny"},
        "style": "danger",
        "value": f"hitl:deny:{request_id}",
        "action_id": f"hitl_deny_{request_id}",
    })
    if approve and task:
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": task_label or "Approve for task"},
            "value": f"hitl:approve_task:{request_id}",
            "action_id": f"hitl_approve_task_{request_id}",
        })
    blocks = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"⚠️ *{text}*"},
        },
        {
            "type": "actions",
            "block_id": f"hitl_actions_{request_id}",
            "elements": elements,
        },
    ]
    if details:
        # Section text is capped at 3,000 characters; a message allows 50 blocks.
        # Plain text keeps argument markup, mentions and links literal.
        sections = [
            {"type": "section", "text": {"type": "plain_text", "text": details[i:i + 3000], "emoji": False}}
            for i in range(0, min(len(details), 144000), 3000)
        ]
        if len(details) > 144000:
            sections.append({"type": "section", "text": {
                "type": "plain_text",
                "text": "More approval details are not shown. Do NOT approve this from chat; review the full request in Kazma web.",
                "emoji": False,
            }})
        blocks = sections + blocks[1:]
    return blocks


def slack_personality_blocks(personalities: list[str]) -> list[dict[str, Any]]:
    elements = [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": name[:75]},
            "value": f"personality:{name}",
            "action_id": f"personality_{i}",
        }
        for i, name in enumerate(personalities[:5])
    ]
    return [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Choose a personality*"},
        },
        {"type": "actions", "elements": elements},
    ]


def slack_provider_blocks(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    elements = []
    for i, p in enumerate(providers[:10]):
        name = p.get("name", p.get("display_name", "?"))
        display = str(p.get("display_name", name))[:75]
        elements.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": display},
                "value": f"model_provider:{name}",
                "action_id": f"model_provider_{i}",
            }
        )
    return [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Choose a provider*"},
        },
        {"type": "actions", "elements": elements},
    ]


def slack_model_blocks(provider_name: str, models: list[str]) -> list[dict[str, Any]]:
    del provider_name
    elements = []
    for i, model_id in enumerate(models[:15]):
        display = model_id.split("/")[-1] if "/" in model_id else model_id
        elements.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": display[:75]},
                "value": f"model_select:{model_id}",
                "action_id": f"model_select_{i}",
            }
        )
    # Slack max 5 buttons per actions block
    blocks: list[dict[str, Any]] = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Choose a model*"},
        }
    ]
    for i in range(0, len(elements), 5):
        blocks.append({"type": "actions", "elements": elements[i : i + 5]})
    return blocks


def discord_semantic_components(request_id: str, options: list[dict]) -> list[dict[str, Any]]:
    """Semantic clarify/confirm option buttons for Discord (one per option)."""
    buttons = []
    for opt in (options or []):
        oid = opt.get("id", "")
        label = (opt.get("label", oid) or "")[:80]
        buttons.append({
            "type": 2, "style": 4 if oid == "cancel" else 3,
            "label": label, "custom_id": encode_callback_data(f"hitl:opt:{oid}:{request_id}", max_bytes=100),
        })
    rows = [{"type": 1, "components": buttons[i:i + 5]} for i in range(0, len(buttons), 5)]
    return rows or discord_approval_components(request_id)


def slack_semantic_blocks(request_id: str, text: str, options: list[dict]) -> list[dict[str, Any]]:
    """Semantic clarify/confirm option buttons for Slack (one per option)."""
    elements = []
    for opt in (options or []):
        oid = opt.get("id", "")
        label = (opt.get("label", oid) or "")[:75]
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": label},
            "style": "danger" if oid == "cancel" else "primary",
            "value": f"hitl:opt:{oid}:{request_id}",
            "action_id": f"hitl_opt_{oid}_{request_id}"[:255],
        })
    if not elements:
        return slack_approval_blocks(request_id, text)
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"❓ *{text}*"}},
        {"type": "actions", "block_id": f"hitl_actions_{request_id}", "elements": elements},
    ]

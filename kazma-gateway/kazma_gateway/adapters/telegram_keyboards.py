"""Telegram inline keyboard builders — extracted from telegram adapter (S5)."""

from __future__ import annotations

from typing import Any

from kazma_gateway.adapters.callback_store import encode_callback_data

__all__ = [
    "build_approval_keyboard",
    "build_model_keyboard",
    "build_personality_keyboard",
    "build_provider_keyboard",
]


def build_approval_keyboard(
    request_id: str, *, task: bool = True, approve: bool = True, **labels: Any,
) -> dict[str, Any]:
    """Build an inline keyboard for HITL approval prompts.

    Three actions:
    - ✅ Approve: approve once (re-prompt next turn if the agent calls
      another danger tool).
    - ❌ Deny: deny the tool (agent must synthesize without it).
    - 🔓 Approve for task: auto-approve ALL danger tools for this thread
      until the user sends a new message (or the 10-minute TTL expires).
      Eliminates approval spam for multi-step tasks.

    A public action (X writes) names itself on the approving button
    (*approve_label*, "Post now") and has no task approval (``task=False``):
    it takes a one-time approval only (2026-10-16).

    *labels* are the buttons' words in the card's language
    (``approval_words.button_labels``); one not given is the install's
    (``approval_words.button_words``).
    """
    from kazma_gateway.approval_words import button_words

    words = button_words(labels)
    deny = {
        "text": f"❌ {words['deny_label']}",
        "callback_data": encode_callback_data(f"hitl:deny:{request_id}"),
    }
    if not approve:
        return {"inline_keyboard": [[deny]]}
    rows: list[list[dict[str, Any]]] = [
        [
            {
                "text": f"✅ {words['approve_label']}",
                "callback_data": encode_callback_data(f"hitl:approve:{request_id}"),
            },
            deny,
        ],
    ]
    if task:
        rows.append([
            {
                "text": f"🔓 {words['task_label']}",
                "callback_data": encode_callback_data(f"hitl:approve_task:{request_id}"),
            },
        ])
    return {"inline_keyboard": rows}


def build_semantic_keyboard(request_id: str, options: list[dict], **labels: Any) -> dict[str, Any]:
    """Build an inline keyboard for a semantic clarify/confirm card.

    One button per option (callback: ``hitl:opt:{option_id}:{request_id}``);
    with none, the approval buttons, in *labels*' words.
    """
    rows = []
    for opt in (options or []):
        oid = opt.get("id", "")
        label = opt.get("label", oid)[:60]
        rows.append([{
            "text": label,
            "callback_data": encode_callback_data(f"hitl:opt:{oid}:{request_id}"),
        }])
    return {"inline_keyboard": rows} if rows else build_approval_keyboard(request_id, **labels)


def build_personality_keyboard(personalities: list[str]) -> dict[str, Any]:
    """Build an inline keyboard for personality selection (top 3)."""
    return {
        "inline_keyboard": [
            [{"text": name, "callback_data": encode_callback_data(f"personality:{name}")}]
            for name in personalities[:3]
        ]
    }


def build_provider_keyboard(providers: list[dict[str, Any]]) -> dict[str, Any]:
    """Build inline keyboard for model provider selection (2 buttons per row)."""
    buttons: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for p in providers:
        name = p.get("name", p.get("display_name", "?"))
        display = p.get("display_name", name)
        row.append({"text": display, "callback_data": encode_callback_data(f"model_provider:{name}")})
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return {"inline_keyboard": buttons}


def build_model_keyboard(provider_name: str, models: list[str],
                         marked: dict[str, str] | None = None) -> dict[str, Any]:
    """Build inline keyboard for model selection within a provider.

    *marked* maps a model to words its button adds after the name (the
    active model its provider's location does not serve); the button still
    picks the model alone.

    Each button names ``provider:model`` (providers stage 3): one model name
    under two providers is two buttons that pick two things. A long one is
    stored and sent as a short token (``encode_callback_data``).
    """
    buttons: list[list[dict[str, str]]] = []
    for model_id in models:
        display = model_id
        if "/" in display:
            display = display.split("/")[-1]
        if (marked or {}).get(model_id):
            display = f"{display} {marked[model_id]}"
        ref = f"{provider_name}:{model_id}" if provider_name else model_id
        buttons.append(
            [{"text": display, "callback_data": encode_callback_data(f"model_select:{ref}")}]
        )
    return {"inline_keyboard": buttons}

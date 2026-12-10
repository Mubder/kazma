"""One durable-settings error response for every API write path."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from kazma_core.config_availability import ConfigStoreUnavailableError
from kazma_core.errors import validation_error

from kazma_ui.i18n import current_language


def install_config_error_handler(app: FastAPI) -> None:
    """Keep failed saves explicit, retryable and free of database secrets."""
    @app.exception_handler(ConfigStoreUnavailableError)
    async def unavailable(request: Request, exc: ConfigStoreUnavailableError) -> JSONResponse:
        # Kazma's sentence (the database's answer worded by refusal_reason).
        detail = validation_error(exc, max_chars=600)
        if current_language() == "ar":
            detail = "تعذر تأكيد حفظ الإعدادات في التخزين الدائم. تحقق من اتصال قاعدة البيانات ثم أعد التحميل والمراجعة قبل المحاولة مجدداً."
        return JSONResponse(
            status_code=503,
            content={"status": "error", "code": "config_store_unavailable", "detail": detail, "backend": exc.backend},
            headers={"Retry-After": "5"},
        )

    from kazma_core.security.vault import VaultKeyMismatch

    @app.exception_handler(VaultKeyMismatch)
    async def vault_key_wrong(request: Request, exc: VaultKeyMismatch) -> JSONResponse:
        # A secret saved while KAZMA_VAULT_KEY is not the vault's is refused,
        # never kept as plaintext (config_store._vault_scope_refusals): the
        # page says why, in the person's language.
        if current_language() == "ar":
            detail = ("لم يُحفظ: مفتاح KAZMA_VAULT_KEY ليس مفتاح خزنة هذا التثبيت، فلا يحفظ كاظمه به أي سر "
                      "ولم يتغيّر شيء. الأمر `kazma vault check-key` يبيّن ما يفتحه المفتاح.")
        else:
            detail = ("Not saved: KAZMA_VAULT_KEY is not this install's vault key, so Kazma saves no secret with "
                      "it and nothing was changed. `kazma vault check-key` says what the key opens.")
        return JSONResponse(status_code=503, content={"status": "error", "code": "vault_key_wrong", "detail": detail})

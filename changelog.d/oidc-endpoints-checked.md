## Sign-in with an outside provider sends nothing to unknown hosts (2026-12-16)

**Security** · With OIDC sign-in, the provider's own document names where Kazma sends the sign-in code and the client secret. Kazma now uses an address only on the provider's own host, on one Google or Microsoft is known to use, or on one you name in `KAZMA_OIDC_ENDPOINT_HOSTS`. It must be a public `https` address, and redirects are not followed. A provider on your own network still works.

If your provider signs in on another host (Amazon Cognito does), set that variable before you update. The log names the host when one is refused. Kazma must reach the provider itself: a proxy from `HTTPS_PROXY` is no longer used for sign-in.

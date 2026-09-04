# Prompt for future migration

```text
You are migrating browser-based AI access from an application into the standalone
Python package browser-ai-client. Keep all provider-specific selectors and flows
inside browser_ai_client/providers, not in the host application.

Requirements:
1. The public provider API is start(), stop(), ensure_ready(), ask(),
   upload_files(), send_message(), wait_for_response().
2. Use a separate persistent Playwright profile per provider.
3. Do not depend on Telegram, marketplace code, application configuration, or API keys.
4. DeepSeek must support its optional "Send to recognition mode" action after file upload.
5. Gemini must detect the Google sign-in page and fail clearly without pretending a request was sent.
6. Detect a new assistant response rather than returning a stale earlier message.
7. Keep screenshots and logs configurable by the library consumer.
8. Add/adjust provider selectors only in the provider module and cover the changes with tests or a reproducible smoke script.
9. Support user-mediated provider login. Optional username/password inputs may fill a visible provider form, but must never be logged or persisted by the library. If credentials are absent or rejected, keep the browser open for manual input and expose the failure explicitly.
10. Credentials configuration must be opt-in, local and ignored by Git. Support environment-variable references; never log credential values or write them back to a file.
11. Provide a transferable interactive onboarding command that creates separate persistent profiles, guides a user through browser login one provider at a time, and never asks for or prints passwords/MFA codes.
12. Keep arbitrary local-file attachments supported. Typed audio/image/document helpers must select provider file inputs using current UI capabilities and raise `UploadError` instead of silently sending a prompt without a rejected attachment.
13. Keep browser lifetime and conversation reuse independently configurable. The default client must retain its browser after `ask()` and restore a same-provider conversation URL from its private persistent profile; explicit `stop()` remains a shutdown operation.
```

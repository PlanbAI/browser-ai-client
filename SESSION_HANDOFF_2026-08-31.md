# Архив сессии / handoff — 31.08.2026

Этот файл сохраняет контекст разработки `browser-ai-client`, чтобы продолжить
работу на другом компьютере или в новой сессии. Он не содержит паролей, cookie,
Google MFA-кодов или содержимого private persistent profiles.

## Цель проекта

Независимая async Python-библиотека на Playwright для веб-интерфейсов LLM без
API-ключей. Она не зависит от Telegram, OLX/eBay или marketplace-логики.

Поддерживаемые провайдеры:

- `DeepSeekClient`
- `GeminiClient`
- `ChatGPTClient`
- `QwenClient`
- `KimiClient`
- `PerplexityClient`
- `HuggingChatClient`
- `BrowserAIClient` / `FailoverChatClient` для выбора и fallback.

Единый базовый API: `start()`, `stop()`, `ensure_ready()`, `ask()`,
`upload_files()`, `send_message()`, `wait_for_response()`.

Дополнительный API авторизации: `login_with_google()`,
`wait_for_google_login()`, `login()`, `wait_for_manual_login()`.

## Что реализовано за эту сессию

### Надёжность библиотеки

- Typed errors: `BrowserAIError`, `AuthenticationRequiredError`, `UploadError`,
  `ResponseTimeoutError`, `CredentialsConfigError`.
- Configurable `timeout`, `navigation_timeout`, `profile_dir`, `debug_dir`,
  `debug_hook`, logging.
- Screenshots при ошибках и явные errors вместо пустой строки.
- Проверка выбора/загрузки файлов и provider-specific attachment selectors.
- Response polling переживает transient navigation / Playwright error
  `Execution context was destroyed`.
- Persistent profiles раздельны по умолчанию:
  `.browser_profiles/<provider>`.
- `.gitignore` исключает browser profiles, debug, credential files и build
  artefacts.

### Провайдеры и найденные живые селекторы

- **ChatGPT**: добавлены `textarea.wm-composer-textarea`,
  `textarea[name="prompt"]`, `div[class*="messageCopy"]`,
  `li[class*="messageTurn"]`; закрывается cookie-dialog.
- **DeepSeek**: добавлены `textarea[placeholder*="DeepSeek" i]` и `textarea`.
  Также `/sign_in` распознаётся как login page.
- **Qwen**: добавлен `textarea.message-input-textarea` и Qwen placeholder.
- **HuggingChat**: закрывается welcome dialog `Start chatting`.
- Gemini, Kimi, Perplexity имеют отдельные selectors и upload triggers.

### Router / fallback

`BrowserAIClient(["qwen", "perplexity", "huggingchat"])`:

- `supported_providers()` возвращает доступные имена.
- `select_provider(name)` вручную меняет текущий provider.
- Только `ResponseTimeoutError` запускает fallback по умолчанию.
- Ошибки login/upload не маскируются fallback-ом.
- При fallback prompt и files повторно отправляются следующему сервису.

### Авторизация

- Google OAuth user-mediated: библиотека открывает flow, но не получает пароль,
  cookie, MFA или API key.
- Username/password login: `login(username, password)` не логирует и не
  записывает credentials. При отсутствии/отказе credentials остаётся открытый
  браузер для ручного ввода, причина есть в `last_login_error`.
- `credentials.py` добавляет opt-in `CredentialsStore` и
  `ProviderCredentials`.
- В корне есть `.browser_ai_credentials.json` с пустым `providers` и
  `credentials.example.json`. Первый файл ignored by Git.
- Поддержаны plaintext `username` / `password` и рекомендованные
  `username_env` / `password_env`.

### Onboarding для передачи другим пользователям

Добавлен интерактивный CLI:

```bash
python -m pip install .
playwright install chromium
browser-ai-login
```

Альтернатива из checkout:

```bash
python scripts/setup_profiles.py
```

Он последовательно открывает visible browser для всех providers кроме Kimi по
умолчанию, ждёт ручной login и создаёт профили пользователя. Опции:

```bash
browser-ai-login --providers deepseek gemini chatgpt
browser-ai-login --providers kimi --method manual
browser-ai-login --method password --credentials-file .browser_ai_credentials.json
```

Запускать CLI должен сам конечный пользователь в своём interactive desktop
terminal. Фоновый процесс агента может открыть Chromium в невидимой сессии.

## Вспомогательные scripts

- `scripts/smoke_import.py` — offline public API smoke check.
- `scripts/live_query.py` — отправляет реальный prompt одному provider;
  сохраняет UTF-8 ответ с `--response-file`.
- `scripts/google_login.py` — открывает manual Google OAuth одного provider.
- `scripts/open_provider.py` — держит provider browser открытым для ручного login.
- `scripts/setup_profiles.py` — wrapper для `browser-ai-login`.

## Результаты реальных запросов

Использованный prompt:

> Ты эксперт по перепродаже бывших в употреблении товаров на OLX.pt. За сколько
> можно продать наушники JBL Wave Buds 2 в хорошем состоянии? Дай цену в евро,
> краткое обоснование и стратегию размещения объявления.

### Успешные

- **ChatGPT**: рекомендует выставить `32 €`, реально продать `27–30 €`, быстрая
  продажа `27–28 €`. Ответ: `debug/live-query/chatgpt-response.txt`.
- **Gemini**: диапазон `25–30 €`, начать с `35 €`, минимум `25 €`. Ответ:
  `debug/live-query/gemini-response.txt`.
- **DeepSeek** (после ручного Google login): диапазон `35–45 €`, выставить
  `45 €`, минимум `35 €`. Ответ:
  `debug/live-query/deepseek-response.txt`.

### Предыдущие ограничения до login

- Perplexity отвечал «Зарегистрируйтесь и повторите свой запрос».
- Qwen не вернул ответ за 65 секунд в guest mode.
- HuggingChat требовал авторизацию после onboarding.
- Kimi показывал китайский QR/phone login; пока исключён из setup default.

## Состояние авторизации, сообщённое пользователем

Пользователь вручную сообщил, что Google login завершён для:

- DeepSeek — дополнительно реально проверен успешным prompt.
- ChatGPT — login заявлен; ранее guest response тоже успешно работал.
- Perplexity — login заявлен, повторный live query после login ещё не делался.
- Qwen — login заявлен, повторный live query после login ещё не делался.
- Gemini — login заявлен; live prompt работал и до этого.
- HuggingChat — login заявлен, повторный live query после login ещё не делался.

Перед проверкой через Playwright нужно закрыть обычные Chrome-окна с тем же
`--user-data-dir`, иначе профиль будет заблокирован. Затем можно запускать:

```bash
python scripts/live_query.py --provider perplexity --timeout 65 \
  --response-file debug/live-query/perplexity-response.txt
```

На Windows PowerShell перенесите команду в одну строку или используйте обратный
апостроф вместо `\`.

## Важные файлы

```text
src/browser_ai_client/core.py          Base client, lifecycle, login, debug
src/browser_ai_client/failover.py      BrowserAIClient router
src/browser_ai_client/credentials.py   Local credentials config loader
src/browser_ai_client/onboarding.py    browser-ai-login CLI
src/browser_ai_client/{provider}.py    Provider selectors/workflows
tests/test_core.py                     Offline tests
README.md                              Public documentation
MIGRATION_PROMPT.md                    Requirements for future changes
credentials.example.json               Safe template
.browser_ai_credentials.json          Empty ignored local config
```

## Проверки на момент handoff

Последняя полная проверка до добавления этого архивного файла:

```text
python -m compileall -q src tests scripts
python -m unittest discover -s tests -v
python -m browser_ai_client.onboarding --help
python -m pip install --no-deps -e .
browser-ai-login --help
```

После первоначального handoff добавлены typed attachments: `Attachment`,
`AttachmentKind`, `AttachmentCapabilities`, `upload_attachments()`,
`upload_audio()`, `upload_images()`, `upload_documents()` и runtime
`attachment_capabilities()`. File input выбирается по HTML `accept` атрибуту;
формат окончательно принимает UI provider, иначе возникает `UploadError`.

Последняя проверка: `19 tests passed`; CLI, smoke import и editable install
успешны. Версия в `pyproject.toml`: `0.10.0`.

После этого добавлены `keep_browser_open` и `reuse_chat` (оба `True` по
умолчанию), `current_chat_url` и `reset_chat()`. Последняя проверка после этих
изменений: `22 tests passed`, compile, smoke import и editable install успешны.
Версия: `0.11.0`.

## Безопасный перенос на другой компьютер

1. Перенести исходный код и этот `SESSION_HANDOFF_2026-08-31.md`.
2. **Не переносить** `.browser_profiles` и `.browser_ai_credentials.json` через
   Git, публичное облако или мессенджер: это приватные browser sessions и,
   возможно, credentials.
3. Установить пакет и Chromium.
4. Новый пользователь запускает `browser-ai-login` на своём компьютере.
5. После onboarding проверить providers через `scripts/live_query.py`.

## Git

Коммиты в этой сессии не создавались по явному требованию пользователя.

# Инструкция для AI-агента: browser-ai-client

## Назначение

`browser-ai-client` — независимая async Python-библиотека на Playwright для
работы с веб-чатами LLM **без API-ключей**. Поддерживаются DeepSeek, Gemini,
ChatGPT, Qwen, Kimi, Perplexity и HuggingChat.

Библиотека не должна зависеть от Telegram, OLX/eBay, marketplace-логики,
внешнего приложения или его конфигурации.

## Неизменяемые правила

1. Не добавляй API-ключи, Telegram, OLX/eBay или marketplace-код.
2. Не запрашивай, не логируй и не сохраняй пароли, cookie, MFA-коды или Google
   credentials. User-mediated login выполняется только в видимом браузере.
3. Не коммить, не пушь и не создавай PR без явного запроса пользователя.
4. Не передавай и не добавляй в Git `.browser_profiles`,
   `.browser_ai_credentials.json`, screenshots или реальные ответы с private
   данными.
5. При критической ошибке не возвращай пустую строку: используй typed exception
   или явный `False` для login flow с `last_login_error`.

## Архитектура

```text
src/browser_ai_client/
  core.py          BrowserChatClient: lifecycle, selectors, upload, response,
                   screenshots, Google/manual login
  exceptions.py    BrowserAIError и typed subclasses
  credentials.py   Opt-in JSON credentials store; не пишет credentials
  failover.py      BrowserAIClient / FailoverChatClient и ordered fallback
  onboarding.py    CLI browser-ai-login для нового пользователя
  deepseek.py, gemini.py, chatgpt.py, qwen.py, kimi.py,
  perplexity.py, huggingchat.py
                   Provider-specific URLs, selectors, exceptional flows
  __init__.py      Только публичный API
scripts/
  live_query.py       Реальная проверка одного provider (отправляет prompt)
  google_login.py     Открывает manual Google OAuth одного provider
  open_provider.py    Держит окно provider открытым для ручного login
  setup_profiles.py   Wrapper для browser-ai-login
tests/test_core.py    Offline tests без реальных browser запросов
```

## Публичный API

Все provider clients должны сохранять методы:

```python
start()
stop()
ensure_ready()
ask(prompt, files=None, timeout=None)
upload_files(paths)
send_message(prompt)
wait_for_response(timeout=None, baseline_count=0, baseline_text="")
```

Дополнительные методы login:

```python
login_with_google()
wait_for_google_login(timeout=300)
login(username=None, password=None, timeout=30)
wait_for_manual_login(timeout=300)
```

Typed local attachments:

```python
upload_attachments(attachments)
upload_audio(paths)
upload_images(paths)
upload_documents(paths)
attachment_capabilities()
```

Используй `Attachment(path, AttachmentKind.AUDIO|IMAGE|DOCUMENT|...)`, если
сайт показывает несколько file inputs. Не заявляй универсальную поддержку
microphone/voice-recording: UI permissions для записи звука provider-specific.

`BrowserAIClient` принимает ordered provider list и повторяет запрос только
после `ResponseTimeoutError`. Login и upload errors не должны скрываться
fallback-ом.

## Browser lifetime и reusable chat

- `keep_browser_open=True` (default) не вызывает automatic `stop()` после
  `ask()`. `stop()` всегда остаётся явным shutdown.
- `reuse_chat=True` (default) сохраняет последний provider conversation URL в
  private profile state и восстанавливает его для нового client instance.
- `reset_chat()` удаляет сохранённую ссылку и открывает новый chat.
- `keep_browser_open=False, reuse_chat=False` предназначены для stateless
  single-request сценариев.
- Не меняй эти два флага как одну настройку: browser lifecycle и conversation
  reuse независимы.

## Persistent profiles и авторизация

- По умолчанию профиль каждого provider находится в
  `.browser_profiles/<provider>`.
- Один profile нельзя одновременно использовать обычным Chrome и Playwright:
  перед live-проверкой закрывай Chrome-окно с тем же `--user-data-dir`.
- Профили намеренно раздельны. Google session не распространяется между ними.
- Для нового пользователя запускай локально `browser-ai-login`; не пытайся
  автоматизировать пароль/MFA.
- Kimi исключён из onboarding default из-за QR/phone login; включается явно:
  `browser-ai-login --providers kimi --method manual`.

## Credentials config

- Используй только opt-in параметр `credentials_file`.
- Безопасный шаблон: `credentials.example.json`.
- Локальный ignored файл: `.browser_ai_credentials.json`.
- Предпочитай `username_env` / `password_env`; plaintext `username` /
  `password` допустимы только по явному выбору пользователя.
- `credentials_file` не должен автоматически отправлять login: credentials
  используются только после явного `await client.login()`.

## Как менять provider selectors

1. Меняй selectors и special flow только в модуле соответствующего provider.
2. Сначала воспроизведи проблему через screenshot/debug hook или
   `scripts/live_query.py` **только с разрешения пользователя**, потому что он
   отправляет реальный prompt в сторонний сервис.
3. Добавляй наиболее специфичный стабильный selector перед fallback selector.
4. Не используй хрупкие dynamic CSS hashes, если есть semantic attribute,
   aria-label, test id или устойчивая часть класса.
5. Добавь offline regression test либо задокументированный smoke сценарий.

## Реальные результаты и известные особенности

- ChatGPT: current composer `textarea.wm-composer-textarea`; answer
  `div[class*="messageCopy"]`.
- DeepSeek: current composer включает `textarea[placeholder*="DeepSeek" i]`.
- Qwen: guest mode ранее не дал ответ за 65 секунд; login необходим для
  повторной live-проверки.
- Perplexity ранее отвечал «Зарегистрируйтесь и повторите свой запрос» до login.
- HuggingChat требует login после welcome dialog.
- DeepSeek, ChatGPT и Gemini успешно отвечали на реальный prompt в текущей
  сессии. Более подробный журнал — `SESSION_HANDOFF_2026-08-31.md`.
- Версия `0.10.0` добавляет typed attachments и выбирает file input по текущему
  HTML `accept` атрибуту. Формат всё равно окончательно принимает или отклоняет
  сам provider; отклонение должно приводить к `UploadError`.
- Версия `0.11.0` добавляет persistent reusable-chat URL и configurable
  automatic browser cleanup.

## Проверки перед завершением изменений

Не отправляй реальные prompts без разрешения. Для обычных изменений выполни:

```powershell
$env:PYTHONPATH = 'src'
python -m compileall -q src tests scripts
python -m unittest discover -s tests -v
python scripts/smoke_import.py
python -m pip install --no-deps -e .
browser-ai-login --help
```

Сообщи пользователю: изменённые файлы, результаты проверок, известные
ограничения и факт отсутствия commit (если его не просили).

## Передача проекта другому пользователю

Передавать можно исходный код, `README.md`, `AI_AGENT_GUIDE.md` и
`SESSION_HANDOFF_2026-08-31.md`. Не переносить чужие profiles или credentials.
На новом компьютере пользователь должен установить Chromium и пройти
`browser-ai-login` в своём interactive desktop terminal.

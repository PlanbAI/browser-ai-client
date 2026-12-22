# browser-ai-client

**Для приложений, которые обращаются к серверу:** [описание шлюза v2](v2/README.md) · [подключение и примеры запросов](OPENCODE_API.md) · [статус развёртывания](v2/STATUS.md). В шлюзе v2 изображения для Perplexity по умолчанию отключены. Для картинок используйте Gemini или ChatGPT.

## Python-библиотека

Независимая async-библиотека на Playwright для веб-чатов DeepSeek, Gemini, ChatGPT, Qwen, Kimi, Perplexity и HuggingChat. Она использует **ручной вход в браузере и persistent profile**, а не API-ключи. В пакет не входит логика Telegram, OLX, eBay или marketplace.

> Веб-интерфейсы поставщиков могут менять DOM, лимиты и правила использования. Проверяйте правила соответствующего сервиса и обновляйте библиотеку при изменении селекторов.

## Установка

```bash
python -m pip install -e .
python -m playwright install chromium
```

Для проверок без браузера:

```bash
python -m unittest discover -s tests -v
python scripts/smoke_import.py
```

## Первый вход

У каждого клиента свой профиль. В первый раз откройте видимый браузер, завершите вход на странице провайдера и затем остановите клиент. Cookies сохранятся в `profile_dir`; не добавляйте этот каталог в репозиторий и не передавайте его третьим лицам.

```python
import asyncio
from browser_ai_client import GeminiClient

async def login_once():
    client = GeminiClient(headless=False, profile_dir=".profiles/gemini")
    await client.start()  # Выполните вход в открывшемся окне.
    input("Нажмите Enter после завершения входа...")
    await client.ensure_ready()
    await client.stop()

asyncio.run(login_once())
```

## Передача библиотеки другому пользователю

Не передавайте другому пользователю свои `.browser_profiles` или `.browser_ai_credentials.json`: в них содержатся сессии и потенциально credentials. После установки из checkout или wheel получатель запускает интерактивный setup **в своём локальном терминале**:

```bash
python -m pip install .
playwright install chromium
browser-ai-login
```

Команда последовательно открывает видимое окно для DeepSeek, Gemini, ChatGPT, Qwen, Perplexity и HuggingChat, ожидает ручного завершения Google OAuth и сохраняет отдельный профиль для каждого. Она не запрашивает пароль или MFA-код. Kimi исключён по умолчанию из-за QR/телефонного login-flow; при необходимости:

```bash
browser-ai-login --providers kimi --method manual
```

Эквивалент для checkout из репозитория: `python scripts/setup_profiles.py`. Можно ограничить набор, например `browser-ai-login --providers deepseek gemini chatgpt`, либо использовать локальный credentials-файл только для `--method password`.

### Вход через Google

Для сервисов, которые показывают `Continue with Google`, библиотека может открыть OAuth-поток, но **никогда не принимает пароль, cookie или MFA-код Google**. Вход выполняется вами в видимом браузере и сохраняется только в выбранном persistent profile:

```python
from browser_ai_client import BrowserAIClient

client = BrowserAIClient(["perplexity"], headless=False, profile_dir=".profiles")
await client.login_with_google()          # Открывает сайт, затем кнопку Google OAuth.
await client.wait_for_google_login(300)   # В это время завершите вход в окне браузера.
await client.stop()
```

Также есть ручной helper:

```bash
python scripts/google_login.py --provider perplexity
```

Работают те же методы у каждого конкретного клиента (`DeepSeekClient`, `GeminiClient`, `ChatGPTClient`, `QwenClient`, `KimiClient`, `PerplexityClient`, `HuggingChatClient`). Возможность Google OAuth определяется самим сервисом и его регионом: если сайт не показывает кнопку Google, будет `AuthenticationRequiredError` с ясным сообщением. В этом случае используйте поддерживаемый сервисом ручной способ входа; пароли нельзя и не нужно передавать библиотеке.

### Логин по имени пользователя и паролю с ручным fallback

`login()` заполняет форму текущего сайта только когда переданы **оба** значения. Библиотека не логирует и не записывает их в профиль/файл. Если данных нет, форма изменилась или сервис отклонил вход, метод возвращает `False`, оставляет видимое окно открытым и помещает подробность в `last_login_error`; можно продолжить ввод вручную.

```python
client = PerplexityClient(headless=False, profile_dir=".profiles/perplexity")

# Нет credentials: откроется штатная форма сайта для ручного ввода.
if not await client.login():
    await client.wait_for_manual_login(timeout=300)

# Credentials поступают только из безопасного хранилища приложения,
# а не из исходного кода или аргументов командной строки.
success = await client.login(username=account_username, password=account_password)
if not success:
    print(client.last_login_error)
    await client.wait_for_manual_login(timeout=300)
```

Для этого сценария обязателен `headless=False`: CAPTCHA, MFA и изменённые формы всегда должен завершать пользователь в браузере.

### Локальный файл credentials

В проект уже добавлен пустой `.browser_ai_credentials.json`, исключённый из Git. При необходимости его можно восстановить из `credentials.example.json`. Рекомендуемый вариант — хранить значения в переменных окружения, а в JSON оставить только их имена:

```json
{
  "providers": {
    "deepseek": {
      "username_env": "DEEPSEEK_USERNAME",
      "password_env": "DEEPSEEK_PASSWORD"
    }
  }
}
```

Также поддерживаются поля `username` и `password`, но это plaintext: ограничьте доступ к файлу только своей учётной записи и не размещайте его в облачных папках или репозитории.

```python
client = BrowserAIClient(
    ["deepseek", "gemini"],
    headless=False,
    credentials_file=".browser_ai_credentials.json",
)
await client.start()
if not await client.login():
    # В конфиге нет этой пары, форма изменилась или вход отклонён.
    print(client.client.last_login_error)
    await client.wait_for_manual_login()
```

`credentials_file` ничего не делает до явного вызова `login()`. Значения не выводятся в логах, не сохраняются библиотекой и не передаются другим провайдерам.

## DeepSeek

```python
import asyncio
from browser_ai_client import DeepSeekClient

async def main():
    client = DeepSeekClient(
        headless=False,
        profile_dir=".profiles/deepseek",
        timeout=120,
        debug_dir="debug",
    )
    await client.start()
    try:
        answer = await client.ask(
            "Опиши содержимое прикреплённого изображения.",
            files=["C:/images/item.jpg"],
        )
        print(answer)
    finally:
        await client.stop()

asyncio.run(main())
```

DeepSeek отправляет каждый файл отдельно и нажимает предложенное сайтом действие `Send to recognition mode` / «Отправить в режим распознавания».

## Gemini

```python
import asyncio
from browser_ai_client import GeminiClient

async def main():
    client = GeminiClient(headless=True, profile_dir=".profiles/gemini", timeout=120)
    await client.start()
    try:
        print(await client.ask("Суммируй этот документ.", files=["C:/docs/report.pdf"]))
    finally:
        await client.stop()

asyncio.run(main())
```

## ChatGPT

```python
import asyncio
from browser_ai_client import ChatGPTClient

async def main():
    client = ChatGPTClient(headless=False, profile_dir=".profiles/chatgpt", timeout=120)
    await client.start()
    try:
        print(await client.ask("Проанализируй вложенный документ.", files=["C:/docs/report.pdf"]))
    finally:
        await client.stop()

asyncio.run(main())
```

При первом запуске выполните вход в ChatGPT в видимом окне (`headless=False`). Страница OpenAI Auth распознаётся как требующая авторизации; затем используйте тот же `profile_dir` для следующих запусков.

## Qwen, Kimi, Perplexity и HuggingChat

Эти провайдеры используют идентичный API и отдельные профили по умолчанию (`qwen`, `kimi`, `perplexity`, `huggingchat`). Замените импорт и конструктор в примере:

```python
from browser_ai_client import QwenClient, KimiClient, PerplexityClient, HuggingChatClient

# Любой из классов ниже; первый вход выполняется с headless=False.
client = PerplexityClient(headless=False, profile_dir=".profiles/perplexity", timeout=120)
```

Адреса веб-интерфейсов: `chat.qwen.ai`, `kimi.com`, `www.perplexity.ai` и `huggingface.co/chat`. Доступность моделей, входа и загрузки файлов определяется текущими бесплатными лимитами и возможностями сайта. Если конкретный сайт не показывает control вложений, `upload_files()` явно вызовет `UploadError`, а не отправит prompt без файла.

## Выбор провайдера и fallback при timeout

`BrowserAIClient` (также доступен как `FailoverChatClient`) принимает упорядоченный список. Он отправляет запрос только текущему провайдеру. Если тот не вернул новый стабильный ответ и выбросил `ResponseTimeoutError`, тот же запрос будет отправлен следующему провайдеру; успешно ответивший становится текущим.

```python
import asyncio
from browser_ai_client import BrowserAIClient

async def main():
    print(BrowserAIClient.supported_providers())
    client = BrowserAIClient(
        ["qwen", "perplexity", "huggingchat"],
        headless=False,
        profile_dir=".profiles/failover",  # внутри создаётся папка на каждого провайдера
        timeout=90,
    )
    await client.start()  # Войдите в текущий Qwen при первом запуске.
    try:
        print(await client.ask("Кратко объясни эту тему."))
        print("Ответил:", client.current_provider)
        client.select_provider("perplexity")  # Явный выбор из настроенного списка.
    finally:
        await client.stop()

asyncio.run(main())
```

Fallback по умолчанию **не** маскирует `AuthenticationRequiredError`, `UploadError` и другие ошибки браузера: они требуют явного исправления. Выполните первый ручной login для каждого провайдера, который может быть использован в цепочке. Повторная отправка означает, что prompt и файлы будут переданы следующему сервису; используйте fallback только когда это допустимо.

## Ошибки, таймауты и отладка

Критические сбои не маскируются пустой строкой:

```python
from browser_ai_client import (
    AuthenticationRequiredError, BrowserAIError,
    ResponseTimeoutError, UploadError,
)

try:
    answer = await client.ask("Проанализируй файл", files=["C:/docs/a.pdf"])
except AuthenticationRequiredError:
    # Запустите с headless=False и войдите в сохранённый profile_dir.
    pass
except UploadError as error:
    print("Вложение не принято:", error)
except ResponseTimeoutError:
    print("Новый стабильный ответ не появился вовремя")
except BrowserAIError as error:
    print("Ошибка браузерной автоматизации:", error)
    if error.debug_screenshot:
        print("Screenshot:", error.debug_screenshot)
```

`timeout` задаёт стандартное ожидание ответа в секундах, `navigation_timeout` — загрузку страницы. Передайте `debug_dir`, чтобы при библиотечных ошибках сохранялся screenshot, и/или `debug_hook(label, screenshot_path)` для своей телеметрии. Логи стандартные Python logging: например, `logging.basicConfig(level=logging.INFO)`.

## Жизненный цикл браузера и повторное использование чата

Два независимых параметра управляют состоянием клиента:

- `keep_browser_open=True` — `ask()` не закрывает browser context после ответа
  (default). Явный `await client.stop()` всегда закрывает браузер.
- `reuse_chat=True` — сохраняет последний URL чата в persistent profile и
  открывает его после создания нового экземпляра клиента (default).

```python
client = DeepSeekClient(
    headless=False,
    profile_dir=".profiles/deepseek",
    keep_browser_open=True,
    reuse_chat=True,
)
await client.start()
try:
    first = await client.ask("Первый вопрос")
    second = await client.ask("Продолжи предыдущий ответ")  # Тот же чат.
    print(client.current_chat_url)
finally:
    await client.stop()  # Закрывать только при завершении приложения.
```

Чтобы начать новый chat и удалить сохранённую ссылку:

```python
await client.reset_chat()
```

Для stateless single-request сценария используйте
`keep_browser_open=False, reuse_chat=False`.

## Вложения: файлы, изображения, аудио и документы

`upload_files()` по-прежнему принимает любые локальные файлы. Для явного типа есть typed API:

```python
from browser_ai_client import Attachment, AttachmentKind

await client.upload_audio(["C:/audio/voice-note.m4a"])
await client.upload_images(["C:/photos/item.jpg"])
await client.upload_documents(["C:/docs/manual.pdf"])

await client.upload_attachments([
    Attachment("C:/audio/voice-note.m4a", AttachmentKind.AUDIO),
    Attachment("C:/docs/manual.pdf", AttachmentKind.DOCUMENT),
])
```

Библиотека выбирает file input по текущему `accept` атрибуту сайта, а затем
проверяет принятие вложения UI. Узнать фактически доступные input ограничения
после `start()` можно так:

```python
capabilities = await client.attachment_capabilities()
print(capabilities.accept_values)
```

Поддержка форматов определяется текущим интерфейсом конкретного provider и его
тарифом/регионом. Если сайт отклоняет аудио, видео, архив или иной файл,
возникнет `UploadError`; prompt без этого вложения не будет тихо отправлен.
Автоматизация microphone/voice-recording controls намеренно не заявлена как
универсальная возможность: это отдельный permission- и UI-flow каждого сайта.

## Публичный API

Все клиенты имеют единый async API:

- `start()` / `stop()` — жизненный цикл persistent Chromium context;
- `ensure_ready()` — проверяет доступность и авторизацию;
- `login_with_google()` / `wait_for_google_login()` — ручной OAuth через Google в видимом браузере;
- `login()` / `wait_for_manual_login()` — optional username/password и ручной fallback;
- `ask(prompt, files=None, timeout=None)` — полный сценарий;
- `upload_files(paths)` — загрузка с проверкой принятия каждого файла;
- `upload_attachments()`, `upload_audio()`, `upload_images()`, `upload_documents()` — typed local attachments;
- `attachment_capabilities()` — runtime `accept` ограничения file inputs;
- `current_chat_url` / `reset_chat()` — reusable conversation state;
- `send_message(prompt)` и `wait_for_response(...)` — низкоуровневые шаги.

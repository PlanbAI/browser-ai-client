# Browser AI Client 2.0.0 — Gateway

Шлюз принимает запросы через OpenAI-совместимый HTTP API и направляет их в DeepSeek, Gemini, ChatGPT или Perplexity. Браузер может работать на сервере или на подключённой рабочей станции Windows. Шлюз находится в `v2/` и не меняет Python API библиотеки 0.11.0.

**Подключение других приложений:** [OPENCODE_API.md](../OPENCODE_API.md) — адреса, авторизация, примеры запросов с текстом и PNG, выбор модели и обработка ошибок.

**Состояние на 22 декабря 2026 года:** 131 локальный тест пройден. На сервере последним проверен коммит `7847296`. Новые правила для Perplexity требуют обновления шлюза и Windows worker. Подробности и план работ — в [STATUS.md](STATUS.md).

Для действующей подписки ChatGPT выбран браузерный маршрут `chatgpt-web` на сервере. Его проверили на тестовой HTML-странице; вход в аккаунт и получение ответа на сервере ещё не подтверждены. Отдельно оплачиваемый `openai-api` выключен.

## Архитектура

```
Боты / тестовая консоль → FastAPI (Bearer) → маршрутизатор
                                             ├─ Сервер: Playwright + Xvfb, профили в Docker volume
                                             ├─ Windows: WSS → worker → Chrome Extension
                                             ├─ Оператор: ручная обработка по настройке
                                             └─ OpenAI API: только при отдельном включении
```

Шлюз ограничивает очередь в памяти и выполняет не более одного запроса на провайдера одновременно. Windows worker обрабатывает запросы последовательно. Например, `chatgpt-windows-web` использует вкладку ChatGPT в группе `Browser AI Worker`. При `WORKER_RESTORE_TABS=1` после входа в Windows worker восстанавливает недостающие вкладки. Для серверных браузеров аналогичное восстановление пока в плане.

При повторном использовании диалога шлюз ждёт новый ответ и не перезаписывает непустой черновик. Если неизвестно, дошёл ли запрос до провайдера, шлюз не повторяет его и не передаёт другому исполнителю.

## 1. Установка на Debian 13 без GUI

Предварительные требования: Docker Engine + Compose v2, интернет для сборки и провайдеров, ориентировочно 3–4 ГБ RAM для VM и 32 ГБ SSD (проверить фактическое потребление). GPU и графическая оболочка хоста не нужны. Не меняйте firewall, Proxmox, VPN, SSH и конфигурацию других контейнеров для установки этого приложения.

Из каталога `v2/`:

```sh
cp .env.example .env
chmod 600 .env
openssl rand -hex 32
```

Вставьте полученный токен в `GATEWAY_TOKEN` в `.env`. Выберите только те веб-сервисы, использование которых разрешено условиями провайдера для конкретного сценария. По умолчанию список пустой. Например, если оба разрешены:

```dotenv
ENABLED_WEB_PROVIDERS=deepseek,gemini
```

Для режима ручного входа задайте случайный `VNC_PASSWORD` (VNC использует первые 8 символов). Секреты не коммитить. Далее:

```sh
docker network inspect ai-clients >/dev/null 2>&1 || docker network create ai-clients
docker compose build
docker compose up -d ai-gateway
docker compose ps
docker compose logs --tail=100 ai-gateway
```

API не публикуется на порту хоста. Он доступен в сети `ai-clients` как `http://ai-gateway:8000/v1`. Для проверки из контейнера шлюза:

```sh
docker compose exec ai-gateway python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health').read().decode())"
```

`/health` проверяет процесс API, а не авторизацию или доступность внешнего сайта.

## 2. Ручная авторизация

Сначала остановите API, чтобы освободить профиль. В режиме обслуживания noVNC публикуется только на loopback VM. Не открывайте порт 6080 наружу.

```sh
docker compose stop ai-gateway
LOGIN_PROVIDER=deepseek docker compose --profile maintenance run --rm --service-ports -e LOGIN_PROVIDER=deepseek login
```

На рабочем компьютере в отдельном терминале создайте SSH-туннель (если SSH alias `bot-hosting` уже настроен):

```sh
ssh -N -L 6080:127.0.0.1:6080 bot-hosting
```

Откройте `http://127.0.0.1:6080/vnc.html`, нажмите Connect, введите VNC пароль. Авторизуйтесь вручную в открытом браузере, включая MFA. Убедитесь, что виден именно ваш аккаунт. Если провайдер запрещает вход или показывает проверку, остановитесь, не обходите ограничение. Для сохранения профиля остановите login через Ctrl+C и дождитесь завершения процесса. При необходимости повторите команду с `-e LOGIN_PROVIDER=gemini`. Затем:

```sh
docker compose up -d ai-gateway
```

Смена режима требует остановки API; оба процесса защищены общим файловым lock. После перезагрузки сохраняются cookies и другие данные профиля, но не очереди. Провайдер может отозвать сессию в любой момент. Не используйте `docker compose down -v`, если хотите сохранить авторизацию.

## 3. Подключение соседних контейнеров

В compose-файле бота добавьте сеть (сохраните его существующие сети):

```yaml
services:
  my-bot:
    networks:
      - default
      - ai-clients
networks:
  ai-clients:
    external: true
```

Передайте токен боту через его собственный файл секретов или окружение. Не храните его в исходниках. Для OpenAI Python SDK:

```python
import os
from openai import OpenAI

client = OpenAI(base_url="http://ai-gateway:8000/v1",
                api_key=os.environ["GATEWAY_TOKEN"], timeout=360,
                max_retries=0)
response = client.chat.completions.create(
    model="deepseek-web",
    messages=[{"role": "user", "content": "Ответь одним словом: 2+2?"}]
)
print(response.choices[0].message.content)
```

Не передавайте `temperature`, `tools`, `max_tokens`, `stream=true` или другие неподдерживаемые поля. API реализует только подмножество OpenAI. Параметр `model` — локальный псевдоним провайдера, не гарантия конкретной upstream-модели. `system` и `assistant` в истории сериализуются в текст; это не нативные роли провайдера. Сайты могут сохранять полученные запросы и историю у себя.

Поддерживаются изображения в OpenAI-формате `image_url` с base64 data URL и файлы в расширении `{"type":"file","file":{"filename":"report.pdf","mime_type":"application/pdf","data":"<base64>"}}`. Лимит: 10 MiB на файл, 20 MiB суммарно. ChatGPT и Gemini объявлены поддерживающими загрузку; фактическая работа UI-загрузки требует проверки живого адаптера. Для маршрутизации добавьте `routing.require_capabilities: ["images"]`, `["files"]` или оба значения. Вложения автоматически добавляют соответствующее требование; fixed запрос к неподдерживающему провайдеру отклоняется до отправки.

### Endpoints

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | /health | Liveness; без токена |
| GET | /v1/models | Настроенные локальные модели (каталог, не live-health) |
| GET | /v1/models/available?mode=working\|free | Живой список working (READY/BUSY) или free (idle и reservable); требует токен |
| POST | /v1/chat/completions | Текст/вложения и полный ответ; поддержка `routing` и `model=auto` |
| GET | /providers | Готовность/очередь/последняя безопасная ошибка, включая disabled и not-implemented диагностику; требует токен |
| GET | /test | Встроенная Test Console (данные только через защищённый API) |

Все API endpoints кроме `/health` требуют `Authorization: Bearer ...`; оболочка `/test` и её static assets не содержат данных и получают их только через защищённые API-вызовы. Очередь: максимум один активный + `MAX_PENDING` ожидающих на провайдера; ожидание ограничено `QUEUE_TIMEOUT`. При `queue_full`/`queue_timeout` отправка не производилась. При `response_timeout`/`submission_unknown` ответ или отправка неизвестны; исходный запрос не повторяется и не передаётся оператору. Ошибки, требующие проверки, приостанавливают провайдера. Безопасные статусы и время последнего теста сохраняются в `/data/provider-status.json`; очередь запросов после рестарта теряется.

## 4. Безопасность и ограничения

- Репозиторий публичный: не коммитить `.env`, профили, скриншоты, логи с содержимым, пароли, cookies или пользовательские запросы. Volume содержит секреты входа и требует защиты/ограниченного доступа. Логи API не содержат намеренно сохранённых текстов запросов.
- По умолчанию Chromium sandbox выключен ради совместимости Docker. Контейнер запускается непривилегированным пользователем без capabilities и без Docker socket; всё равно это не полноценная изоляция от вредоносного сайта. По возможности включите `CHROMIUM_SANDBOX=1` после проверки совместимости и используйте отдельную VM/доверенный аккаунт. Не давайте шлюзу доступ к личным данным, к которым ботам доступ не нужен.
- noVNC только через SSH. Не доверяйте одной лишь VNC-аутентификации. Docker network предназначена для доверенных сервисов; один общий токен не обеспечивает изоляцию между клиентами.
- На данный момент нет подтверждения разрешения веб-автоматизации для всех сайтов. Проверьте актуальные условия до включения. При необходимости используйте официальные API: https://api-docs.deepseek.com/ и https://ai.google.dev/gemini-api/docs/openai . В версии 2.0 API-адаптеры ещё не реализованы.
- Селекторы DeepSeek/Gemini/Perplexity основаны на прежней библиотеке и предположениях о кнопках завершения; реальные DOM и вход не проверены. Если окончание генерации не подтверждено, возвращается ошибка, а не предположительно полный ответ. Возможны ошибочные определения завершения; требуется ручная проверка каждого адаптера, включая долгие рассуждения, локализацию, ошибки и лимиты. Ручной вход и профиль не являются доказательством того, что сайт использует нужный аккаунт в каждом запросе.
- ChatGPT имеет начальный адаптер с селекторами из прежней библиотеки; вход и реальная совместимость требуют отдельной проверки. В контейнере `BROWSER_CHANNEL=chrome` выбирает установленный Google Chrome для DeepSeek, Gemini и ChatGPT; Perplexity продолжает использовать Chromium. Смена браузера не гарантирует сохранность авторизации или совместимость профиля.
- Отсутствуют durable queue, native stateful sessions, streaming, метрики Prometheus, административная панель, отдельные ключи ботов, автоматическое восстановление после истечения сессии, адаптеры для остальных четырёх сайтов. Загрузка вложений реализована лишь через browser file input для ChatGPT/Gemini и нуждается в live UI-проверке. См. STATUS.md.

## 5. Проверки

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
python -m playwright install chromium
pytest -q
sh -n entrypoint.sh
```

Офлайн-тесты браузера используют синтетические HTML-страницы (без обращения к провайдерам); можно указать `TEST_CHROMIUM=/usr/bin/chromium`. Проверка Docker должна выполняться отдельно на сервере: `docker compose config --quiet`, `docker compose build`, `docker compose up -d`, затем healthcheck и ручной тест авторизации. Не публикуйте вывод `docker compose config` с секретами.

## 6. Mandatory acceptance requirements

See [REQUIREMENTS.md](REQUIREMENTS.md) for cross-container access, Test Console, four routing strategies, working/free AI discovery and local workstation API access via opt-in SSH tunnel. FR-02-FR-05 implementations are verified offline on the workstation with deterministic fake providers and local Chromium. Deployment acceptance on target VM 102 (`bot-hosting`) passed on 2026-12-16 for FR-01–FR-05: cross-container access, empty-catalog routing, Restart persistence, Workstation tunnel, local Python API client and Playwright Test Console. No real AI accounts/providers were enabled or contacted. FR-06 reserves a transport-neutral extension point for a future workstation-hosted Qwen adapter; its implementation and connection are deferred. Live-provider acceptance remains not performed.


## 7. Routing and availability (implementation checkpoint)

Automatic routing may attempt an enabled, unverified or stale provider with the caller's actual request. It tries candidates in order only after a confirmed pre-submission failure; an unknown outcome stops routing. With `ENABLE_MANUAL_FALLBACK=1`, if no candidate can be attempted or all candidates fail before submission, the request is sent to the operator queue. This never applies after `submission=unknown`.

Daily health probes are enabled by default when settings are loaded (`ENABLE_HEALTH_PROBES=1`); `HEALTH_PROBE_INTERVAL=86400` sets the default rolling 24-hour interval. The gateway sends each enabled web provider the fixed prompt `Reply with exactly: OK`, never user content. A successful response marks that provider ready; a safe failure updates its state. An uncertain probe is not repeated until the next interval. Tests skip a busy provider and exclude `manual-web`. `last_probe` is persisted in `/data/provider-status.json`. Set `ENABLE_HEALTH_PROBES=0` to disable. These are real browser-provider requests and may consume provider quota.

`working` and `free` remain confirmed-success lists, while `/v1/models/available?mode=routable` and `/providers` `routable` indicate eligibility, not proven health. The default confirmation freshness is 24 hours. After manually resolving a problem, an authenticated `POST /providers/{model}/reset` marks that provider unverified without submitting a prompt. Never reset merely to replay an ambiguous user submission. Perplexity sign-up requests are reported as authentication failures, not answers.

Concrete model with no routing object remains fixed. For automatic selection use model=auto. Examples of request bodies:

- Fixed: model=deepseek-web, routing={"strategy":"fixed"}.
- First free: model=auto, routing={"strategy":"first_available"}.
- Preferred with fallback: model=deepseek-web, routing={"strategy":"fallback","order":["gemini-web"]}.
- Priority: model=auto, routing={"strategy":"priority","order":["gemini-web","deepseek-web"],"skip_busy":true}.

Include the usual messages array; OpenAI SDK callers pass routing via extra_body. A daily provider health probe or successful user request can establish readiness. After restart, persisted readiness is retained only until `HEALTH_TTL` expires. The enabled catalog `/v1/models` differs from `/v1/models/available?mode=working` or `mode=free`. `/providers` includes disabled and not-yet-implemented adapters. Automatic retries after uncertain submission are forbidden.

## 8. Test Console and workstation access (implementation checkpoint)

The /test page uses the same REST API; enter the bearer token manually and Refresh providers. The token field is masked by default; the Show token checkbox toggles visibility without persisting it or moving credentials out of page memory. Choose strategy, model, order and skip-busy, enter a prompt, then explicitly send. The page shows provider status, working/free lists, queue/last_error summary, routing attempts, HTTP status, elapsed time, response size, plain-text answer and raw JSON, and offers Copy answer, Copy response JSON and sanitized curl with `YOUR_GATEWAY_TOKEN`. It does not retry or auto-submit.

On this target Docker 26.1.5, publishing a localhost port is not a sufficient isolation guarantee against same-L2 hosts. Prefer no port publication: obtain the current container private IPv4 address on the VM using authorized Docker access and inspect the ai-clients network. From Windows use SSH local forwarding through the existing alias:

    ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8000:CONTAINER_PRIVATE_IP:8000 bot-hosting

If local port 8000 is occupied, map another local port, e.g. `-L 127.0.0.1:18000:CONTAINER_PRIVATE_IP:8000`, and open `http://127.0.0.1:18000/test` or set `AI_BASE_URL=http://127.0.0.1:18000/v1`. Where actual host-loopback isolation has been verified, the loopback-only target may be used instead: `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8000:127.0.0.1:8000 bot-hosting`. The optional `compose.dev-access.yaml` loopback mapping (Docker publishes `127.0.0.1:8000` only, never all interfaces) is for environments where that isolation is proven; do not enable it on the target until confirmed. Substitute the current private IP and recreate the tunnel if it changes. Do not configure a fixed IP or change SSH policies. Server containers continue using `http://ai-gateway:8000/v1`. All protected endpoints still require the bearer token, and SSH does not retry requests.

Verification: 75 offline tests passed, including local Chromium E2E of /test against fake adapters (Show token checkbox without persistence, invalid token/model, empty catalog, routing controls, queue_full, timeout, malicious HTML rendering, no token in HTML). Target Docker build/run, cross-container client acceptance, SSH tunnel acceptance and container health were verified on VM 102; see STATUS.md.

## 8a. Central gateway and Windows browser worker

The VM gateway remains the only client-facing API/router. The Windows worker is a provider only and does not expose an API or listen for inbound connections. A small TLS passthrough proxy forwards encrypted worker/API traffic to the same central gateway; internal Docker clients keep using `http://ai-gateway:8000/v1`.

For the worker’s loopback-SSH mode, on the VM create a self-signed certificate for its private address plus `localhost`, and enable the loopback-only TLS proxy:

```sh
sh ./scripts/create-lan-cert.sh 10.80.0.2
docker compose -f compose.yaml -f compose.worker-tls.yaml up -d ai-gateway worker-tls
```

The proxy binds only to VM loopback at port 18443. Do not use the LAN override unless direct LAN routing is verified and LAN client access is separately intended. That override binds the same TLS proxy to the configured private address only; it does not change the gateway’s internal HTTP listener.

Copy the **public** `/data/tls/gateway-cert.pem` and a separately generated 32+ character worker token to the Windows machine through the existing authenticated SSH alias. Keep the private key in `/data`. On Windows start a loopback-only SSH forward to VM loopback port 18443 (for example `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18001:127.0.0.1:18443 bot-hosting`). Create `.env.windows-worker` from `.env.windows-worker.example`, configure the token, WSS URL `wss://localhost:18001/workers/v1/connect`, certificate path and provider list. The example uses Playwright 1.66's `extension` connection mode for Chrome `Profile 3`: install the [official Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm) in that profile. To avoid repeating connection approval on reconnects, set the optional `PLAYWRIGHT_MCP_EXTENSION_TOKEN` from the extension's **Manage clients** screen; the worker sends it as `x-playwright-extension-token` and requests resume of its `Browser AI Worker` tab group. Store it only in the ignored local `.env.windows-worker`, never in source control or logs. The token skips connection approval, but the extension intentionally starts a new client with a blank tab unless it can resume a matching group. Resume is possible only when exactly one free gray group has the exact configured title; an active group, no match, or multiple groups with that title causes a new group. Keep one uniquely named worker group and avoid starting extra extension clients with the same title. If duplicate groups already exist, manually select/rename the intended group once and give it a unique title before restarting the worker. This attaches to the existing signed-in browser instead of launching Chrome with automation flags. The worker operates shared/owned tabs and leaves them open. The extension has browser-wide cookie-reading capability; the worker code does not call cookie APIs, but review the extension permissions before installing. Install/sync dependencies and run `run-windows-worker.ps1`; the worker connects outbound over WSS through the encrypted SSH transport and reconnects after network loss. Model aliases include `deepseek-windows-web` and `gemini-windows-web`; VM browser aliases retain names such as `deepseek-web`.

To start the tunnel and worker automatically at Windows user logon, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\register-windows-worker-tasks.ps1`. It creates two current-user, non-elevated scheduled tasks and restarts failed tasks. The worker uses only its dedicated Chrome user-data directory; regular Chrome can stay open. The tasks use the current user's SSH configuration and do not store the worker token in Task Scheduler. If either named task already exists, review it first; use `-Force` only to replace these exact task names. The tasks start on the next logon; if already connected now, they can be started immediately with `Start-ScheduledTask -TaskName 'Browser AI Worker Tunnel'` and `Start-ScheduledTask -TaskName 'Browser AI Windows Worker'`.

The worker token is separate from `GATEWAY_TOKEN`. Never put either token in a URL, source file, log, or chat. In extension mode the worker reuses an existing shared provider tab. If that tab is missing, it reports `ui_changed` before submission. Move the provider tab into the active worker group. The worker leaves tabs open for manual recovery. With manual fallback enabled, the final API error can be `manual_timeout`; check the routing attempts for the original provider error.

### Ограничения Perplexity

На шлюзе `PERPLEXITY_IMAGES_ENABLED=0` по умолчанию. Оба маршрута (`perplexity-web` и `perplexity-windows-web`) принимают текст, а поддержку документов `files` следует проверить на конкретном аккаунте. Изображения исключены из автоматического выбора Perplexity. Для них используйте Gemini или ChatGPT. Прямой запрос с картинкой к Perplexity вернёт HTTP 400 `unsupported_capability` до обращения к браузеру. Сброс статуса провайдера не меняет эту настройку.

Если оба аккаунта получат доступ к изображениям, установите `PERPLEXITY_IMAGES_ENABLED=1` в серверном `.env`, пересоздайте контейнер шлюза и проверьте `capabilities` в `GET /v1/models`. Настройка общая для двух маршрутов.

Если при загрузке Perplexity показывает окно лимита анализа документов до отправки, шлюз возвращает код попытки `attachment_rate_limited`. Для запроса только с картинками (`images`) или только с документами (`files`) шлюз на 15 минут исключает этот тип из автоматического выбора. Текст и второй тип остаются доступными. Для смешанных вложений шлюз не делает предположений о типе лимита. Общие ограничения аккаунта действуют на весь маршрут.

`GET /providers` показывает время окончания паузы в `attachment_limits_until` (Unix-время). `GET /v1/models/available` исключает временно недоступные возможности. Пауза сохраняется при перезапуске; сброс провайдера снимает её. Истечение паузы разрешает новый запрос, но не повторяет предыдущий.

### Automatic recovery at Windows logon

Set `WORKER_RESTORE_TABS=1` with `WORKER_CHROME_CONNECTION=extension` and a valid extension token. The scheduled worker starts Chrome in the configured profile through the extension, resumes the single free gray `Browser AI Worker` group if available, and opens missing home pages from `WINDOWS_WORKER_PROVIDERS` inside its group. The recovery loop runs independently of the gateway connection, checks every 15 seconds when idle, and backs off on connection errors. It never submits a prompt. Existing conversations and sign-in redirects are left alone. To intentionally close a provider, remove it from the list before restarting the worker.

The tasks require an interactive Windows logon. No automatic Windows sign-in, provider credentials or challenge handling are configured.

## 9. Operator-mediated manual fallback (opt-in)

For temporary recovery when a server browser provider is unavailable **before**
submission, enable `ENABLE_MANUAL_FALLBACK=1`. With this explicit operator
setting, ordinary fixed-model requests can wait for a manual answer after a
confirmed pre-submission provider failure; callers do not need code changes.
An explicit fallback route may also name `manual-web`:

```json
{"model":"deepseek-web","messages":[{"role":"user","content":"..."}],
 "routing":{"strategy":"fallback","order":["manual-web"]}}
```

Open `/test` from the operator workstation through an SSH tunnel to the
gateway's current private address (example below uses local port 18000):

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:CONTAINER_PRIVATE_IP:8000 bot-hosting
```

Then open `http://127.0.0.1:18000/test`. In **Manual fallback**, enter the
separate `MANUAL_OPERATOR_TOKEN` if configured (otherwise the gateway Bearer
token), check the queue, copy the prompt, download each attachment, and add
them in an AI website in your browser. Paste the finished answer back into the
console. The bot continues to use the same `/v1/chat/completions` API and gets a
normal completion response. Files are downloaded only to the operator's
workstation; the gateway does not forward them to a provider. The in-memory
queue and attachment downloads are protected by authenticated operator
endpoints and expire with the request.

The separate operator token authorizes only `/operator/manual/*`, not bot API
calls. Invalid operator credentials are limited to five attempts per source IP
per minute. A short PIN such as `1111` is still weak: use it only over the
loopback SSH tunnel and keep the gateway unpublished to LAN/public networks.
The manual queue defaults to disabled; enabling it means the operator may copy
request text and files to the AI website they choose.

Never retry automatically after `submission=unknown` or a response timeout:
the original provider may already have accepted the request. Manual fallback
has a bounded `MANUAL_TIMEOUT` (default 240 seconds, under the documented
360-second SDK example timeout); after a prompt is claimed,
timeout is conservatively reported as unknown. Do not refresh/retry that client
request until its state is checked.

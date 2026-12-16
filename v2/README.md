# Browser AI Client 2.0.0 — Gateway

Отдельный серверный компонент для существующей библиотеки browser-ai-client 0.11.0. Размещается в каталоге `v2/` исходного репозитория, не меняет старые Python API и тесты. Предварительная версия: 19 офлайн-тестов пройдены, реальные сайты и Docker ещё требуют проверки.

## Архитектура

```
Bot A ─┐                         ┌─ DeepSeek (отдельный профиль)
       ├─ HTTP/Bearer → FastAPI ─┤
Bot B ─┘       Docker bridge     └─ Gemini (отдельный профиль)
                                    Chromium + Playwright + Xvfb
                                    Docker volume profiles
```

Один процесс Uvicorn, один активный запрос на провайдера, ограниченная очередь ожидания в памяти. Разные провайдеры работают параллельно. Браузеры создаются лениво; каждый запрос открывает новую вкладку и проверяет, что видимый чат пуст. История передаётся текстом, а не переиспользованием серверного диалога. Сессии авторизации сохраняются в volume, не в Git. Автоматического входа паролем, обхода защит, повторной отправки и автоматического переключения между провайдерами нет.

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

Не передавайте `temperature`, `tools`, `max_tokens`, `stream=true`, изображения или другие неподдерживаемые поля. API реализует только подмножество OpenAI. Параметр `model` — локальный псевдоним провайдера, не гарантия конкретной upstream-модели. `system` и `assistant` в истории сериализуются в текст; это не нативные роли провайдера. Сайты могут сохранять полученные запросы и историю у себя.

### Endpoints

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | /health | Liveness; без токена |
| GET | /v1/models | Настроенные локальные модели |
| POST | /v1/chat/completions | Текстовый запрос и полный ответ |
| GET | /providers | Статус, очередь, последний код ошибки, счётчик |

Все endpoints кроме `/health` требуют `Authorization: Bearer ...`. Очередь: максимум один активный + `MAX_PENDING` ожидающих на провайдера; ожидание ограничено `QUEUE_TIMEOUT`. При `queue_full`/`queue_timeout` отправка не производилась. При `response_timeout`/`submission_unknown` ответ или отправка неизвестны; не повторять автоматически. При `AUTH_REQUIRED`, `CHALLENGE_REQUIRED`, `RATE_LIMITED`, `UI_CHANGED` и неоднозначных сбоях провайдер приостанавливается до ручной проверки и перезапуска шлюза. Статусы и очередь пока не переживают рестарт; повторять прерванные запросы автоматически нельзя. Никакого скрытого failover или платного API.

## 4. Безопасность и ограничения

- Репозиторий публичный: не коммитить `.env`, профили, скриншоты, логи с содержимым, пароли, cookies или пользовательские запросы. Volume содержит секреты входа и требует защиты/ограниченного доступа. Логи API не содержат намеренно сохранённых текстов запросов.
- По умолчанию Chromium sandbox выключен ради совместимости Docker. Контейнер запускается непривилегированным пользователем без capabilities и без Docker socket; всё равно это не полноценная изоляция от вредоносного сайта. По возможности включите `CHROMIUM_SANDBOX=1` после проверки совместимости и используйте отдельную VM/доверенный аккаунт. Не давайте шлюзу доступ к личным данным, к которым ботам доступ не нужен.
- noVNC только через SSH. Не доверяйте одной лишь VNC-аутентификации. Docker network предназначена для доверенных сервисов; один общий токен не обеспечивает изоляцию между клиентами.
- На данный момент нет подтверждения разрешения веб-автоматизации для всех сайтов. Проверьте актуальные условия до включения. При необходимости используйте официальные API: https://api-docs.deepseek.com/ и https://ai.google.dev/gemini-api/docs/openai . В версии 2.0 API-адаптеры ещё не реализованы.
- Селекторы DeepSeek/Gemini основаны на прежней библиотеке и предположениях о кнопках завершения; реальные DOM и вход не проверены. Если окончание генерации не подтверждено, возвращается ошибка, а не предположительно полный ответ. Возможны ошибочные определения завершения; требуется ручная проверка каждого адаптера, включая долгие рассуждения, локализацию, ошибки и лимиты. Ручной вход и профиль не являются доказательством того, что сайт использует нужный аккаунт в каждом запросе.
- Отсутствуют durable queue, native stateful sessions, streaming, вложения, метрики Prometheus, административная панель, отдельные ключи ботов, автоматическое восстановление после истечения сессии, адаптеры для остальных пяти сайтов. См. STATUS.md.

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

See [REQUIREMENTS.md](REQUIREMENTS.md) for cross-container access, Test Console, four routing strategies, working/free AI discovery and local workstation API access via opt-in SSH tunnel. FR-01 has an initial implementation but has not passed deployment acceptance; FR-02 through FR-05 are requirements pending implementation/validation. FR-06 reserves a transport-neutral extension point for a future workstation-hosted Qwen adapter; its implementation and connection are deferred. Existing endpoints and fixed-model behavior remain unchanged until implementation. Do not treat proposed endpoints or addresses as currently active.


## 7. Routing and availability (implementation checkpoint)

Concrete model with no routing object remains fixed. For automatic selection use model=auto. Examples of request bodies:

- Fixed: model=deepseek-web, routing={"strategy":"fixed"}.
- First free: model=auto, routing={"strategy":"first_available"}.
- Preferred with fallback: model=deepseek-web, routing={"strategy":"fallback","order":["gemini-web"]}.
- Priority: model=auto, routing={"strategy":"priority","order":["gemini-web","deepseek-web"],"skip_busy":true}.

Include the usual messages array; OpenAI SDK callers pass routing via extra_body. Automatic candidates need a recent successful fixed-model request (explicitly authorized by operator), not merely a successful login. After restart readiness is unverified. HEALTH_TTL controls age of last success; no hidden prompt probes. The enabled catalog /v1/models differs from /v1/models/available?mode=working or mode=free. /providers includes disabled and not-yet-implemented adapters. Automatic retries after uncertain submission are forbidden.

## 8. Test Console and workstation access (implementation checkpoint)

The /test page uses the same REST API; enter the bearer token manually and Refresh providers. Credentials remain in page memory. Choose strategy, model, order and prompt, then explicitly send. It is not a noVNC login screen.

On this target Docker 26.1.5, publishing a localhost port is not a sufficient isolation guarantee against same-L2 hosts. Prefer no port publication: obtain the current container private IPv4 address on the VM using authorized Docker access and inspect the ai-clients network. From Windows use SSH local forwarding to that private IP through bot-hosting:

    ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8000:CONTAINER_PRIVATE_IP:8000 bot-hosting

Substitute the real private IP, confirm reachability from the VM, and recreate the tunnel if IP changes. Do not configure a fixed IP or change SSH policies. Then open http://127.0.0.1:8000/test or use http://127.0.0.1:8000/v1 as AI_BASE_URL. Server containers continue using http://ai-gateway:8000/v1. The optional compose.dev-access.yaml loopback mapping is for environments where actual network isolation has been verified; do not enable it on the target until that is proven. All protected endpoints still require token.

No new source tests or deployment acceptance have been executed for this checkpoint; see STATUS.md.

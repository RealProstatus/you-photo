# История разработки и журнал изменений проекта «YouPhoto» (Development History)

Журнал фиксирует историю ветки `develop`, состояние модулей и проверки.
Порядок работ, критерии вех и связь с четырьмя документами команды вынесены
в [план разработки](DEVELOPMENT_PLAN.md).

## 1. Исходное состояние на 2 декабря 2026 года

Проверенная база — [`origin/develop` на `38e06d6`](https://github.com/RealProstatus/you-photo/commit/38e06d6).
Обновление документации подготовлено в локальной ветке `docs/specification-alignment`.

| Веха | Плановая дата | Состояние |
|---|---|---|
| M1 · Концепция | 18.09.2026 | Концепция, структура проекта и границы первой очереди оформлены. |
| M2 · Планирование | 09.10.2026 | Есть функциональная спецификация, UML и спецификация тестов. Перед разработкой контрактов открытые расхождения сверяются по плану. |
| M3 · Серверная часть | 30.10.2026 | Частично. Доступны модели, миграции и инфраструктура Django. Нет сквозного цикла заказа с ценами, распределением и API. |
| M4 · Разработка FTR1–FTR7 | 20.11.2026 | Не достигнута в проверенной ветке. Веб, Windows АРМ и оборудование пока на уровне пакетов-заготовок. |
| M5 · Готовность к внедрению | 11.12.2026 | Подготовлен пакет E2E; приёмка, стенд и CI ещё не подтверждены. |
| M6 · Внедрение и демо | 25.12.2026 | Релизного тега и поставки для пилота в проверенном репозитории нет. |

### Состояние семи модулей

| Модуль | Что есть в ветке | Что нужно для готовности |
|---|---|---|
| Backend Core | [Модели и проверки переходов](../backend/apps/core/models.py), миграция, Django Admin, бэкенд входа по email/телефону. | Сервисы расчёта, назначения и заказа, команда начального наполнения, REST API с проверками доступа. |
| File Storage | [Валидация и хранилище](../backend/apps/storage/), локальный режим, MinIO и команда очистки. | Авторизованные загрузка и скачивание в жизненном цикле заказа, запуск очистки по расписанию и стендовая проверка. |
| Notification Service | [Привязка Telegram, webhook и Apprise](../backend/apps/notifications/). | Интеграция профиля и изменений статуса, напоминания, TTL по спецификации тестов и проверка доставки на стенде. |
| Client Web App | [Пакет-заготовка](../backend/apps/web/). | Регистрация, заказ, кабинет, опрос статуса, русские формы и ошибки. |
| Employee Desktop App | [Пакеты-заготовки](../desktop/). | PySide6, клиент API, очереди, администрирование и выдача. |
| Camera & Printer | [Пакет-заготовка](../desktop/hardware/), коды форматов в серверном перечислении. | USB-импорт, ручная рамка, Windows Spooler, эмуляторы и физический стенд. |
| QA, Testing & DevOps | Шесть файлов [E2E](../tests/e2e/) с фикстурами, настройки Ruff и Pytest. | Покрытие по слоям, GitHub Actions, Docker Compose, Windows-сборка и приёмочные прогоны. |

### Базовые проверки

Локальный прогон выполнен на macOS с Python 3.12.9, Django 5.1.15, SQLite,
`USE_MINIO=False` и `YOUPHOTO_HARDWARE_MOCK=True`, без реальных внешних сервисов.

| Проверка | Результат |
|---|---|
| `python backend/manage.py check` | Системных ошибок Django нет. |
| `makemigrations --check --dry-run` и `migrate` | Изменений схемы нет, миграции применились в новой SQLite. |
| Smoke маршрутов Django | `/admin/` возвращает перенаправление на вход, привязка Telegram без авторизации — HTTP 401. `/` и `/api/v1/orders/` возвращают HTTP 404. |
| `ruff check .` | Одна ошибка `EXE001` в `backend/manage.py`. У файла с shebang отсутствует исполняемый бит. |
| `pytest` на исходной базе | 11 из 143 прошли, 132 упали. |
| `pytest` после правок документации | 12 из 143 прошли, 131 упал. Дополнительно прошла проверка наличия `CHANGELOG.md` и `docs/DEPLOYMENT.md`. |

Главные причины падений — отсутствующие маршруты входа и заказов, веб-страницы,
модули АРМ/оборудования, команда `seed_initial_data` и конфигурации поставки.
Часть E2E останавливается на предусловиях (например, на входе до проверки
хранилища). Работа с PostgreSQL, MinIO, Telegram и физическим оборудованием
подлежит отдельной стендовой проверке.

## 2. История и структура веток (Git Flow)

В репозитории используется **Git Flow** с двумя защищёнными ветками: `main` (релизы) и `develop` (интеграция текущей разработки). Актуальный граф коммитов в любой момент можно посмотреть командой:

```bash
git log --graph --oneline --decorate --all
```

Каноническая схема ветвления проекта:

```text
main       ●──────────────────────────────────────────────────────▶ (v1.0.0 — Веха M6)
            \                                                   /
develop      ●────●────●────●────●────●────────────────────────●
              \  / \  / \  / \  / \  /
feature/*      ●    ●    ●    ●    ●   (PR в develop через --no-ff)
```

Фактическая хронология ключевых этапов и слияний в `develop`:

| Этап / PR | Ветка | Ключевой коммит / Merge | Содержание |
|-----------|-------|-------------------------|------------|
| Init (`M1–M2`) | `main` -> `develop` | `70c24d8`, `ab8671c` | Инициализация репозитория, конфигов и гайдлайнов `00..09`. |
| PR #1 (локальный merge) | `feature/US-02-backend-core-and-routing` | `9da852f` -> `923a3f4` | Модели БД (`User`, `Salon`, `Equipment`, `Service`, `Order` и др.), миграции, auth backend (`FTR1`, `FTR2`, `FTR4`). |
| PR #2 (локальный merge) | `feature/US-01-storage-and-notifications` | `359fc9a`, `b5fb525` -> `d5b1140` | Модуль `storage` (`FileValidator`, `MinioFileStorage`, очистка 30 дней) и модуль `notifications` (`Apprise`, `TelegramBotBinder`). |
| PR #3 (локальный merge) | `feature/US-01-US-08-e2e-test-suite` | `69dcc39` -> `af5d1ce` | Пакет из 143 сквозных приёмочных тестов `tests/e2e/` (`Tier 1–4`, `US-01..US-08`). |
| Docs & Sync | `develop` | `4a07be6`, `decb999`, `6de73a7`, `72748cc` | Фиксация истории разработки, замена абсолютных локальных путей на относительные, уточнение ссылок. |
| PR #4 (GitHub) | `Serebro1:develop` -> `develop` | `0f3e487` | Интеграция Этапа 1 (`Core`, `Storage`, `Notifications`, `E2E` и обновлённой документации) в `origin/develop`. |
| PR #5 (GitHub) | `docs/agents-guidelines-and-history` -> `develop` | `270f7e2` | Добавление [AGENTS.md](../AGENTS.md), исключение `.codegraph/` в [`.gitignore`](../.gitignore) и актуализация `DEVELOPMENT_HISTORY.md`. |
| PR #6 (GitHub) | `refactor/agents-code-standards` -> `develop` | `38e06d6` | Рефакторинг существующего кода (`config`, `core`, `storage`, `notifications`) под стандарты [AGENTS.md](../AGENTS.md): Google-style docstrings и комментарии на английском, строгая типизация и сохранение русских UI-строк (`S-USE-01`). |
---

## 3. Подробное описание выполненных этапов разработки

### Этап 0. Инициализация репозитория и проектирование архитектуры (Вехи M1–M2)
- **Базовые коммиты**:
  - `70c24d8` — `Create README.md` (первичная инициализация репозитория).
  - `ab8671c` — `chore(init): инициализация репозитория, конфигурации и архитектурных гайдлайнов 00..09`.
- **Выполненные работы**:
  1. Настроена конфигурация проекта: [pyproject.toml](../pyproject.toml) (`pytest`, `ruff`), [requirements.txt](../requirements.txt), [requirements-desktop.txt](../requirements-desktop.txt), [.env.example](../.env.example) и [.gitignore](../.gitignore) (защита секретов в соответствии с `152-ФЗ`, `S-SEC-01`, `S-SEC-02`).
  2. Сформирована модульная структура пакетов `backend/`, `desktop/`, `tests/`, `docs/guidelines/`.
  3. Реализованы единые перечисления и граф допустимых переходов 10 статусов заказа в [backend/apps/core/enums.py](../backend/apps/core/enums.py) и русскоязычные доменные исключения в [backend/apps/core/exceptions.py](../backend/apps/core/exceptions.py).
  4. Разработаны детальные архитектурные гайдлайны по всем 7 модулям и процессу Git Flow:
     - [00_ARCHITECTURE_OVERVIEW.md](guidelines/00_ARCHITECTURE_OVERVIEW.md) — общие инварианты, роли, таблица переходов 10 статусов и межмодульные интерфейсы.
     - [01_BACKEND_CORE.md](guidelines/01_BACKEND_CORE.md) — модели, сервисы (`OrderService`, `RoutingService`, `PricingService`) и REST API.
     - [02_FILE_STORAGE.md](guidelines/02_FILE_STORAGE.md) — валидация `JPEG/PNG/HEIC/TIFF <= 50 МБ`, `MinioFileStorage`, очистка через 30 дней (`S-SEC-04`).
     - [03_NOTIFICATION_SERVICE.md](guidelines/03_NOTIFICATION_SERVICE.md) — Telegram-уведомления через `Apprise` и привязка `TelegramBotBinder`.
     - [04_CLIENT_WEB_APP.md](guidelines/04_CLIENT_WEB_APP.md) — клиентский портал на Django Templates + Bootstrap 5 и `StatusPollerJS` (5 сек).
     - [05_DESKTOP_CLIENT.md](guidelines/05_DESKTOP_CLIENT.md) — десктопное приложение сотрудника на `PySide6` (паттерн MVP).
     - [06_HARDWARE_CAMERA_PRINTER.md](guidelines/06_HARDWARE_CAMERA_PRINTER.md) — интеграция с USB-камерой (`UsbCameraService`, `DocumentCropper`) и принтерами Windows (`WindowsPrinterService`).
     - [07_QA_TESTING_DEVOPS.md](guidelines/07_QA_TESTING_DEVOPS.md) — матрица автотестов `PyTest` и конфигурация `Docker Compose` / `Nginx` / `PyInstaller` / `CI`.
     - [08_REPOSITORY_AND_WORKFLOW.md](guidelines/08_REPOSITORY_AND_WORKFLOW.md) и [09_GIT_FLOW_AND_PR_HISTORY.md](guidelines/09_GIT_FLOW_AND_PR_HISTORY.md) — регламент управления конфигурацией, изменениями (RFC) и ветвлением Git Flow.

---

### Этап 1.1. Серверное ядро и доменная модель БД (Модуль 1 — Ветка `feature/US-02-backend-core-and-routing`)
- **Ветка**: `feature/US-02-backend-core-and-routing`
- **Коммит реализации**: `9da852f` — `feat(core): реализовать модели User, Salon, Equipment, Service, Order и миграции БД`
- **Коммит слияния (PR #1)**: `923a3f4` — `Merge pull request #1 from feature/US-02-backend-core-and-routing: Серверное ядро и модели данных (FTR1, FTR2, FTR4)`
- **Реализованные компоненты**:
  - Настройки серверного приложения Django ([backend/config/settings.py](../backend/config/settings.py), [urls.py](../backend/config/urls.py), [wsgi.py](../backend/config/wsgi.py), [asgi.py](../backend/config/asgi.py)).
  - Полная схема реляционной БД ([backend/apps/core/models.py](../backend/apps/core/models.py)) и миграция [0001_initial.py](../backend/apps/core/migrations/0001_initial.py):
    - `User` — кастомная модель пользователя с UUID, ролями `CLIENT` / `MANAGER` / `ADMIN`, признаком блокировки `is_blocked`, привязкой менеджера к салону `salon`, `telegram_chat_id` и датой согласия на ПДн `pdn_consent_at`.
    - `Salon` — филиал сети с признаком активности (`is_active`), загрузкой, тарифом доставки и проверками `can_fulfill(item)` / `can_fulfill_order(order)`.
    - `Equipment` — печатное оборудование салона с проверкой максимальных габаритов печати `supports_format(width_cm, height_cm)` (включая поворот листа на 90°) и признаком исправности `is_operational`.
    - `Service` — справочник услуг с базовой ценой, тарифом за кв. см, допустимыми материалами и опциями оформления.
    - `Order`, `OrderItem`, `PhotoFile`, `OrderStatusHistory` — модели заказа, позиций, метаданных файлов и журнала истории переходов статусов.
  - Бэкенд аутентификации как по `email`, так и по `phone` с проверкой блокировки аккаунта ([backend/apps/core/backends.py](../backend/apps/core/backends.py), требования `U-C-02`, `U-A-03`).
  - Административная панель Django ([backend/apps/core/admin.py](../backend/apps/core/admin.py)).

---

### Этап 1.2. Файловое хранилище и Сервис Telegram-уведомлений (Модули 2 и 3 — Ветка `feature/US-01-storage-and-notifications`)
- **Ветка**: `feature/US-01-storage-and-notifications`
- **Коммиты реализации**:
  - `359fc9a` — `feat(storage): реализовать FileValidator (JPEG/PNG/HEIC/TIFF <= 50MB), MinioFileStorage и очистку 30 дней (S-SEC-04)`
  - `b5fb525` — `feat(notifications): реализовать AppriseNotificationService и привязку TelegramBotBinder (US-08, FUNC 3.3)`
- **Коммит слияния (PR #2)**: `d5b1140` — `Merge pull request #2 from feature/US-01-storage-and-notifications: Файловое хранилище MinIO и сервис Telegram-уведомлений`
- **Реализованные компоненты**:
  - **Модуль 2 (`backend/apps/storage/`)**:
    - [dto.py](../backend/apps/storage/dto.py) — неизменяемый `FileMetadata`.
    - [validators.py](../backend/apps/storage/validators.py) — `FileValidator`: проверка размера до `50 МБ` включительно и проверка сигнатур форматов `JPEG`, `PNG`, `HEIC`, `TIFF` с русскоязычными сообщениями об ошибках (`U-C-03`, `S-INT-01`).
    - [services.py](../backend/apps/storage/services.py) — интерфейс `IFileStorage` и сервис `MinioFileStorage` (прозрачное переключение между объектным хранилищем S3/MinIO и локальным изолированным хранилищем по флагу `USE_MINIO`, `S-ENV-04`).
    - [tasks.py](../backend/apps/storage/tasks.py) и management-команда [purge_expired_photos.py](../backend/apps/storage/management/commands/purge_expired_photos.py) — `RetentionCleanupJob` для удаления исходных файлов через 30 календарных дней после перехода заказа в статус `COMPLETED` с сохранением карточки заказа и истории (`S-SEC-04`).
  - **Модуль 3 (`backend/apps/notifications/`)**:
    - [dto.py](../backend/apps/notifications/dto.py) — `NotificationMessage`.
    - [models.py](../backend/apps/notifications/models.py) и миграция [0001_initial.py](../backend/apps/notifications/migrations/0001_initial.py) — модель одноразовых токенов привязки `TelegramBindingToken` с проверкой срока действия (`TTL`).
    - [services.py](../backend/apps/notifications/services.py) — `TelegramBotBinder` (генерация ссылок `https://t.me/<bot>?start=<token>` и обработка `/start`) и `AppriseNotificationService` (отправка русскоязычных уведомлений о смене статуса и напоминаний о выдаче без отката транзакции заказа при недоступности внешнего сервиса).
    - [views.py](../backend/apps/notifications/views.py) и [urls.py](../backend/apps/notifications/urls.py) — HTTP-эндпоинты вебхука Telegram-бота.

---

### Этап 1.3. Сквозной пакет приемочного тестирования E2E (Трек QA — Ветка `feature/US-01-US-08-e2e-test-suite`)
- **Ветка**: `feature/US-01-US-08-e2e-test-suite`
- **Коммит реализации**: `69dcc39` — `test(e2e): реализовать набор сквозных приемочных тестов Tier 1-4 по сценариям US-01..US-08`
- **Коммит слияния (PR #3)**: `af5d1ce` — `Merge pull request #3 from feature/US-01-US-08-e2e-test-suite: Сквозные автотесты E2E Tier 1-4 по сценариям US-01..US-08`
- **Реализованные компоненты (`tests/e2e/`)**:
  - [conftest.py](../tests/e2e/conftest.py) — фикстуры тестовых салонов, оборудования, услуг, ролей пользователей и изолированного хранилища.
  - [test_tier1_backend_and_storage.py](../tests/e2e/test_tier1_backend_and_storage.py) и [test_tier2_backend_and_storage.py](../tests/e2e/test_tier2_backend_and_storage.py) — проверки моделей, графа переходов статусов, алгоритма распределения `US-02`, расчетов `PricingService`, валидации файлов до 50 МБ, очистки через 30 дней и уведомлений.
  - [test_tier1_web_desktop_ops.py](../tests/e2e/test_tier1_web_desktop_ops.py) и [test_tier2_web_desktop_ops.py](../tests/e2e/test_tier2_web_desktop_ops.py) — проверки веб-портала клиента (`US-01`, `US-04`, `US-08`), десктопных презентеров (`PySide6`), импорта с камеры и печати (`US-07`).
  - [test_tier3_cross_feature.py](../tests/e2e/test_tier3_cross_feature.py) и [test_tier4_workflows.py](../tests/e2e/test_tier4_workflows.py) — сквозные бизнес-процессы от онлайн-заказа или съемки в салоне до выдачи по коду и обработки всех исключительных ветвей (`1a..10a`).

---

### Этап 1.4. Интеграция Этапа 1 в `origin/develop`, регламент ИИ-агентов и актуализация документации
- **Коммиты и PR**:
  - `4a07be6` — фиксация журнала разработки `docs/DEVELOPMENT_HISTORY.md`.
  - `e49261a`..`2152f2c`, `decb999`, `6de73a7`, `72748cc` — перевод ссылок в документации на относительные пути и уточнение структуры каталога документации.
  - `0f3e487` (**PR #4** `Serebro1:develop` -> `develop`) — интеграция наработок Этапа 1 в общую ветку `develop`.
  - `270f7e2` (**PR #5** `docs/agents-guidelines-and-history` -> `develop`) — добавление [AGENTS.md](../AGENTS.md) с правилами Git Flow, чек-листом проверок, стандартами кода и обязательными скилами (`codegraph`, `ponytail`, `ponytail-review`, `git`, `github-pr-status`, `browser-automation`, `workflows`), а также обновление [`.gitignore`](../.gitignore) (исключение `.codegraph/`) и `docs/DEVELOPMENT_HISTORY.md`.
  - Ветка `refactor/agents-code-standards` (**PR #6**) — рефакторинг существующих модулей (`backend/config/`, `backend/apps/core/`, `backend/apps/storage/`, `backend/apps/notifications/` и пакетных `__init__.py`) в соответствии с разделом 6 [AGENTS.md](../AGENTS.md): приведение всех модульных, классовых и публичных методовых докстрингов к единому стандарту **Google-style на английском языке**, перевод комментариев в коде на английский язык, дополнение аннотаций типов Python 3.11+ при 100% сохранении русскоязычных пользовательских строк, статусов, сообщений об ошибках валидации и уведомлений Telegram (`S-USE-01`).

---

## 4. Следующие работы

Начать с серверных сервисов и контрактных тестов для M3. После этого
подключить REST API и вести веб и АРМ параллельно. Полный порядок,
зависимости стенда, расхождения требований и критерии завершения приведены
в [плане разработки](DEVELOPMENT_PLAN.md).

## Реализация сценариев US-01–US-08

Ветка `feature/US-01-US-08-order-workflows` основана на `develop` после
[PR №8](https://github.com/RealProstatus/you-photo/pull/8).

| Модуль | Что реализовано |
|---|---|
| Сервер | Django 5.2 LTS, ролевой REST API, регистрация с согласием, цены, назначение салона, история, изменение каталога и подтверждение выдачи. |
| Файлы и Telegram | Черновики, авторизованное скачивание, истекающие ссылки, очистка и отдельная очередь событий с повторными попытками доставки. |
| Веб | Клиентский кабинет с регистрацией, заказом, информацией об оплате при выдаче, опросом статуса, привязкой Telegram и ответом на уточнение. |
| АРМ | Интерфейсы менеджера и администратора, очереди, справочники, выдача, ручная рамка, адаптеры USB/WIA и Windows Spooler, эмуляторы. |
| QA и поставка | Набор тестов по сценариям, интеграционные проверки PostgreSQL и очереди Telegram, CI для сервера и Windows, Docker Compose и сборка АРМ. |

На этой итерации проверяются серверная часть M3 и функциональность M4.
Для подтверждения M5 остаются [проверки на стенде](../tests/README.md#приёмка-на-стенде),
включая реальное оборудование, доставку Telegram и развёрнутый MinIO.
Нагрузочный прогон §6.8.1 отложен. Пилот и релиз M6 проходят после приёмки.

После слияния [PR №9](https://github.com/RealProstatus/you-photo/pull/9) в `develop`
обновлены команды в README и [пошаговая инструкция](DEPLOYMENT.md) для локальной
установки без Docker, стенда Compose с HTTPS, подключения АРМ и первого заказа.

Обновлены выпадающие списки веб-кабинета и АРМ. Названия и адреса переносятся
на следующие строки в открытом списке и после выбора. Добавлены проверки
длинных подписей, работы с клавиатуры и размещения меню в браузере.

Панель вкладок АРМ получила общий стиль для администратора и менеджера.
Подписи целиком видны при минимальной ширине окна, а активная вкладка выделена.

Кнопка «Выйти» завершает локальный сеанс и возвращает к форме входа
в АРМ администратора и менеджера.

Уменьшены отступы между пунктами выпадающих списков АРМ и расширено поле входа.
Кнопка «Новый сотрудник» открывает пустую форму. Ошибки сохранения,
включая требования к длине пароля, отображаются рядом с соответствующими полями.
Отметка «Оплачено в салоне» получила контрастное оформление в карточке заказа
и на вкладке «Фото на документы». Неактивное состояние тоже различимо.

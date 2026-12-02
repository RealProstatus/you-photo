# Система заказов сети фотосалонов «YouPhoto»

Репозиторий первой очереди проекта **«Система заказов салона YouPhoto»** (ННГУ им. Н.И. Лобачевского, ИИТММ, курс «Проектирование и архитектура программных систем», 2026).

---

## 🏗️ Архитектура и состав модулей

Целевая архитектура первой очереди включает семь модулей по функциональной спецификации (`FTR1–FTR7`, сценарии `US-01–US-08`). Таблица показывает назначение и целевые пути модулей.

| № | Модуль | Технологический стек | Путь в репозитории | Гайдлайн разработки |
|---|--------|----------------------|--------------------|---------------------|
| 1 | **Backend Core** | Python 3.11+, Django 5 + DRF, PostgreSQL | `backend/apps/core/`, `backend/api/` | [docs/guidelines/01_BACKEND_CORE.md](docs/guidelines/01_BACKEND_CORE.md) |
| 2 | **File Storage** | MinIO (S3) + `django-storages`, Pillow/HEIF | `backend/apps/storage/` | [docs/guidelines/02_FILE_STORAGE.md](docs/guidelines/02_FILE_STORAGE.md) |
| 3 | **Notification Service** | Apprise + Telegram Bot API | `backend/apps/notifications/` | [docs/guidelines/03_NOTIFICATION_SERVICE.md](docs/guidelines/03_NOTIFICATION_SERVICE.md) |
| 4 | **Client Web App** | Django Templates, Bootstrap 5, JS Polling | `backend/apps/web/`, `backend/templates/`, `backend/static/` | [docs/guidelines/04_CLIENT_WEB_APP.md](docs/guidelines/04_CLIENT_WEB_APP.md) |
| 5 | **Employee Desktop App** | Python 3.11+, PySide6 (MVP), REST Client | `desktop/` | [docs/guidelines/05_DESKTOP_CLIENT.md](docs/guidelines/05_DESKTOP_CLIENT.md) |
| 6 | **Camera & Printer Hardware** | USB PTP/MTP/WIA, Win32Print / QtPrintSupport | `desktop/hardware/` | [docs/guidelines/06_HARDWARE_CAMERA_PRINTER.md](docs/guidelines/06_HARDWARE_CAMERA_PRINTER.md) |
| 7 | **QA, Testing & DevOps** | PyTest (`pytest-django`, `pytest-qt`), Docker, Nginx | `tests/`, `deploy/`, `.github/workflows/` | [docs/guidelines/07_QA_TESTING_DEVOPS.md](docs/guidelines/07_QA_TESTING_DEVOPS.md) |

Главный архитектурный индекс и контракты взаимодействия модулей: [docs/guidelines/00_ARCHITECTURE_OVERVIEW.md](docs/guidelines/00_ARCHITECTURE_OVERVIEW.md).
Регламент работы с проектом и репозиторием (MSF, Git Flow, управление конфигурацией, изменениями и релизами): [docs/guidelines/08_REPOSITORY_AND_WORKFLOW.md](docs/guidelines/08_REPOSITORY_AND_WORKFLOW.md).
История разработки по этапам и веткам Git Flow: [docs/DEVELOPMENT_HISTORY.md](docs/DEVELOPMENT_HISTORY.md).
Регламент фиксации истории разработки в Git Flow (коммиты, ветки `feature/*`, Pull Request / Merge Request граф по вехам): [docs/guidelines/09_GIT_FLOW_AND_PR_HISTORY.md](docs/guidelines/09_GIT_FLOW_AND_PR_HISTORY.md).

---

## Текущее состояние

Реализован цикл заказа от регистрации и загрузки до выдачи. REST API
проверяет доступ к заказам и файлам, рассчитывает стоимость, назначает
салон, сохраняет историю действий и ставит уведомления в очередь.

| Роль | Интерфейс и действия |
|---|---|
| Клиент | Веб-кабинет. Регистрация, согласие, файлы и черновик, расчёт, выбор салона выдачи, история, код выдачи, ответ на уточнение, Telegram. |
| Менеджер | АРМ. Очередь своего салона, обработка, приёмка и выдача. Салон-исполнитель скачивает и печатает фото. Менеджер ведёт каталог своего салона и оформляет «Фото на документы». |
| Администратор | АРМ. Очередь всех салонов, переназначение, управление салонами, оборудованием, услугами и учётными записями сотрудников. |

- [История разработки и результаты проверок](docs/DEVELOPMENT_HISTORY.md)
- [План разработки и матрица приёмки](docs/DEVELOPMENT_PLAN.md)
- [Подробная инструкция по запуску](docs/DEPLOYMENT.md)

## Локальный запуск

Веб-кабинет и REST API запускаются вместе. Клиент открывает сайт в браузере.
Сотрудник запускает АРМ отдельно и подключает его к API этого же сервера.
Сначала [получите нужную версию проекта](docs/DEPLOYMENT.md#получение-проекта).
Все команды выполняются из корня репозитория.

### Без Docker

Для быстрой демонстрации нужны Python 3.11+, SQLite и локальное хранилище
файлов. Команды для macOS и Linux приведены ниже. Для Windows используйте
[вариант для PowerShell](docs/DEPLOYMENT.md#без-docker-на-windows).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export DEBUG=True USE_SQLITE=True USE_MINIO=False
export SECURE_SSL_REDIRECT=False SESSION_COOKIE_SECURE=False CSRF_COOKIE_SECURE=False
python backend/manage.py migrate
python backend/manage.py seed_initial_data
python backend/manage.py createsuperuser
python backend/manage.py runserver
```

Веб-кабинет доступен по `http://127.0.0.1:8000/`, API — по
`http://127.0.0.1:8000/api/v1`. Команда `seed_initial_data` добавляет учебные
салоны, услуги и оборудование. Учётные записи сотрудников создаёт администратор.

### С Docker Compose

Этот вариант поднимает Django, PostgreSQL, MinIO, Nginx и фоновые процессы.
Сначала [подготовьте HTTPS и `.env.deploy`](docs/DEPLOYMENT.md#подготовка-локального-https).
Затем запустите контейнеры, добавьте учебный каталог и создайте администратора.

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml config --quiet
docker compose --env-file .env.deploy -f deploy/docker-compose.yml up --build -d
docker compose --env-file .env.deploy -f deploy/docker-compose.yml ps -a
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py seed_initial_data
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py createsuperuser
```

При локальной настройке веб-кабинет доступен по `https://localhost/`,
API — по `https://localhost/api/v1`. Для остановки выполните
`docker compose --env-file .env.deploy -f deploy/docker-compose.yml stop`.

### АРМ сотрудника

На Windows запустите `YouPhoto.exe` из артефакта `YouPhoto-Windows` или установите
`requirements-desktop.txt` и выполните `python -m desktop.main`. Укажите адрес API
через `YOUPHOTO_API_BASE_URL`. Для демонстрации без камеры и принтера задайте
`YOUPHOTO_HARDWARE_MOCK=True`. После входа администратор может добавить менеджера
и привязать его к салону. Подробнее о [настройке АРМ](docs/DEPLOYMENT.md#арм-windows)
и [проверке первого заказа](docs/DEPLOYMENT.md#первый-заказ).

### Автоматические проверки

```bash
ruff check .
python backend/manage.py makemigrations --check --dry-run
python -m pytest tests/unit tests/integration tests/e2e
```

Соответствие автоматических тестов спецификации и отдельные проверки
Windows, браузеров и сервиса Telegram описаны в [матрице тестов](tests/README.md).
Для Qt-тестов без дисплея задайте `QT_QPA_PLATFORM=offscreen`.

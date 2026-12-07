# Запуск и развёртывание YouPhoto

| Сценарий | Что запускается | Адрес веб-кабинета |
| --- | --- | --- |
| [Без Docker](#без-docker-на-macos-и-linux) | Django, SQLite и файлы на диске. Подходит для разработки и демонстрации. | `http://127.0.0.1:8000/` |
| [Docker Compose](#docker-compose) | Django/Gunicorn, PostgreSQL, MinIO, Nginx, очередь Telegram и ежедневная очистка исходников. | `https://localhost/` или домен стенда |

АРМ запускается отдельно и подключается к API выбранного сервера. Для работы
с USB-камерой и принтером нужна Windows 10/11. Для демонстрации можно включить
эмуляцию и импортировать фотографию из файла.

## Получение проекта

Установите Git и откройте терминал. Ветка `develop` содержит интегрированную
версию проекта.

```bash
git clone https://github.com/RealProstatus/you-photo.git
cd you-photo
git switch develop
```

Дальше выполняйте команды из корня `you-photo`.

## Без Docker на macOS и Linux

1. Установите Python 3.11 или новее. Создайте окружение и поставьте зависимости.

   ```bash
   python3 --version
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

2. Включите локальную конфигурацию. Переменные действуют в текущем терминале.
   Для постоянной локальной настройки можно перенести их в `.env` в корне
   репозитория по образцу [`.env.example`](../.env.example). При копировании
   шаблона задайте `USE_SQLITE=True`, чтобы Django выбрал SQLite.

   ```bash
   export DEBUG=True USE_SQLITE=True USE_MINIO=False
   export SECURE_SSL_REDIRECT=False SESSION_COOKIE_SECURE=False CSRF_COOKIE_SECURE=False
   ```

3. Примените миграции, загрузите учебный каталог и создайте администратора.
   `createsuperuser` запросит email, имя, телефон и пароль администратора.

   ```bash
   python backend/manage.py migrate
   python backend/manage.py seed_initial_data
   python backend/manage.py createsuperuser
   python backend/manage.py check
   python backend/manage.py runserver 127.0.0.1:8000
   ```

4. Оставьте терминал открытым. Проверьте сервис командой
   `curl --fail http://127.0.0.1:8000/health/` в другом терминале.
   Ожидается ответ `{"status": "ok"}`. Откройте веб-кабинет по
   `http://127.0.0.1:8000/` и используйте `http://127.0.0.1:8000/api/v1` для АРМ.

Сервер останавливается по `Ctrl+C`. База остаётся в `backend/db.sqlite3`,
загруженные файлы — в `backend/media/storage/`. Для повторного запуска
активируйте окружение, задайте те же переменные и выполните `runserver`.
`seed_initial_data` можно повторить, чтобы добавить отсутствующие учебные записи.

### Без Docker на Windows

Откройте PowerShell в корне репозитория. Прямой вызов Python из `.venv` работает
без изменения политики выполнения PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:DEBUG = "True"
$env:USE_SQLITE = "True"
$env:USE_MINIO = "False"
$env:SECURE_SSL_REDIRECT = "False"
$env:SESSION_COOKIE_SECURE = "False"
$env:CSRF_COOKIE_SECURE = "False"
.\.venv\Scripts\python.exe backend/manage.py migrate
.\.venv\Scripts\python.exe backend/manage.py seed_initial_data
.\.venv\Scripts\python.exe backend/manage.py createsuperuser
.\.venv\Scripts\python.exe backend/manage.py check
.\.venv\Scripts\python.exe backend/manage.py runserver 127.0.0.1:8000
```

Если установлен другой Python версии 3.11 или новее, укажите его версию в первой
команде. Для проверки выполните `curl.exe --fail http://127.0.0.1:8000/health/`.

### PostgreSQL без Docker

Выполните эти команды от имени администратора запущенного PostgreSQL.

```bash
createuser --pwprompt --login youphoto_user
createdb --owner=youphoto_user youphoto
```

В локальном `.env` задайте `USE_SQLITE=False` и
`DATABASE_URL=postgresql://youphoto_user:ПАРОЛЬ@127.0.0.1:5432/youphoto`.
Замените `ПАРОЛЬ` на пароль роли с URL-кодированием специальных символов.
Снимите ранее заданное в терминале `USE_SQLITE=True` или переключите его на
`False`. Повторите `migrate`, `seed_initial_data` и `createsuperuser` в новой базе.
При `USE_MINIO=False` файлы продолжают храниться на диске.

## Docker Compose

Установите Docker с Compose v2 и запустите Docker Engine. Для команд
подготовки ниже нужны Bash и OpenSSL. На Windows их можно выполнять из WSL
с включённой интеграцией Docker Desktop.

```bash
docker info
docker compose version
```

### Подготовка локального HTTPS

Для стенда на этом компьютере сгенерируйте в `secrets/tls` сертификат для
`localhost` и конфигурацию `.env.deploy`. Команды рассчитаны на порты 80 и 443.
Оба пути исключены из Git. Блок сохраняет существующую конфигурацию и сертификат.

```bash
(
  set -eu
  umask 077
  mkdir -p secrets/tls
  if [ ! -e secrets/tls/fullchain.pem ] && [ ! -e secrets/tls/privkey.pem ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
      -subj '/CN=localhost' \
      -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' \
      -keyout secrets/tls/privkey.pem -out secrets/tls/fullchain.pem
  fi
  if [ ! -s secrets/tls/fullchain.pem ] || [ ! -s secrets/tls/privkey.pem ]; then
    echo 'Нужны оба файла secrets/tls/fullchain.pem и secrets/tls/privkey.pem.' >&2
    exit 1
  fi
  if [ ! -e .env.deploy ]; then
    db_password=$(openssl rand -hex 24)
    secret_key=$(openssl rand -hex 40)
    minio_secret=$(openssl rand -hex 24)
    cat > .env.deploy <<ENV
SECRET_KEY=$secret_key
ALLOWED_HOSTS=localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=https://localhost,https://127.0.0.1
POSTGRES_DB=youphoto
POSTGRES_USER=youphoto
POSTGRES_PASSWORD=$db_password
DATABASE_URL=postgresql://youphoto:$db_password@db:5432/youphoto
MINIO_ACCESS_KEY=youphoto-local
MINIO_SECRET_KEY=$minio_secret
MINIO_BUCKET_NAME=youphoto-orders
YOUPHOTO_TLS_DIR="$PWD/secrets/tls"
HTTPS_BIND_ADDRESS=127.0.0.1
ENV
  fi
)
```

`DATABASE_URL` указывает на `db` внутри Compose. Для доступа через браузер
добавьте доверие к своему тестовому `fullchain.pem` в локальном профиле системы
или браузера. Пример настройки АРМ для того же сертификата приведён ниже.
Закрытый ключ `privkey.pem` остаётся на стороне сервера.

### Запуск и проверка контейнеров

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml config --quiet
docker compose --env-file .env.deploy -f deploy/docker-compose.yml up --build -d
docker compose --env-file .env.deploy -f deploy/docker-compose.yml ps -a
curl --fail --cacert secrets/tls/fullchain.pem https://localhost/health/
curl -I http://localhost/
```

Первая сборка скачивает зависимости и компилирует фиксированный выпуск MinIO.
Одноразовый контейнер `migrate` применяет миграции, собирает статику и завершается
с кодом `0`. У `backend` ожидается состояние `healthy`, у `nginx`, `db` и
`minio` — `running`. Первый `curl` возвращает `{"status": "ok"}`, второй — `301`
на `https://localhost/`. Снаружи опубликованы только порты Nginx.

Для демонстрации создайте учебный каталог и администратора.

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py seed_initial_data
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py createsuperuser
```

Откройте `https://localhost/`. Адрес для АРМ — `https://localhost/api/v1`.
Если запуск завершился ошибкой, сохраните вывод `ps -a` и проверьте журналы.

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml logs --tail=80 migrate backend nginx db minio
```

Для остановки используйте `stop`. После неё `start` поднимает те же контейнеры
с сохранёнными данными. Для обновления кода используйте `up --build -d`. Обычный
`down` сохраняет именованные тома, а `down -v` удаляет данные базы и MinIO.

### Стенд с внешним доменом

Направьте DNS-имя на сервер и разместите файлы доверенного сертификата и ключа
`fullchain.pem` и `privkey.pem` в каталоге `YOUPHOTO_TLS_DIR`. В `.env.deploy`
укажите домен в `ALLOWED_HOSTS`, origin вида `https://photo.example.org` в
`CSRF_TRUSTED_ORIGINS` и адрес интерфейса сервера в `HTTPS_BIND_ADDRESS`.
В `ALLOWED_HOSTS` указывают имена хостов без схемы и порта. Откройте клиентам
порты 80 и 443 Nginx и используйте адрес `https://ваш-домен/api/v1` на АРМ.
После запуска проверьте `https://ваш-домен/health/` и конфигурацию Django.

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py check --deploy
```

На стенде с рабочими данными создавайте салоны, оборудование и услуги через АРМ
администратора. Учебный каталог предназначен для демонстрации. При размещении
базы с персональными данными применяются требования проекта `S-ENV-03`.

## АРМ Windows

### Готовый `YouPhoto.exe`

Скачайте артефакт `YouPhoto-Windows` из успешного запуска GitHub Actions,
извлеките `YouPhoto.exe` из архива и положите рядом с ним файл `.env`.
Для локального сервера без Docker этот файл содержит следующие настройки.

```dotenv
YOUPHOTO_API_BASE_URL=http://127.0.0.1:8000/api/v1
YOUPHOTO_HARDWARE_MOCK=True
```

Для Compose на том же компьютере укажите `https://localhost/api/v1`. Если
используется локальный сертификат, скопируйте только `fullchain.pem`
в каталог `C:/YouPhoto/local-certs/` и добавьте в `.env` строку
`REQUESTS_CA_BUNDLE=C:/YouPhoto/local-certs/fullchain.pem`. Для удалённого
сервера используйте его HTTPS-домен с доверенным сертификатом. `localhost`
всегда указывает на компьютер, на котором запущено АРМ.

Запустите `YouPhoto.exe` и войдите по email или телефону и паролю сотрудника.
Для реальной камеры и печати установите `YOUPHOTO_HARDWARE_MOCK=False`,
подключите USB-камеру и установите драйвер принтера в Windows.

### Запуск и сборка из исходников

Запустите PowerShell в корне репозитория. Если окружение уже подготовлено
по инструкции для Windows, начните с установки настольных зависимостей.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
$env:YOUPHOTO_API_BASE_URL = "http://127.0.0.1:8000/api/v1"
$env:YOUPHOTO_HARDWARE_MOCK = "True"
.\.venv\Scripts\python.exe -m desktop.main
```

Замените URL на HTTPS-адрес, если используете Compose или удалённый стенд.
Для сборки автономного `.exe` на Windows выполните команду ниже.

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm deploy/pyinstaller/YouPhoto.spec
```

Файл появится в `dist/YouPhoto.exe`. Закройте АРМ перед заменой версии. При
удалении уберите каталог приложения и оставшиеся временные папки `youphoto-arm-*`
в `%TEMP%`. Заказы и учётные записи находятся на сервере.

Администратор и менеджер входят в один настольный клиент. Нажмите **Выйти**
в правом верхнем углу, чтобы вернуться к окну входа и сменить учётную запись.

## Первый заказ

1. Войдите в АРМ под созданным администратором. На вкладке **Сотрудники**
   нажмите **Новый сотрудник** и заполните имя, email, телефон и пароль из 8–128 символов,
   выберите роль **Менеджер** и салон, затем нажмите **Сохранить сотрудника**.
2. Откройте веб-кабинет, зарегистрируйте отдельного клиента, отметьте согласие
   на обработку данных и перейдите к оформлению заказа. Загрузите тестовый JPEG
   или PNG, выберите **Фотопечать**, допустимый материал, формат 10 × 15 см,
   тираж и салон выдачи. Подтвердите заказ и сохраните номер и код выдачи.
3. В очереди администратора проверьте, какому салону назначен заказ. Войдите
   под менеджером этого салона и проведите заказ через доступные статусы
   обработки и печати. Если салоны исполнения и выдачи различаются, отметьте
   передачу и выполните приёмку в АРМ менеджера салона выдачи.
4. Когда заказ станет готовым к выдаче, менеджер салона выдачи вводит код,
   отмечает **Оплачено в салоне** и нажимает **Подтвердить выдачу**. В кабинете
   клиента появится статус **Завершен**. Для проверки отдельного сценария
   откройте **Фото на документы** в АРМ менеджера и импортируйте снимок из файла.

## Telegram и обслуживание

Для привязки Telegram настройте `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`
и `TELEGRAM_WEBHOOK_SECRET` в `.env.deploy` или `.env`. Зарегистрируйте в Bot API
публичный HTTPS-адрес `/api/v1/notifications/telegram/webhook/` на своём домене
и передайте то же значение в параметре `secret_token`. На Compose сообщения
отправляет контейнер `notifications`. После изменения `.env.deploy` примените
конфигурацию через `up -d`. При запуске без Docker запустите обработчик
в отдельном терминале с тем же окружением и конфигурацией Django.

```bash
python backend/manage.py send_queued_notifications --watch
```

Клиент может оформить заказ без Telegram. Для ручного запуска очистки
просроченных исходников используйте `python backend/manage.py purge_expired_photos`
или выполните эту команду в контейнере `backend`. Compose также запускает
очистку в контейнере `cleanup` раз в сутки.

## Резервное копирование и откат

Запускайте `deploy/scripts/backup_db.sh /абсолютный/путь/к/резервным-копиям`
по суточному расписанию. Для запуска скрипта передайте тот же Compose-файл
окружения через `COMPOSE_ENV_FILES` с абсолютным путём к `.env.deploy`.
Скрипт атомарно сохраняет дамп `pg_dump` в формате custom. Настройте
отдельное резервирование тома MinIO или версионирование объектов в соответствии
с эксплуатационным регламентом.

Проверяйте `pg_restore` в отдельную базу. До выпуска зафиксируйте теги образов,
версию АРМ и копию данных. При неуспешной проверке вернитесь к предыдущей
согласованной версии и восстановите состояние по регламенту.

[Матрица автоматических и стендовых проверок](../tests/README.md)

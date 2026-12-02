# Развёртывание YouPhoto

Для разработки используйте [локальный запуск](../README.md#локальный-запуск).
Для приёмки предусмотрены Django с Gunicorn, PostgreSQL, MinIO, Nginx,
обработчик очереди Telegram и фоновая очистка файлов.

## Стенд Linux

Создайте отдельный `.env.deploy` вне Git. Задайте случайный `SECRET_KEY`,
`POSTGRES_PASSWORD`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` и `DATABASE_URL`
с именем хоста `db`. Специальные символы в составе пароля в URL кодируются
по правилам URL. Задайте `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` и
`YOUPHOTO_TLS_DIR` с файлами `fullchain.pem` и `privkey.pem`.
Порты Nginx по умолчанию слушают только loopback. Для стенда с внешним
интерфейсом задайте разрешённый адрес в `HTTPS_BIND_ADDRESS`.

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml config --quiet
docker compose --env-file .env.deploy -f deploy/docker-compose.yml up --build -d
docker compose --env-file .env.deploy -f deploy/docker-compose.yml ps
docker compose --env-file .env.deploy -f deploy/docker-compose.yml exec backend python manage.py check --deploy
```

Контейнер `migrate` применяет миграции и собирает статические файлы. У PostgreSQL
и MinIO нет опубликованных портов. MinIO собирается из фиксированного выпуска Community Edition. Проверьте endpoint `/health/` через HTTPS,
запись в БД, загрузку в MinIO и неизменность содержимого при скачивании через
авторизованный API. Для базы с персональными данными действуют требования
`S-ENV-03`. Учебное наполнение `seed_initial_data` предназначено для отдельного
стенда с синтетическими данными. Для первого входа администратора используйте
`createsuperuser` в контейнере `backend`.

Для Telegram задайте `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` и
`TELEGRAM_WEBHOOK_SECRET`. При регистрации вебхука
`/api/v1/notifications/telegram/webhook/` передайте тот же `secret_token`.
Статус заказа и событие сохраняются вместе, отдельный контейнер `notifications`
отправляет сообщения. Обработка исходников по истечении срока хранится в
отдельном контейнере `cleanup`.

## Резервное копирование и откат

Запускайте `deploy/scripts/backup_db.sh /абсолютный/путь/к/резервным-копиям`
по суточному расписанию. Для запуска скрипта передайте тот же Compose-файл
окружения через `COMPOSE_ENV_FILES` с абсолютным путём к `.env.deploy`.
Скрипт атомарно сохраняет дамп `pg_dump` в формате custom. Настройте
отдельное резервирование тома MinIO или версионирование объектов в соответствии
с эксплуатационным регламентом.

Проверяйте `pg_restore` в отдельную базу. До выпуска зафиксируйте теги образов,
версию АРМ и копию данных. При неуспешном smoke вернитесь к согласованной
предыдущей версии и восстановите состояние по регламенту.

## АРМ Windows

На Windows установите `requirements-desktop.txt` и выполните:

```powershell
python -m PyInstaller --noconfirm deploy/pyinstaller/YouPhoto.spec
```

Сборка сохраняется как `dist/YouPhoto.exe`. Для подключения укажите
`YOUPHOTO_API_BASE_URL` с окончанием `/api/v1`. На физической машине
проверьте HTTPS, импорт USB/WIA, ручное кадрирование, задание в очереди печати,
тираж и оттиск. Флаг `YOUPHOTO_HARDWARE_MOCK=True` применяется для тестов без
оборудования. При удалении АРМ очистите каталог приложения и временные
снимки. Заказы и учётные записи хранятся на сервере.

[Матрица автоматических и стендовых проверок](../tests/README.md)

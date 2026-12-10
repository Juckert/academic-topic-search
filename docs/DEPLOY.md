# Запуск на сервере Ubuntu

Сервис — приложение FastAPI `topic_search.asgi:app`. Один процесс uvicorn обслуживает API и раздаёт собранный интерфейс.

Нужны Python 3.12 или новее, Node.js 22.12 или новее для сборки интерфейса и около 3 ГБ места.

## Установка

```bash
sudo apt update
sudo apt install -y git python3 python3-venv
curl -fsSL https://deb.nodesource.com/setup_24.x | sudo -E bash -
sudo apt install -y nodejs

sudo mkdir -p /opt/topic-search && sudo chown "$USER" /opt/topic-search
git clone <адрес репозитория> /opt/topic-search
cd /opt/topic-search
python3 -m venv .venv
.venv/bin/pip install -r requirements-dense-lock.txt -r requirements-api.txt
.venv/bin/python -m baseline.download_model
(cd frontend && npm ci --ignore-scripts && VITE_SEARCH_MODE=api npm run build)
```

База не хранится в Git. Скопируйте её с рабочей машины:

```bash
scp data/projects.sqlite <пользователь>@<сервер>:/opt/topic-search/data/
```

## Запуск

```bash
.venv/bin/uvicorn topic_search.asgi:app --host 127.0.0.1 --port 8000
```

Запускайте один процесс, без `--workers`: каждый процесс заново загружает модели. Если база или модель не загрузились, сервис запишет причину в журнал, а API ответит кодом 503.

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `TOPIC_SEARCH_CONFIG` | `configs/search.json` | Профиль поиска |
| `TOPIC_SEARCH_DEVICE` | из профиля | `cpu`, `cuda:0` или `auto` |
| `TOPIC_SEARCH_FRONTEND_DIST` | `frontend/dist` | Собранный интерфейс; пустое значение отключает раздачу |

## Постоянная работа

Файл `/etc/systemd/system/topic-search.service`:

```ini
[Unit]
Description=Academic topic search
After=network.target

[Service]
User=<пользователь>
WorkingDirectory=/opt/topic-search
ExecStart=/opt/topic-search/.venv/bin/uvicorn topic_search.asgi:app --host 127.0.0.1 --port 8000
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now topic-search
journalctl -u topic-search -f
```

## Доступ и резервные копии

В сервисе нет входа и прав доступа: любой посетитель может принимать решения и менять архив. Сервис не шифрует соединение. Поставьте перед ним nginx с HTTPS и ограничением доступа.

Решения и добавленные проекты хранятся в `data/projects.sqlite`. Регулярно сохраняйте копию файла.

## Обновление

```bash
cd /opt/topic-search && git pull
.venv/bin/pip install -r requirements-dense-lock.txt -r requirements-api.txt
(cd frontend && npm ci --ignore-scripts && VITE_SEARCH_MODE=api npm run build)
sudo systemctl restart topic-search
```

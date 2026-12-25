# Запуск и настройка

Установка и первый запуск описаны в [README](../README.md#быстрый-запуск).

## Команда запуска

```powershell
.\.venv\Scripts\python.exe -m scripts.serve
```

Команда собирает интерфейс и запускает его вместе с API по адресу <http://127.0.0.1:8000>.

| Параметр | Назначение |
| --- | --- |
| `--skip-build` | Не пересобирать интерфейс |
| `--config` | Профиль поиска, по умолчанию `configs/search.json` |
| `--device` | `cpu`, `cuda:0` или `auto` |
| `--host`, `--port` | Адрес и порт |

Первый запуск занимает до минуты: E5 обрабатывает все проекты. Для архива SQLite векторы сохраняются в таблице project_embedding этого же файла. При повторном запуске E5 вычисляет только недостающие или изменённые векторы. Перед первым открытием сохраните копию архива: схема автоматически обновится до версии 3, для старой версии приложения понадобится прежняя копия.

## Профили поиска

| Профиль | Поиск | Что нужно |
| --- | --- | --- |
| `search.json` | Гибридный с оценкой сходства, основной | База и E5 |
| `search-words.json` | Только по словам | База |
| `search-dense.json` | Только по смыслу | База и E5 |
| `search-rerank.json` | Гибридный с reranker | База, E5 и reranker |
| `search-local-gpu.json` | То же на видеокарте | CUDA, E5 и reranker |

Уровни сходства показывает только основной профиль. Их границы заданы в `configs/similarity.json`, параметры объединения — в `configs/hybrid-rrf.json`.

Модели скачиваются один раз:

```powershell
.\.venv\Scripts\python.exe -m baseline.download_model
.\.venv\Scripts\python.exe -m baseline.download_model --config configs/reranker.json
```

Первая команда загружает E5, вторая — reranker. Каждая модель занимает около 0,5 ГБ.

## Видеокарта

Создайте отдельное окружение и установите `requirements-cuda.txt` вместо `requirements-dense-lock.txt`. Проверка:

```powershell
python -m scripts.check_device --device cuda
python -m scripts.check_device --device cuda --full
```

С параметром `--full` загружаются модели и выполняется пробный поиск.

## Разработка интерфейса

Запустите сервис с `--skip-build`, затем в папке `frontend` создайте `.env.local` со строкой `VITE_SEARCH_MODE=api` и выполните `npm run dev`. Интерфейс откроется по адресу <http://127.0.0.1:5173>, запросы к API он направит на порт 8000.

## Поиск из терминала и Python

```powershell
.\.venv\Scripts\python.exe -m topic_search --query "Поиск похожих тем" --top-k 5
```

```python
from topic_search import SearchPipeline

search = SearchPipeline.from_config("configs/search.json")
result = search.search("Поиск похожих тем", top_k=5, filters={"year": 2025})
```

Экземпляр создаётся один раз и используется повторно. Если данные изменились, `search.refreshed()` вернёт новый экземпляр с уже загруженными моделями.

Архив можно хранить не только в SQLite, но и в JSON, JSONL или CSV: путь и названия полей задаёт `configs/corpus.json`. Раздел «Архив» и решения руководителя работают только с SQLite.

# Веб-интерфейс

React, TypeScript и Vite. [Устройство интерфейса](../docs/FRONTEND.md).

Вместе с сервисом интерфейс собирает и запускает команда `python -m scripts.serve` из корня проекта. Отдельно он нужен для разработки:

```powershell
npm ci --ignore-scripts
npm run dev
```

Адрес — <http://127.0.0.1:5173>. Без настройки работает демонстрационный режим: поиск по словам среди восьми вымышленных тем.

Чтобы подключить API, запустите сервис на порту 8000 и создайте `.env.local`:

```dotenv
VITE_SEARCH_MODE=api
VITE_API_BASE_URL=/api/v1
```

Переменные `VITE_*` видны в браузере, секретов в них быть не должно.

## Проверка и сборка

```powershell
npm test
npm run build
```

# win-net-telegram-watchdog

Набор лёгких утилит для Windows-хоста: автоматическое определение реального внешнего IPv4-адреса после старта/перезагрузки с доставкой в Telegram (включая резервный канал через Google Apps Script) и «чёрный ящик» сетевой и системной телеметрии.

## Зачем это нужно

1. **Проблема динамического IP и запуска до входа в систему:** после перезагрузки ПК или сброса роутера внешний IP может смениться, а доступ к API мессенджера бывает временно недоступен.
2. **Проблема «тихих» сетевых зависаний:** стандартные логи часто не показывают, что именно деградировало — шлюз, внешний канал, пул сокетов или нехватка системных ресурсов (RAM / Kernel Nonpaged Pool / handles).

## Состав проекта

- `send_ip.ps1` — PowerShell-скрипт получения публичного IPv4:
  - сначала запрашивает внешний адрес напрямую у локального шлюза по **UPnP SOAP (`WANIPConnection:1#GetExternalIPAddress`)** без DNS-запросов, затем проверяет резервные HTTP-сервисы (`icanhazip.com`, `ident.me`, `api.ipify.org`), отсеивая приватные/CGNAT-диапазоны (`Test-IsPublicIPv4`);
  - доставляет IP в **Telegram Bot API** через `curl.exe`, а при недоступности прямого канала через заданное окно ожидания переключается на резервный **Google Apps Script Relay**.
- `google_relay.gs` — компактный обработчик `doGet(e)` для Google Apps Script (`UrlFetchApp.fetch`), который пересылает уведомление в Telegram и поддерживает опциональную проверку `RELAY_SECRET`.
- `blackbox_logger.py` — лёгкий сервис телеметрии на чистом Python 3 (без внешних зависимостей, только стандартная библиотека + **Win32 API через `ctypes`**):
  - читает системные метрики (`GetTickCount64`, `psapi.GetPerformanceInfo`: RAM %, Kernel Nonpaged Pool MB, HandleCount);
  - параллельно выполняет неблокирующие TCP-пробы (`ThreadPoolExecutor`) до заданных узлов (`config.json`);
  - собирает статистику TCP/UDP-сокетов (`netstat -ano` с маскированием внешних IP);
  - контролирует наличие целевых процессов (`tasklist`) и инкрементально дочитывает указанные лог-файлы с учётом их ротации;
  - синхронно сбрасывает буфер на диск (`flush` + `os.fsync`) и поддерживает ротацию собственных сессионных логов и режим `--ticks N`.

## Стек

- **Python 3** (stdlib: `ctypes` / Win32 API `kernel32` + `psapi`, `concurrent.futures`, `socket`, `subprocess`, `argparse`)
- **PowerShell** (UPnP SOAP, `Get-NetRoute`, `curl.exe`)
- **Telegram Bot API** + **Google Apps Script** (`UrlFetchApp`)

## Быстрый старт

1. Скопируйте шаблоны конфигурации:
   ```powershell
   copy .env.example .env
   copy config.example.json config.json
   ```
2. Заполните `TG_BOT_TOKEN` и `TG_CHAT_ID` в `.env` (и при необходимости `GOOGLE_RELAY_URL`, развернув `google_relay.gs` как Web App).
3. Запуск уведомления об IP:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\send_ip.ps1
   ```
4. Пробный запуск телеметрии (1 срез и выход):
   ```powershell
   py blackbox_logger.py --ticks 1
   ```

## Пример строки телеметрии (`logs/blackbox/session_*.log`)

```text
[2026-12-03 22:50:12] up=14820s ram=41.2% np=312.4MB h=94210 | gw=1ms dns=18ms local_app=ERR(10061) | tcp(e=42,sr=0,cw=3,tw=11) udp=28 watched_cli=0 | procs=PY+PWSH-
```

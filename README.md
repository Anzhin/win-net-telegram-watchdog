# Zapret XD 2.0.3 (zapret2 v1.0.9) + YouTube Watchdog v7 + Auto-VPN 1.0.9

Репозиторий обновлений: https://github.com/Anzhin/win-net-telegram-watchdog

---

## Архитектура (3 эшелона)

1. **zapret2 (`bin\winws2.exe` + `lua\`) + YouTube WS (`wssize_fixer`)** — пробивает TLS/QUIC-рукопожатие с `googlevideo.com` прямо со старта соединения. Профиль `VPN Bypass` (`--applist`) исключает `yt_vpn_proxy.exe`, `AdGuardVpnSvc.exe` и `AdGuardVpn.exe`, чтобы движок не мешал трафику VPN-моста.
2. **YouTube Watchdog v7 (`yt_watchdog.exe`)** — следит за потоками браузера во время просмотра: сбрасывает задушенные ТСПУ потоки (шейпер) и отправляет мёртвые IP в карантин на 5 минут. Трафик моста/VPN и других программ не трогает.
3. **YouTube VPN Bridge (`yt_vpn_proxy.exe` + расширение `yt_auto_vpn_ext` v1.0.9)** — необязательный резерв: автоматически переводит зависший ролик в VPN (включая деградирующие РФ-кэши GGC) и бесшовно возвращает обратно.

---

## Установка и обновление

Самый простой способ — запустить **`zapret xd.exe`**:

- установщик сам найдёт уже установленную копию (по службе `zapret` или задачам планировщика) и предложит **«Обновить»**;
- ваши списки (`*-user.txt`), флаги `utils\*.enabled`, режим **YouTube WS**, режим **IPSet** и собственные `.bat` **не перезаписываются**;
- при переходе с версии 1.x служба `zapret` автоматически перерегистрируется с `winws.exe` на `winws2.exe`, старый `winws.exe` удаляется.

**Ручная установка:** распаковать папку, запустить `service.bat` от имени Администратора → **`1. Install Service`** → выбрать **`general xd.bat`** (или любую `general*.bat`; при проблемах — **`13. Run Tests`**).

---

## Настройки в `service.bat`

| Пункт меню | Назначение |
| :--- | :--- |
| **7. YouTube WS** | Режим пробития `googlevideo` через `wssize_fixer` (по умолчанию `ws-disorder`, `scale=1`). Если 4K с зарубежного сервера упирается в скорость — попробуйте `ws-disorder-s2` (`scale=2`) или `ws-disorder2` / `ws-fake` / `disabled`, затем **`1. Reinstall Service`**. |
| **11. Check for Updates** | Проверка новой версии в репозитории `Anzhin/win-net-telegram-watchdog`; при наличии `.exe` в релизе можно скачать и запустить обновление в 1 клик. |
| **14. YouTube Watchdog** | **`2. Enable with zapret`** (Python не нужен). |
| **15. Restart Services** | Перезапуск `zapret` + сторожа + моста. |
| **16. YouTube VPN Bridge** | Мост `127.0.0.1:8889` и пункт **`6. Physical NIC Filter`**. |
| **17. Export Debug Report** | Один файл `yt_full_debug_report.txt` для разбора проблем. |

---

## VPN (AdGuard VPN и аналоги) и расширение

Если при включённом VPN скорость падает до ~100 кбит/с:

- в `service.bat` → `16` → **`6. Physical NIC Filter`** укажите `ifIndex` физического адаптера (Ethernet/Wi-Fi) и переустановите службу — `winws2.exe` перестанет трогать трафик внутри VPN-туннеля;
- добавьте подсеть своего VPN-сервера в `lists\ipset-exclude-user.txt`;
- в AdGuard VPN выберите протокол **HTTP/2** вместо QUIC и режим **«Выборочно»** с добавленным `yt_vpn_proxy.exe`.

**Установка / обновление расширения:**

1. Откройте `chrome://extensions` (или `opera://extensions`).
2. Включите **«Режим разработчика»** → **«Загрузить распакованное»** → выберите папку `yt_auto_vpn_ext`.
3. После обновления нажмите у расширения кнопку перезагрузки (версия должна стать **`1.0.9`**).

---

## Публикация новой версии (для автора сборки)

1. Поднять `LOCAL_VERSION` во 2-й строке `service.bat` (например, `2.0.3`).
2. Пересобрать `zapret xd.exe`.
3. В репозитории `Anzhin/win-net-telegram-watchdog`:
   - обновить файл `.service/version.txt` (одна строка, например `2.0.3`), и/или
   - опубликовать **Release** с тегом `2.0.3` и прикреплённым `zapret xd.exe`.

Клиенты с включённым **`6. Auto-Update Check`** увидят обновление при запуске стратегии, а пункт **11** предложит скачать `.exe`.

# Desktop client guide

The polmon desktop client is the operator console for a polmon backend. It runs on Windows and
Linux (Qt 6 via PySide6), talks to the backend only over its HTTP API, and never performs
laboratory networking itself. Screenshots of every page, rendered from the running client:
[ui/SCREENSHOTS.md](ui/SCREENSHOTS.md).

## Install and start

For the development candidate see the [qualification record](diploma/qualification.md).

| Platform | Get it from the release | Start |
|---|---|---|
| Windows, single file | `polmon-<version>-windows-x64.exe` | double-click; the L0 backend is embedded (unpacks itself on every start) |
| Windows, portable | `polmon-<version>-windows-x64-portable.zip` | unzip and run `polmon-client.exe`; the L0 backend is embedded, no `polmon-backend.exe` |
| Linux | `polmon-<version>-linux-x64.tar.gz` | extract; run `./polmon-backend` and `./polmon-client` in separate terminals; `--install-desktop-entry` adds a menu entry |
| Debian/Ubuntu, Fedora/RHEL | `polmon-client_<version>_amd64.deb`, `polmon-client-<version>-1.x86_64.rpm` | install with the package manager; run `polmon-backend` and `polmon-client` |
| Any, from source | `pip install "polmon[gui]"` | `polmon-client` |

Windows single-file and portable clients contain the L0 backend and SQLite in the client
executable. The Linux tarball and native `.deb`/`.rpm` packages include the frozen backend module
graph and a separate `polmon-backend` launcher; no Python installation or source checkout is
needed. Native packages install the client and backend under `/opt/polmon`, `/usr/bin/polmon-client`
and `/usr/bin/polmon-backend` launchers, a desktop entry, and an icon. They install no service or
maintainer script. Uninstalling does not remove results or settings in the user's home directory.

Verify downloads against `SHA256SUMS.txt` (`scripts/verify-release.sh vX.Y.Z`, or `Get-FileHash`
on Windows). Check the package manifest for the required glibc version (2.36 for
the qualified Bookworm build). For X11 install `libxcb-cursor0` (see
[BUILD-LINUX.md](../BUILD-LINUX.md)). The client starts without a backend.

Command-line options: `--version`; `--self-test` (checks Qt, its plugins, the main window and the
API client without opening a window; exit status 0 when healthy); `--smoke-start SECONDS` (shows
the window on the native platform and reports start-up time and memory); `--url URL` (prefill the
backend URL and select the remote preset); `--backend-executable PATH` (override the local child);
`--local-backend-self-test`; `--theme system|light|dark`; `--language ru|en`;
`--install-desktop-entry` (Linux).

## Settings

Open **View → Settings** or **Вид → Настройки** even when disconnected. Language
and theme changes apply immediately and stay synchronized with the View menu.
The refresh interval (1–60 seconds; default 3) controls client polling. After
connection loss the client retries every 5 seconds until it reconnects. Changing
this preference does not change the sampling rate of an experiment.

## Language

The client is in Russian by default. *Вид → Язык → English* (View → Language), or
**Ctrl+Shift+U**, switches to English immediately — the connection, open documents, tables and a
running operation are kept — and the choice is remembered. `--language` or the
`POLMON_LANGUAGE` environment variable override it for one run. This guide names controls by
their English labels; terms and their Russian equivalents are in the glossary of
[UI-GUIDE.md](UI-GUIDE.md#glossary). Refusals from the backend (for example the Local backend's
L0-only refusal) are shown in the UI language; the English backend text appears only for a
backend older than v0.4.0.

## Локальный проект лаборатории

1. Выберите **Файл → Новый проект** и соберите схему. Закройте окно схемы.
   При необходимости откройте сценарий для этой схемы на странице «Сценарии».
2. Выберите **Файл → Сохранить проект** (`Ctrl+Shift+S`). Файл `.polmon`
   содержит схему с UUID, расположение и настройки узлов, службы, один
   необязательный сценарий и ссылки на отчёты. `Ctrl+S` по-прежнему
   сохраняет отдельный документ YAML. Для копии используйте **Сохранить
   проект как…**. Точка в заголовке отмечает несохранённые изменения.
3. Откройте проект через `Ctrl+Alt+O`. Подключение к серверу не требуется.
   Клиент проверяет структуру схемы и ссылки сценария на узлы и службы.
   Полную проверку перед запуском выполняет сервер. Открытие проекта
   не запускает стенд, не меняет работающие машины и не восстанавливает
   содержимое дисков. Постоянные диски хранятся отдельно в «Мои ВМ».
4. После опыта выберите **Файл → Отчёты проекта → Добавить ссылку на
   последний опыт**, затем сохраните проект. В файл попадёт идентификатор
   опыта. Для просмотра нужен сервер, на котором хранится отчёт.

Файл ограничен 5 МБ, каждый документ — 2 МБ, число ссылок — 100.
Якоря и ссылки YAML нужно заменить явными значениями. При добавлении UUID
в старую схему клиент заново записывает YAML, поэтому комментарии в такой
схеме могут исчезнуть. Исходный файл YAML остаётся без изменений.

## Схема стенда и моделирование

1. Откройте **Топологии → Новая топология** (`Ctrl+N`). Имя назначается
   автоматически. На пустой схеме нажмите **Добавить две связанные ВМ** или
   добавляйте устройства и соединяйте их свободные порты вручную. Для прямого соединения
   редактор выделяет `/29`: два адреса занимают гости, ещё один нужен для проверок.
   Сохранить документ можно прямо из редактора схемы (`Ctrl+S`). Для рисования
   сервер не нужен. Для запуска стенда подключитесь к встроенному серверу Linux.
2. **Путь пакета** работает и без сервера. Выберите отправителя и получателя
   в общей подсети, затем «Один пакет» или «Запрос и ответ». Кнопка **Шаг**
   перемещает маркер к следующему элементу схемы, **Воспроизвести** проходит
   весь путь. Это модель связи в одном сегменте, а не наблюдение за сетью.
   Для пошагового опыта откройте **Сценарии на схеме** (см. ниже).
   Кнопка **Редактор сценариев** открывает отдельную страницу заданий.
3. Кнопка развёртывания в редакторе передаёт схему с L2 в менеджер ВМ.
   Проверьте длительность и нажмите **Запустить**. По умолчанию стенд работает
   300 секунд после загрузки. Ноль означает короткий прогон без наблюдения.
4. Когда гости готовы, откроется **Схема стенда**. Вкладка **Пакеты L2**
   показывает накопительные значения на интерфейсах ВМ. Приём на стороне
   хоста соответствует передаче гостя. Жёлтая линия отмечает активность
   за интервал. В истории остаются последние 200 изменений счётчиков;
   пропуск или сброс счётчика не считается переданным пакетом.
   **Сохранить JSON** на вкладке счётчиков сохраняет последние значения и до
   200 изменений, включая сбросы (`tap-intervals-v1`). Для сброса `reset=true`,
   оба прироста равны `null`. После пропуска отсчёт начинается заново.
   По суммам TAP нельзя установить адресата или время отдельного пакета.
5. Выберите гостя на схеме и откройте **Консоль** для просмотра экрана
    и последовательного вывода. Во встроенном режиме Linux в верхнем поле
    можно вводить команды. После загрузки нажмите Enter, введите `root`,
    затем пароль `root` (символы пароля не отображаются). Если сеть уже
    работает, а приглашения ещё нет, дождитесь завершения cloud-init.
    **Выключить ВМ** отключает питание выбранного
   гостя без сохранения данных. При включённом откате нужны все гости,
   поэтому эта кнопка недоступна. **Остановить стенд** завершает всё задание
   и освобождает его ресурсы. Закрытие окна схемы только скрывает его.
   После переподключения откройте менеджер ВМ, чтобы увидеть текущее задание.

### Управление стендом со схемы

После подключения откройте схему. Для L0 и L1 кнопка **Запустить стенд**
сохраняет схему на сервере и запускает её. Если исходный YAML не содержит
UUID, редактор добавит их перед запуском. Сохраните проект с этими UUID,
чтобы снова управлять тем же стендом после переподключения.

Для L2 кнопка развёртывания открывает параметры ВМ. Задайте ненулевое
время наблюдения и запустите стенд. Во время наблюдения вернитесь к
схеме. Выберите работающую ВМ, чтобы открыть консоль комплектного сервера
или экран удалённой ВМ. Для отдельного стенда L1 с настроенной службой
SSH кнопка консоли выбирает узел на странице «Консоль». У L0 консоли нет.

Метка «активен» отражает состояние стенда; доступность службы проверяется
сценарием. Изменения схемы не применяются к запущенному экземпляру.
Вернитесь к исходной схеме, чтобы снова увидеть **Остановить стенд**.
Остановка требует подтверждения. Для предыдущих версий сервера используйте
страницу развёртывания.

### Проверка доступа между двумя сегментами L1

Понадобится сервер Linux с поддержкой пространств имён L1, `iproute2`,
`nftables` и `procps`. В режиме «Только L0» опыт недоступен. Используйте
клиент и сервер с поддержкой поля `http_route`. В прежней сборке RC1.9
этого поля нет.

1. Выберите **Файл → Новый проект → Два сегмента L1**. Клиент и сервер
   подключены к разным мостам Linux. У маршрутизатора два интерфейса.
   На сервере настроена служба `web` на порту 8080.
2. Нажмите **Создать сценарий проверки**, выберите службу и сохраните
   проект. На странице «Топологии» откройте схему, разверните её и
   запустите сценарий на странице «Сценарии». Первый шаг проверяет HTTP
   с маршрутизатора. Второй проверяет доступ с клиента. Без маршрута
   ожидается **доступен / недоступен**. После опыта стенд удаляется.
3. Вернитесь на схему. Нажмите **Настроить маршрут HTTP**, выберите
   `l1-1 → l1-2 → l1-3 · web` и снова нажмите **Создать сценарий проверки**.
   Подтвердите замену сценария: теперь ожидается **доступен / доступен**.
   Сохраните проект под другим именем, разверните схему и повторите опыт.
4. Откройте второй проект и повторите развёртывание и запуск. При изменении
   маршрута пересоздайте сценарий: ожидаемый результат записан в нём явно.

Поддерживается один маршрут к одной статической HTTP-службе в схеме из
узлов L1. У клиента и сервера должно быть по одному интерфейсу. Маршруты
`/32` действуют только на этой паре узлов. Фильтр в пространстве имён
маршрутизатора пропускает TCP к выбранному порту и ответный трафик.
Пересылка остальных пакетов запрещена. Маршрут по умолчанию не создаётся.
При удалении нужного интерфейса или службы редактор убирает связанный
маршрут. Отмена действия восстанавливает его.

### Стенд трёх уровней с одной ВМ

Откройте **Топологии → Новая топология → Стенд L0 + L1 + L2**.
На схеме появятся три узла в одном сегменте. На L1 и L2 уже настроены
статические HTTP-службы на порту 8080. Кнопка создаёт редактируемую
схему без запуска процессов. Отменить вставку можно одним нажатием Ctrl+Z.

Для запуска подключите комплектный сервер Linux с KVM. Нажмите кнопку
развёртывания на схеме, проверьте параметры в менеджере ВМ и запустите
стенд. Для короткой проверки укажите время наблюдения 0. Для повторного
запуска с теми же UUID сохраните схему и откройте её снова: каждая
вставка шаблона создаёт новые идентификаторы.

### Статические HTTP-службы на схеме

Выберите узел L1 или L2, внизу нажмите **Службы HTTP → Добавить HTTP**.
Редактор предложит первый свободный порт начиная с 8080. Задайте порт,
нажмите **Сохранить**, затем сохраните схему. Служба привязывается к
первому интерфейсу при следующем развёртывании. Служба возвращает
фиксированный ответ внутри лаборатории. У L0 прикладного сервера нет.

Редактор поддерживает до четырёх служб на узел. Конфликт TCP-портов
блокирует сохранение. Импортированные службы других типов можно просмотреть;
их поддержка зависит от выбранного режима. Все правки в диалоге отменяются
одним действием в редакторе схемы. Сохранение не меняет работающий стенд.

### Наблюдения эхообмена

Откройте **Путь пакета → Наблюдения эхообмена**, выберите два интерфейса
разных узлов и нажмите **Эхообмен L0**. Для выбранной пары создаётся
изолированная модель с пустым кэшем. Классы узлов в редакторе не меняются.
Для общего сегмента эталон содержит широковещательный запрос ARP, ответ ARP,
эхозапрос ICMP и эхоответ. Для разделённых сегментов без маршрута ожидается
пустая трасса. Сверяются порядок, типы и направления кадров.

Чтобы сравнить три уровня по [архиву](evidence/paired-laptop/README.md),
откройте схему `docs/evidence/paired-laptop/l0.yml` в редакторе. На вкладке
наблюдений нажмите **Открыть наблюдения** и выберите
`examples/observations/paired-block-1.json`. Это результаты доставки
`node-000 → node-001` из первого блока `raw.jsonl`. Архив не содержит
времени отдельных ответов, поэтому в таблице стоит прочерк. Время кадров
ниже относится к новому локальному повтору L0. Запуск L1 или L2 не требуется.

Допускается JSON `echo-observations-v1` до 64 КиБ. Должны совпадать имена
узлов, интерфейсы, адреса и сегменты. `observed_at` — микросекунды Unix
или `null`. Время пробы отмечает получение результата. Время кадра отмечает
запись в буфер L0. **Сохранить JSON** сохраняет наблюдения, отличия от
модели и пропуски по уровням. При чтении кадры и сравнение рассчитываются
заново. Пропущенный уровень остаётся неизвестным. Проверка структуры файла
не подтверждает происхождение измерений.

## Сценарии на схеме

Откройте **Топологии → Новая топология → Добавить две связанные ВМ →
Сценарии на схеме**. Запускать сервер или ВМ не нужно. Выберите источник
и щёлкните узел назначения. Если общих сетей несколько, выберите нужную
в поле «Сеть». Переход через маршрутизаторы не моделируется.

| Сценарий | Что происходит на этапе воздействия |
|---|---|
| Отключение узла | Ответ ICMP отсутствует, линия до цели становится пунктирной. |
| Остановка службы HTTP | Узел остаётся доступным, попытка подключения отклоняется. После восстановления снова ожидается HTTP 200. |
| Ограничение скорости | При постоянном потоке 10 Мбит/с модель передаёт от 1 до 9 Мбит/с согласно заданному лимиту. |
| Периодические потери | Первый пакет теряется в начале воздействия, далее каждые 2–10 с. Узел включён. |
| Замедление HTTP | Код 200 сохраняется, время ответа растёт с 10 до выбранных 11–999 мс. |
| Подмена ответа DNS | Для `service.test` вместо `192.0.2.1` показан адрес с последним октетом от 2 до 254. |

Укажите начало и длительность воздействия (от 1 до 30 с). Один шаг — одна
секунда, после воздействия показаны ещё три секунды. Нажмите **Воспроизвести**,
**Пауза** или **Шаг**. Для перехода к конкретному событию выберите строку
таблицы или передвиньте ползунок. Итог под схемой учитывает только просмотренные
секунды. Смена параметров возвращает воспроизведение в начало.

**Сохранить модель в JSON** записывает исходную топологию, параметры и все
рассчитанные события с отметкой `simulated: true`. Маркер показывает направление
обмена. Модель не отправляет пакеты, не проверяет наличие настоящей службы
и не изменяет настройки стенда. Для возврата в редактор нажмите **К схеме**.

Чтобы повторить сохранённый опыт, откройте **Сценарии на схеме → Открыть JSON**.
Можно начать с пустой топологии. Программа проверяет формат `shared-segment-v1`,
параметры, общую сеть узлов и совпадение всех событий с повторным расчётом.
Допускаются файлы UTF-8 до 4 000 000 байт, не более 1024 узлов и 1024 сетей.
Сохранённая схема открывается в проигрывателе с начала, без автозапуска.
**К схеме** возвращает исходный черновик с историей отмены. Если файл
отклонён, предыдущая модель остаётся на текущем шаге с воспроизведением на паузе.

### Разбор инцидентов

Выберите два разных узла в одной сети и нажмите **Разбор инцидентов**.
В списке доступны учебная почта, записи ARP и предложения DHCP. Сравните
поля со справочником и нажмите **Пропустить** или **Подозрительно**.
После пояснения нажмите **Следующая**. Первая оценка фиксируется.
После восьми решений можно менять цену пропуска и сохранить отчёт JSON.
Это отчёт для анализа, открыть его как модель проигрывателя нельзя.
Перед сменой пары или сети сохраните результат: при открытии другого
контекста решения сбрасываются. **Начать заново** очищает текущую выборку.
Для независимой проверки сохранённого файла из окружения Python проекта
выполните `python -m polmon.scenarios.verify_incident report.json`.
Команда выведет пересчитанные итоги либо укажет на ошибку.
[Методика и контрольные значения](diploma/incident-review.md).

## Мои ВМ: постоянные машины

1. Запустите встроенный сервер Linux. В менеджере ВМ откройте **Мои ВМ →
   Создать ВМ**. Например, создайте `alpha` и `bravo`. Каждая получает свой
   UUID, MAC, адрес IPv4 и записываемый диск поверх проверенного образа Alpine.
   Ёмкость диска задаётся при создании. В **Параметрах** выключенной машины
   можно изменить память и бюджет ЦП от 250 до 4000 миллиядер с шагом 250.
   По умолчанию выбрано 1000 (одно ядро). При 250 гость видит один процессор,
   но весь процесс QEMU получает до четверти времени ядра; загрузка может
   занять больше времени. При 1250 гость видит два процессора с общим лимитом
   1,25 ядра. Для дробных значений нужны `systemd-run --user` и контроллер
   `cpu` в cgroup v2. Если квота не подтверждена, запуск прерывается.
   Целые значения задают число виртуальных процессоров без отдельной квоты.
2. Выберите строку и нажмите **Запустить**. Повторите для второй машины.
   Консоль каждой машины открывается в отдельном окне. Чтобы открыть её снова,
   дважды щёлкните работающую ВМ или нажмите **Консоль**. `Ctrl+Shift+C`
   копирует выделенный текст, `Ctrl+Shift+V` вставляет одну строку без
   выполнения, `Ctrl+C` прерывает команду.
   Вход `root` / `root` предназначен для локальной консоли. Вход по SSH
   с паролем выключен. Для проверки выполните `ping -c 3 192.168.239.12`
   на первой машине, подставив адрес второй из таблицы.
3. По умолчанию у машин есть только общий изолированный сегмент `192.168.239.0/24`.
   TX считает принятые от гостя кадры, RX — поставленные в очередь для гостя.
   Счётчики начинаются с нуля при каждом запуске. Это не подтверждение
   получения кадра приложением. Временные топологии экспериментов используют
   отдельные диски и сеть. Перед опытом остановите постоянные ВМ.
4. Закрытие окна библиотеки оставляет машины работающими без таймера.
   Для штатного выключения выполните `poweroff` в госте. Кнопки выключения
   и перезапуска, отключение сервера и выход из программы снимают питание:
   незаписанные данные могут потеряться. Диски и настройки хранятся в
   `$XDG_STATE_HOME/polmon/linux-lab/var/vm/library` (по умолчанию в
   `~/.local/state`). **Удалить ВМ** после подтверждения удаляет и её диск.

### Утилиты Alpine Tools

В Linux-сборке с Alpine Tools новые ВМ библиотеки и временные гости топологии
получают инструменты до первого запуска. Для их использования NAT не нужен.
Для проверки в консоли выполните `ip -br address`, `ss -s`, `tree --version`.
В образ также входят `tc`, `tracepath`, `dig`, `host`, `curl`, `wget`, `ethtool`,
`iperf3`, Bash, `nano`, `less`, `jq`, `htop`, `procps-ng`, `coreutils`,
`findutils`, `file`, `unzip` и `tar`. Сетевые службы дополнительно не включаются.

Диски ранее созданных машин остаются на своей основе. Не удаляйте старый
файл основы из каталога библиотеки. Воспроизведение архивного опыта требует
совпадения SHA-256 исходного диска; для нового образа создайте новый опыт.

### Установка дополнительных пакетов в «Моих ВМ»

Включите **Доступ в интернет через NAT** при создании машины или в **Параметрах**
выключенной ВМ. Запустите её и введите в консоли, например:

```sh
apk add --no-cache figlet
figlet POLMON
```

Для этой ВМ QEMU добавляет адаптер `eth1` с DHCP в `10.180.128.0/17`.
Шлюз — `10.180.128.2`, DNS — `10.180.128.3`. NAT каждой ВМ работает отдельно,
без проброса портов. Это исходящий сетевой доступ через хост, не ограниченный
репозиториями Alpine. Для обмена между машинами используйте адреса `eth0`;
счётчики в таблице относятся к этой лабораторной сети.

Выполните `poweroff`, снимите флажок и запустите машину снова: второй адаптер
исчезнет, установленные пакеты останутся на диске. У временных ВМ в редакторе
топологий и у экспериментальных заданий такой настройки нет.

## Connect

Choose a connection type in the header (Ctrl+Return), or use the dashboard:

- **Bundled Linux** is the Linux default. **Start server** launches the packaged server
  and connects over loopback. The Linux package includes L0, L1, the VM runtime and Alpine.
  Check host readiness on the dashboard. Use **L2 virtual machines** for VM and mixed
  topologies. QEMU/KVM and namespace permissions are host prerequisites. The server stops
  on disconnect or exit and keeps data under `$XDG_STATE_HOME/polmon/linux-lab`.
- **L0 only** is the Windows default and remains selectable on Linux. The client starts its embedded backend on a free
  `127.0.0.1` port with an ephemeral token, waits for health without blocking the window, and
  stops/reaps it on disconnect or exit. The status bar keeps the fidelity label visible. *Backend
  log* opens the captured stdout/stderr. On Windows a kill-on-close Job Object also reaps the
  child if the client crashes. The local backend keeps its data — experiment history, reports and
  captures — in one persistent directory, so the Reports page still lists earlier local runs after
  a reconnect or restart: `%LOCALAPPDATA%\polmon\data` on Windows,
  `$XDG_STATE_HOME/polmon/data` (default `~/.local/state/polmon/data`) on Linux. It is bounded by
  the backend's data-directory limit (1024 MiB by default; new experiments are refused beyond
  it). Each start writes its log to a new `sessions/<time>-<pid>-<id>/` directory beside it;
  the newest 20 are kept.
- **Remote Linux backend** enables the URL/token fields. The URL drop-down remembers eight
  backends. This connects to a separately managed server. Remote backends are best
  reached through an SSH tunnel (`ssh -N -L 8080:127.0.0.1:8080 operator@lab-host`, then
  `http://127.0.0.1:8080`); on the same Linux host, start its packaged `polmon-backend` and use
  `http://127.0.0.1:8080` directly. See [OPERATIONS.md](OPERATIONS.md). The token is held in memory only.

In **L0 only**, deploying a topology containing L1 or L2 shows
the same actionable refusal in the UI and API: “Local backend supports L0 synthetic nodes only;
L1/L2 requires a polmon backend on a Linux host with network namespace privileges.”

![The packaged Windows client refusing an L1 topology on its local backend](ui/local-backend-refusal-windows.png)

*Rendered by the packaged `polmon-<version>-windows-x64.exe --local-backend-gui-probe` on a hosted
Windows runner (Build Windows run 36278743140); the probe also records the backend's HTTP 422
answer and that no `polmon-backend.exe` remains after disconnect, backend death or window close.*

The LED and the status bar show the connection: *connected*, *unauthorized* (token missing or
wrong — the token field stays editable), or *lost* (the backend stopped answering; the client
retries every 5 s and disables actions until it is back). An older backend connects with an
"Older backend" warning naming the features it lacks.

## Pages

| Page | What you do there |
|---|---|
| Dashboard (Ctrl+1) | Backend identity and round-trip time; live counters (endpoints, namespaces, deployments/experiments, backend RSS, current CPU, memory headroom above the reserve, swap, data directory) with sparklines; the backend's admission limits. |
| Topologies (Ctrl+2) | Open YAML from the library folder or a file (Ctrl+O), edit with highlighting, validate on the backend (automatic while typing, or Ctrl+Shift+V). Errors list the field, message and line — double-click jumps to it. Inspect nodes, interfaces, MAC and IPv4 addresses, networks, and whether the topology fits the admission limits. *Load to backend*, *Deploy…*, save (Ctrl+S). |
| Deployment (Ctrl+3) | Deploy (Ctrl+D), destroy (Ctrl+Shift+D), reset everything (Ctrl+Shift+R). A refused deployment names each violated limit. Owned resources and backend details of the selected deployment, and the live counters. Cancelling a deployment rolls it back when the backend call returns. |
| Scenarios (Ctrl+4) | Open and validate a scenario against its topology (loaded, deployed, compatible). *Deploy required topology* when needed, then *Run experiment* (Ctrl+R): per-action status, progress with percent, step, elapsed time and ETA. *Cancel* (Esc) asks the backend to stop after the current action; a second Esc abandons waiting. |
| Console (Ctrl+5) | Open one real SSH tab per L1 machine through the authenticated backend relay. The tab shows the normal name, ID and UUID; use command history, the basic-command palette, custom commands and Ctrl+C. Windows local mode refuses this honestly; connect to a remote Linux backend. |
| Packets (Ctrl+9) | Select a deployed, isolated two-node L1 pair, a node and its lab interface; enter a complete Ethernet frame as hex and send it once without a scenario. The result shows the operation ID, interface and byte count or a refusal code. |
| Telemetry (Ctrl+6) | The experiment's event stream, live while it runs; filter by category and text; payload of the selected event; capture summary (frames, bytes, dropped, truncated). *Export CSV…* saves the rows shown; *Save capture…* downloads the PCAP. |
| Logs (Ctrl+7) | Detailed structured backend records separate from telemetry. Filter by minimum level, source, deployment, node id/name/UUID and text; follow new records; inspect full JSON, copy a row, inspect on-disk file paths/sizes, and export the bounded selection. |
| Reports (Ctrl+8) | Experiments on the backend (including those of earlier backend runs). Overall status, expected versus actual conditions, observations, errors and resource statistics. Export JSON, Markdown, CSV or printable HTML. |
| Benchmarks | Run a bounded benchmark job on the backend host with explicit limits (checked against the backend's own limits; one job at a time, never during an experiment), follow its progress, cancel it, and inspect retained results. |
| Virtual machines | Plan a saved or proposed L2 topology, configure per-guest resources, start and cancel jobs on a ready Linux KVM host. Inspect probes, CPU time, memory, disk and traffic. Set a nonzero view time for read-only screen and serial snapshots. Select a finished job to export JSON or load its inputs. See [experimental limits](../addons/l1-vm/README.md). |
| Resources | Select a node and chart RSS, CPU, cumulative received or transmitted data, or guest overlay allocation. Export history as JSON or the selected chart as SVG. From Virtual machines, select a completed job and choose Resources to review archived samples. Gaps and guest restoration interrupt the line. Choose Resume live data to leave the archive. |
| Fidelity optimizer | Load a topology, specify capabilities and budgets, choose heuristic, exact or manual placement. Save the proposed YAML or select **Review deployment**. This passes a draft without starting it. For mixed L2 on a capable remote Linux backend, select **Review in VM manager**, then **Plan**. |
| Experiment comparison | Select reference and candidate runs. Review per-action paths, elapsed-time differences, and comparable frame counts. Export the result as JSON or the protocol chart as SVG. Recover validated YAML for the reference run. |
| Traffic inspector | Filter a completed capture by endpoint, protocol and elapsed microseconds. Inspect packet metadata and directional flow totals, check truncation and export the chart as SVG. |

[Bilingual screenshots and steps](evidence/desktop-research/README.md) show the
comparison, traffic inspection and mixed-plan workflow. The VM planner uses the
selected draft even if a different topology with the same ID exists in the library.

Long operations run in the background: the status bar shows what is running with percent, step,
elapsed time, ETA and a Cancel button, and the window stays responsive. When an experiment or a
benchmark finishes while you are on another page (or in another window) the status bar says so
and the task bar flashes. The *Activity* dock (Ctrl+Shift+L) logs every operation and its result.

## Редактор топологии

В разделе **Топологии** откройте YAML или начните с пустого черновика. Нажмите
**Открыть схему**: редактор откроется поверх главного окна и впишет устройства в холст.

1. В меню **Добавить устройство** выберите узел L0/L1 или **Концентратор Ethernet**.
   Концентратор — видимый на схеме общий Ethernet-сегмент, а не отдельный узел лаборатории.
2. Нажмите **Добавить связь**. Щёлкните по первому устройству и выберите свободный
   порт, затем сделайте то же на втором устройстве. `Esc` выключает режим соединения.
   У синтетического узла L0 один порт; для соединения нескольких узлов используйте концентратор.
3. Выделите устройство или линию и нажмите **Удалить**. Удаление концентратора убирает его
   сегмент и связанные порты. **Очистить схему** удаляет все устройства, связи и сети из
   черновика. Обе операции можно отменить; они не останавливают запущенную лабораторию.

Изменения схемы обновляют YAML. Закройте окно редактора и сохраните черновик через `Ctrl+S`.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| Ctrl+Return | Connect / disconnect |
| Ctrl+L | Focus the backend URL |
| F5 | Refresh backend state now |
| Ctrl+O / Ctrl+Shift+O | Open topology / scenario |
| Ctrl+Alt+O / Ctrl+Shift+S | Open / save a project |
| Ctrl+S | Save the topology or scenario being edited |
| Ctrl+Shift+V | Validate the topology in the editor |
| Ctrl+D / Ctrl+Shift+D | Deploy / destroy the selected topology |
| Ctrl+Shift+R | Reset the environment |
| Ctrl+R | Run the experiment |
| Esc | Cancel the running operation (twice: abandon) |
| Ctrl+1 … Ctrl+9 | Switch page |
| Ctrl+Shift+T | Toggle light/dark theme |
| Ctrl+Shift+L | Show or hide the activity log |
| Ctrl+Shift+U | Switch between Russian and English |
| F1 | Show this list |
| Shift+F1 | Show help for the current page |
| Ctrl+Q | Quit |

F1 shows the same list in the client (in the UI language). The theme follows the operating
system unless chosen in *View → Theme*; the language is Russian unless chosen in
*View → Language* (or started with `--language en`).

## Troubleshooting

| Message | Meaning and action |
|---|---|
| Backend unreachable — connection refused | Nothing listens at that URL: start `polmon-backend`, check host, port and tunnel. |
| Backend did not respond | The request exceeded the timeout in the connection bar; the backend is busy or the network is slow. |
| API token required | The backend has a token: enter it (from `POLMON_API_TOKEN` or its token file). |
| Refused by admission control | The listed limits would be exceeded: destroy other deployments, shrink the workload, or raise the backend limits. |
| Rejected / Problems tab | The document is invalid: each problem names the field and line. |
| Unexpected response | The URL does not point at a polmon backend (for example a web server or proxy). |
| Backend lost (during an experiment) | The backend stopped answering mid-run; the outcome is unknown until it is reachable — check the Reports page afterwards. |
| Local backend — L0 only | Select Bundled Linux or connect to a remote Linux server for L1/hybrid work. |
| Local backend stopped | The child exited unexpectedly; open *Backend log*, run its `--self-test`, then reconnect. |
| Not supported by this backend / Older backend | The backend is older than the client; upgrade it to the same version. |

`polmon-client --self-test` diagnoses the installation itself; a missing Qt platform plugin is
reported with the directory that was searched. Settings (URL history, timeout, theme, window
layout, last folders — never the token) are stored with `QSettings` under `polmon/polmon-client`.

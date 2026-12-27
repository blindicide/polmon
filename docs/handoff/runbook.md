# Получение, запуск и проверка POLMON

Снимок на 27.12.2026. Команды для Linux выполняются из корня проекта обычным
пользователем. На исходном компьютере это `/home/op/Documents/projects/polmon-v1-remote`.
Общие правила и карта модулей — в [HANDOFF.md](../../HANDOFF.md).

## На другом компьютере

Для новой копии RC1.9:

```bash
git clone -b feat/polmon-v1 https://github.com/blindicide/polmon.git polmon-dev
cd polmon-dev
git merge-base --is-ancestor 7a19585 HEAD
```

Альтернативный пример ниже восстанавливает только RC1.7.
Если передан архив `polmon-handoff-rc1.7.zip`, распакуйте его и перейдите
в каталог, где лежат `SHA256SUMS` и `polmon.bundle`. Сначала сверьте
полученную от владельца контрольную сумму ZIP. Затем:

```bash
sha256sum -c SHA256SUMS
git clone -b feat/polmon-v1 ./polmon.bundle polmon-dev
cd polmon-dev
git merge-base --is-ancestor ba5ecdd HEAD
git status -sb
git remote -v
```

Это самостоятельная история ветки, включая локальные изменения RC1.6 и RC1.7.
После такого клонирования `origin` указывает на файл. Для чтения GitHub
можно добавить отдельный адрес `git remote add github https://github.com/blindicide/polmon.git`
и выполнить `git fetch github`. Перед публикацией сверьте расхождения и разрешения.
В архиве нет окружения Python, установщиков, гостевых дисков, журналов пользователя
или локальных настроек. Ссылки из Markdown открывайте в клонированном дереве.

## Быстрая проверка

При наличии рабочего `.venv` пропустите создание окружения. Для новой копии
потребуются `uv`, системный Python 3.12 и доступ к зависимостям:

```bash
uv venv --python /usr/bin/python3.12
uv pip install -e '.[dev,gui,build]'
```

```bash
.venv/bin/python -V
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/gui/test_scenario_player.py tests/unit/test_foundation.py --tb=short
POLMON_BACKEND_EXECUTABLE="$PWD/.venv/bin/polmon-backend" .venv/bin/polmon-client
```

На RC1.9 ожидается 17 тестов быстрой проверки.
Явный путь исключает случайный запуск `/usr/bin/polmon-backend` от старого DEB.
Для автоматических проверок без экрана последнюю команду пропустите.

## Проверки по типу изменения

Для RC1.9 прошли 89 тестов первой команды и 12 второй. Выборки пересекаются.

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/gui/test_incident_review.py tests/gui/test_scenario_player.py \
  tests/unit/test_incident_study.py tests/unit/test_scenario_replay.py \
  tests/unit/test_i18n_gates.py tests/unit/test_foundation.py --tb=short
QT_QPA_PLATFORM=xcb xvfb-run -a .venv/bin/python -m pytest -q \
  tests/gui/test_incident_review.py tests/gui/test_scenario_player.py --tb=short
```

Дополнительные проверки:

```bash
git diff --check
.venv/bin/ruff check src addons/l1-vm/src tests/gui
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/gui/test_scenario_player.py tests/gui/test_topology_studio.py \
  tests/gui/test_vm_page.py tests/gui/test_language.py tests/gui/test_vm_console.py \
  tests/unit/test_i18n_gates.py tests/unit/test_foundation.py \
  tests/unit/test_scenario_replay.py --tb=short
QT_QPA_PLATFORM=xcb xvfb-run -a .venv/bin/python -m pytest -q tests/gui/test_scenario_player.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -m 'not privileged and not performance' -q -ra --tb=short
.venv/bin/python scripts/check-research.py
```

Первые две выборки Qt на RC1.8: 100 и 6 успешных тестов соответственно.
Вторая выборка пересекается с первой. Полную регрессию и пересчёт исследований
на новой машине фиксируйте отдельно. Пересчёт архивов не создаёт новые замеры.

## Образы и Linux-пакет

Файлы на исходной машине в `~/Downloads/`:

| Файл | SHA-256 |
|---|---|
| `polmon-client_1.0.0-rc1.9_amd64.deb` | `2786df8f76bac206061ab5f800c7abcc159296c88ddea84bf4cf9ca9feba7cd1` |
| `polmon-client_1.0.0-rc1.8_amd64.deb` | `4eb2540ab3a05594f887bd9d7e33c13ed7cd3bd1f3a5f9e565d4f841b3ddcf5d` |
| `polmon-client_1.0.0-rc1.7_amd64.deb` | `c2f813089429d467eacf0f9f24aaab102dbc50d24b8710e4aebf0e454b969c8c` |
| `polmon-alpine-tools/alpine-tools.qcow2` | `e78fbd23f9036483b8cd7b08a90e646f3ec02701e8c619d506bf9f5c39456cad` |

Рядом с диском лежат `tools.json`, `packages.json` (252 записи) и `build.log`.
Исходная Alpine (200 пакетов) хранится вне Git в `packaging/vm-image/`.
Для её получения и проверки: `.venv/bin/python scripts/fetch-vm-image.py`.
SHA-256: `6e2e6fe0572b6632527f268d3659e8fccebda4e1ee470fafe2c4d7b85b6a4df6`.
Исходный клиент использует базовую Alpine. Для расширенной сборки нужны
**обе** переменные `POLMON_ALPINE_TOOLS` и `POLMON_ALPINE_SHA256`.
Если прежний образ недоступен, следуйте [инструкции сборщика](../diploma/alpine-tools.md).
Новый диск проверяйте отдельно: версии APK и сумма могут измениться.

```bash
export POLMON_ALPINE_TOOLS="$HOME/Downloads/polmon-alpine-tools"
export POLMON_ALPINE_SHA256=e78fbd23f9036483b8cd7b08a90e646f3ec02701e8c619d506bf9f5c39456cad
.venv/bin/pyinstaller --noconfirm --clean --log-level WARN packaging/linux/polmon-client.spec
```

Для других пакетов см. [сборку Linux](../../BUILD-LINUX.md) и
`scripts/build-linux-packages.py`. Локальный DEB требует glibc 2.38.
Проверка имеющегося пакета без установки:

```bash
(cd "$HOME/Downloads" && sha256sum -c polmon-client_1.0.0-rc1.9_amd64.deb.sha256)
work=$(mktemp -d)
dpkg-deb -x "$HOME/Downloads/polmon-client_1.0.0-rc1.9_amd64.deb" "$work"
client="$work/opt/polmon/polmon-client"
QT_QPA_PLATFORM=offscreen "$client" --self-test
QT_QPA_PLATFORM=offscreen "$client" --local-backend-self-test
"$client" --run-vm bundle-check
```

В RC1.9 прошли самопроверки Qt и локального сервера. `bundle-check` сверяет образ;
`integration_verified: false` означает, что загрузка гостя этим вызовом не проверялась.
Обновление на исходном компьютере проверяли через симуляцию APT.

## Аппаратная проверка

Только на разрешённом Linux-стенде с доступом к KVM, QEMU, `genisoimage`
и необходимым окружением. Из той же оболочки после распаковки:

```bash
QT_QPA_PLATFORM=offscreen POLMON_GUI_KVM=1 POLMON_GUI_TOOLS=1 \
  POLMON_LIBRARY_CLIENT="$client" .venv/bin/python -m pytest -q \
  tests/gui/test_vm_library_hardware.py::test_independent_guests --tb=short
QT_QPA_PLATFORM=offscreen POLMON_GUI_KVM=1 POLMON_GUI_OWNED_LAB=1 \
  POLMON_GUI_PACKAGED_BACKEND="$work/opt/polmon/polmon-backend" \
  .venv/bin/python -m pytest -q tests/gui/test_vm_hardware.py::test_live_guest_power_and_stop --tb=short
```

Это тесты из исходников с выбранными компонентами пакета. Первый включает
проверку переключения NAT. Не задавайте `POLMON_GUI_APK=1` без разрешения
на скачивание пакета. Запускайте аппаратные серии последовательно.
Хранилище владельца по умолчанию — `~/.local/state/polmon/linux-lab/var/vm/`.
Не используйте его для испытаний с отключением питания, не удаляйте старые
QCOW2-основы, не меняйте `machine.json` вручную.

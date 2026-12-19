# Проверка единой ревизии 427a724

Ревизия `427a724f841f06c52ccefc966fe91842ae73a3b7`, версия `1.0.0rc1`.
Задания от 18.12.2026, архивы сверены 20.12.2026.

| Задание | Что проверено |
|---|---|
| [CI](https://github.com/blindicide/polmon/actions/runs/50379885497) | [Ubuntu](ci/ubuntu-results-unit.xml) 613 прошли, 15 пропущены; [Windows](ci/windows-results-unit.xml) 591 и 37. В каждой из двух локалей GUI соответственно 83 и 1, 81 и 3. [Производительность](ci/ubuntu-results-perf.xml) 1/1, [L1](ci/l1.xml) 6/6 |
| [KVM](https://github.com/blindicide/polmon/actions/runs/50379885022) | [Именованные проверки](kvm/summary.json), [userns](kvm/junit-userns.xml) и [netns](kvm/junit-netns.xml) по 12 из 12 без пропусков |
| [Linux](https://github.com/blindicide/polmon/actions/runs/50379886246) | [Архив](linux/linux-local-backend.txt), обновление с 0.7.2 и локальная проверка [DEB](linux/deb-upgrade.txt) и [RPM](linux/rpm-upgrade.txt) |
| [Windows](https://github.com/blindicide/polmon/actions/runs/50379886141) | [EXE](windows/windows-onefile-local-backend.txt), [ZIP](windows/windows-portable-local-backend.txt), [замена версий](windows/upgrade.txt) и [шаг удаления](windows/run.json) |

В каждой из пяти поставок сверены 12 результатов с [эталонами](../reference-suite/README.md):
пять запусков модели L0 и семь расчётов по готовым трассам. Проверены входы,
источники, ожидаемые и фактические наблюдения, отсутствие ошибок и очистка.
Пересчёт `scripts/check-research.py` прошёл также в распакованном `git archive`
ревизии `2edb271` с добавлением этого архива свидетельств и новой редакции
скрипта. Окружение Python 3.12 создано заново через `uv sync --offline --frozen
--extra dev --extra gui` с локальным кэшем. Это проверка воспроизводимости
расчётов, не независимый повтор измерений оператором.

В [смешанном опыте](kvm/endurance.json) от первого отсчёта до последнего
перед восстановлением прошло 600,005 с. Записаны начальный, 12 промежуточных
и один заключительный отсчёт. Наибольший наблюдавшийся RSS QEMU —
262 488 064 байта. Идентификаторы узлов и PID гостя и процесса пространства
имён сохранились. Счётчик после сохранения и после восстановления вновь
вернул единицу в том же экземпляре ВМ. Область отката — только L2.
[Очистка](kvm/endurance-cleanup.txt) подтверждена. Сходный отдельный
[опыт на 81350f1](../endurance-50375647791/endurance.json) не объединялся с этим.

После принудительного завершения локального сервера в [Linux](linux/linux-restart.json)
и [Windows ZIP](windows/windows-portable-restart.json) незавершённый опыт
получил статус `interrupted`. После повторного запуска устаревшего развёртывания
не осталось. Это перезапуск процесса, а не перезагрузка хоста.

На Windows за три запуска медианы времени холодного старта и RSS составили
3,065 с и 136,1 МиБ для [EXE](windows/windows-client-measurements.json),
1,846 с и 135,8 МиБ для [ZIP](windows/windows-portable-measurements.json).
В пяти отчётах Windows `windows-*.json` окончания строк приведены к LF;
[исходные суммы](windows/original-crlf.json) проверяются после восстановления CRLF.
В двух текстовых отчётах `windows-*-local-backend.txt` удалена пустая строка
после итоговой отметки `PASS`.
В [Linux](linux/linux-smoke.txt) измерено время **внутри** процесса.
Его нельзя напрямую сравнивать с холодным стартом Windows.

## Повторная проверка поставок

На ноутбуке проверены суммы [DEB и RPM](linux/package-manifest.json),
114 записей ZIP, включая CRC, и SHA-256 образа Alpine в tar.gz. Клиент
из распакованного tar.gz прошёл `--self-test` (16 страниц, 1415 ключей
в каждой локали) и [локальную проверку](linux/local-backend-self-test.txt).
При `--run-vm readiness` доступны оба режима, `integration_verified=false`:
сама диагностика не загружает гостя. [Проверка из исходников](linux/source-gui.xml)
на рабочей копии поверх `2edb271` выполнялась отдельно от сборки кандидата.

В [повторном тесте](linux/packaged-gui.xml) сервер запущен через `polmon-backend`
из tar.gz, а виджеты Qt — из той же рабочей копии в режиме `offscreen`.
За 145,46 с выполнены [два задания](linux/packaged-jobs.json) `595ed893f75d`
и `fb1fc735c42c`. У них совпадают хеши конфигураций и UUID узлов. При повторном
развёртывании изменились PID гостя и пространства имён. Внутри каждого
запуска PID сохранились при восстановлении гостя. После обоих запусков
активного задания нет, сервер завершился с кодом 0. [Команда повтора](../../diploma/acceptance.md#условия-проверки-смешанного-стенда).

Для этих заданий [профиль памяти](../mixed-memory-repeat/analysis/profile.json)
возвращает `unsupported`: включено наблюдение и определены две службы вместо
одной. Это проверка области применения. Точность под нагрузкой по этим заданиям
не оценивалась: RSS гостя нельзя сопоставлять с приростом суммы RSS дерева.

Из корня проекта с установленным GitHub CLI, пока артефакты доступны:

```bash
gh run download 50379886246 -n polmon-linux-x64 -D packages/linux
gh run download 50379886141 -n polmon-windows-x64 -D packages/windows
.venv/bin/python scripts/verify-candidate-files.py packages docs/evidence/qualification-427a724
```

[Контрольные суммы](package-sha256.txt) относятся к файлам внутри артефактов,
а не к внешней упаковке GitHub. Не смешивайте их с файлами одноимённой
версии из другой ревизии. Для очной проверки используйте
[бланк оператора](../../diploma/operator-check.md).

## Лимит клиента

На ноутбуке с Linux и systemd каждый запуск получал отдельный временный
домашний каталог и cgroup v2. Внутри группы перед запуском читались
`memory.max` и `memory.swap.max`. В [плане](client-limit/manifest.json)
зафиксирован SHA-256 того же файла `polmon-client`, который запускал сервер
в тесте Qt/KVM. Предварительной очистки файлового кэша хоста не было.

[Исходные коды завершения](client-limit/raw.jsonl): 15 успешных циклов
на пяти уровнях от 512 до 160 МиБ. [Пример](client-limit/160-2.json):
подключение, отказ L1 с HTTP 422, отключение, обнаружение аварии сервера,
повторное подключение и закрытие окна. При 128 МиБ systemd зарегистрировал
`oom-kill` во всех трёх случаях: [1](client-limit/128-0.txt),
[2](client-limit/128-1.txt), [3](client-limit/128-2.txt). По правилу остановки
группы 96 и 64 МиБ не запускались. В успешных запусках `Memory peak`
в сводках systemd составил лишь 256–512 КиБ. Происхождение расхождения
с RSS сервера не установлено. Эти значения не использованы для оценки
потребления памяти.

Первая команда проверяет архив, вторая создаёт новую серию на Linux
с пользовательским systemd и доступным контроллером памяти:

```bash
.venv/bin/python scripts/measure-client-limit.py docs/evidence/qualification-427a724/client-limit
.venv/bin/python scripts/measure-client-limit.py new-client-limit --client /путь/к/polmon-client
```

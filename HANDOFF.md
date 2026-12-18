# POLMON — передача работы, 18.12.2026

Работа приостановлена по просьбе пользователя. Ветка `feat/polmon-v1`,
рабочая копия `/home/op/Documents/projects/polmon-v1-remote`. Последняя
ревизия кода для проверки: `427a724f841f06c52ccefc966fe91842ae73a3b7`.
Версия `1.0.0rc1`. Итоговая приёмка не подписана, выпуск 1.0.0 не создан.
Начать с [§19 спецификации](docs/SPECIFICATION.md#19-final-acceptance-criteria),
[матрицы приёмки](docs/diploma/acceptance.md) и [результатов](docs/diploma/results.md).
Соблюдать `AGENTS.md` для коммитов и изменений версий.

## С чего продолжить

1. Проверить `git status -sb`. Локальная серия `docs/evidence/mixed-variable-ram/`
   запущена, на момент передачи не завершена и не включена в коммит.
   Не перезаписывать каталог. План: 25 L0, один L1, одна или две ВМ,
   256/288/320 МиБ на гостя, три повтора, всего 18. Запущенная команда
   после измерений сама формирует `study.json`, `analysis/` и проверяет архив.
   При прерывании сохранить частичные данные отдельно и повторить в новом каталоге.
   Не объединять серии. После завершения выполнить команды ниже. Новый скрипт
   сравнения ещё не проверен на полной серии. Для старого профиля 256 МиБ
   проверить шесть новых запусков и отказ прогноза при 288 и 320 МиБ.
   Для новой модели отложены шесть запусков при 288 МиБ.
2. Собрать результаты **одной ревизии `427a724`**:
   [CI](https://github.com/blindicide/polmon/actions/runs/50379885497),
   [KVM](https://github.com/blindicide/polmon/actions/runs/50379885022),
   [Linux](https://github.com/blindicide/polmon/actions/runs/50379886246),
   [Windows](https://github.com/blindicide/polmon/actions/runs/50379886141).
   Запущен сбор в `/tmp/opencode/candidate-427a724/`; если каталог неполон,
   скачать недостающее через `gh run download`. Проверить JUnit, пропуски,
   именованные случаи KVM, длительное наблюдение, контрольные суммы, обновление,
   удаление и все 12 эталонов в каждой поставке. Запуски 50377692910,
   50377693268 и 50377693111 относятся к более ранней `a6e59fb`.
3. Добавить проверки новых архивов в `scripts/check-research.py`, обновить
   `docs/diploma/{acceptance,qualification,results}.md`. Повторить полный
   пересчёт, Ruff и проверку из чистой копии. Проверить покрытие всех 19
   разделов. Для физического экрана Windows/Linux и независимого повтора
   нужен заполненный [протокол оператора](docs/diploma/operator-check.md).
   Отдельно проверить восстановление после перезагрузки хоста. Откат ВМ
   и пересоздание смешанного стенда не доказывают совместный откат памяти
   L0/L1/L2. Не объявлять минимальный объём ОЗУ по одному испытанному хосту.

```bash
.venv/bin/python scripts/verify-mixed-memory.py docs/evidence/mixed-variable-ram
.venv/bin/python scripts/compare-guest-ram.py docs/evidence/mixed-memory-repeat docs/evidence/mixed-variable-ram
.venv/bin/python scripts/verify-endurance.py docs/evidence/endurance-50375647791/endurance.json
.venv/bin/python scripts/check-research.py
.venv/bin/ruff check .
```

## Подтверждённые результаты

- [Длительное наблюдение на 81350f1](docs/evidence/endurance-50375647791/):
  проверены оба JUnit, по 12 из 12 без пропусков. За 600,005 с до отката
  приняты начальный и 12 дополнительных отсчётов, после отката ещё один.
  PID и UUID стабильны, счётчик восстановлен в том же экземпляре ВМ.
  [Журнал очистки](docs/evidence/endurance-50375647791/endurance-cleanup.txt)
  подтверждает отсутствие оставшихся ресурсов и изменений сети хоста.
- [Масштабирование](docs/evidence/guest-scaling-repeat/README.md): 40 запусков,
  150 гостей, до 8 одновременно; 12 отклонены по ЦП. Локально 699 тестов
  прошли, 13 пропущены, 36 исключены. После уточнения описания метрик прошли
  28 тестов бенчмарков.
- [50 L0 и два L1](docs/evidence/target-laptop/README.md): максимум учтённого
  прироста RSS 41,25 МиБ, без памяти ядра. [Два сегмента](docs/evidence/placement-laptop/README.md):
  средняя парная экономия с учётом поиска 34,69%. [RTT](docs/evidence/native-50374758773/README.md)
  вышел за допуск 0,1 мс во всех десяти парах.
- [Пять поставок 0d94257](docs/evidence/qualification-0d94257/README.md):
  проверены SHA-256 и 12 эталонов в каждой, включая семь расчётов по трассам.
  Это предыдущая ревизия. В `9950385` изменён начальный размер диска GUI
  на 1536 МиБ и сохранён [состав Alpine](docs/diploma/appliance.md).

---

# Current state and PR #4 release preparation (архив)

Last checked: 2026-11-07. This is a status snapshot, not a merge waiver or a
complete VM functional/security acceptance report.

## PR #4

[PR #4](https://github.com/blindicide/polmon/pull/4), `dev/no-kvm-hardening`, was
merged to `main` on 2026-11-07 as `fd40fe265447a71742b303687a86bc24141193b4`.
The previous failing head was `1a99d08`:
[CI](https://github.com/blindicide/polmon/actions/runs/40130947922),
[VM gate](https://github.com/blindicide/polmon/actions/runs/40130948058).
Those failures were diagnosed and fixed, not waived:

- Windows log-streaming test raced asynchronous log-file creation.
- Userns HTTP probes appended an extra newline, rejecting valid guest identities.
- Netns source probes could not import the addon after sudo removed `PYTHONPATH`.
- Gate summaries lost measurements when pytest prefixed evidence with progress text.

The real-KVM lifecycle gate passed locally in **both userns and netns**, with two
guests per mode and no skips; see [the retained evidence](docs/evidence/vm-gate-20261107-pr4/).
All six GitHub checks at implementation head `baae249` passed: Linux, Windows, both
screenshot jobs, dependency audit and expanded two-mode KVM gate. These changes add
real fault/recovery and mixed-topology coverage and fix the pre-existing local dashboard
layout failure. [Hosted evidence](docs/evidence/vm-gate-20261107-pr4-expanded/) retains
the clean checkout's logs, JUnit, measurements and synthetic-merge provenance.

- Seven real-KVM fault cases passed in **each** of userns and netns: guest crash,
  readiness timeout, partial startup, API cancel/timeout, command SIGKILL, and backend
  death with successor recovery. Every case checked deterministic cleanup.
- Dashboard `test_language.py`: **5 passed** with unchanged 1440×900 assertions.
  Padding was reduced, not font size or visible content.
- Full GUI suites: **67 passed in Russian, 67 passed in English**.
- Rootless unit/integration: **546 passed, 11 skipped** (unconfigured real-VM tests).
  A separate temporary root avoids global socket-directory snapshots racing concurrent
  KVM tests; no assertion was weakened. Ruff, translation gates and client self-test passed.
- Mixed communication and rollback initially passed in both modes (**4 tests**); an outer
  process guard flagged unrelated Firefox sandbox processes. The expanded rerun passed
  rollback and pre-VM-start owner recovery in both modes (**4 passed**) but failed both
  communication tests during BIOS boot with KVM entry errors while VirtualBox was active.
  Its cleanup/host-network guard passed. This rerun is **not** passing guest acceptance.
- The hosted expanded gate passed **11 tests per mode, zero skips**, including lifecycle,
  seven fault cases and three mixed-network/rollback/recovery cases. It ran from a clean
  synthetic PR-merge checkout; the PR merge itself is recorded above. Local host
  applications were not stopped and kernel settings were not changed.

See [docs/HANDOFF.md](docs/HANDOFF.md) for causes, fixes, validation and remaining
acceptance work. No check bypass, waiver or acceptance-flag promotion was used.

## Releases and runtime boundaries

- Release preparation targets core `0.7.1`, with optional addon `0.1.1` pinned to that
  core. The stable release remains `v0.6.0` until the `v0.7.1` release workflow succeeds;
  published experimental `v0.7.0-rc.3` artifacts and their acceptance status are unchanged.
- Ordinary local client topologies remain L0-only on Windows and Linux. Namespace
  L1/hybrid execution needs an authorized Linux lab backend; L2 remains unsupported.
- The optional QEMU/KVM addon, `/v1/vm/*` jobs and VM page remain experimental, with
  `integration_verified: false`. Passing the two-guest lifecycle gate does not prove
  comprehensive VM or security acceptance.
- Mixed VM/L0/namespace labs are explicit addon selections, not changes to ordinary L1
  semantics. Guest scenarios, SSH/VNC integration, guest-side metrics and persistent VM
  time series remain unfinished.
- The v0.6.0 benchmark's 38.5 MiB for 50 L0 + 2 namespace L1 nodes is historical,
  not a VM cost claim; see [the summary](benchmarks/results/SUMMARY-v0.6.0-frontier.md).
- The executor is now a KVM-capable Linux laptop with the project virtual environment,
  not the earlier dependency-limited VM-hosted server. Local VM tests use isolated
  lab namespaces and verify host-network preservation and cleanup.
- [SECURITY.md](SECURITY.md) still applies: `sudo ip` is root-equivalent; production
  operation belongs on a dedicated lab host. No license has been granted, and
  Windows executables are unsigned.

## Next actions

1. Gate the release-preparation commit on `main` before creating the annotated `v0.7.1` tag.
2. Preserve expanded raw VM evidence; selected fault tests do not establish comprehensive
   VM functionality or security acceptance.
3. Keep the 1440×900 layout contract and verify both GUI language suites on native CI.
4. The archived [Phase VI handoff](docs/history/HANDOFF-PHASE-VI-ASTRA.md) and Phase V
   progress are historical; their scaffold-only claims do not describe this runtime.

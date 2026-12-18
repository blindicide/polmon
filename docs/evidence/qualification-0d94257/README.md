# Проверка одной ревизии на Linux и Windows

Ревизия `0d942570ff68be2cc26eafc8c179b6768b11156a`, версия `1.0.0rc1`.
Первые попытки остановлены оператором. Здесь использованы результаты
повторных запусков 18.12.2026. Команда `.venv/bin/python scripts/check-research.py`
сверяет архивы без запуска ВМ или установки пакетов.

## Автоматические проверки

| Набор | Прошли | Пропущены |
|---|---:|---:|
| [Ubuntu, основная выборка](ci/ubuntu-results-unit.xml) | 611 | 15 |
| Ubuntu, [русский](ci/ubuntu-results-gui.xml) и [английский](ci/ubuntu-results-gui-en.xml) интерфейсы, каждый | 83 | 1 |
| [Ubuntu, производительность](ci/ubuntu-results-perf.xml) | 1 | 0 |
| [Windows, основная выборка](ci/windows-results-unit.xml) | 589 | 37 |
| Windows, [русский](ci/windows-results-gui.xml) и [английский](ci/windows-results-gui-en.xml) интерфейсы, каждый | 81 | 3 |
| [L1, отдельное задание](ci/l1.xml) | 6 | 0 |
| KVM, [userns](kvm/junit-userns.xml) и [netns](kvm/junit-netns.xml), каждый | 12 | 0 |

Ошибок и отказов в перечисленных выборках нет. Выборки пересекаются, поэтому
числа не суммируются. Причины пропусков приведены в JUnit. В частности, GUI
с настоящим гостем не запускался в обычной матрице. [Квалификация KVM](kvm/summary.json)
проверяет серверные операции. [Журнал L1](ci/l1.txt) содержит проверку очистки.

## Пять форм поставки

В каждой форме через локальный HTTP API прошли 12 эталонов: пять запусков
движка L0 и семь расчётов по синтетическим трассам. Проверены входы,
происхождение данных, равенство наблюдений ожидаемым значениям и очистка.
Это пять проверок поставки одного набора, не 60 независимых сетевых опытов.

- [Linux tar.gz](linux/linux-local-backend.txt), [DEB](linux/deb-upgrade.txt),
  [RPM](linux/rpm-upgrade.txt). Для DEB и RPM сохранены фрагменты журналов
  от подтверждения обновления с 0.7.2 до первой успешной самопроверки.
  Переустановка и удаление входят в [задание сборки](linux/run.json).
- [Windows EXE](windows/windows-onefile-local-backend.txt) и
  [переносимый ZIP](windows/windows-portable-local-backend.txt).
  На отдельном исполнителе [проверены версии](windows/upgrade.txt) до и после
  замены. [Задание](windows/run.json) также проверяет удаление каталога
  программы и сохранность вынесенного отчёта. Это замена файлов, не MSI.

Исходные задания: [CI](https://github.com/blindicide/polmon/actions/runs/49670792682),
[KVM](https://github.com/blindicide/polmon/actions/runs/49670791847),
[Linux](https://github.com/blindicide/polmon/actions/runs/49670791842),
[Windows](https://github.com/blindicide/polmon/actions/runs/49670791941).
Результаты не переносятся автоматически на последующие изменения и не
заменяют проверку интерфейса человеком на физическом экране.

## Повтор после скачивания

Все пять файлов скачаны и [суммы SHA-256](package-sha256.txt) сверены
с контрольными суммами поставки. Пока артефакты доступны, из корня проекта:

```bash
gh run download 49670791842 -n polmon-linux-x64 -D packages/linux
gh run download 49670791941 -n polmon-windows-x64 -D packages/windows
(cd packages && sha256sum --check --strict ../docs/evidence/qualification-0d94257/package-sha256.txt)
```

На ноутбуке архив Linux распакован вне рабочей копии. При отдельном `HOME`
и `QT_QPA_PLATFORM=offscreen` прошли [проверка Qt](linux/self-test.txt)
и [локальный HTTP-цикл с 12 эталонами](linux/local-backend-self-test.txt).
SHA-256 вложенного диска совпал с [манифестом](../../../examples/vm/alpine-3.24.1-manifest.json).
Проверка CRC всех 114 записей ZIP прошла; Windows-программы выполнялись на
исполнителе Windows. Суммы относятся только к этим сборкам `0d94257`.

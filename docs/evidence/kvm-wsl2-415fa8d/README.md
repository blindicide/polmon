# Функциональная проверка KVM на WSL2, 28.12.2026

Проверена чистая ревизия `415fa8d040209a46ee6ff45513351be421044ae0`
(`feat/polmon-v1`, RC1.9). Ubuntu 26.04.1, WSL2 `6.18.58.1` x86-64,
QEMU 10.2.1, Python 3.12.13. QEMU подтвердил `kvm support: enabled`.
`genisoimage` 1.1.11 извлечён из пакета Ubuntu во временный каталог,
без установки и изменения настроек хоста. SHA-256 исходного диска Alpine 3.24.1:
`6e2e6fe0572b6632527f268d3659e8fccebda4e1ee470fafe2c4d7b85b6a4df6`.

## Шлюз KVM

Запуск в `2026-12-28T05:45:23Z`:

```bash
PYTEST_ADDOPTS='-p no:pytest-qt' .venv/bin/python scripts/vm-gate.py \
  --mode both --image "$work/alpine.qcow2" --output "$work/gate"
```

| Режим | Итог | Пройдено | Отказало | Пропущено |
|---|---|---:|---:|---:|
| `userns` | `FAIL` | 10 | 2 | 0 |
| `netns` | `NOT_RUN` — недоступен `sudo -n ip netns list` | 0 | 0 | — |

Во всех десяти пройденных случаях шлюз сохранил `cleanup: true`:
`checkpoint`, `guest_crash`, `readiness_timeout`, `partial_launch_failure`,
`cancel`, `timeout`, `owner_crash`, `backend_crash_and_startup_recovery`,
`mixed_rollback`, `nested_recovery`.

Обе проверки остановились на утверждении, что TCP-подключение к адресу
стенда на порту 8080 из пространства имён хоста должно вызвать `OSError`:

- `test_real_two_guest_lifecycle_identity_isolation_and_cleanup[userns]`
  (`tests/integration/test_vm_guest.py:156`);
- `test_real_mixed_communication_isolation_and_cleanup[userns]`
  (`tests/integration/test_vm_mixed.py:121`).

В обоих случаях подключение установилось, но тест не проверял идентичность
ответившего сервиса. После прогона маршруты хоста к проверяемым адресам
указывали на шлюз по умолчанию, а не на интерфейс стенда. Это не устанавливает
источник ответа и не подтверждает изоляцию. Оба случая требуют повтора на
изолированном нативном стенде с известной маршрутизацией. Общий статус
шлюза — `FAIL`; результат не включён в квалификацию или измерения ВКР.

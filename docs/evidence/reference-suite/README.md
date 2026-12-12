# Эталонные опыты POLMON

Воспроизведение: `.venv/bin/python scripts/evaluate-references.py <каталог>`.
Исходные данные и время каждого прогона: [runs.json](runs.json).

Каждый опыт L0 начинается с двух новых узлов n1 и n2, пустых очередей и кэша. Сегмент a общий, кроме опыта сегментации. Узлы удаляются после каждого опыта.
Трассы — заданные массивы наблюдений, а не измерения действующей сети. Результат положителен при точном совпадении всех показателей и успешной очистке.
Эти опыты не подтверждают работу гостевых ОС или средств защиты.

## normal · модель L0

После разрешения адреса повторный обмен требует только двух кадров эха.

After address resolution a second echo exchange needs only two frames.

`n1 ── a ── n2`

- Начальные условия: `{"echoes": 2}`
- Ожидание: `{"frames": 6, "replies": 2}`
- Наблюдение: `{"frames": 6, "replies": 2}`
- Итог: **passed**

## resolution · модель L0

Первый запрос заполняет пустой кэш ARP. Повторный использует запись.

The first request populates an empty ARP cache. The second reuses it.

`n1 ── a ── n2`

- Начальные условия: `{"echoes": 2}`
- Ожидание: `{"arp_exchanges": 1, "cache_entries": 1}`
- Наблюдение: `{"arp_exchanges": 1, "cache_entries": 1}`
- Итог: **passed**

## segmentation · модель L0

Два раздельных сегмента без маршрута не доставляют кадры друг другу.

Isolated segments without a route do not deliver frames to one another.

`n1 ── a ╳ b ── n2`

- Начальные условия: `{"segments": ["a", "b"]}`
- Ожидание: `{"blocked": true, "delivered": 0}`
- Наблюдение: `{"blocked": true, "delivered": 0}`
- Итог: **passed**

## availability · синтетическая трасса

Доступность — доля успешных ответов в заданной последовательности.

Availability is the fraction of successful responses in the supplied trace.

`trace → evaluator → metrics`

- Начальные условия: `{"success": [true, true, false, true]}`
- Ожидание: `{"availability": 0.75}`
- Наблюдение: `{"availability": 0.75}`
- Итог: **passed**

## burst · синтетическая трасса

Отношение максимума к медиане показывает кратковременный всплеск нагрузки.

The peak-to-median ratio describes a transient burst in equal time windows.

`trace → evaluator → metrics`

- Начальные условия: `{"frames_per_second": [4, 4, 20, 4, 4]}`
- Ожидание: `{"peak_to_median": 5}`
- Наблюдение: `{"peak_to_median": 5.0}`
- Итог: **passed**

## identity · синтетическая трасса

Сравнение с эталонной таблицей выявляет расхождения условных идентификаторов.

Compare symbolic identities against the initial inventory to count mismatches.

`trace → evaluator → metrics`

- Начальные условия: `{"inventory": {"a": "x", "b": "y"}, "observed": [["a", "x"], ["b", "z"]]}`
- Ожидание: `{"mismatches": 1}`
- Наблюдение: `{"mismatches": 1}`
- Итог: **passed**

## congestion · модель L0

Очередь без чтения заполняется. Новые записи отклоняются без вытеснения старых.

A queue with no consumer fills up and rejects new arrivals without eviction.

`n1 ── a ── n2`

- Начальные условия: `{"arrivals": 260}`
- Ожидание: `{"queued": 256, "rejected": 4, "loss_fraction": 0.015384615384615385}`
- Наблюдение: `{"queued": 256, "rejected": 4, "loss_fraction": 0.015384615384615385}`
- Итог: **passed**

## latency · синтетическая трасса

Вариация задержки — среднее абсолютное изменение между соседними отсчётами.

Jitter here is the mean absolute difference between consecutive delay samples.

`trace → evaluator → metrics`

- Начальные условия: `{"delay_ms": [10, 12, 9, 10]}`
- Ожидание: `{"mean_ms": 10.25, "jitter_ms": 2}`
- Наблюдение: `{"mean_ms": 10.25, "jitter_ms": 2.0}`
- Итог: **passed**

## degradation · синтетическая трасса

Сравнение медиан до и после изменения условий отделяет замедление от отказа.

Compare response medians before and after a change, separately from availability.

`trace → evaluator → metrics`

- Начальные условия: `{"before_ms": [8, 10, 12], "after_ms": [19, 20, 25]}`
- Ожидание: `{"slowdown": 2}`
- Наблюдение: `{"slowdown": 2.0}`
- Итог: **passed**

## filtering · синтетическая трасса

Сопоставление разрешений с метками даёт число ошибочных допусков и отказов.

Compare policy decisions with reference labels to count both kinds of error.

`trace → evaluator → metrics`

- Начальные условия: `{"allowed": [true, false, true, false], "accepted": [true, false, false, false]}`
- Ожидание: `{"false_accept": 0, "false_reject": 1}`
- Наблюдение: `{"false_accept": 0, "false_reject": 1}`
- Итог: **passed**

## anomaly · синтетическая трасса

По размеченным интервалам оцениваются точность и полнота готовых тревог.

Labeled windows provide precision and recall for recorded alerts.

`trace → evaluator → metrics`

- Начальные условия: `{"positive": [true, false, true, false], "alert": [true, true, false, false]}`
- Ожидание: `{"precision": 0.5, "recall": 0.5}`
- Наблюдение: `{"precision": 0.5, "recall": 0.5}`
- Итог: **passed**

## recovery · модель L0

После пересоздания узлов кэш и очередь пусты, связь восстанавливается.

Reconstruct both endpoints and verify empty state followed by a fresh exchange.

`n1 ── a ── n2`

- Начальные условия: `{"echoes": 1}`
- Ожидание: `{"empty_state": true, "reconnected": true, "fresh_arp": true}`
- Наблюдение: `{"empty_state": true, "reconnected": true, "fresh_arp": true}`
- Итог: **passed**

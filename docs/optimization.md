# Индексы и EXPLAIN ANALYZE
Запустим контейнер:
```bash
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ docker compose up -d --wait
[+] up 4/4
 ✔ Network semester_1-sql_default     Created                                                                                             0.0s
 ✔ Volume semester_1-sql_pgdata       Created                                                                                             0.0s
 ✔ Container course_db                Healthy                                                                                             6.9s
 ✔ Container semester_1-sql-adminer-1 Healthy                                                                                             6.7s
```

## Генерация данных
Скрипт генерации данных и обновления статистики по таблицам представлен в [generate_bookings.sql](../queries/optimization/generate_bookings.sql). В рамках данного скрипта создается 1_000 пользователей, 100 мест в коворкинге и 100_000 бронирований каждого из созданных мест в ковокринге на протяжении 8 часов каждый день случайным из созданных пользователей.

## Медленные запросы
Напишем и выполним следующие запросы:
- найти все бронирования, пересекающиеся с временным промежутком `['2024-01-02 09:00:00+00', '2024-01-02 11:00:00+00')`
- найти все бронирования в статусе `confirmed`, пересекающиеся с временным промежутком `['2024-01-02 09:00:00+00', '2024-01-02 11:00:00+00')`
- посчитать количество бронирований в разрезе каждого места в коворкинге в статусе `confirmed`

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT * 
FROM bookings 
WHERE starts_at < '2024-01-02 11:00:00+00' 
	and ends_at > '2024-01-02 09:00:00+00'
ORDER BY starts_at;

EXPLAIN (ANALYZE, BUFFERS)
SELECT * 
FROM bookings 
WHERE starts_at < '2024-01-02 11:00:00+00' 
	and ends_at > '2024-01-02 09:00:00+00'
	and status = 'confirmed'
ORDER BY starts_at;

EXPLAIN (ANALYZE, BUFFERS)
SELECT place_id,
       COUNT(*) AS booking_count
FROM bookings
WHERE status = 'confirmed'
GROUP BY place_id
ORDER BY booking_count desc;
```
Результаты анализа плана каждого запроса представлены ниже:
<details>
<summary>План выполнения запроса с фильтрацией по периоду</summary>

![optimization_period.png](../images/optimization_period.png)

При исполнении запроса сначала будет выполнена фильтрация `WHERE`, затем - сортировка `ORDER BY`.

В ходе фильтрации 1235 раз будет реализовано обращение к страницам данных, находящихся в буферном кеше. 
Общее количество проанализированных записей - 100_000: `(rows removed by filter (99800) + rows (200)) * loops (1)` = 100_000. То есть основная часть времени выполнения запроса будет тратится на последовательное сканирование таблицы и фильтрацию 99.8% несоответствующих данных. 

Время планирования запроса - `0.196 ms`, время выполнения сканирования, фильтрации и сортировки - `21.988 ms`.
</details>
<details>
<summary>План выполнения запроса с фильтрацией по периоду и статусу</summary>

![optimization_period_status.png](../images/optimization_period_status.png)

Результаты аналогичны предыдущему анализу, сканируются все записи, большая часть из которых (`>99.8%`) отфильтровывается. 

Время планирования запроса - `0.292 ms`, время выполнения сканирования, фильтрации и сортировки - `20.849 ms`. 
</details>
<details>
<summary>План выполнения запроса с агрегацией по местам коворкинга</summary>

![optimization_agr_places.png](../images/optimization_agr_places.png)

При выполнении запроса сначала будет выполнена фильтрация `WHERE`, затем группировка `GROUP BY`, затем - сортировка `ORDER BY`. 

В ходе фильтрации сканируются все строки по статусу `confirmed`, отбирается `85.5%` от исходного количества строк (100_000).

В ходе агрегации строится хэш таблица (HasAggregate) и подсчитывается количество вхождений `place_id`, в ходе выполнения операции затрачено `24kB` памяти.


Время завершения операции сортировки ~ `25.441 ms`, время завершения операции группировки - `25.415 ms`, время завершения операции фильтрации - `13.498 ms`, таким образом от общего времени запроса фильтрация занимает `53.06%`, группировка - `46.84%`.


Время планирования запроса - `0.101 ms`, время выполнения сканирования, фильтрации, группировки и сортировки - `25.481 ms`.
</details>

## Индексы
### Фильтрация по периоду
Рассмотрим следующие типы индексов:
- `B-tree` индекс по `starts_at`
- составной `B-tree` индекс по `(starts_at, ends_at)`
- `gist` индекс по интервалу `(starts_at, ends_at)`
- `brin` индекс по `(starts_at, ends_at)`

<details>
<summary>B-tree индекс по starts_at</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_starts_at
ON bookings (starts_at);
```

![img_1.png](../images/img_1.png)

Построение индекса по `starts_at` позволяет не проводить дополнительную сортировку `ORDER BY starts_at`.

Сначала выполняется отсечение записей по значению индекса левой границе периода (`starts_at < '2024-01-02 11:00:00+00'`), затем дополнительная фильтрация с помощью `WHERE` по правой границе периода, поскольку `ends_at` отсуствует в индексе.

Всего проанализировано 1000 записей: `(removed by Filter (800) + row (200)) * loops (1)`.

Время планирования запроса - `0.139ms`, время выполнения запроса - `0.173ms`. Общее время выполнения сократилось, поскольку использование индекса по `starts_at` позволило отсечь большую часть строк, не подходящих под условие.

Удалим индекс:
```sql
DROP INDEX idx_bookings_starts_at;
```
</details>
<details>
<summary>B-tree индекс по (starts_at, ends_at)</summary>
Создадим индекс:

```sql
CREATE INDEX idx_bookings_period
ON bookings (starts_at, ends_at);
```

![img_2.png](../images/img_2.png)

Время выполнения запроса по сравнению в индексом по `starts_at` еще сократилось, так как теперь выполнение `WHERE` полностью покрывается поиском по `B-tree` дереву индекса по паре значений `starts_at, ends_at`.

Удалим индекс:
```sql
DROP INDEX idx_bookings_period;
```
</details>
<details>
<summary>GiST индекс по периоду</summary>
Создадим индекс:

```sql
CREATE INDEX idx_bookings_period_gist
ON bookings USING gist (tstzrange(starts_at, ends_at, '[)'));
```

![img_3.png](../images/img_3.png)

Использование `GiST` индекса также позволяет ускорить выполнение запроса фильтрации по периоду по сравнению с показателями без индекса.

`GiST` не хранит данные в отсортированном порядке, поэтому дополнительно потребовалось провести сортировку по `starts_at`.

Удалим индекс:
```sql
DROP INDEX idx_bookings_period_gist;
```
</details>
<details>
<summary>Brin индекс по (starts_at, ends_at)</summary>
Создадим индекс:

```sql
CREATE INDEX idx_bookings_period_brin
ON bookings USING brin (starts_at, ends_at);
```

![img_4.png](../images/img_4.png)

Brin индекс хранит минимальное и максимальное значение индексируемого столбца для выбранной страницы. Далее отбираются подходящие страницы и проводится дополнительная проверка соответствия условию.

При фильтрации подходящих страниц по индексу было отобрано 128 страниц. Далее была проведена дополнительная фильтрация и удалены 10168 неподходящих записей.

Общее время выполнение запроса составляет `1.2229ms`, выше, чем при использовании `GiST` индекса, поскольку была проведена доп. фильтрация отобранных с помощью индекса страниц.

Удалим индекс:
```sql

DROP INDEX idx_bookings_period_brin;
```
</details>

### Фильтрация по периоду и статусу
Рассмотрим следующие типы индексов:
- `B-tree` индекс по `status`
- составной `B-tree` индекс по `(status, starts_at, ends_at)`
- частичный `B-tree` индекс по периоду для статуса бронирования `confirmed`
- составной `GiST` индекс по интервалу и статусу

<details>
<summary>B-tree индекс по статусу</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_status
ON bookings (status);
```

![img_5.png](../images/img_5.png)

Видим, что индекс не применился, при планировании запроса посчиталось более выгодным провести последовательное сканирование всей таблицы.

Удалим индекс:
```sql
DROP INDEX idx_bookings_status;
```
</details>

<details>
<summary>B-tree индекс по статусу и периоду</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_status_period
ON bookings (status, starts_at, ends_at);
```

![img_6.png](../images/img_6.png)

В ходе выполнения запроса использовался Bitmap Index Scan вместо Index Scan, поэтому дополнительно потребовалось выполнить сортировку по `starts_at`. Время выполнения запроса уменьшилось по сравнению с предыдущим запросом (`execution time: 0.131ms`).

Удалим индекс:
```sql
DROP INDEX idx_bookings_status_period;
```
</details>

<details>
<summary>Частичный B-tree индекс по периоду</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_confirmed_period
ON bookings (starts_at, ends_at)
WHERE status = 'confirmed'
```

![img_7.png](../images/img_7.png)

Видим что использовался `Index Scan`, поэтому при выполнении запроса не потребовалось проводить дополнительную сортировку.

Удалим индекс:
```sql
DROP INDEX idx_bookings_confirmed_period;
```
</details>

<details>
<summary>Составной GiST индекс по статусу и периоду</summary>

Создадим индекс:
```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE INDEX idx_bookings_status_period_gist
ON bookings USING gist (
    status,
    tstzrange(starts_at, ends_at, '[)')
);
```
![img_9.png](../images/img_9.png)

Все строки было отобраны с помощью использования индекса. Далее потребовалось применить сортировку по `starts_at`.

Удалим индекс:
```sql
DROP INDEX idx_bookings_status_period_gist;
```
</details>

### Агрегация по местам кофоркинга
Рассмотрим следующие типы индексов:
- частичный `B-tree` индекс по `place_id` с фильтрацией по статусу
- составной `B-tree` индекс по `(status, place_id)`
- составной `B-tree` индекс по `(place_id, status)`
- `B-tree` индекс по статусу

<details>
<summary>Частичный B-tree индекс по place_id с фильтрацией по статусу</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_confirmed_place
    ON bookings (place_id)
    WHERE status = 'confirmed';
```

![img_10.png](../images/img_10.png)

Видим, что использовался `Index Only Scan`. Индекс содержит только бронирования в статусе `confirmed`, поэтому дополнительная фильтрация по статусу не потребовалась. 

Записи в индексе упорядочены по `place_id`, поэтому для группировки PostgreSQL использовал `GroupAggregate`. После подсчёта количества бронирований потребовалось отсортировать 100 мест по убыванию `booking_count`.

Время выполнения запроса сократилось с `25.481 ms` до `12.586 ms`.

Удалим индекс:
```sql
DROP INDEX idx_bookings_confirmed_place;
```
</details>

<details>
<summary>Составной B-tree индекс по (status, place_id)</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_status_place
    ON bookings (status, place_id);
```

![img_11.png](../images/img_11.png)

Как и в предыдущем случае, использовались `Index Only Scan` и `GroupAggregate`. Поскольку `status` стоит в индексе первым, все записи со статусом `confirmed` расположены подряд и упорядочены по `place_id`. Условие отбора по статусу применялось при сканировании индекса (`Index Cond`).

Время выполнения запроса составило `15.120 ms`.

Удалим индекс:
```sql
DROP INDEX idx_bookings_status_place;
```
</details>

<details>
<summary>Составной B-tree индекс по (place_id, status)</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_place_status
    ON bookings (place_id, status);
```

![img_12.png](../images/img_12.png)

При изменении порядка столбцов в индексе план выполнения запроса остался прежним. Теперь записи упорядочены по статусу внутри каждого места, поэтому бронирования со статусом `confirmed` распределены по разным участкам индекса.

Удалим индекс:
```sql
DROP INDEX idx_bookings_place_status;
```
</details>

<details>
<summary>B-tree индекс по статусу</summary>

Создадим индекс:
```sql
CREATE INDEX idx_bookings_status
    ON bookings (status);
```

![img_13.png](../images/img_13.png)

Видим, что индекс не применился. Условию `status = 'confirmed'` соответствует около `85.5%` всех записей. При использовании индекса по статусу для каждой отобранной записи потребовалось бы получить `place_id` из таблицы, поэтому планировщик счёл более выгодным последовательное сканирование всей таблицы (`Seq Scan`).

Как и в исходном плане, PostgreSQL использовал `HashAggregate` для группировки и 1 235 раз обратился к страницам в буферном кеше. Время выполнения запроса составило `26.405 ms` против `25.481 ms` без индекса.

Удалим индекс:
```sql
DROP INDEX idx_bookings_status;
```
</details>

## Партиционирование
Создадим временную копию `bookings` с партициями по месяцу начала бронирования (`starts_at`):
```sql
CREATE TEMP TABLE bookings_partitioned (
    LIKE bookings
) PARTITION BY RANGE (starts_at);

CREATE TEMP TABLE bookings_2024_01 PARTITION OF bookings_partitioned
    FOR VALUES FROM ('2024-01-01 00:00:00+00') TO ('2024-02-01 00:00:00+00');

CREATE TEMP TABLE bookings_2024_02 PARTITION OF bookings_partitioned
    FOR VALUES FROM ('2024-02-01 00:00:00+00') TO ('2024-03-01 00:00:00+00');

CREATE TEMP TABLE bookings_2024_03 PARTITION OF bookings_partitioned
    FOR VALUES FROM ('2024-03-01 00:00:00+00') TO ('2024-04-01 00:00:00+00');

CREATE TEMP TABLE bookings_2024_04 PARTITION OF bookings_partitioned
    FOR VALUES FROM ('2024-04-01 00:00:00+00') TO ('2024-05-01 00:00:00+00');

CREATE TEMP TABLE bookings_2024_05 PARTITION OF bookings_partitioned
    FOR VALUES FROM ('2024-05-01 00:00:00+00') TO ('2024-06-01 00:00:00+00');

INSERT INTO bookings_partitioned
SELECT *
FROM bookings
WHERE starts_at >= '2024-01-01 00:00:00+00'
  AND starts_at <  '2024-06-01 00:00:00+00';

ANALYZE bookings_partitioned;
```

Построим план выполнения запроса с включенным pruning и нет:

<details>
<summary>План запроса с enable_partition_pruning = off</summary>

```sql
SET enable_partition_pruning = off;

EXPLAIN (ANALYZE, BUFFERS)
SELECT place_id, COUNT(*) AS booking_count
FROM bookings_partitioned
WHERE status = 'confirmed'
  AND starts_at >= '2024-02-01 00:00:00+00'
  AND starts_at <  '2024-03-01 00:00:00+00'
GROUP BY place_id
ORDER BY booking_count DESC;
```

![img_14.png](../images/img_14.png)
![img_15.png](../images/img_15.png)

</details>

<details>
<summary>План запроса с enable_partition_pruning = on</summary>

```sql
SET enable_partition_pruning = on;

EXPLAIN (ANALYZE, BUFFERS)
SELECT place_id, COUNT(*) AS booking_count
FROM bookings_partitioned
WHERE status = 'confirmed'
  AND starts_at >= '2024-02-01 00:00:00+00'
  AND starts_at <  '2024-03-01 00:00:00+00'
GROUP BY place_id
ORDER BY booking_count DESC;
```

![img_16.png](../images/img_16.png)

</details>

Таким образом, `enable_partition_pruning` позволяет исключать из сканирования часть данных, в которых гарантированно не найдется искомых строк.
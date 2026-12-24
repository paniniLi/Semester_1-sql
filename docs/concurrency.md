# Транзакции и конкурентный доступ

## Аномалии в двух сессиях
В базах данных доступны следующие уровни изоляции:
- `read uncommitted` - в параллельных транзакциях допускается чтение незакомиченных изменений
- `read committed` - в параллельных транзакциях допускается чтение только закомиченных изменений
- `repeatable read` - в каждой транзакции сохраняется снимок данных, актуальный на момент начала транзакции, повторное чтение возвращает тот же результат
- `serializable` - выполнение параллельных транзакций должен иметь такой же результат, что и последовательное выполнение, в случае возникновения ошибки транзакция повторяется заново

В Postgres по-умолчанию выставлен уровень изоляции `read committed`, в котором допускаются все перечисленные в задании аномалии: `non-repeatable read`, `phantom read`, `lost update`.

Аномалия `non-repeatable read` означает, что при повторном выполнении запроса результат содержание колонок ранее прочитанных строк может измениться вследствии выполнения параллельной транзакции по изменению этих данных. Подобное поведение устраняется при выставлении уровня изоляции `repeatable read`, поскольку повторный запрос видит снимок данных, зафиксированный при выполнении первого запроса. Аналогично устраняется аномалия `phantom read` - изменения состава строк, возвращаемого повторным запросом. Аномалия `lost update` также устраняется на уровне изоляции `repeatable read`: в рамках каждой параллельной транзакции будет изменено значение одной и той же строки, но при записи одна из транзакций упадет с ошибкой `ERROR: could not serialize access due to concurrent update`.

Всопроизведем каждую из аномалий на примере следующих сценариев:
| Аномалия    | Сценарий                             | 
|----------------------|---------------------------------------------|
|`non-repeatable read`| Сценарий **формирования промежуточного отчета по платежам**.<br/><br/> На основе таблицы `payments` администратор коворкинга строит промежуточный отчет, в рамках которого выполняется серия запросов к таблице `payments`. Если при формировании отчета **изменяется статус начисления**, в части подзапросов измененный статус будет учтен, а в другой части - нет.|
|`phantom read`                                             | Сценарий **формирования промежуточного отчета по платежам**.<br/><br/> На основе таблицы `payments` администратор коворкинга строит промежуточный отчет, в рамках которого выполняется серия запросов к таблице `payments`. Если при формировании **создается новое начисление**, в части подзапросов оно будет учтено, а в другой части - нет.|
|`lost update`| Сценарий **редактирования характеристик места в коворкинге**.<br/><br/> В таблице `coworking_places` есть атрибут `characteristics` - характеристики места и оборудования. В рамках двух параллельных транзакций два сотрудника коворкинга могут изменить состав характеристик места (один добавляет информацию о наличие монитора, другой - о наличие принтера), при последовательном сохранении характеристик одна правка затирает другую. |

Запустим контейнер:
```bash
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ docker compose -f docker-compose-anomaly.yaml up -d --wait
[+] up 4/4
 ✔ Network coworking-anomaly_default       Created                                                                     0.0s
 ✔ Volume coworking-anomaly_anomaly_pgdata Created                                                                     0.0s
 ✔ Container course_db_anomaly             Healthy                                                                     6.8s
 ✔ Container coworking-anomaly-adminer-1   Healthy                                                                     6.6s
```

### Non-repeatable Read
Подключимся к базе в двух параллельных сессиях и выполним запросы [non_repeatable_read_t1.psql](../queries/anomalies/non_repeatable_read_t1.psql) и [non_repeatable_read_t2.psql](../queries/anomalies/non_repeatable_read_t2.psql):
<details>
<summary>Результат для уровня изоляции Read committed</summary>

![concurrency_non_repeatable_read.png](../images/concurrency_non_repeatable_read.png)
</details>

Видим, что при уровне изоляции `Read committed` сумма успешных оплат отличается от детализированного отчета. При выставлении уровня изоляции `Repeatable Read` данная аномалия уходит:
<details>
<summary>Результат для уровня изоляции Repeatable Read</summary>

![concurrency_non_repeatable_read_fix.png](../images/concurrency_non_repeatable_read_fix.png)
</details>

### Phantom read
Аналогично проведем эксперимент для `Phantom read` (см. скрипты [phantom_read_t1.psql](../queries/anomalies/phantom_read_t1.psql) и [phantom_read_t2.psql](../queries/anomalies/phantom_read_t2.psql)):
<details>
<summary>Результат для уровня изоляции Read committed</summary>

![img.png](../images/concurrency_phantom_read.png)
</details>
<details>
<summary>Результат для уровня изоляции Repeatable Read</summary>

![img_1.png](../images/concurrency_phantom_read_fix.png)
</details>

### Lost update
Скрипты транзакций расположены соответственно в (см. скрипты [lost_update_t1.psql](../queries/anomalies/lost_update_t1.psql) и [lost_update_t2.psql](../queries/anomalies/lost_update_t2.psql)):
<details>
<summary>Результат для уровня изоляции Read committed</summary>

![img_4.png](../images/concurrency_lost_update.png)
</details>
<details>
<summary>Результат для уровня изоляции Repeatable Read</summary>

![img_2.png](../images/concurrency_lost_update_fix.png)
</details>

## Deadlock
Создадим скрипты отмены двух бронирований:
- в скрипте [deadlock_t1.psql](../queries/anomalies/deadlock_t1.psql) последовательно отменим бронирование 1, затем бронирование 2
- в скрипте [deadlock_t2.psql](../queries/anomalies/deadlock_t2.psql) наоборот, сначала отменим бронирование 2, затем бронирование 1

В обоих случаях между отменой бронирований потребуется дождаться команды пользователя для продолжения запроса.

В таком случае возникнет deadlock: после обновления строки с booking_id = 1 она блокируется до окончания транзакции, аналогично со вторым бронированием во втором скрипте, затем первый скрипт пытается обновить бронирование с booking_id = 2, но данная строка заблокирована вторым скриптом, со вторым скриптом аналогично - пользователь ждет снятия блокировки с booking_id = 1 и образуется deadlock.
![img.png](../images/concurrency_booking_1.png)

Посмотрим логи:
<details>
<summary>Логи</summary>

```bash
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ docker compose -f docker-compose-anomaly.yaml logs --tail=80 db
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | CREATE TABLE
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | CREATE TABLE
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMENT
course_db_anomaly  | COMMIT
course_db_anomaly  | 
course_db_anomaly  | 
course_db_anomaly  | /usr/local/bin/docker-entrypoint.sh: running /docker-entrypoint-initdb.d/20_setup.sql
course_db_anomaly  | BEGIN
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | INSERT 0 2
course_db_anomaly  | INSERT 0 1
course_db_anomaly  | COMMIT
course_db_anomaly  | 
course_db_anomaly  | 
course_db_anomaly  | waiting for server to shut down...2026-12-19 13:56:14.810 UTC [48] LOG:  received fast shutdown request
course_db_anomaly  | .2026-12-19 13:56:14.816 UTC [48] LOG:  aborting any active transactions
course_db_anomaly  | 2026-12-19 13:56:14.818 UTC [48] LOG:  background worker "logical replication launcher" (PID 54) exited with exit code 1
course_db_anomaly  | 2026-12-19 13:56:14.818 UTC [49] LOG:  shutting down
course_db_anomaly  | 2026-12-19 13:56:14.824 UTC [49] LOG:  checkpoint starting: shutdown immediate
course_db_anomaly  | 2026-12-19 13:56:14.997 UTC [49] LOG:  checkpoint complete: wrote 1057 buffers (6.5%); 0 WAL file(s) added, 0 removed, 0 recycled; write=0.031 s, sync=0.116 s, total=0.180 s; sync files=361, longest=0.027 s, average=0.001 s; distance=5399 kB, estimate=5399 kB; lsn=0/1A4A5B0, redo lsn=0/1A4A5B0
course_db_anomaly  | 2026-12-19 13:56:15.003 UTC [48] LOG:  database system is shut down
course_db_anomaly  |  done
course_db_anomaly  | server stopped
course_db_anomaly  | 
course_db_anomaly  | PostgreSQL init process complete; ready for start up.
course_db_anomaly  | 
course_db_anomaly  | 2026-12-19 13:56:15.041 UTC [1] LOG:  starting PostgreSQL 16.16 (Debian 16.16-1.pgdg13+1) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
course_db_anomaly  | 2026-12-19 13:56:15.041 UTC [1] LOG:  listening on IPv4 address "0.0.0.0", port 5432
course_db_anomaly  | 2026-12-19 13:56:15.041 UTC [1] LOG:  listening on IPv6 address "::", port 5432
course_db_anomaly  | 2026-12-19 13:56:15.054 UTC [1] LOG:  listening on Unix socket "/var/run/postgresql/.s.PGSQL.5432"
course_db_anomaly  | 2026-12-19 13:56:15.069 UTC [68] LOG:  database system was shut down at 2026-12-19 13:56:14 UTC
course_db_anomaly  | 2026-12-19 13:56:15.080 UTC [1] LOG:  database system is ready to accept connections
course_db_anomaly  | 2026-12-19 14:00:30.315 UTC [423] ERROR:  deadlock detected
course_db_anomaly  | 2026-12-19 14:00:30.315 UTC [423] DETAIL:  Process 423 waits for ShareLock on transaction 749; blocked by process 383.
course_db_anomaly  | 	Process 383 waits for ShareLock on transaction 750; blocked by process 423.
course_db_anomaly  | 	Process 423: UPDATE bookings
course_db_anomaly  | 	SET status = 'cancelled'
course_db_anomaly  | 	WHERE booking_id = 1
course_db_anomaly  | 	RETURNING booking_id, status;
course_db_anomaly  | 	Process 383: UPDATE bookings
course_db_anomaly  | 	SET status = 'cancelled'
course_db_anomaly  | 	WHERE booking_id = 2
course_db_anomaly  | 	RETURNING booking_id, status;
course_db_anomaly  | 2026-12-19 14:00:30.315 UTC [423] HINT:  See server log for query details.
course_db_anomaly  | 2026-12-19 14:00:30.315 UTC [423] CONTEXT:  while updating tuple (0,1) in relation "bookings"
course_db_anomaly  | 2026-12-19 14:00:30.315 UTC [423] STATEMENT:  UPDATE bookings
course_db_anomaly  | 	SET status = 'cancelled'
course_db_anomaly  | 	WHERE booking_id = 1
course_db_anomaly  | 	RETURNING booking_id, status;
```
</details>

Для того, чтобы избежать deadlock необходимо в одном запросе сразу блокировать обе строчки, как релизовано в [deadlock_fix.psql](../queries/anomalies/deadlock_fix.psql):
![img_1.png](../images/concurrency_booking_2.png)

## Защита от двойной брони
Защиту от создания двойной или пересекающейся брони на одно и то же место в `bookings` можно создать двумя способами: блокировкой места `coworking_places` с помощью `SELECT ... FOR UPDATE` и с помощью ограничения `EXCLUDE` в самой таблице `bookings`:
```sql
CONSTRAINT bookings_no_overlap EXCLUDE USING gist (
        place_id WITH =,
        tstzrange(starts_at, ends_at, '[)') WITH &&
    ) WHERE (status IN ('confirmed', 'pending_payment'))
```
Реализация защиты от двойной брони с помощью `SELECT ... FOR UPDATE` приведена в скрипте [for_update.psql](../queries/booking_comparison/for_update.psql). Проведем эксперимент с попыткой создать двойную бронь в каждом случае. Поднимем 2 контейнера с помощью docker-compose [docker-compose-for-update.yaml](../docker-compose-for-update.yaml) и [docker-compose-exclude.yaml](../docker-compose-exclude.yaml). В каждом контейнере создадим 2 параллельные сессии и запустим соответственно скрипты [for_update.psql](../queries/booking_comparison/for_update.psql) и [exclude.psql](../queries/booking_comparison/exclude.psql).
<details>
<summary>Результат FOR_UPDATE</summary>

![img_2.png](../images/concurrency_booking_3.png)
</details>

<details>
<summary>Результат EXCLUDE</summary>

![img_3.png](../images/concurrency_booking_4.png)
</details>
Видим что в обоих случаях повторная бронь не создается, что удовлетворяет требованиям системы.

Проведем замеры ппроизводительности каждого из способа защиты от двойной брони с помощью нагрузочного скрипта [benchmark.py](../queries/booking_comparison/benchmark.py):
```bash
pona@pona-RedmiBook-14:~$ cd ~/Documents/Semester_1-sql
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ python3 -m venv /tmp/booking-comparison-venv
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ source /tmp/booking-comparison-venv/bin/activate
(booking-comparison-venv) pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ pip install -r queries/booking_comparison/requirements.txt
Collecting psycopg[binary]<4,>=3.2
  Downloading psycopg-3.3.10-py3-none-any.whl (228 kB)
     ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 228.3/228.3 KB 2.1 MB/s eta 0:00:00
Collecting typing-extensions>=4.6
  Using cached typing_extensions-4.16.0-py3-none-any.whl (45 kB)
Collecting psycopg-binary==3.3.10
  Downloading psycopg_binary-3.3.10-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.whl (4.0 MB)
     ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 4.0/4.0 MB 2.5 MB/s eta 0:00:00
Installing collected packages: typing-extensions, psycopg-binary, psycopg
Successfully installed psycopg-3.3.10 psycopg-binary-3.3.10 typing-extensions-4.16.0
```
Откатим изменения предыдущих экспериментов и проведем замеры с профилем нагрузки: 16 клиентов, запускающих последовательно 500 запросов на бронирование одного и того же места `place_1`:
```bash
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ docker compose -f docker-compose-for-update.yaml exec -T db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /comparison/reset.psql'
BEGIN
DELETE 1
COMMIT
VACUUM
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ python queries/booking_comparison/benchmark.py for-update overlap --clients 16 --requests 500
Strategy: for-update; workload: overlap
Clients: 16; total requests: 8000
Accepted: 4000; rejected: 4000; expected accepted: 4000
Transaction retries (40P01/40001): 0
Elapsed: 20.238 s
Requests/s: 395.30; accepted/s: 197.65
Latency mean: 40.426 ms
Latency p95: 77.482 ms
Lock-wait samples: 968/969
Mean waiting sessions: 14.67; peak: 15
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ docker compose -f docker-compose-exclude.yaml exec -T db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /comparison/reset.psql'
BEGIN
DELETE 1
COMMIT
VACUUM
pona@pona-RedmiBook-14:~/Documents/Semester_1-sql$ python queries/booking_comparison/benchmark.py exclude overlap --clients 16 --requests 500
Strategy: exclude; workload: overlap
Clients: 16; total requests: 8000
Accepted: 4000; rejected: 4000; expected accepted: 4000
Transaction retries (40P01/40001): 30
Elapsed: 8.905 s
Requests/s: 898.34; accepted/s: 449.17
Latency mean: 14.077 ms
Latency p95: 10.851 ms
Lock-wait samples: 426/434
Mean waiting sessions: 8.78; peak: 15
```

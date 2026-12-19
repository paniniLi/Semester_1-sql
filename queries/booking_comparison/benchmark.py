"""Measure concurrent booking requests, including client-side conflict handling."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from math import ceil
from statistics import mean
from threading import Barrier, Event, Thread
from time import perf_counter

import psycopg


BASE_TIME = datetime(2035, 6, 1, tzinfo=timezone.utc)


class BookingUnavailable(Exception):
    """A business rejection that rolls back the transaction."""


def create_booking(conn, strategy, user_id, place_id, tariff_price_id, starts_at, ends_at):
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            place_query = "SELECT status FROM coworking_places WHERE place_id = %s"
            if strategy == "for-update":
                place_query += " FOR UPDATE"

            place = conn.execute(place_query, (place_id,)).fetchone()
            if place is None or place[0] != "available":
                raise BookingUnavailable

            if strategy == "for-update":
                # Separate statement: READ COMMITTED sees the latest committed bookings.
                overlap = conn.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM bookings
                        WHERE place_id = %s
                          AND status IN ('confirmed', 'pending_payment')
                          AND tstzrange(starts_at, ends_at, '[)') &&
                              tstzrange(%s, %s, '[)')
                    )
                    """,
                    (place_id, starts_at, ends_at),
                ).fetchone()[0]
                if overlap:
                    raise BookingUnavailable

            conn.execute(
                """
                INSERT INTO bookings
                    (user_id, place_id, starts_at, ends_at, tariff_price_id)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_id, place_id, starts_at, ends_at, tariff_price_id),
            )

        return True
    except BookingUnavailable:
        return False
    except psycopg.errors.ExclusionViolation as error:
        # The transaction context has already rolled back the failed INSERT.
        if strategy == "exclude" and error.diag.constraint_name == "bookings_no_overlap":
            return False
        raise


def request_interval(workload, client, iteration, clients, places):
    if workload == "overlap":
        # Each pair of clients requests exactly the same interval.
        place_id = places[0]
        slot = iteration * ceil(clients / 2) + client // 2
    elif workload == "same-place":
        place_id = places[0]
        slot = iteration * clients + client
    else:
        place_id = places[client]
        slot = iteration

    starts_at = BASE_TIME + timedelta(hours=slot)
    return place_id, starts_at, starts_at + timedelta(hours=1)


def run_worker(conn, barrier, strategy, workload, client, clients, requests, fixture):
    user_id, tariff_price_id, places = fixture
    durations = []
    accepted = 0
    retries = 0

    barrier.wait()
    for iteration in range(requests):
        place_id, starts_at, ends_at = request_interval(
            workload, client, iteration, clients, places
        )
        start = perf_counter()
        for attempt in range(5):
            try:
                accepted += create_booking(
                    conn, strategy, user_id, place_id, tariff_price_id, starts_at, ends_at
                )
                break
            except (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure):
                if attempt == 4:
                    raise
                retries += 1
        durations.append(perf_counter() - start)

    return accepted, durations, retries


def sample_locks(conn, stop, samples):
    # Every sample counts workers currently waiting on a heavyweight lock.
    while not stop.is_set():
        waiting = conn.execute(
            """
            SELECT count(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND application_name = 'booking_comparison_worker'
              AND wait_event_type = 'Lock'
            """
        ).fetchone()[0]
        samples.append(waiting)
        stop.wait(0.02)


def load_fixture(conn, strategy, clients, workload):
    has_exclusion = conn.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'bookings'::regclass
              AND conname = 'bookings_no_overlap' AND contype = 'x'
        )
        """
    ).fetchone()[0]
    if has_exclusion != (strategy == "exclude"):
        raise ValueError("Selected strategy does not match the database constraint.")

    user_id, tariff_price_id = conn.execute(
        """
        SELECT u.user_id, tp.tariff_price_id
        FROM users u
        JOIN tariff_prices tp ON tp.assigned_by = u.user_id
        JOIN tariff_plans t ON t.tariff_plan_id = tp.tariff_plan_id
        WHERE u.login = '__booking_compare_client'
          AND t.name = '__booking_compare_tariff'
        """
    ).fetchone()

    places = [
        row[0]
        for row in conn.execute(
            """
            SELECT cp.place_id
            FROM coworking_places cp
            JOIN coworking_sections cs ON cs.section_id = cp.section_id
            WHERE cs.name = '__booking_compare_section'
            ORDER BY cp.place_id
            """
        )
    ]
    if not places or (workload == "different-places" and clients > len(places)):
        raise ValueError("Not enough test places for the requested number of clients.")

    if conn.execute(
        "SELECT EXISTS (SELECT 1 FROM bookings WHERE user_id = %s)", (user_id,)
    ).fetchone()[0]:
        raise ValueError("Reset the test bookings before each benchmark (reset.psql).")

    return user_id, tariff_price_id, places


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("strategy", choices=["for-update", "exclude"])
    parser.add_argument("workload", choices=["overlap", "same-place", "different-places"])
    parser.add_argument("--clients", type=int, default=16)
    parser.add_argument("--requests", type=int, default=500, help="requests per client")
    parser.add_argument("--host", default=os.getenv("PGHOST", "localhost"))
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if not 1 <= args.clients <= 32 or args.requests < 1:
        parser.error("Use 1–32 clients and at least one request per client.")

    default_port = (
        os.getenv("FOR_UPDATE_POSTGRES_PORT", "5434")
        if args.strategy == "for-update"
        else os.getenv("EXCLUDE_POSTGRES_PORT", "5435")
    )
    settings = {
        "host": args.host,
        "port": args.port or int(default_port),
        "dbname": os.getenv("PGDATABASE", os.getenv("POSTGRES_DB", "coworking")),
        "user": os.getenv("PGUSER", os.getenv("POSTGRES_USER", "app")),
        "password": os.getenv("PGPASSWORD", os.getenv("POSTGRES_PASSWORD", "app")),
        "autocommit": True,
    }

    with ExitStack() as stack:
        observer = stack.enter_context(psycopg.connect(**settings))
        fixture = load_fixture(observer, args.strategy, args.clients, args.workload)
        connections = [
            stack.enter_context(
                psycopg.connect(**settings, application_name="booking_comparison_worker")
            )
            for _ in range(args.clients)
        ]
        stop = Event()
        samples = []
        monitor = Thread(target=sample_locks, args=(observer, stop, samples))
        barrier = Barrier(args.clients + 1)

        with ThreadPoolExecutor(max_workers=args.clients) as executor:
            futures = [
                executor.submit(
                    run_worker, conn, barrier, args.strategy, args.workload,
                    client, args.clients, args.requests, fixture,
                )
                for client, conn in enumerate(connections)
            ]
            monitor.start()
            start = perf_counter()
            barrier.wait()
            try:
                results = [future.result() for future in futures]
                elapsed = perf_counter() - start
            finally:
                stop.set()
                monitor.join()

        accepted = sum(result[0] for result in results)
        latencies = sorted(duration for _, durations, _ in results for duration in durations)

    total = len(latencies)
    expected = (
        ceil(args.clients / 2) * args.requests
        if args.workload == "overlap"
        else args.clients * args.requests
    )
    print(f"Strategy: {args.strategy}; workload: {args.workload}")
    print(f"Clients: {args.clients}; total requests: {total}")
    print(f"Accepted: {accepted}; rejected: {total - accepted}; expected accepted: {expected}")
    print(f"Transaction retries (40P01/40001): {sum(result[2] for result in results)}")
    print(f"Elapsed: {elapsed:.3f} s")
    print(f"Requests/s: {total / elapsed:.2f}; accepted/s: {accepted / elapsed:.2f}")
    print(f"Latency mean: {mean(latencies) * 1000:.3f} ms")
    print(f"Latency p95: {latencies[ceil(total * 0.95) - 1] * 1000:.3f} ms")
    if samples:
        print(f"Lock-wait samples: {sum(count > 0 for count in samples)}/{len(samples)}")
        print(f"Mean waiting sessions: {mean(samples):.2f}; peak: {max(samples)}")
    if accepted != expected:
        raise SystemExit("Unexpected number of accepted bookings.")


if __name__ == "__main__":
    main()

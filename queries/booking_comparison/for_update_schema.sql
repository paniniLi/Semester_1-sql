BEGIN;

ALTER TABLE bookings DROP CONSTRAINT bookings_no_overlap;

-- Сохраняем аналогичный индекс поиска пересечений для честного сравнения.
CREATE INDEX bookings_active_period_idx
ON bookings USING gist (
    place_id,
    tstzrange(starts_at, ends_at, '[)')
)
WHERE status IN ('confirmed', 'pending_payment');

COMMIT;

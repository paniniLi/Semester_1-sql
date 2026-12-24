DO $$
DECLARE
    booking_count CONSTANT INTEGER := 100000; -- 100k
    user_count CONSTANT INTEGER := 1000; -- 1k
    place_count CONSTANT INTEGER := 100;
    first_slot CONSTANT TIMESTAMPTZ := '2024-01-01 09:00:00+00';
    batch_prefix TEXT := '__optimization_' || pg_current_xact_id() || '_';
    user_ids BIGINT[];
    place_ids BIGINT[];
    new_section_id BIGINT;
    new_tariff_id BIGINT;
    new_price_id BIGINT;
    inserted_count BIGINT;
BEGIN
    -- Создаём user_count пользователей
    WITH inserted AS (
        INSERT INTO users (login, full_name, email)
        SELECT batch_prefix || 'user_' || n,
               'Тестовый пользователь ' || n,
               batch_prefix || 'user_' || n || '@example.org'
        FROM generate_series(1, user_count) AS gs(n)
        RETURNING user_id
    )
    SELECT array_agg(user_id ORDER BY user_id) INTO user_ids
    FROM inserted;

    -- Создаём секцию и place_count мест в коворкинге
    INSERT INTO coworking_sections (name)
    VALUES (batch_prefix || 'section')
    RETURNING section_id INTO new_section_id;

    WITH inserted AS (
        INSERT INTO coworking_places (name, section_id)
        SELECT 'Место ' || n, new_section_id
        FROM generate_series(1, place_count) AS gs(n)
        RETURNING place_id
    )
    SELECT array_agg(place_id ORDER BY place_id) INTO place_ids
    FROM inserted;

    -- Создаём тариф, его цену и назначение тарифа секции.
    INSERT INTO tariff_plans (name)
    VALUES (batch_prefix || 'tariff')
    RETURNING tariff_plan_id INTO new_tariff_id;

    INSERT INTO tariff_prices (tariff_plan_id, price, price_unit, valid_from, assigned_by)
    VALUES (new_tariff_id, 150.00, 'hour', first_slot, user_ids[1])
    RETURNING tariff_price_id INTO new_price_id;

    INSERT INTO section_tariff_assignments (tariff_plan_id, section_id, starts_at, assigned_by)
    VALUES (new_tariff_id, new_section_id, first_slot, user_ids[1]);

    -- каждое место из place_ids бронируется каждый час случайным пользователем из user_ids
    WITH slots AS (
        SELECT n,
               place_ids[n % place_count + 1] AS place_id,
               first_slot
                   + (n / place_count / 8) * INTERVAL '24 hours'
                   + (n / place_count % 8) * INTERVAL '1 hour' AS starts_at
        FROM generate_series(0, booking_count - 1) AS gs(n)
    )
    INSERT INTO bookings (user_id, place_id, starts_at, ends_at, status, tariff_price_id)
    SELECT user_ids[floor(random() * user_count)::INTEGER + 1],
           place_id,
           starts_at,
           starts_at + INTERVAL '1 hour',
           CASE
               WHEN n % 17 = 0 THEN 'cancelled'
               WHEN n % 11 = 0 THEN 'pending_payment'
               ELSE 'confirmed'
           END,
           new_price_id
    FROM slots;

    GET DIAGNOSTICS inserted_count = ROW_COUNT;
    RAISE NOTICE 'Добавлено бронирований: %', inserted_count;
END $$;

-- Обновляем статистику для планировщика запросов.
ANALYZE bookings;
ANALYZE users;
ANALYZE coworking_places;

SELECT count(*) AS total_bookings FROM bookings;

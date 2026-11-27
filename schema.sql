-- Table for sensor readings. Run once, against the "iot" database:
--   psql -U postgres -d iot -f schema.sql
-- Safe to run again: nothing is created twice.

CREATE TABLE IF NOT EXISTS readings (
    id           BIGSERIAL    PRIMARY KEY,
    device_id    TEXT         NOT NULL,              -- from the MQTT topic: sensors/<device_id>/data
    temperature  REAL         NOT NULL,              -- °C
    humidity     REAL         NOT NULL,              -- % relative humidity
    heat_index   REAL,                               -- "feels like" °C, optional in the payload
    recorded_at  TIMESTAMPTZ  NOT NULL DEFAULT now() -- set by the database when the row is inserted
);

-- The dashboard will ask "readings for device X in the last N hours", so index exactly that.
CREATE INDEX IF NOT EXISTS readings_device_time
    ON readings (device_id, recorded_at DESC);

-- Which room each ESP32 is in. The dashboard sets it (api.py: POST /api/devices/room).
-- room_id is NULL for a board that has no room yet: the dashboard lists it under "New boards".
-- UNIQUE: at most one board per room. Room ids (G01, F03, ...) are the ones in dashboard/index.html.
CREATE TABLE IF NOT EXISTS devices (
    device_id   TEXT         PRIMARY KEY,
    room_id     TEXT         UNIQUE,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- The first board starts in the living room. Only once: if esp32-room1 already has a row (it was
-- moved or taken out) or G01 already has a board, nothing happens.
INSERT INTO devices (device_id, room_id) VALUES ('esp32-room1', 'G01') ON CONFLICT DO NOTHING;

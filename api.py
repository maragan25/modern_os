"""HTTP API for the dashboard. Uses only Python's standard library plus psycopg
(already needed by subscriber.py), so it adds no new dependency.

The dashboard runs in a browser, and a browser cannot talk to PostgreSQL directly.
This small program sits in between: the browser asks it a question over HTTP, it asks
the database, and it answers in JSON.

It only READS the `readings` table. Saving readings is still subscriber.py's job, so
the data keeps being saved even if this program is stopped. The one thing it writes is
the `devices` table: which room each board is in, chosen on the dashboard.
When it starts it runs schema.sql (safe to run again), so that table is created by itself.

It also serves the dashboard itself, so the page and its data come from one address.

Run (same PGPASSWORD as for subscriber.py):
    python api.py
Open the dashboard:
    http://localhost:8000              (on this computer)
    http://<this-computer's-ip>:8000   (from a phone or laptop on the same network)
Try the API:
    http://localhost:8000/api/devices
    http://localhost:8000/api/history?device=esp32-room1&range=24h
    POST http://localhost:8000/api/devices/room   {"device": "esp32-a1b2c3", "room": "A07-02"}
         ("room": null takes the board out of its room)
"""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg

# Same database settings as subscriber.py. The password is not here: psycopg reads
# the PGPASSWORD environment variable by itself.
DB_DSN = os.environ.get("IOT_DB_DSN", "host=localhost port=5432 dbname=iot user=postgres")
# 0.0.0.0 = other devices on the network can open the dashboard too (Windows still asks the
# firewall: port 8000 must be in the "Mosquitto" rule, see README step 2). Set IOT_API_HOST=127.0.0.1
# to allow only this computer.
HOST = os.environ.get("IOT_API_HOST", "0.0.0.0")
PORT = int(os.environ.get("IOT_API_PORT", "8000"))
DASHBOARD_DIR = Path(__file__).resolve().parent / "dashboard"
SCHEMA_FILE = Path(__file__).resolve().parent / "schema.sql"
DEVICE_ID = re.compile(r"[\w.-]{1,64}")   # what can appear in sensors/<device_id>/data
ROOM_ID = re.compile(r"[A-Za-z0-9-]{1,16}")   # room ids as in dashboard/index.html: A07-02, A07-24B, ...
FILE_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}

# range -> (how far back to look, size of one bucket). Each gives a few hundred points:
# 60, 288 and 168, which is a good size to draw as a line.
RANGES = {
    "1h":  ("1 hour",   "1 minute"),
    "24h": ("24 hours", "5 minutes"),
    "7d":  ("7 days",   "1 hour"),
}


class BadRequest(Exception):
    """The request itself is wrong (missing or unknown parameter): answered with HTTP 400."""


class Conflict(Exception):
    """The request is fine but clashes with what is saved (room already taken): HTTP 409."""


schema_ready = False


def ensure_schema(conn):
    """Runs schema.sql once per start of this program. Everything in it is IF NOT EXISTS /
    ON CONFLICT DO NOTHING, so on a database that already has the tables nothing changes;
    on an older one it adds the devices table. If the database is down, the next request tries again."""
    global schema_ready
    if not schema_ready:
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.commit()
        schema_ready = True


def get_devices(params):
    """Every device the database knows (it saved a reading, or it has a room), with the time of its
    last reading (null if none is left) and its room (null = no room yet)."""
    with psycopg.connect(DB_DSN) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            """
            SELECT device_id, r.last_seen, d.room_id
            FROM (SELECT device_id FROM readings UNION SELECT device_id FROM devices) AS ids
            LEFT JOIN (SELECT device_id, max(recorded_at) AS last_seen
                       FROM readings GROUP BY device_id) AS r USING (device_id)
            LEFT JOIN devices AS d USING (device_id)
            ORDER BY device_id
            """
        ).fetchall()
    # isoformat() turns the timestamp into text such as 2026-11-04T12:30:00+00:00,
    # which JSON can carry and the browser's Date() can read back.
    return [{"device": device_id, "last_seen": last_seen and last_seen.isoformat(), "room": room}
            for device_id, last_seen, room in rows]


def set_room(body):
    """Puts a board in a room ({"device": ..., "room": "A07-02"}) or takes it out ("room": null).
    A room holds one board: a room that already has another one is refused with 409."""
    device, room = body.get("device"), body.get("room")
    if not isinstance(device, str) or not DEVICE_ID.fullmatch(device):
        raise BadRequest("device must be a device id such as esp32-a1b2c3")
    if room is not None and (not isinstance(room, str) or not ROOM_ID.fullmatch(room)):
        raise BadRequest("room must be a room id such as A07-02, or null")
    with psycopg.connect(DB_DSN) as conn:
        ensure_schema(conn)
        try:
            conn.execute(
                """
                INSERT INTO devices (device_id, room_id) VALUES (%s, %s)
                ON CONFLICT (device_id) DO UPDATE SET room_id = EXCLUDED.room_id, updated_at = now()
                """,
                (device, room),
            )
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            other = conn.execute("SELECT device_id FROM devices WHERE room_id = %s", (room,)).fetchone()
            raise Conflict(f"room {room} already has a board ({other[0] if other else 'another one'})")
    return {"device": device, "room": room}


def get_history(params):
    """Averaged readings of one device: one point per time bucket, with min and max.

    A bucket with no readings (the ESP32 was off) is simply left out, so a gap in the
    data shows up as a gap between two points.
    """
    device = params.get("device", [""])[0]
    rng = params.get("range", [""])[0]
    if not device:
        raise BadRequest("missing parameter: device")
    if rng not in RANGES:
        raise BadRequest(f"range must be one of: {', '.join(RANGES)}")
    look_back, bucket = RANGES[rng]

    # look_back and bucket come from the RANGES table above, never from the request,
    # and device is passed as a parameter (%s), so nothing the browser sends is ever
    # pasted into the SQL text.
    with psycopg.connect(DB_DSN) as conn:
        rows = conn.execute(
            """
            SELECT date_bin(%(bucket)s::interval, recorded_at, TIMESTAMPTZ '2000-01-01') AS t,
                   count(*),
                   avg(temperature), min(temperature), max(temperature),
                   avg(humidity),    min(humidity),    max(humidity)
            FROM readings
            WHERE device_id = %(device)s
              AND recorded_at > now() - %(look_back)s::interval
            GROUP BY t
            ORDER BY t
            """,
            {"bucket": bucket, "look_back": look_back, "device": device},
        ).fetchall()

    def stats(avg, lo, hi):
        # REAL columns come back as 24.299999..., so round to the one decimal the sensor has
        return {"avg": round(avg, 1), "min": round(lo, 1), "max": round(hi, 1)}

    return {
        "device": device,
        "range": rng,
        "bucket": bucket,
        "points": [
            {"t": t.isoformat(), "n": n,
             "temperature": stats(*temp), "humidity": stats(*hum)}
            for t, n, *rest in rows
            for temp, hum in [(rest[0:3], rest[3:6])]
        ],
    }


# URL path -> function that produces the answer. New endpoints are added here.
ROUTES = {
    "/api/devices": get_devices,
    "/api/history": get_history,
}
# Requests that change something. They get the JSON body instead of the query string.
POST_ROUTES = {
    "/api/devices/room": set_room,
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        route = ROUTES.get(url.path)
        if route is None:
            return self.send_file(url.path)
        self.answer(route, parse_qs(url.query))

    def do_POST(self):
        route = POST_ROUTES.get(urlparse(self.path).path)
        if route is None:
            return self.send_json(404, {"error": "not found"})
        if not self.origin_ok():
            return self.send_json(403, {"error": "changes are only accepted from the dashboard itself"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:   # also covers bad JSON (json.JSONDecodeError is a ValueError)
            return self.send_json(400, {"error": "expected a small JSON object as the body"})
        self.answer(route, body)

    def do_OPTIONS(self):
        # A browser asks this first ("may I POST JSON?") when the dashboard is opened as a file.
        self.send_response(204 if self.origin_ok() else 403)
        self.send_cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def origin_ok(self):
        """Changes may come from the dashboard served by this program, from the dashboard opened as a
        file (the browser then says Origin: null), or from a tool such as curl (no Origin). Any other
        web page the person happens to have open must not be able to move boards around."""
        origin = self.headers.get("Origin")
        return origin in (None, "null") or urlparse(origin).netloc == self.headers.get("Host")

    def answer(self, route, arg):
        try:
            self.send_json(200, route(arg))
        except BadRequest as e:
            self.send_json(400, {"error": str(e)})
        except Conflict as e:
            self.send_json(409, {"error": str(e)})
        except psycopg.OperationalError as e:
            # Database down or wrong password: say so instead of crashing.
            self.send_json(503, {"error": f"database unavailable: {str(e).strip()}"})
        except psycopg.Error as e:
            # Any other database problem (e.g. the readings table does not exist yet)
            self.send_json(500, {"error": f"database error: {str(e).strip()}"})

    def send_file(self, path):
        """The dashboard's own files. Only files directly inside dashboard/ are served,
        so a request like /../api.py cannot read anything else on this computer."""
        if path == "/favicon.ico":           # browsers ask for a tab icon; there is none
            self.send_response(204)
            self.end_headers()
            return
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        file = (DASHBOARD_DIR / name).resolve()
        if file.parent != DASHBOARD_DIR or not file.is_file():
            return self.send_json(404, {"error": "not found"})
        body = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", FILE_TYPES.get(file.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_cors()
        self.end_headers()
        self.wfile.write(body)

    def send_cors(self):
        # Opened through this server, the dashboard reads the API from its own address. If it
        # is opened as a file instead (file:///.../index.html), browsers refuse to let it read
        # answers from another address unless the answer says it is allowed. "*" = any page
        # may read it; fine for readings. Changes are checked separately (origin_ok).
        self.send_header("Access-Control-Allow-Origin", "*")


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        raise SystemExit(f"Could not listen on port {PORT}: {e}\nIs api.py already running in another window?")
    try:
        with psycopg.connect(DB_DSN) as conn:
            ensure_schema(conn)
        print("Database ready (schema.sql checked)")
    except psycopg.Error as e:
        print(f"Database not reachable yet, will try again on the first request: {str(e).strip()}")
    print(f"Dashboard: http://localhost:{PORT}   API: http://localhost:{PORT}/api/devices  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")

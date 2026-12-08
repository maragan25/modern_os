# Erin Su Öz 230504010
# Ömer Altan Ünal 230504052

"""MQTT -> PostgreSQL bridge.

Subscribes to sensors/<device_id>/data and stores one reading per device every
SAVE_EVERY_S seconds (100 by default) in the `readings` table of the `iot` database.
The ESP32s keep sending a reading every 5 seconds for the live dashboard; the ones
between two saves are not stored.

Change the interval without editing anything:
    python subscriber.py --every 30        (seconds; 0 = store every reading)
    set IOT_SAVE_EVERY_S=30                (environment variable, same meaning)
or change DEFAULT_SAVE_EVERY_S below. The command-line option wins over the variable.

After each saved row it publishes a short message to sensors/<device_id>/saved.
The ESP32 listens on that topic and blinks its LED once, so the light means
"the database really saved this reading".

Once a day (and when it starts) it deletes readings older than KEEP_DAYS (7 days),
so the database does not keep growing. The dashboard never shows more than 7 days.

Expected payload (JSON):
    {"temperature": 23.4, "humidity": 45.1, "heat_index": 23.1}
"""

import argparse
import json
import os
import threading
import time
from datetime import datetime

import paho.mqtt.client as mqtt
import psycopg

import dbconfig   # database login: db_settings.py (see dbconfig.py)

MQTT_HOST = "localhost"
MQTT_PORT = 1883
MQTT_TOPIC = "sensors/+/data"

DEFAULT_SAVE_EVERY_S = 100   # one row per device every 100 seconds (about 860 rows a day per device)


def save_interval():
    """Seconds between two saved rows of one device: --every, else IOT_SAVE_EVERY_S, else the default."""
    ap = argparse.ArgumentParser(description="MQTT -> PostgreSQL bridge")
    ap.add_argument("--every", metavar="SECONDS",
                    help=f"store one reading per device every SECONDS (default {DEFAULT_SAVE_EVERY_S}; 0 = every reading)")
    args = ap.parse_args()
    raw = args.every if args.every is not None else os.environ.get("IOT_SAVE_EVERY_S", str(DEFAULT_SAVE_EVERY_S))
    source = "--every" if args.every is not None else "IOT_SAVE_EVERY_S"
    try:
        seconds = int(raw)
        if seconds < 0:
            raise ValueError
    except ValueError:
        raise SystemExit(f"{source} must be a whole number of seconds, 0 or more (got {raw!r}).")
    return seconds


SAVE_EVERY_S = save_interval()

# Readings older than this are deleted, once a day. Override with IOT_KEEP_DAYS.
KEEP_DAYS = int(os.environ.get("IOT_KEEP_DAYS", 7))
CLEANUP_EVERY_S = 24 * 60 * 60

# The database login (user, password) is in db_settings.py: copy db_settings.example.py to
# db_settings.py and fill it in. PGPASSWORD still works when DB_PASSWORD is empty.
# (On Erin's Mac the old value "dbname=iot" works: set IOT_DB_DSN=dbname=iot)
DB_DSN = dbconfig.DSN

try:
    db = dbconfig.connect(autocommit=True)
except psycopg.OperationalError as e:
    hint = ("No password was found: fill in DB_PASSWORD in db_settings.py (or run start.py, which asks for it)."
            if dbconfig.PASSWORD is None else
            f"The password used came from {dbconfig.PASSWORD_SOURCE}. Is it the right one, and is PostgreSQL running?")
    raise SystemExit(f"Could not connect to PostgreSQL ({DB_DSN}):\n{e}\n{hint}")
print(f"Connected to PostgreSQL ({DB_DSN})")

def delete_old_readings():
    """Runs in its own thread: now, then once a day. It uses its own short connection,
    because the MQTT callbacks use `db` and a connection must not be shared by two threads."""
    while True:
        try:
            with dbconfig.connect(autocommit=True) as conn:
                deleted = conn.execute(
                    "DELETE FROM readings WHERE recorded_at < now() - make_interval(days => %s)",
                    (KEEP_DAYS,),
                ).rowcount
            now = datetime.now().strftime("%H:%M:%S")
            print(f"[{now}] clean-up: deleted {deleted} reading(s) older than {KEEP_DAYS} days")
        except psycopg.Error as e:
            print(f"Clean-up failed, trying again in a day: {e}")
        time.sleep(CLEANUP_EVERY_S)


threading.Thread(target=delete_old_readings, daemon=True).start()

# device id -> time.monotonic() of its last saved reading (kept in memory only,
# so the first reading after this program starts is always saved)
last_saved = {}


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"Could not connect to MQTT broker: {reason_code}")
        return
    print(f"Connected to MQTT broker at {MQTT_HOST}:{MQTT_PORT}")
    client.subscribe(MQTT_TOPIC)
    every = f"one reading per device every {SAVE_EVERY_S} s" if SAVE_EVERY_S else "every reading"
    print(f"Listening on '{MQTT_TOPIC}', saving {every} ... (Ctrl+C to stop)\n")


def on_message(client, userdata, msg):
    device_id = msg.topic.split("/")[1]
    try:
        data = json.loads(msg.payload)
        temperature = float(data["temperature"])
        humidity = float(data["humidity"])
        heat_index = data.get("heat_index")
    except (ValueError, KeyError, TypeError) as e:
        print(f"Skipped bad message on {msg.topic}: {msg.payload!r} ({e})")
        return

    now_s = time.monotonic()
    if device_id in last_saved and now_s - last_saved[device_id] < SAVE_EVERY_S:
        return   # saved one recently: this reading is only for the live dashboard

    db.execute(
        "INSERT INTO readings (device_id, temperature, humidity, heat_index) "
        "VALUES (%s, %s, %s, %s)",
        (device_id, temperature, humidity, heat_index),
    )
    last_saved[device_id] = now_s   # only after the INSERT worked, so a failed save is retried on the next reading
    now = datetime.now().strftime("%H:%M:%S")
    print(f"[{now}] {device_id}: {temperature:.1f} °C, {humidity:.1f} % -> saved")

    # Tell the device (its LED blinks once). Not retained: an old confirmation must not replay on reconnect.
    client.publish(f"sensors/{device_id}/saved", "saved", qos=0, retain=False)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="db-subscriber")
client.on_connect = on_connect
client.on_message = on_message
client.connect(MQTT_HOST, MQTT_PORT)

try:
    client.loop_forever()
except KeyboardInterrupt:
    print("\nStopped.")
finally:
    db.close()

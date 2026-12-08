# Erin Su Öz 230504010
# Ömer Altan Ünal 230504052

"""Where the database login comes from: one place for subscriber.py, api.py and start.py.

Put the login in db_settings.py (copy db_settings.example.py to db_settings.py; that file stays on your
computer and is not committed to git):

    DB_USER     = "postgres"
    DB_PASSWORD = "the-password"

Everything else has a default: host localhost, port 5432, database iot.

Where the password is taken from, first match wins:
  1. IOT_DB_PASSWORD   environment variable (start.py sets it for the programs it starts)
  2. DB_PASSWORD       in db_settings.py
  3. PGPASSWORD        environment variable (the standard PostgreSQL one)
If none is set, start.py asks for it in the terminal; subscriber.py and api.py stop with a message.

IOT_DB_DSN (environment variable) still replaces host/port/database/user completely, e.g.
    IOT_DB_DSN="host=localhost port=5433 dbname=iot user=someone"
"""

import os
import re
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "db_settings.py"
EXAMPLE_FILE = HERE / "db_settings.example.py"


def _read_settings():
    if not SETTINGS_FILE.exists():
        return {}
    try:
        return runpy.run_path(str(SETTINGS_FILE))
    except Exception as e:   # noqa: BLE001 - a typo in the settings file must give a readable message
        raise SystemExit(f"Cannot read {SETTINGS_FILE.name}: {type(e).__name__}: {e}")


def _quote(value):
    """A value of a libpq connection string: quoted only when it has to be."""
    value = str(value)
    return value if re.fullmatch(r"[\w.\-]+", value) else "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


_s = _read_settings()
HOST = str(_s.get("DB_HOST") or "localhost")
PORT = int(_s.get("DB_PORT") or 5432)
NAME = str(_s.get("DB_NAME") or "iot")
USER = str(_s.get("DB_USER") or "postgres")

if os.environ.get("IOT_DB_DSN"):
    DSN, DSN_SOURCE = os.environ["IOT_DB_DSN"], "the IOT_DB_DSN environment variable"
else:
    DSN = f"host={_quote(HOST)} port={PORT} dbname={_quote(NAME)} user={_quote(USER)}"
    DSN_SOURCE = SETTINGS_FILE.name if SETTINGS_FILE.exists() else "the defaults"

if os.environ.get("IOT_DB_PASSWORD"):
    PASSWORD, PASSWORD_SOURCE = os.environ["IOT_DB_PASSWORD"], "start.py"
elif _s.get("DB_PASSWORD"):
    PASSWORD, PASSWORD_SOURCE = str(_s["DB_PASSWORD"]), SETTINGS_FILE.name
elif os.environ.get("PGPASSWORD"):
    PASSWORD, PASSWORD_SOURCE = os.environ["PGPASSWORD"], "the PGPASSWORD environment variable"
else:
    PASSWORD, PASSWORD_SOURCE = None, None


def connect(**kwargs):
    """psycopg.connect with our DSN and password (password=None: libpq may still find ~/.pgpass)."""
    import psycopg
    return psycopg.connect(DSN, password=PASSWORD, **kwargs)


def describe():
    """One line for the screen (never contains the password)."""
    return (f"login: {DSN} (from {DSN_SOURCE}); password: "
            + (f"from {PASSWORD_SOURCE}" if PASSWORD is not None else "not set yet"))

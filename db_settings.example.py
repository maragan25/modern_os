# Erin Su Öz 230504010
# Ömer Altan Ünal 230504052

# Database login for subscriber.py, api.py and start.py.
#
# Copy this file to db_settings.py and fill it in:
#     cp db_settings.example.py db_settings.py          (Windows: copy db_settings.example.py db_settings.py)
#
# db_settings.py is listed in .gitignore, so the password is never committed or pushed.
# Never put the password in this example file (this one IS committed).
# On Ubuntu, also make it readable only by you:   chmod 600 db_settings.py

DB_USER = "postgres"       # the PostgreSQL user
DB_PASSWORD = ""           # its password. Empty: start.py asks for it each time (or uses PGPASSWORD)

# Rarely needed; the defaults are fine when PostgreSQL runs on this same computer:
# DB_HOST = "localhost"
# DB_PORT = 5432
# DB_NAME = "iot"

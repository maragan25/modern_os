# ESP32 Temperature & Humidity – MQTT + Database + Dashboard

Erin Su Öz 230504010  
Ömer Altan Ünal 230504052

```
                                  ┌─ (WebSockets, port 9001) ──► dashboard  (live values)
ESP32 + DHT11 ──MQTT (port 1883)──► Mosquitto ─┤
                                  └─ subscriber.py ──► PostgreSQL (iot)  ──► api.py ──► dashboard  (history)
```

Each ESP32 reads its DHT11 every 5 seconds and publishes the reading over MQTT. Mosquitto (the broker) passes
it to the dashboard for the live view, and `subscriber.py` stores one reading per board every 100 seconds in
PostgreSQL for the history, which `api.py` serves to the dashboard.

**The short version.** Do the one-time setup (steps 1–5) once on each computer. After that, every day:

| Windows | Ubuntu / Linux |
|---|---|
| `start.bat` | `.venv/bin/python start.py` |

Both run the same script, `start.py`. It checks that everything is in order, starts what is not running, and
starts the subscriber and the API (Windows: as tabs of one window, Ubuntu: as tmux windows). Step 6 explains
what it does and how to read what it tells you.

Every step below has a **Windows** part and an **Ubuntu** part: do the one for your computer.
Windows commands are for cmd, Ubuntu commands for a terminal. (macOS notes are at the end.)

## What you need

- **Mosquitto** (the MQTT broker), **PostgreSQL**, **Python 3**, and the **Arduino IDE** with the ESP32 board
  package (the Arduino IDE only on the computer you upload from)
- ESP32 boards with a DHT11, and a **2.4 GHz** Wi-Fi network that the boards and the computer running the
  broker share
- **Windows:** Windows Terminal is recommended, so `start.bat` can open its tabs in one window
- **Ubuntu:** install everything in one go (`tmux` lets `start.py` show the subscriber and API as windows):
  ```
  sudo apt update
  sudo apt install -y mosquitto mosquitto-clients postgresql python3-venv python3-pip tmux git
  ```
  Mosquitto and PostgreSQL start by themselves at boot after this.

## One-time setup

### 1. Mosquitto configuration

By default Mosquitto only accepts connections from the same computer, and has no WebSocket port. Add these
lines:

```
listener 1883
allow_anonymous true

listener 9001
protocol websockets
```

- `listener 1883` — plain MQTT, used by the ESP32 and `subscriber.py`. Do not add an address to this line: with
  one (for example `listener 1883 127.0.0.1`) the ESP32 can never connect.
- `allow_anonymous true` — no username/password (fine on a home network; do not use on a public one).
- `listener 9001` + `protocol websockets` — the dashboard runs in a browser, and browsers can only
  speak MQTT over WebSockets. `protocol` must be on its own line, directly under its `listener`.

**Windows:** open `C:\Program Files\Mosquitto\mosquitto.conf` in Notepad **as administrator** (otherwise it
cannot be saved) and add the lines at the end. Restart the service afterwards (`net stop mosquitto`, then
`net start mosquitto` in an administrator cmd).

**Ubuntu:** do not edit the main file; put the lines in their own file, which Mosquitto reads automatically:

```
sudo nano /etc/mosquitto/conf.d/iot.conf        # paste the lines above, save with Ctrl+O, leave with Ctrl+X
sudo systemctl restart mosquitto
```

### 2. Firewall (allow the ESP32 to reach the broker)

**Why:** the ESP32 is a different device that connects *into* this computer. A firewall blocks incoming
connections to ports it has not been told to allow, so without a rule the ESP32 prints `failed (state -2)` and
never connects. Port 1883 is needed for the ESP32. Ports 9001 (live data) and 8000 (the dashboard and its
history, from `api.py`) are only needed if the dashboard is opened from *another* device.

**Windows:** the rule is limited to **Private** networks so the ports stay closed on public Wi-Fi.

1. Make sure the Wi-Fi network is set to **Private**: *Settings → Network & internet → Wi-Fi →
   your network → Network profile type → Private*.
2. Add the rule, either:
   - **PowerShell as administrator, one command:**
     ```
     New-NetFirewallRule -DisplayName "Mosquitto" -Direction Inbound -Protocol TCP -LocalPort 1883,9001,8000 -Action Allow -Profile Private
     ```
   - **or in the GUI:** *Windows Defender Firewall with Advanced Security → Inbound Rules → New Rule…
     → Port → TCP → Specific local ports: `1883, 9001, 8000` → Allow the connection →* tick **only Private**
     *→ name it "Mosquitto"*.

**Ubuntu:** a fresh Ubuntu has its firewall (`ufw`) switched off, and then there is nothing to do. Check:

```
sudo ufw status
```

If it says `Status: active`, open the three ports:

```
sudo ufw allow 1883/tcp
sudo ufw allow 9001/tcp
sudo ufw allow 8000/tcp
```

(To be stricter, allow only your own network, e.g. `sudo ufw allow from 192.168.0.0/16 to any port 1883 proto tcp`,
and the same for the other ports.) On a server at a hosting provider, their web console has a second firewall:
open the same ports there.

### 3. Python environment

Inside this project folder, once.

**Windows:**

```
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

**Ubuntu:**

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`requirements.txt` lists `paho-mqtt` and `psycopg[binary]`. The start script uses this `.venv` by itself
(`start.bat` on Windows; on Ubuntu you run `.venv/bin/python start.py`), so there is nothing to activate.
Do not copy or commit `.venv`: it contains paths to the computer that created it, so create a new one on each
computer. (If `python3 -m venv` complains on Ubuntu: `sudo apt install python3-venv`.)

### 4. The database

The data lives in PostgreSQL's own data folder, not in this project folder, so a new computer starts with no
database and needs three things once: a password for the `postgres` user (the default database user of this
project), the database `iot`, and its tables (`schema.sql`).

**Windows:** the installer asked for the `postgres` password. Start PostgreSQL if it is not running
(administrator cmd: `net start postgresql-x64-18`, with your version number).

**Ubuntu:** the fresh `postgres` user has no password, and over the network (which is how our programs connect)
a password is required. Set one:

```
sudo -u postgres psql -c "ALTER USER postgres PASSWORD 'choose-a-password';"
```

Remember it: it goes into `db_settings.py` below. (`psql -U postgres` on its own fails with *"Peer
authentication failed"*: that is the other kind of login, which wants a *Linux* user called postgres. Use
`sudo -u postgres psql` for a shell as the database owner, or `psql -h localhost -U postgres -d iot` to log in
with the password.)

**Tell the programs the login: `db_settings.py`.** `start.py`, `subscriber.py` and `api.py` read the database user
and password from one file, `db_settings.py`, in the project folder. The first time you run the start script it
creates that file for you (or copy it yourself: `copy db_settings.example.py db_settings.py` on Windows,
`cp db_settings.example.py db_settings.py` on Ubuntu). Open it and fill in the two lines:

```python
DB_USER = "postgres"
DB_PASSWORD = "the-password"
```

- It stays on your computer: `db_settings.py` is in `.gitignore`, so the password is never committed or pushed.
  Never write the password into `db_settings.example.py`, which *is* committed. On Ubuntu also run
  `chmod 600 db_settings.py` so only you can read it (the script does this when it creates the file).
- Leave `DB_PASSWORD` empty if you prefer to type it: the start script then asks each time. The programs it starts
  get the password from it, so you never need to export anything.
- This replaces setting `PGPASSWORD` in the terminal. That still works when `DB_PASSWORD` is empty, but it is
  easy to get wrong: a variable set without `export`, or only for a single command (`PGPASSWORD=x env`), is gone
  by the time `subscriber.py` runs and gives `no password supplied`. Check with
  `python3 -c "import os; print(os.environ.get('PGPASSWORD'))"` in the same terminal if you ever doubt it.
- `DB_HOST`, `DB_PORT` and `DB_NAME` are in the file too, commented out: the defaults (`localhost`, `5432`, `iot`)
  are right when PostgreSQL runs on the same computer.

**Then, on both:** nothing else is needed by hand. If the database or the tables are missing, **the start
script asks whether to create them and does it** (it needs the login above, and uses `schema.sql`). To do it
yourself instead:

| Windows (from `C:\Program Files\PostgreSQL\18\bin`) | Ubuntu |
|---|---|
| `psql -U postgres -c "CREATE DATABASE iot;"` | `sudo -u postgres createdb iot` |
| `psql -U postgres -d iot -f "<project folder>\schema.sql"` | `sudo -u postgres psql -d iot < schema.sql` |

`schema.sql` is safe to run again: it never creates anything twice. (`api.py` also runs it when it starts, so
tables added later appear without any extra step.)

<details>
<summary>Windows: if <code>psql</code> says "Connection refused" and the service does not exist</summary>

The installer sometimes fails to create the database folder (seen on Turkish-language Windows).
Create it by hand in an administrator cmd, from `C:\Program Files\PostgreSQL\18\bin`:

```
mkdir C:\pgdata
initdb -D C:\pgdata -U postgres -W -E UTF8 --locale=C --auth=scram-sha-256
icacls C:\pgdata /grant "NT AUTHORITY\NetworkService":(OI)(CI)F
pg_ctl register -N postgresql-x64-18 -D C:\pgdata -S auto
net start postgresql-x64-18
```
</details>

### 5. The ESP32

(This is done on the computer with the Arduino IDE, which does not have to be the one running the broker.)
Sketch: `esp32_mqtt/esp32_mqtt.ino`. In the Arduino IDE install the libraries **PubSubClient**
(Nick O'Leary), **DHT sensor library** (Adafruit) and **Adafruit Unified Sensor**.
Pick the board you actually have (e.g. *ESP32 Dev Module*, or *ESP32S3 Dev Module* for an ESP32-S3),
otherwise the status LED stays dark. On Ubuntu, if the port is greyed out or "permission denied":
`sudo usermod -aG dialout $USER`, then log out and in again.

**Create `config.h` first.** The Wi-Fi name, Wi-Fi password and broker IP are not in the sketch: they are
read from `esp32_mqtt/config.h`, which is not in the repository (it is listed in `.gitignore`). Without it
the sketch stops with `Missing config.h`. Copy the template in the same folder:

```
cd esp32_mqtt
copy config.example.h config.h          (Windows)
cp config.example.h config.h            (Ubuntu / macOS)
```

Open `config.h` and fill in:

```cpp
const char* WIFI_SSID     = "YOUR_WIFI_NAME";        // 2.4 GHz network only
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* MQTT_HOST     = "192.168.x.x";           // IPv4 of the computer running Mosquitto
```

`MQTT_HOST` is the IPv4 address of the broker computer on the Wi-Fi network (Windows: `ipconfig`, Ubuntu:
`hostname -I`). A router can hand out a new address after a restart; the start script compares it with the real
one every time and offers to fix it. Reopen the sketch in the Arduino IDE: `config.h` should appear as a second
tab next to `esp32_mqtt.ino`. At the top of the sketch itself set `DHTPIN` (4) and `DHTTYPE` (DHT11).

Then **Upload** (hold the **IO0** button while it says "Connecting…"). The values are stored inside the
board's program, so after changing `config.h` the sketch must be uploaded again. The EN button only restarts
the board. Never commit `config.h` or share it: it contains the real Wi-Fi password.

Wiring (DHT11 module): `S` → GPIO 4, middle pin → 3V3, other end → GND. Never use GPIO 0 for the data pin.

**Device ID:** every board makes its own id from its hardware address, e.g. `esp32-a1b2c3`, so the same
sketch can be uploaded to every ESP32. The serial monitor prints it at start-up (`Device ID: ...`). To choose
it yourself, add `#define DEVICE_ID "esp32-room1"` to `config.h` (every board needs a different one: two boards
with the same id knock each other off the broker). The board that already saved readings as `A7-27` keeps that
name with `#define DEVICE_ID "A7-27"`, so its history stays together.

**Status LED:** the board's own LED. (The red light that is always on is the power LED; the sketch cannot
change it.)

| LED (plain blue LED / color dot) | Meaning |
|---|---|
| slow blink / blue blink | connecting to Wi-Fi and the broker |
| solid on / solid red | an attempt failed; it keeps retrying (the Serial Monitor says why) |
| fast flashing for 3 s / green flashing | Wi-Fi and MQTT connected |
| one short blink / one white blink | `subscriber.py` saved a reading in the database (every 100 seconds) |

After the 3 seconds the two kinds of board differ. The classic ESP32 DevKit only has a blue LED, so it goes
**off**. Boards with a color dot (ESP32-S3 / C3 / C6 DevKits) show how the room is: green = comfortable,
yellow = a little outside, red = far outside or the sensor failed. The save blink only appears while
`subscriber.py` is running. Two options for `config.h` if the LED misbehaves:

- the dot on an ESP32-S3 DevKitC-1 v1.1 stays dark: add `#define STATUS_RGB_PIN 38`
- the blue LED is lit all the time and goes dark for a moment where it should blink (it is wired the other way
  round): add `#define STATUS_LED_INVERTED`

## 6. Starting everything (every day)

| Windows | Ubuntu / Linux |
|---|---|
| double-click **`start.bat`**, or type `start.bat` in cmd inside the project folder | `.venv/bin/python start.py` inside the project folder |

It does these checks, in this order, and tells you in plain words what is wrong when something is:

1. the Python packages are installed (in `.venv`)
2. `MQTT_HOST` in `esp32_mqtt/config.h` is really this computer's address (it offers to fix it)
3. the Mosquitto and PostgreSQL services run, and starts them if not (Windows asks for administrator
   permission for just that step, Ubuntu asks for your `sudo` password)
4. nothing else holds ports 1883 / 9001, Mosquitto does not listen on this computer only, there is no second
   Mosquitto, the Mosquitto settings have the listeners, and the firewall lets port 1883 in (Windows: the rule
   covers your Wi-Fi's profile; Ubuntu: `ufw` is off or has the rule)
5. the database login works, and **the tables are the ones `schema.sql` describes**. It prints which user and where
   the password comes from (never the password itself). The password is taken from `db_settings.py` (or
   `PGPASSWORD`); if there is none, **it asks for it** (3 tries, never saved). Then it looks at the database:
   - missing database, table or index: it asks `y/n` and adds them from `schema.sql`; nothing is deleted
   - tables that exist but **differ** from `schema.sql` (a column missing or of another type, a board allowed in
     two rooms, …): it lists the differences and offers to **delete both tables and create them again**. That
     erases every stored reading and room assignment, so `-y` does *not* answer this question: you must type `y`.
     Answer `n` to keep the data and fix the tables by hand. With `--check` it only reports
6. the broker answers on both 1883 and 9001

If nothing is marked **[FAIL]**, it starts `subscriber.py` and `api.py`, waits a few seconds and lists which
boards are sending and whether the API answers, then prints the dashboard address. A second subscriber is never
started: two would store every reading twice.

```
[ OK ]  checked and fine          [WARN]  works, but look at it          [FAIL]  must be fixed first
```

**Where the two programs run.** Windows: in two tabs of Windows Terminal (Ctrl+C in a tab stops that program).
Ubuntu: in a tmux session called `iot`, so they keep running when you close the terminal or the SSH connection:

```
tmux attach -t iot        # look at them; Ctrl+B then n switches window, Ctrl+B then d leaves them running
```

Without tmux they run in the background and write to `logs/subscriber.log` and `logs/api.log`
(`tail -f logs/subscriber.log`). After a reboot, just run the start script again.

Options (type them after `start.bat` / `.venv/bin/python start.py`):

| Option | What it does |
|---|---|
| `--check` | only look, change and start nothing |
| `--stop` | stop `subscriber.py` and `api.py` (Mosquitto and PostgreSQL keep running) |
| `--every 30` | the subscriber stores one reading per board every 30 seconds instead of 100 (`0` = every reading) |
| `-y` | answer "yes" to its questions (fix `config.h`, install packages, create the database) |

### When the start script complains

| It says | It means, and what to do |
|---|---|
| `There is no .venv folder yet` (Windows) / `missing packages` | do step 3 |
| `MQTT_HOST in config.h is X, but this computer is Y` | the board would connect to the wrong address. Answer yes to fix `config.h`, then **upload the sketch to every board again**. To stop it changing, reserve a fixed address for this computer in the router |
| `no Mosquitto / PostgreSQL service found` | it is not installed, or has an unusual service name (Ubuntu: the apt line under "What you need") |
| `… did not start` | Windows: `net start <name>` in an administrator cmd. Ubuntu: `sudo systemctl start <name>` and `journalctl -u <name> -n 30`. For PostgreSQL on Windows see the "Connection refused" box in step 4 |
| `nothing listens on port 1883 / 9001` | Mosquitto is not running, or its settings lack the listeners (step 1) |
| `port 1883 is held by <program>, not Mosquitto` | another program is using the port (another MQTT broker, Docker, …): stop it |
| `Mosquitto … only listens on this computer (127.0.0.1)` | write `listener 1883` without an address (step 1) |
| `Mosquitto also listens on port(s) …` / `2 Mosquitto processes are running` | a second broker is running, probably one started by hand next to the service: stop one |
| `the Mosquitto settings lack: …` | add the missing lines (step 1) |
| `no inbound firewall rule allows TCP port 1883` (Windows) / `ufw is on and has no rule for TCP port 1883` | add the rule (step 2) |
| `the firewall rule only covers Private networks, but this Wi-Fi is Public` | set the Wi-Fi network profile to Private (step 2) |
| `ufw is on, but its rules cannot be read without sudo` | only a notice. Check with `sudo ufw status` that 1883/tcp is allowed |
| `wrong PostgreSQL password for user …` / `three wrong passwords` | it says where the refused password came from: fix it there (usually `DB_PASSWORD` in `db_settings.py`). PostgreSQL gives this same message when the **user does not exist**. List the users with `sudo -u postgres psql -c "\du"` (Windows: `psql -U postgres -c "\du"`). On Ubuntu a fresh `postgres` user has no password yet: set it (step 4). Forgotten password: see below |
| `no password supplied` (from `subscriber.py` or `api.py`) | they found no password: fill in `DB_PASSWORD` in `db_settings.py`, or start them through the start script |
| `the IOT_DB_DSN environment variable is set: it replaces the user and host in db_settings.py` | an old `IOT_DB_DSN` is still set in this terminal (maybe from `~/.bashrc` or `setx`). Remove it (`unset IOT_DB_DSN`, Windows: `set IOT_DB_DSN=`) unless you want it |
| `Cannot read db_settings.py` | a typo in the file (a missing quote, for example); the message names the line |
| `cannot connect to PostgreSQL` | the service is not running, or PostgreSQL uses another port: see the settings below |
| `the database "iot" does not exist` | answer yes when it offers to create it, or do it by hand (step 4) |
| `the database lacks parts of schema.sql` | a table or index is missing. Answer yes: it adds them and deletes nothing |
| `the tables in the database do not match schema.sql` | it lists what differs (for example `readings.temperature has type text`). Typing `y` deletes both tables and builds them again, which erases the stored readings and room assignments; `n` leaves everything as it is |
| `user … may connect, but is not allowed to use the tables` | the login works but that user has no rights on the tables: see "Changing a password or the database user" below |
| `this database user is not allowed to change the tables` | only the owner of the tables (or a superuser) may delete them: same section below |
| `subscriber.py is already running` | fine. To restart it: `--stop`, then start again |
| `port 8000 is used by something else` | close that program, or set `IOT_API_PORT` to another port |
| `no board has sent anything` | no board is powered, not uploaded since `config.h` changed, on the wrong Wi-Fi, or `MQTT_HOST` is wrong. A board that has connected flashes its LED for 3 seconds |
| `api.py does not answer` | look at the `api` tab / `logs/api.log` for its error message |

### Settings

The database login lives in `db_settings.py` (step 4). The rest are environment variables and normally not
needed. To change one, set it before the start script: Windows `set NAME=value` in cmd (permanently:
`setx NAME "value"`, then a new cmd window); Ubuntu `export NAME=value` in the terminal (permanently: put that
line in `~/.bashrc`).

| Name | Default | Meaning |
|---|---|---|
| `DB_USER` / `DB_PASSWORD` (in `db_settings.py`) | `postgres` / asked each time | the database login |
| `DB_HOST`, `DB_PORT`, `DB_NAME` (in `db_settings.py`) | `localhost`, `5432`, `iot` | where the database is |
| `PGPASSWORD` | not set | the standard PostgreSQL variable; used only when `DB_PASSWORD` is empty |
| `IOT_DB_DSN` | not set | replaces host, port, database and user completely (`host=localhost port=5433 dbname=iot user=name`). If set by mistake it beats `db_settings.py`, and the start script warns about it |
| `IOT_SAVE_EVERY_S` | `100` | seconds between two stored readings of one board (or `--every`) |
| `IOT_KEEP_DAYS` | `7` | readings older than this are deleted when the subscriber starts, then once a day |
| `IOT_API_PORT` / `IOT_API_HOST` | `8000` / `0.0.0.0` | where `api.py` listens |
| `MOSQUITTO_CONF` | Windows: `C:\Program Files\Mosquitto\mosquitto.conf`, Ubuntu: `/etc/mosquitto/mosquitto.conf` | only if Mosquitto's main config is elsewhere (Ubuntu: its `conf.d` folder is read too) |

### Changing a password or the database user

`start.py`, `subscriber.py` and `api.py` log in as `DB_USER` with `DB_PASSWORD` from `db_settings.py` (step 4).
If `DB_USER = "rasit"`, the start script asks for **rasit's** password (when `DB_PASSWORD` is empty). Two things have
to be true: that PostgreSQL user exists, and its password is the one you give. Two separate things hold a password:
PostgreSQL itself, and `db_settings.py`. When you change one, change the other to match.

**See which users exist** (the `Role name` column):

| Ubuntu / WSL | Windows (in `C:\Program Files\PostgreSQL\18\bin`) |
|---|---|
| `sudo -u postgres psql -c "\du"` | `psql -U postgres -c "\du"` |

**I don't know the password, or I want a new one.**

*Ubuntu / WSL.* You do not need the old password: `sudo` lets you in as the database owner. Open a shell and use
`\password`, which asks twice and keeps the password out of your command history:

```
sudo -u postgres psql
postgres=# \password postgres        <- or \password rasit, for any user in the \du list
Enter new password for user "postgres":
postgres=# \q
```

Then put the same password in `db_settings.py` (`DB_PASSWORD`), or leave it empty and type it when `start.py` asks.

*Windows, you know the `postgres` password.* `psql -U postgres`, then `\password postgres` (or another user).

*Windows, you forgot the `postgres` password.* Let yourself in without one for a moment:
1. In an administrator Notepad open `pg_hba.conf` in the data folder (`C:\Program Files\PostgreSQL\18\data`, or
   `C:\pgdata` if you created the folder by hand in step 4).
2. On the lines for `127.0.0.1/32` and `::1/128`, change the last word `scram-sha-256` to `trust`. Save.
3. Administrator cmd: `net stop postgresql-x64-18`, then `net start postgresql-x64-18`.
4. `psql -U postgres`, then `\password postgres`, then `\q`.
5. Change `trust` back to `scram-sha-256`, save, and restart the service again. (Left on `trust`, anyone on
   this computer could log in without a password.)

**A user of your own, such as `rasit`, that can run this project.** It needs a password and the right to change
the tables. On Ubuntu / WSL:

```
sudo -u postgres psql
postgres=# CREATE ROLE rasit LOGIN;
postgres=# \password rasit
postgres=# \q
```

If the database does not exist yet, make `rasit` its owner and let `start.py` fill it:

```
sudo -u postgres createdb -O rasit iot
```

If the database already exists (made by `postgres`), hand it over, tables included:

```
sudo -u postgres psql -d iot -c "ALTER DATABASE iot OWNER TO rasit"
sudo -u postgres psql -d iot -c "ALTER TABLE readings OWNER TO rasit"
sudo -u postgres psql -d iot -c "ALTER TABLE devices OWNER TO rasit"
sudo -u postgres psql -d iot -c "GRANT ALL ON SCHEMA public TO rasit"
```

Then set `DB_USER = "rasit"` in `db_settings.py`. (Skip the two `ALTER TABLE` lines if a table does not exist yet:
`start.py` creates it, as `rasit`, on the next run.) If you put a password into a command such as
`CREATE ROLE rasit LOGIN PASSWORD '…'`, it stays in your shell history and in PostgreSQL's logs; `\password` does not.

## The dashboard

With the start script done, open **http://localhost:8000** on this computer, or **http://&lt;computer-ip&gt;:8000**
from a phone or laptop on the same network. The bar at the top should say **connected** and "History: from the
database". It shows a rotatable 3D floor plan of floor 7A (24 rooms, ids `A07-02` … `A07-27`, e.g. `A07-24B`)
with the live values. Toilets, storage, stairs and elevators are drawn grey: they are not rooms and can't hold a
board. The rooms are listed in `ROOMS` in `dashboard/index.html` (rough sizes, real positions).

- **Putting a board in a room:** a board that has no room yet is listed under **New boards**. Choose **Place**,
  then click a green (free) room. A room with a board has **Move to another room** and **Take out of room**.
  Each room holds one board. The choice is saved in the database, so every computer and phone shows the same rooms.
- **Offline:** a room turns Offline about 8 seconds after its board vanishes (the board's *Last Will* message),
  or after 30 seconds without a reading.
- **History:** the charts and the Today card come from the database (one stored point per 100 seconds by default,
  readings of the last 7 days), with live readings added on top.

Topics, for anyone building another dashboard: `sensors/<device_id>/data` carries
`{"temperature": 23.4, "humidity": 45.0, "heat_index": 23.1}`; `sensors/<device_id>/status` carries `online` or
`offline` (retained); `sensors/<device_id>/saved` carries `saved` after each stored reading. The API:
`GET /api/devices`, `GET /api/history?device=<id>&range=1h|24h|7d`, `POST /api/devices/room`.

## Starting by hand (without the start script)

Only needed to see what the script does. First the services: Windows (administrator cmd)
`net start mosquitto` and `net start postgresql-x64-18`; Ubuntu `sudo systemctl start mosquitto postgresql`.
Then, in **two** more terminals inside the project folder, each with the virtual environment active
(Windows `.venv\Scripts\activate`, Ubuntu `source .venv/bin/activate`) and the password filled in in
`db_settings.py` (without it they stop with `no password supplied`):

```
python subscriber.py
python api.py
```

`subscriber.py` should print `Connected to PostgreSQL`, `Connected to MQTT broker` and, for each board, a
`-> saved` line (the first reading is saved at once, then one every 100 seconds). To watch Mosquitto in its own
window instead of as a service: stop the service, then `mosquitto -c <config file> -v`
(Windows: `cd "C:\Program Files\Mosquitto"` first).

Useful checks:

| Check | Windows | Ubuntu | Good result |
|---|---|---|---|
| PostgreSQL | `sc query postgresql-x64-18` | `systemctl status postgresql` | running / active |
| Broker ports | `netstat -ano \| findstr ":1883 :9001"` | `ss -ltn \| grep -E ':(1883\|9001)'` | two `LISTEN` lines |
| Messages arriving | `mosquitto_sub -h localhost -t "sensors/#" -v` | same | a reading every 5 s |
| Board status | `mosquitto_sub -h localhost -t "sensors/+/status" -v` | same | `online` for every connected board |
| Rows being saved | `psql -h localhost -U postgres -d iot -c "SELECT * FROM readings ORDER BY recorded_at DESC LIMIT 10;"` | same | a new row per board every 100 seconds |
| API | open `http://localhost:8000/api/devices` | `curl localhost:8000/api/devices` | a list with your device ids |

Test without hardware (Windows quoting; on Ubuntu use single quotes around the JSON):
`mosquitto_pub -h localhost -t sensors/test/data -m "{\"temperature\": 24.5, \"humidity\": 50}"`

## Ubuntu on Windows (WSL)

The Ubuntu steps work inside WSL too, with three differences:
- **Services.** Without systemd, `start.py` falls back to `sudo service mosquitto start` / `sudo service postgresql start`
  by itself. To get the normal behaviour, switch systemd on: put `[boot]` and `systemd=true` (two lines) into
  `/etc/wsl.conf`, then run `wsl --shutdown` in Windows and open Ubuntu again.
- **Reaching the boards.** By default WSL 2 sits behind its own virtual network, so an ESP32 on your Wi-Fi cannot
  reach port 1883 inside it, and `start.py` would see a virtual address that is not the one the boards must use.
  Use *mirrored networking*: in `C:\Users\<you>\.wslconfig` put `[wsl2]` and `networkingMode=mirrored`, then
  `wsl --shutdown`. The Windows firewall must also allow the ports (step 2, Windows part).
- **Files.** Keep the project inside the Linux home (`~/modern_os`), not under `/mnt/c/...`: it is much faster and
  avoids line-ending trouble.

## macOS notes

`start.py` also runs there (`.venv/bin/python start.py`), but it cannot start services or check the firewall:
- Mosquitto config: `/opt/homebrew/etc/mosquitto/mosquitto.conf` (same lines as step 1);
  start/stop with `brew services start mosquitto` / `brew services stop mosquitto`.
- Python: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`, then
  `IOT_DB_DSN="dbname=iot" .venv/bin/python start.py` (the default database user does not exist on a Homebrew
  PostgreSQL, so it connects as your own user; the start script still asks for a password: press Enter).

## Removing an old board from the database

A board that was renamed, replaced or only used for a test stays in the dashboard until it is removed in **three**
places: the `devices` table (its room), the `readings` table (its history), and Mosquitto (it remembers each board's
last `online`/`offline` message). Replace `OLD-ID` with the id exactly as listed.

First look at what exists (Ubuntu / WSL):

```
sudo -u postgres psql -d iot -c "SELECT device_id, count(*) AS readings, max(recorded_at) AS last_seen FROM readings GROUP BY device_id ORDER BY 1;"
sudo -u postgres psql -d iot -c "SELECT * FROM devices;"
```

Then delete it. **This is permanent and erases the board's stored readings:**

```
sudo -u postgres psql -d iot -c "DELETE FROM devices  WHERE device_id = 'OLD-ID';"
sudo -u postgres psql -d iot -c "DELETE FROM readings WHERE device_id = 'OLD-ID';"

mosquitto_pub -h localhost -t "sensors/OLD-ID/status" -r -n
```

The last line publishes an empty retained message, which deletes the one Mosquitto kept. Refresh the dashboard
(Ctrl+F5). If the id comes back, a board with that id is still switched on and publishing: unplug it, or upload it
again with another `DEVICE_ID` (step 5).

- To keep the history and only free the room, replace the two `DELETE` lines with
  `sudo -u postgres psql -d iot -c "UPDATE devices SET room_id = NULL WHERE device_id = 'OLD-ID';"`.
- Several boards at once: `WHERE device_id IN ('id-1', 'id-2')`.
- Windows: use `psql -U postgres -d iot -c "..."` from `C:\Program Files\PostgreSQL\18\bin` (it asks for the
  password), and `mosquitto_pub` from `C:\Program Files\Mosquitto`, with the same SQL and topic.

## Measurements for the report

`eval/measure.py` watches the running system and prints the numbers used in the final report.
It never writes to the database or publishes to the broker. Run it from the repo folder, with the
venv active and everything started:

```
python eval/measure.py live --minutes 60     # readings, gaps, save round trip, offline detection
python eval/measure.py storage               # database size per day / per week
python eval/measure.py api --requests 200    # api.py response times
```

- For many save round-trip samples, start the subscriber with `python subscriber.py --every 0`
  during the live run (it saves every reading). Restart it normally afterwards.
- To measure offline detection, unplug one board during the live run and plug it back in.
- CPU and memory of subscriber.py and api.py are recorded only if `pip install psutil` was done.
- Results are saved to `eval/results/` (not committed).

`eval/race.py` is different: it **writes** to the database. It tests that several simultaneous requests for
the same room end with exactly one winner (the UNIQUE constraint on `devices.room_id`, see the report, section IV-D).
It creates boards `race-test-N` in a room `TEST-RACE` that is not on the floor plan and deletes them again at the end.
api.py must be running:

```
python eval/race.py                  # about a minute: 100 rounds with 2 and with 8 clients
```

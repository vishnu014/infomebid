# TeamBid – Live Team Auction

An admin-driven team auction with two pages:

| Page | Address | Who |
|---|---|---|
| **Admin portal** | `/portal/` | The auctioneer (login required) |
| **Live screen** | `/live/<auction>/` (or just `/live/`) | TV / projector – public, read-only |

There are no captain logins and no bidding inside the app: the captains discuss the
price out loud, and the administrator records it.

## How an auction runs

1. **Members tab** – download the Excel template, fill in your members, upload it with a
   ZIP of photos (`MEM001.jpg` …), check the preview and import. Single members can be
   added or edited by hand; more photos can be uploaded later.
2. **Teams tab** – team names, colours, logos, captain names and photos, and team size.
   *Auto-balance* splits 47 members 16 / 16 / 15 (17 / 17 / 16 with captains).
3. **Auction tab**
   * Press **▶** next to a member (or **Random** / **Next**) – the member appears on the
     live screen.
   * The captains agree a price. Type it, tap the team, press **Assign** (Enter).
     * **Below 15** → the member joins the team, the price is deducted from the team's
       points, and the live screen shows **Congratulations!**
     * **15 or more** → the member goes to the gold **Premium** section (no points
       deducted). When the waiting list is done, play the premium members again and
       assign them at the final agreed price – any team, no limit per team.
   * **Undo last** reverses the most recent assignment or premium move (points refunded);
     on the Members tab any member can be taken back out of a team.
4. **Random teams (no auction)** – *Shuffle teams…* on the Auction tab places members into
   teams at random, filling each team evenly up to its size and sharing premium members
   fairly. Choose *only members not in a team yet* (keeps auction results) or *everyone*
   (clears the teams first, refunding points). The live screen plays the shuffle, and
   **Undo last** reverses the whole shuffle.
5. **Publish final teams** shows the grand final-teams reveal on the live screen.
   **Download teams (Excel)** exports every team with prices and a points ledger.

Rules are configurable in **Settings**: points per team (200), minimum price (1),
premium threshold (15) and whether teams must keep enough points to fill their
remaining slots (a team with 16 empty slots can pay at most 185 for one member).

Keyboard shortcuts in the Auction tab: **R** random · **N** next · type the price ·
**1/2/3** team · **Enter** assign · **U** undo. On the live screen: **F** fullscreen,
**M** sound.

## Run it on Windows

```powershell
cd "D:\path\to\teambid"
py -m venv env
.\env\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # edit if needed – the defaults work on one PC
```

For a quick start without MySQL, put these in `.env`:

```
DJANGO_DEBUG=True
DB_ENGINE=sqlite
CHANNEL_LAYER=memory
CACHE_BACKEND=locmem
```

Then:

```powershell
python manage.py migrate
python manage.py createsuperuser     # your admin login
python manage.py runserver
```

Open http://127.0.0.1:8000/portal/ (admin) and click **Open live screen**.
`python manage.py seed_demo` creates a practice auction with 47 sample members
(admin login `admin / admin12345` – development only).

**Upgrading from the earlier bidding version:** the data model changed. Delete
`db.sqlite3` (or drop and recreate the MySQL database), then run `migrate` again.

### MySQL

```sql
CREATE DATABASE teambid CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'teambid'@'localhost' IDENTIFIED BY 'choose-a-password';
GRANT ALL PRIVILEGES ON teambid.* TO 'teambid'@'localhost';
GRANT ALL PRIVILEGES ON test_teambid.* TO 'teambid'@'localhost';
```

Set `DB_ENGINE=mysql` and the `DB_*` values in `.env`. `mysqlclient` may not have a
Windows wheel for the newest Python yet – Python 3.12 is the safe choice.

### Sharing the live screen publicly (Cloudflare quick tunnel)

```powershell
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:8000
```

Add to `.env`, then restart `runserver`:

```
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,.trycloudflare.com
DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,https://*.trycloudflare.com
```

## Tests

```bash
python manage.py test apps
```

44 tests run against MySQL/MariaDB: assignment and premium rules, budget and team-size
limits, undo/unassign, random shuffle, publish, reset, ledger immutability, two tabs saving the same
member at once (real row locks), permissions, CSRF, Excel/ZIP import (including path
traversal and broken images), photo matching, team/settings editing, Excel export and
the live WebSocket feed (broadcast, ping, reconnect).

## How it works

* Django + Channels: the live screen and the portal get every change instantly over a
  WebSocket (`/ws/auction/<id>/`) and fall back to polling if the connection drops; on
  reconnect they receive the full current state, so a refresh never loses anything or
  replays a celebration.
* Every action locks the auction row, so two admin tabs can never assign the same member
  twice; points move only through an immutable ledger (`PointTransaction`), and every
  admin action is recorded in `ActionLog` (which also powers Undo).
* Uploads are re-encoded with Pillow (size and pixel limits, EXIF rotation, square crop);
  ZIPs are checked for size, entry count, symlinks and path tricks.
* All front-end libraries and fonts are bundled in `static/vendor/`, so it works on an
  offline network.

## Production (Linux)

`deploy/systemd/teambid.service` runs Daphne on 127.0.0.1:8001 and
`deploy/nginx-teambid.conf` proxies HTTP and `/ws/` and serves static/media files. Use
`DJANGO_DEBUG=False`, a strong `DJANGO_SECRET_KEY`, real `DJANGO_ALLOWED_HOSTS`, and run
`collectstatic`. With more than one server process set `CHANNEL_LAYER=redis`.
`docker compose up --build` runs MySQL, Redis, TeamBid and Nginx on port 8000.

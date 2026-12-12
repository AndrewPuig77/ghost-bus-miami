# Self-hosting

The live site runs the same Docker Compose stack as local development, on a spare Ubuntu
laptop at home. Tailscale Funnel publishes it over HTTPS without opening any router ports
or exposing the home IP address.

```
Swiftly feeds ─► laptop (Ubuntu, Docker Compose)
                   ├─ db (Postgres + PostGIS)     localhost only
                   ├─ redis                       localhost only
                   ├─ worker (polls Swiftly 24/7)
                   ├─ jobs (detection every 5 min, alerts every minute)
                   ├─ api                         localhost only
                   └─ web (Caddy, port 8080) ◄── Tailscale Funnel ◄── https://<machine>.<tailnet>.ts.net
```

## What it needs

- 8 GB of RAM or more, and about 200 GB of free disk. Raw GPS pings take about 0.5 GB a day.
  The last 11 whole months are kept (`RETENTION_MONTHS`), about 165-180 GB, and on the 1st of
  each month the oldest month is removed. Set `RETENTION_MONTHS=2` (about 30 GB) on a smaller
  disk.
- Plugged in and online all the time. Ethernet is more reliable than Wi-Fi.

## Setup

1. **Docker** (with the Compose plugin):
   ```sh
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER        # then log out and back in
   ```
   Docker starts at boot, and every service is `restart: unless-stopped`, so the site comes
   back on its own after a power cut.

2. **Never sleep**, even with the lid closed:
   ```sh
   sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
   sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/; s/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/; s/^#\?HandleLidSwitchDocked=.*/HandleLidSwitchDocked=ignore/' /etc/systemd/logind.conf
   sudo reboot
   ```
   On Ubuntu Desktop, also run
   `gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'`.

3. **Code and settings:**
   ```sh
   git clone https://github.com/AndrewPuig77/ghost-bus-miami.git && cd ghost-bus-miami
   cp .env.example .env
   sed -i "s/change-me/$(openssl rand -hex 16)/g" .env   # database password, both places
   echo 'PG_SHARED_BUFFERS=4GB' >> .env                   # about 25% of RAM
   nano .env                                              # set SWIFTLY_API_KEY
   docker compose build
   docker compose run --rm --no-deps api python -m app.alerts.keys >> .env   # push alert keys
   docker compose up -d
   docker compose run --rm api python -m app.gtfs.loader                     # load the schedule
   ```
   Only one machine may run the worker: a second one would share the Swiftly rate limit.

4. **Public HTTPS address:**
   ```sh
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up                    # sign in with the link it prints
   sudo tailscale funnel --bg 8080      # approve Funnel with the link it prints, if asked
   tailscale funnel status              # shows the public URL
   ```

## Moving existing data

On the old machine, write a dump inside the container and copy it out (this avoids shells
that mangle binary output):

```sh
docker compose stop worker jobs api web
docker compose exec db pg_dump -U ghostbus -Fc -f /tmp/ghostbus.dump ghostbus
docker compose cp db:/tmp/ghostbus.dump ./ghostbus.dump
docker compose stop
```

On the new machine, before starting the rest of the stack:

```sh
docker compose up -d db
docker compose cp ghostbus.dump db:/tmp/ghostbus.dump
docker compose exec db pg_restore -U ghostbus -d ghostbus --clean --if-exists --no-owner /tmp/ghostbus.dump
docker compose up -d
```

Delete the dump files afterwards; they include alert subscriptions.

## Day to day

- **Update:** `git pull && docker compose up -d --build`
- **Check:** `docker compose ps`, or `/api/status` on the public URL (`"mode": "live"`)
- **Logs:** `docker compose logs -f worker`

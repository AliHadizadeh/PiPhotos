# 10. Upgrading

Time: 15 minutes for a patch release. One afternoon for a major release, with a test first. Result: Immich, its database and the machine-learning containers on the current version, with a way back.

We used this chapter for every release from 3.3.5 to 3.4.3, and for the move to Immich 4.0.0 with Postgres 19 in December 2026.

## 10.1 What updates how

| Part | How it gets a new version |
|---|---|
| Immich server and the Pi's machine-learning container | `IMMICH_VERSION` in `/opt/immich/.env`. A major tag such as `v4` follows every 4.x release at the next pull. |
| Compose file | Each release ships its own `docker-compose.yml`. A patch release rarely changes it. A major release does. |
| Database | The image line in the compose file. A new major version of Postgres is a separate, one-way step ([10.6](#106-a-new-major-version-of-postgres)). |
| GPU machine | The image tags in its own compose file ([chapter 4](04-ml-offload.md)). Same major version as the Pi. |
| Phone apps | The app store. After a major server upgrade, update them the same day: a version 3 app still connects to Immich 4, but its search fails. |

Three kinds of release:

- **Patch** (4.0.0 to 4.0.1): fixes. Pull and restart.
- **Minor** (4.0 to 4.1): features, often with database migrations. Pull and restart.
- **Major** (3 to 4): breaking changes. Read Immich's migration guide. Test on a copy first ([10.4](#104-test-a-major-release-on-a-copy)).

Install security releases soon. Immich 3.4.3 closed a hole in the code that reads the metadata of every upload.

## 10.2 Before every upgrade

1. Read the release notes at `https://github.com/immich-app/immich/releases`. Search them for "breaking".
2. See if the release changed the compose file:

```bash
curl -sL https://github.com/immich-app/immich/releases/latest/download/docker-compose.yml | diff - /opt/immich/docker-compose.yml
```

3. Wait until the job queues are idle and no backup runs. A restart discards queued jobs.

```bash
systemctl is-active immich-backup.service      # expect: inactive
```

4. Take a fresh database dump. Check that it is complete:

```bash
sudo /opt/immich-tools/backup/venv/bin/python /opt/immich-tools/backup/backup_helpers.py dump
gunzip -c /mnt/immich/media/backups/<the new file> | tail -c 300 | grep "PostgreSQL database dump complete"
```

5. Take a snapshot of what the server holds now:

```bash
python3 scripts/upgrade/upgrade_check.py snapshot --dir ~/upgrade-snapshot --api-key-file ~/.config/immich-tools/admin.key
```

   The snapshot holds the version, the row counts of the main tables, the settings and the results of six searches. It contains the mail password if you set one. The file has mode 600. Delete it after the upgrade.

6. Keep the running images under their exact version. After the pull, the tag `v4` points at the new images, and the old ones have no name left.

```bash
V=v$(curl -s http://localhost:2283/api/server/version | python3 -c 'import sys,json; v=json.load(sys.stdin); print("%s.%s.%s" % (v["major"], v["minor"], v["patch"]))')
sudo docker image tag "$(sudo docker inspect immich_server --format '{{.Image}}')" ghcr.io/immich-app/immich-server:$V
sudo docker image tag "$(sudo docker inspect immich_machine_learning --format '{{.Image}}')" ghcr.io/immich-app/immich-machine-learning:$V
```

## 10.3 A patch or minor release

```bash
cd /opt/immich
sudo docker compose pull
sudo docker compose up -d
```

- Only the containers with a new image restart. The apps were offline for about 10 seconds on a patch release, and for 24 seconds on a minor release with three database migrations.
- On a release day the registry may answer `toomanyrequests`. Wait a minute. Pull again.
- Then update the GPU machine ([10.7](#107-the-gpu-machine)) and run the checks ([10.8](#108-after-every-upgrade)).

The way back: set `IMMICH_VERSION` to the exact old version, for example `v4.0.0`, and run `sudo docker compose up -d`. Use it only when the new release applied no database migration. `upgrade_check.py compare` prints the number of migrations before and after. Do not start an old version on a database that a newer version migrated. Restore the dump instead ([chapter 9.3](09-recovery.md)).

## 10.4 Test a major release on a copy

A second Immich runs on the Pi, on port 2284, with a clone of the database. The real library is mounted read-only. The live server keeps running. The test takes about an hour and a few gigabytes on the NVMe. A Pi 5 with 16 GB runs both stacks side by side.

1. Make the folders. Copy the compose file:

```bash
T=/opt/immich-test
sudo mkdir -p $T/db $T/cache $T/model-cache $T/media/backups $T/media/encoded-video $T/media/profile $T/media/thumbs $T/media/upload
sudo cp scripts/upgrade/clone-test.compose.yml $T/docker-compose.yml
```

2. Write `$T/.env`. Start with the version and the database image that run now. The first start must show that the copy works before anything changes.

```bash
{ echo "TEST_ROOT=$T"
  echo "TEST_VERSION=$V"                 # the exact version from 10.2 step 6
  echo "TEST_DB_IMAGE=$(grep -E 'image: .*postgres' /opt/immich/docker-compose.yml | awk '{print $2}')"
  sudo grep -E '^(UPLOAD_LOCATION|DB_PASSWORD|DB_USERNAME|DB_DATABASE_NAME|TZ)=' /opt/immich/.env
} | sudo tee $T/.env > /dev/null
sudo chmod 600 $T/.env
```

   The `IMMICH_CONFIG_...` lines in the compose file need Immich 4 or newer in the test stack. They switch off the mail, the nightly jobs and the remote machine-learning address in the copy.

3. Clone the database. It takes seconds. The clone needs the same folder layout as the live database folder: look at `sudo ls /opt/immich/db`. With Postgres 19 the data sits in a folder `19`. With the older images it sits in `db` itself.

```bash
LIVE=/opt/immich/db/19; D=$T/db/19       # older layout: LIVE=/opt/immich/db; D=$T/db
sudo mkdir -p $D && sudo chown --reference=$LIVE $D && sudo chmod 700 $D
sudo docker exec immich_postgres pg_basebackup -U postgres -D - -Ft -X fetch | sudo tar -x --numeric-owner -C $D
```

4. Start the test stack. Check that it answers and that the copy equals the original:

```bash
sudo docker compose -f $T/docker-compose.yml up -d
curl -s http://localhost:2284/api/server/ping
python3 scripts/upgrade/upgrade_check.py compare --dir ~/upgrade-snapshot --api-key-file ~/.config/immich-tools/admin.key \
  --server http://localhost:2284 --db-container immich_test_postgres --server-container immich_test_server
```

   Expect identical row counts. Expect eight changed settings: the ones the compose file switches off. The server log shows "Ignoring mount folder errors". That is the read-only library, and it is intended.

5. Now upgrade the copy. Set `TEST_VERSION` in `$T/.env` to the new version. Run `sudo docker compose -f $T/docker-compose.yml pull`, then the `up -d` command of step 4 again. Follow the log: `sudo docker logs -f immich_test_server`. Run the `compare` command again. Read every setting it lists: new defaults show up here. For a new Postgres version, do the steps of [10.6](#106-a-new-major-version-of-postgres) on the copy too.
6. Point your own tools at the copy. For the backup job, write a second configuration file and name it in `IMMICH_TOOLS_CONF`:

```
IMMICH_URL=http://localhost:2284
IMMICH_DATA=/opt/immich-test
DB_CONTAINER=immich_test_postgres
ADMIN_KEY_FILE=/etc/immich-tools/admin.key
```

   `backup_helpers.py dump` and `backup_helpers.py export-config <file>` must work against it. The dump lands in `$T/media/backups`.
7. Open `http://<pi>:2284` in a browser. Log in with your own account. Thumbnails are missing in the copy: they live in the real folders. The pages load, and search works.
8. Remove everything:

```bash
sudo docker compose -f /opt/immich-test/docker-compose.yml down -v
sudo rm -rf /opt/immich-test
```

Rules for the copy:

- It has the same accounts, API keys and shared links as the live server. Keep it on the home network. Do not connect a phone to it.
- Do not upload to it. Do not start library-wide jobs on it.
- Never run the `down -v` command in `/opt/immich`. There it deletes the model cache of the live stack.

## 10.5 The major upgrade itself

1. Do the steps of [10.2](#102-before-every-upgrade). Then make the way back wider:

```bash
sudo mkdir -p -m 700 /opt/immich-rollback
sudo cp /mnt/immich/media/backups/<the new dump> /opt/immich-rollback/
sudo docker exec immich_postgres pg_basebackup -U postgres -D - -Ft -X fetch | sudo tee /opt/immich-rollback/database-$(date +%F).tar > /dev/null
cd /opt/immich && sudo cp -p docker-compose.yml docker-compose.yml.bak-$(date +%F) && sudo cp -p .env .env.bak-$(date +%F)
```

   Immich deletes its older dumps. The copy in another folder stays.

2. Set the new major tag in `.env`, for example `IMMICH_VERSION=v4`. Replace the compose file with the one from the release. Keep the old database image line for now if the release also moves to a new Postgres version.
3. `sudo docker compose pull`, then `sudo docker compose up -d`. Follow `sudo docker logs -f immich_server` until it says that it listens.
4. Run `upgrade_check.py compare`. Then go on with [10.6](#106-a-new-major-version-of-postgres) if it applies, [10.7](#107-the-gpu-machine) and [10.8](#108-after-every-upgrade).

The way back from a major upgrade: stop the stack, put the two `.bak` files back, empty the database folder, unpack the tar file into it, start the stack. Everything uploaded after the tar file exists only as files and must be uploaded again. We did not need this way back, and we did not test it end to end.

## 10.6 A new major version of Postgres

Immich 4 recommends Postgres 19. It still starts on Postgres 14. The upgrade is one-way. It needs free space for a second copy of the database, because the old data stays beside the new.

Immich publishes an upgrade image for this step. Take its exact name from Immich's migration guide. In December 2026 it was `ghcr.io/immich-app/postgres:19-vectorchord1.5.0-upgrade`.

1. `cd /opt/immich && sudo docker compose down`.
2. Put the upgrade image into the `image:` line of the `database` service.
3. Start the database alone: `sudo docker compose up -d database`. Follow `sudo docker logs -f immich_postgres` until it says "Major upgrade 14 -> 19 complete".
4. Put the database image line of the release's compose file into place. `sudo docker compose up -d`.
5. Immich creates the vector extension again and builds both search indexes again. Check `sudo docker exec immich_postgres psql -U postgres -At -c 'show server_version'` and run `upgrade_check.py compare`.

What we measured: 43 seconds offline. The old data, 4.0 GB, moved to `db/14.bak`. The new data, 2.3 GB, is in `db/19`. The index rebuild took 19 seconds for more than 100,000 assets. Delete `14.bak` with the rest of the way back ([10.8](#108-after-every-upgrade)).

On the release day this step failed for other people. For several of them the cause was a leftover of the `vectors` extension from early Immich versions (Immich issue 34216). The test on the copy tells you before it matters.

## 10.7 The GPU machine

The machine-learning containers hold no data. Update them right after the Pi.

1. Set the image tags in the machine's compose file to the new version.
2. `docker compose pull`, then `docker compose up -d`, in the folder of that file.
3. Run `scripts/ml/ml_check.py` on the Pi ([chapter 4.9](04-ml-offload.md)).

The Pi's own container does the work while the GPU machine is off. A GPU machine that is one patch release behind is no problem: ours was, for two weeks at a time. Do not leave it on another major version.

On Windows with Docker Desktop:

- After a restart of Windows, the containers start only when someone signs in. Docker Desktop runs per user.
- `docker compose pull` over SSH fails with "A specified logon session does not exist". The Docker client asks the Windows credential store, even for public images, and an SSH session cannot reach it. At the machine's own keyboard the plain pull works. Over SSH, pull each image with the helper out of the search path. Make an empty folder with a `config.json` that holds only `{}`, then run this as one line:

```
set "PATH=C:\Windows\System32;C:\Windows" && "<Docker Desktop folder>\resources\bin\docker.exe" --config <the empty folder> -H npipe:////./pipe/dockerDesktopLinuxEngine pull ghcr.io/immich-app/immich-machine-learning:<tag>
```

  The Docker Desktop folder is `C:\Program Files\Docker\Docker`, or `%LOCALAPPDATA%\Programs\DockerDesktop` for an install without administrator rights. Then run `docker compose up -d` as usual.

To test a new machine-learning image before the switch, start it as an extra container on a spare port and name that address to the check: `ml_check.py --target new=http://<gpu-machine>:<port>`.

## 10.8 After every upgrade

1. `python3 scripts/upgrade/upgrade_check.py compare --dir ~/upgrade-snapshot --api-key-file ~/.config/immich-tools/admin.key --delete`. Expect identical row counts, no schema drift, idle queues, and only the settings that the release notes name.
2. `python3 scripts/ml/ml_check.py --api-key-file ~/.config/immich-tools/admin.key`. Every address must say OK.
3. `backup_helpers.py dump` once more. The backup job depends on it.
4. Open the web app at home and over Tailscale. Open the phone app and search for something in it.
5. Read the next report mail of the weekly backup.

Then clean up, after a week or two without trouble:

- Remove the old images by name: `sudo docker image rm ghcr.io/immich-app/immich-server:<old version>`.
- Do not use `docker image prune` for this. It also deletes images that are pinned by digest and that no container uses, such as the old database image you keep for the way back.
- `docker image ls` hides images without a tag. `docker image ls -a --digests` shows them.
- Delete `/opt/immich-rollback`, the `.bak` files and `db/14.bak` last.

Write the upgrade into your record: versions before and after, the offline time, what the checks printed, what you kept for the way back.

## 10.9 Immich 3 to 4: what we saw

| Area | Change | What we did |
|---|---|---|
| `.env` | `IMMICH_VERSION=v4` | Set it |
| Compose file | New `./cache:/cache` mount on the server, newer Valkey image, Postgres 19 image | Took the release's file |
| Database | 13 migrations, both search indexes built again | 77 seconds offline, nothing to do |
| Postgres | 19 recommended, 14 still starts | Upgraded as in 10.6 |
| Model files | New files by default, same results, faster ([chapter 4.3](04-ml-offload.md)) | Kept the default, put the GPU first |
| Text recognition | The newer PP-OCRv6 models lose text on our GPUs | Stayed on PP-OCRv5_mobile |
| Settings | Thumbnail size 250 to 360 for new photos, passkey login on, a "Backups" button in the administration | Nothing |
| Web security headers | On by default | Nothing: plain HTTP at home and Tailscale both work |
| API | The older job and settings routes still answer, marked as deprecated ([appendix](appendix-api.md)) | The tools call the current routes first and fall back to the older ones |
| Phone apps | A version 3 app still connects, but its search fails: the search reply no longer has the fields that app requires ([appendix](appendix-api.md)) | Updated the app to version 4, which fixed it |

Notes:

- Immich replaced the compose file of the release a few hours after it published it. It now names the Postgres image by tag, without a digest. Compare again on the day you upgrade.
- The server log shows "Failed to import plugin" at each start of 4.0.0 (Immich issue 34214). It matters only for workflows.
- The built-in "Backups" feature of Immich 4 is separate from the backup of [chapter 8](08-backup.md). We do not use it.
- The database dump is smaller on Postgres 19: about 7 KB per asset instead of 8, written in 80 seconds.
- The migration tools of chapters 5 and 6 were last run on Immich 3.3. Check their routes in the appendix before you use them on a newer server.

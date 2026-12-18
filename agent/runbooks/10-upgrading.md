# Runbook 10: upgrading

Chapter: `docs/10-upgrading.md`. A patch or minor release is routine. A major release, or a new major version of Postgres, needs the person's go-ahead after a test on a copy.

## Needs
- The running version: `curl -s http://localhost:2283/api/server/version`. The target version and its release notes.
- The admin API key file. The backup tools installed (chapter 8).
- For the GPU machine: SSH or the person's hands on it. On Windows, someone signed in.

## Steps: every upgrade
1. Read the release notes. Note every item marked breaking, every changed default and every compose change. Compare the compose file:
   `curl -sL https://github.com/immich-app/immich/releases/latest/download/docker-compose.yml | diff - /opt/immich/docker-compose.yml`
2. `systemctl is-active immich-backup.service` says inactive. The job queues are idle.
3. Fresh dump: `sudo /opt/immich-tools/backup/venv/bin/python /opt/immich-tools/backup/backup_helpers.py dump`. Check the end marker: `gunzip -c <file> | tail -c 300 | grep "PostgreSQL database dump complete"`.
4. Snapshot: `python3 scripts/upgrade/upgrade_check.py snapshot --dir ~/upgrade-snapshot --api-key-file <key file>`.
5. Tag the running server and machine-learning images with their exact version (chapter 10.2 step 6).
6. Patch or minor release: `cd /opt/immich && sudo docker compose pull && sudo docker compose up -d`. On `toomanyrequests` wait a minute and pull again.
7. Compare: `python3 scripts/upgrade/upgrade_check.py compare --dir ~/upgrade-snapshot --api-key-file <key file>`.
8. GPU machine: set the tags, `docker compose pull`, `docker compose up -d`. Then on the Pi: `python3 scripts/ml/ml_check.py --api-key-file <key file>`.
9. `backup_helpers.py dump` once more. Delete the snapshot folder.

## Steps: a major release
1. Test on a copy first: chapter 10.4, with `scripts/upgrade/clone-test.compose.yml`. Start the copy on the running version, check it, then move it to the new version. Run `upgrade_check.py compare` against port 2284 and the backup helper against a second configuration file. Remove the copy afterwards.
2. Report the result of the test to the person: what changes, what breaks, what you recommend. Wait for their go-ahead.
3. Make the way back: the dump copied to `/opt/immich-rollback`, a `pg_basebackup` tar file there, the `.bak` copies of `docker-compose.yml` and `.env` (chapter 10.5).
4. Set the major tag in `.env`. Put the release's compose file in place. Pull, `up -d`, follow the log.
5. A new Postgres major version is its own step with its own check (chapter 10.6): `down`, upgrade image, database alone, wait for "Major upgrade ... complete", release image, `up -d`.
6. Steps 7 to 9 of the routine above.
7. Tell the person to update the phone apps to the new major version and to run a search in the app. The search of a version 3 app fails against Immich 4.

## Checks
- `upgrade_check.py compare`: identical row counts, "No schema drift detected", idle queues, searches with the same top result. Every changed setting is one the release notes name.
- `ml_check.py`: every address OK. Lowest cosine above 0.999. Face and text counts close to the stored ones.
- `sudo docker compose ps`: four healthy containers. `sudo docker logs immich_server --since 10m | grep -c ERROR` is 0.
- The web app loads at home and over Tailscale.
- After a major release: the phone app is on the same major version as the server, and a search in it returns results.

## Stop conditions
- A release note marked breaking that you cannot map to this setup: report, do not upgrade.
- Row counts differ after the upgrade and no upload or deletion explains it: stop, report, keep the way back.
- The Postgres upgrade log shows an error: do not start the stack on it. Report. The old data is still in place or in the `.bak` folder.
- `ml_check.py` shows a GPU address with far fewer text lines than the database holds: put the CPU address first with `set_remote_ml.py`, report.
- Someone proposes `docker image prune` or `docker compose down -v` in `/opt/immich`: refuse. Remove old images by name.
- The copy of chapter 10.4 must never get uploads, phones or library-wide jobs.

## Record
Versions before and after (Immich, Postgres, the machine-learning images), the offline time, the output of both checks, every changed setting, what was kept for the way back and where, when it may be deleted.

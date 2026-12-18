# Appendix: Immich API routes and tables the tools use

For agents and for anyone who extends the tools. Written for Immich 3.3. The section [Immich 4](#immich-4) lists what changed in 4.0. Routes move between major versions: the running server publishes its own OpenAPI document, and the server log lists every mapped route at start-up (`docker logs immich_server | grep Mapped`). Check there before you trust this page on another version.

All calls carry the header `x-api-key: <key>` and `Content-Type: application/json`. Keys belong to one user. Writes to another user's assets or people need that user's key.

## Server and user

| Call | Notes |
|---|---|
| `GET /api/server/ping` | `{"res":"pong"}` |
| `GET /api/server/version` | pin tools to the major version |
| `GET /api/server/media-types` | which extensions upload; no audio formats |
| `GET /api/users/me` | the key's user, with `id` |
| `GET /api/admin/users` | admin key; every user with `clusterGroupId` |

## Assets

| Call | Notes |
|---|---|
| `POST /api/assets` | multipart: `assetData`, `deviceAssetId`, `deviceId`, `fileCreatedAt`, `fileModifiedAt`, optional `isFavorite`, `visibility`, `livePhotoVideoId`, `duration`, `sidecarData`. Header `x-immich-checksum` with the SHA-1 lets the server skip a file it has. Reply `{"id","status":"created"|"duplicate"}`. A 0-byte file is refused. |
| `POST /api/assets/bulk-upload-check` | `{"assets":[{"id":"any","checksum":"<sha1 hex>"}]}`; 500 per call worked |
| `GET /api/assets/{id}` | `exifInfo`, `localDateTime`, `livePhotoVideoId`, `stack`, `people`, `tags`, `checksum` (base64) |
| `PUT /api/assets/{id}` | `dateTimeOriginal` as ISO with offset: Immich stores the zone, rewrites the XMP sidecar, re-reads the metadata and moves the file into the new date folder. Also `isFavorite`, `visibility`, `description`. |
| `DELETE /api/assets` | `{"ids":[...],"force":false}` moves to the trash, 30 days |
| `POST /api/assets/jobs` | `{"assetIds":[...],"name":"refresh-metadata"|"transcode-video"|"regenerate-thumbnail"|...}` per-asset jobs; 200 to 500 ids per call |
| `POST /api/search/metadata` | `{"page","size","withExif":true,"model","takenAfter","takenBefore",...}`; reply `assets.items` and `assets.nextPage` |

## Albums, stacks, tags

| Call | Notes |
|---|---|
| `GET /api/albums`, `POST /api/albums` | `{"albumName","assetIds"}` |
| `PUT /api/albums/{id}/assets` | `{"ids":[...]}`, 500 per call |
| `POST /api/stacks` | `{"assetIds":[...]}`, first id on top |
| `PUT /api/tags` | `{"tags":["Parent/Leaf"]}` upserts a hierarchy; the reply may omit part of it, so follow with `GET /api/tags` |
| `PUT` and `DELETE /api/tags/{id}/assets` | `{"ids":[...]}`, 500 per call. Every tag change rewrites the asset's sidecar. |

## People

| Call | Notes |
|---|---|
| `GET /api/people?size=1000&page=N&withHidden=true` | `people`, `total`, `hidden`; the UI hides people under the "minimum faces" preference |
| `PUT /api/people/{id}` | `{"name":"..."}` |
| `POST /api/people/{id}/merge` | `{"ids":[...]}` merges others into `{id}`; 50 per call |
| `POST /api/people/merge` | `{"ids":[host, guest]}` links a person across users; must run with the key of the user whose person is merged away, or it is skipped silently |
| `PUT /api/people/users` | `{"personIds","sharedWithIds","role":"write"}` shares people with another user |
| `PUT /api/cluster-groups/{id}/requests`, `GET /api/cluster-groups/requests`, `POST /api/cluster-groups/requests/{id}/accept`, `GET /api/cluster-groups/{id}/users` | one person set for several users |

## Jobs and settings

| Call | Notes |
|---|---|
| `GET /api/queues`, `GET /api/queues/{name}` | per queue: `name`, `isPaused` and `statistics` (active, waiting, delayed, failed, paused, completed). Counts restart at zero when the stack restarts: the queue is not persistent. Older form, deprecated but served by 4.0: `GET /api/jobs`, with `jobCounts` and `queueStatus` (isActive, isPaused) per queue. |
| `PUT /api/jobs/{queue}` | `{"command":"start"|"pause"|"resume"|"empty"|"clear-failed","force":false}`. `start` with `force:false` is the "missing" mode. While a queue is active the server answers 400 "Job is already running": retry every 10 s. Deprecated but served by 4.0. In the API document of 4.0 it is still the only route that starts a queue. |
| `PUT /api/queues/{name}`, `DELETE /api/queues/{name}/jobs` | from the API document of 4.0, not used by the tools: `{"isPaused":true}` pauses a queue, the `DELETE` empties it. |
| `POST /api/jobs` | `{"name":"backup-database"}` makes a database dump; watch `media/backups/` for the new file. Older form: `PUT /api/jobs/backupDatabase` with `{"command":"start","force":false}`. |
| `GET /api/admin/config`, `PUT /api/admin/config` | read and write the whole settings object; `GET /api/admin/config/defaults` for the defaults. Since 3.2. Older form, deprecated but served by 4.0: `/api/system-config`. |
| `POST /api/admin/notifications/test-email` | since 3.3: body is the `smtp` object and `transport.secure` is required; sends to the caller's address |

## Database tables, read-only through `psql`

`docker exec immich_postgres psql -U postgres -d immich -At -F $'\t' -c "..."` (no `-i` inside a script that reads stdin).

| Table | Columns the tools use |
|---|---|
| `asset` | `id`, `ownerId`, `originalPath` (`/data/...`), `originalFileName`, `checksum` (SHA-1, `encode(checksum,'hex')`), `type`, `visibility` (`timeline`, `archive`, `hidden` for Live clips), `deletedAt`, `localDateTime`, `createdAt`, `duration` in ms, `stackId`, `livePhotoVideoId`. There is no queryable `deviceId`. |
| `asset_exif` | `dateTimeOriginal`, `timeZone`, `fileSizeInByte`, `exifImageWidth`, `exifImageHeight`, `make`, `model`, `description` |
| `asset_file` | `type` in `thumbnail`, `preview`, `fullsize`, `sidecar`, `encoded_video`; `path`; `isEdited` |
| `asset_face` | `assetId`, `personGroupId`, `sourceType` (`exif` for imported regions, else machine learning), `imageWidth`, `imageHeight`, bounding box columns, `deletedAt` |
| `person` | `personGroupId`, `ownerId`, `name`, `thumbnailPath`; one row per user per linked person |
| `face_search`, `smart_search` | embeddings; cosine distance with `<=>`; 0.01 is Immich's own duplicate threshold |
| `tag`, `tag_asset`, `album`, `album_asset`, `user` | as named |
| `asset_ocr` | one row per text line that the text recognition found; `assetId` |
| `stack`, `session`, `api_key`, `shared_link`, `memory` | as named; `upgrade_check.py` counts them |
| `kysely_migrations` | one row per applied database migration |

## Immich 4

Checked against the API document of 4.0.0 and on a running server in December 2026.

- The older job and settings routes still answer, marked as deprecated: `GET /api/jobs`, `PUT /api/jobs/{queue}`, `/api/system-config`. The tools call the current routes first and fall back to the older ones. The newer routes are marked alpha: their shape may still change.
- The API document lists `PATCH` in place of `PUT` for `/api/assets/{id}` and `/api/people/{id}`. The server still accepts `PUT`. Immich plans to remove it in version 5.
- `POST /api/people/{id}/merge` is marked deprecated. Read the body of `POST /api/people/merge` in the API document before you use either.
- `POST /api/assets` no longer has `deviceAssetId` and `deviceId`. The server ignores them. New optional fields: `filename`, `metadata`.
- Search replies hold `assets.items`, `assets.count` and `assets.nextPage`. They no longer hold `albums`, `assets.total` or `assets.facets`. The version 3 phone app requires all three, so its search fails against a version 4 server until the app is updated.
- Queue names in 4.0: `thumbnailGeneration`, `metadataExtraction`, `videoConversion`, `faceDetection`, `facialRecognition`, `smartSearch`, `duplicateDetection`, `ocr`, `sidecar`, `library`, `storageTemplateMigration`, `backupDatabase`, `integrityCheck`, `backgroundTask`, `migration`, `search`, `notifications`, `workflow`, `editor`.
- Every setting can be forced from the environment of the server container: `IMMICH_CONFIG_` plus the path of the setting in capitals with underscores, for example `IMMICH_CONFIG_NOTIFICATIONS_SMTP_ENABLED=false`. `scripts/upgrade/clone-test.compose.yml` uses this to keep a test copy quiet.
- `docker exec immich_server immich-admin schema-check` prints "No schema drift detected" when the database matches the version.
- The machine-learning container answers `POST /predict` with a multipart form: `entries` (JSON that names the task and the model) and `image` or `text`. `scripts/ml/ml_check.py` shows the three bodies.

## Traps we hit

- "Missing" on a job page while a backlog is queued doubles the queue.
- Re-queued jobs do not chain into the next stage.
- A restart of the stack discards the queue.
- "Delete reports" on stale integrity rows can trash assets.
- The untracked-file scan lists the disk when queued and compares later: moved files show as untracked.
- `docker exec -i` inside a `bash -s` script eats the rest of the script.

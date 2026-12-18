#!/usr/bin/env python3
"""Take a snapshot of an Immich server before an upgrade and compare it afterwards. Standard library only.

  upgrade_check.py snapshot --dir DIR --api-key-file FILE [--query "text" ...]
  upgrade_check.py compare  --dir DIR --api-key-file FILE [--delete]

Against a test stack on a clone (docs/10-upgrading.md), name its address and containers:
  upgrade_check.py compare --dir DIR --api-key-file FILE --server http://localhost:2284 \
      --db-container immich_test_postgres --server-container immich_test_server

The snapshot holds the server version, row counts of the main tables, the number of applied database migrations,
the whole settings object and the top 20 results of a few searches. `compare` collects the same again and prints
what changed. Run `snapshot` right before the upgrade and `compare` when the new version is up and its queues are idle.

The snapshot file contains the settings, with the mail password if one is set. It is written with mode 600.
Delete the folder when you are done (`compare --delete` does it).

Run it on the Pi. It calls `docker` for read-only database queries: run it as a user that may do that, or set
DOCKER="sudo docker".
"""
import argparse, json, os, shlex, shutil, subprocess, sys, urllib.error, urllib.request

DOCKER = shlex.split(os.environ.get('DOCKER', 'docker'))
COUNTS = {
    'assets (not in trash)': 'select count(*) from asset where "deletedAt" is null',
    'assets (all)': 'select count(*) from asset',
    'metadata rows': 'select count(*) from asset_exif',
    'faces': 'select count(*) from asset_face',
    'people': 'select count(*) from person',
    'albums': 'select count(*) from album',
    'album entries': 'select count(*) from album_asset',
    'stacks': 'select count(*) from stack',
    'tags': 'select count(*) from tag',
    'tag entries': 'select count(*) from tag_asset',
    'search embeddings': 'select count(*) from smart_search',
    'text lines': 'select count(*) from asset_ocr',
    'users': 'select count(*) from "user"',
    'shared links': 'select count(*) from shared_link',
    'memories': 'select count(*) from memory',
    'API keys': 'select count(*) from api_key',
    'sessions': 'select count(*) from session',
}
QUERIES = ['a beach', 'snow covered mountains', 'a birthday cake', 'a dog', 'a city skyline at night', 'a document with text']
SECRET = ('password', 'secret', 'clientsecret', 'apikey', 'token')


def api(a, method, path, body=None, timeout=300):
    req = urllib.request.Request(a.server.rstrip('/') + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={'x-api-key': a.key, 'Content-Type': 'application/json', 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def first(a, calls):
    for method, path in calls:
        try:
            return api(a, method, path)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405, 410):
                raise
    return None


def psql(a, sql):
    r = subprocess.run(DOCKER + ['exec', a.db_container, 'psql', '-U', a.db_user, '-d', a.db_name, '-At', '-c', sql], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def busy_queues(a):
    """Queues with active, waiting or failed jobs: the current route first, the older one as a fallback."""
    try:
        return {q['name']: q['statistics'] for q in api(a, 'GET', '/api/queues')
                if any(q['statistics'].get(s) for s in ('active', 'waiting', 'failed'))}
    except (urllib.error.HTTPError, KeyError, TypeError):
        old = api(a, 'GET', '/api/jobs')
        return {k: v['jobCounts'] for k, v in old.items() if any(v['jobCounts'].get(s) for s in ('active', 'waiting', 'failed'))}


def collect(a, queries):
    snap = {'version': (api(a, 'GET', '/api/server/about') or {}).get('version'), 'counts': {}, 'searches': {}}
    for name, sql in COUNTS.items():
        snap['counts'][name] = psql(a, sql)                      # None when a table does not exist in this version
    snap['postgres'] = psql(a, 'show server_version')
    snap['migrations'] = psql(a, 'select count(*) from kysely_migrations')
    snap['settings'] = first(a, [('GET', '/api/admin/config'), ('GET', '/api/system-config')])
    for q in queries:
        try:
            r = api(a, 'POST', '/api/search/smart', {'query': q, 'size': 20})
            snap['searches'][q] = [x['id'] for x in r['assets']['items']]
        except Exception as e:                                    # search needs machine learning; say so and go on
            snap['searches'][q] = None
            print(f'search {q!r} failed: {e!r}')
    return snap


def flat(o, p=''):
    out = {}
    if isinstance(o, dict):
        for k, v in o.items():
            out.update(flat(v, f'{p}.{k}' if p else k))
    else:
        out[p] = o
    return out


def show(key, value):
    return '<hidden>' if value not in (None, '', '<absent>') and any(w in key.lower() for w in SECRET) else json.dumps(value)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=['snapshot', 'compare'])
    ap.add_argument('--dir', required=True); ap.add_argument('--api-key-file', required=True)
    ap.add_argument('--server', default='http://localhost:2283'); ap.add_argument('--query', action='append', default=[])
    ap.add_argument('--db-container', default='immich_postgres'); ap.add_argument('--db-user', default='postgres'); ap.add_argument('--db-name', default='immich')
    ap.add_argument('--server-container', default='immich_server')
    ap.add_argument('--delete', action='store_true', help='compare: remove the snapshot folder afterwards')
    a = ap.parse_args()
    a.key = open(os.path.expanduser(a.api_key_file)).read().strip()
    path = os.path.join(a.dir, 'snapshot.json')
    if a.command == 'snapshot':
        os.makedirs(a.dir, mode=0o700, exist_ok=True)
        snap = collect(a, a.query or QUERIES)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(snap, f)
        print(f'snapshot of Immich {snap["version"]} on Postgres {snap["postgres"]}: {snap["counts"]["assets (not in trash)"]} assets, '
              f'{snap["migrations"]} migrations, {len(snap["searches"])} searches. Written to {path} (mode 600, contains the settings).')
        return 0
    old = json.load(open(path))
    new = collect(a, list(old['searches']))
    problems = 0
    print(f'version:    {old["version"]} -> {new["version"]}')
    print(f'Postgres:   {old["postgres"]} -> {new["postgres"]}')
    print(f'migrations: {old["migrations"]} -> {new["migrations"]}')
    changed = {k: (old['counts'].get(k), new['counts'].get(k)) for k in COUNTS if old['counts'].get(k) != new['counts'].get(k)}
    if changed:
        problems += 1
        print('row counts that changed (uploads, deletions and logins since the snapshot also change them):')
        for k, (x, y) in changed.items():
            print(f'   {k}: {x} -> {y}')
    else:
        print(f'row counts: all {len(COUNTS)} identical')
    fo, fn = flat(old.get('settings') or {}), flat(new.get('settings') or {})
    diffs = [k for k in sorted(set(fo) | set(fn)) if fo.get(k, '<absent>') != fn.get(k, '<absent>')]
    print(f'settings:   {len(diffs)} of {len(set(fo) | set(fn))} values changed' + (':' if diffs else ''))
    for k in diffs:
        print(f'   {k}: {show(k, fo.get(k, "<absent>"))} -> {show(k, fn.get(k, "<absent>"))}')
    total = same = top = n = 0
    for q, ids in old['searches'].items():
        now = new['searches'].get(q)
        if ids is None or now is None:
            continue
        n += 1; total += len(ids); same += len(set(ids) & set(now)); top += ids[:1] == now[:1]
    if n:
        print(f'searches:   same top result in {top} of {n}; {same} of {total} of the top-20 results are the same')
        problems += top < n
    r = subprocess.run(DOCKER + ['exec', a.server_container, 'immich-admin', 'schema-check'], capture_output=True, text=True)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    print('schema:     ' + (lines[-1].strip() if lines else 'check not available'))
    busy = busy_queues(a)
    print('queues:     ' + ('idle, nothing failed' if not busy else json.dumps({k: {s: c.get(s, 0) for s in ("active", "waiting", "failed")} for k, c in busy.items()})))
    print('RESULT: ' + ('looks the same as before the upgrade' if not problems else 'differences above need a look'))
    if a.delete:
        shutil.rmtree(a.dir); print(f'removed {a.dir}')
    else:
        print(f'The snapshot in {a.dir} contains the settings. Delete the folder when you are done.')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())

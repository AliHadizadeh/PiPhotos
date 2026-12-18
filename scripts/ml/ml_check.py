#!/usr/bin/env python3
"""Check machine-learning containers against what Immich already stored. Standard library only.

For a sample of photos it sends the preview to each machine-learning address, the way Immich does, and compares:
  - the search embedding with the one in the database (cosine similarity),
  - the number of faces with the number of detected faces in the database,
  - the number of text lines with the number of OCR lines in the database.
It also compares one text embedding between the addresses. Nothing is written anywhere.

Use it after an upgrade of Immich or of a machine-learning image, after a change of the model files, and when a
GPU container gives results you do not trust.

  ml_check.py --api-key-file ~/.config/immich-tools/admin.key [--sample 30] [--target NAME=URL ...]

Without --target it checks every address in Immich's settings. An address that only resolves inside Docker
(http://immich-machine-learning:3003) is replaced by the address of that container.

Run it on the Pi. It calls `docker` for read-only database queries: run it as a user that may do that, or set
DOCKER="sudo docker".
"""
import argparse, concurrent.futures as cf, json, os, shlex, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, uuid

DOCKER = shlex.split(os.environ.get('DOCKER', 'docker'))


def api(server, key, method, path, body=None):
    req = urllib.request.Request(server.rstrip('/') + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={'x-api-key': key, 'Content-Type': 'application/json', 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def settings(server, key):
    for path in ('/api/admin/config', '/api/system-config'):
        try:
            return api(server, key, 'GET', path)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405, 410):
                raise
    sys.exit('this server has no settings route this tool knows')


def psql(a, sql):
    r = subprocess.run(DOCKER + ['exec', a.db_container, 'psql', '-U', a.db_user, '-d', a.db_name, '-At', '-F', '\t', '-c', sql],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit('database query failed: ' + r.stderr.strip()[:300])
    return [line.split('\t') for line in r.stdout.splitlines() if line]


def predict(url, entries, image=None, text=None, timeout=600):
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="entries"\r\n\r\n{json.dumps(entries)}\r\n'.encode()]
    if text is not None:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="text"\r\n\r\n{text}\r\n'.encode())
    if image is not None:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="image"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + image + b'\r\n')
    parts.append(f'--{b}--\r\n'.encode())
    req = urllib.request.Request(url.rstrip('/') + '/predict', data=b''.join(parts), headers={'Content-Type': f'multipart/form-data; boundary={b}'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def vec(v):
    return json.loads(v) if isinstance(v, str) else v


def cos(x, y):
    return sum(p * q for p, q in zip(x, y)) / ((sum(p * p for p in x) ** 0.5) * (sum(q * q for q in y) ** 0.5))


def sample(a):
    base = '''select a.id, f.path,
      (select count(*) from asset_face af where af."assetId" = a.id and af."sourceType" = 'machine-learning' and af."deletedAt" is null) as faces,
      (select count(*) from asset_ocr o where o."assetId" = a.id) as ocr
     from asset a join asset_file f on f."assetId" = a.id and f.type = 'preview' join smart_search s on s."assetId" = a.id
     where a.type = 'IMAGE' and a."deletedAt" is null'''
    items, seen = [], set()
    for group, cond in (('random', 'true'), ('faces', 'faces >= 2'), ('text', 'ocr >= 3')):
        for i, path, faces, ocr in psql(a, f"select * from ({base}) b where {cond} order by md5(id::text || '{a.seed}') limit {a.sample}"):
            if i not in seen:
                seen.add(i)
                items.append({'id': i, 'file': os.path.join(a.media_root, path.replace('/data/', '', 1)), 'faces': int(faces), 'ocr': int(ocr), 'group': group})
    if not items:
        sys.exit('no photos with a preview and a search embedding found')
    ids = ','.join(f"'{x['id']}'" for x in items)
    emb = {i: json.loads(e) for i, e in psql(a, f'select "assetId", embedding::text from smart_search where "assetId" in ({ids})')}
    for x in items:
        x['emb'] = emb[x['id']]
    return items


def targets(a, urls):
    if a.target:
        return [t.split('=', 1) for t in a.target]
    out = []
    for n, url in enumerate(urls, 1):
        host = urllib.parse.urlparse(url).hostname or ''
        if '.' not in host and host != 'localhost':        # a Docker service name: use the container's own address
            r = subprocess.run(DOCKER + ['inspect', a.ml_container, '--format', '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}'],
                               capture_output=True, text=True)
            ip = r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else None
            if not ip:
                print(f'skipping {url}: cannot resolve it from here'); continue
            url = url.replace(host, ip, 1)
        out.append([f'address {n} ({url})', url])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--server', default='http://localhost:2283'); ap.add_argument('--api-key-file', required=True)
    ap.add_argument('--media-root', default='/mnt/immich/media'); ap.add_argument('--sample', type=int, default=30, help='photos per group (random, faces, text)')
    ap.add_argument('--target', action='append', default=[], metavar='NAME=URL'); ap.add_argument('--conc', type=int, default=4)
    ap.add_argument('--min-cosine', type=float, default=0.999); ap.add_argument('--seed', default='ml-check')
    ap.add_argument('--db-container', default='immich_postgres'); ap.add_argument('--db-user', default='postgres'); ap.add_argument('--db-name', default='immich')
    ap.add_argument('--ml-container', default='immich_machine_learning')
    a = ap.parse_args()
    key = open(os.path.expanduser(a.api_key_file)).read().strip()
    ml = settings(a.server, key)['machineLearning']
    clip, face, ocr = ml['clip']['modelName'], ml['facialRecognition'], ml.get('ocr') or {}
    e_clip = {'clip': {'visual': {'modelName': clip}}}
    e_text = {'clip': {'textual': {'modelName': clip, 'options': {'language': 'en'}}}}
    e_face = {'facial-recognition': {'detection': {'modelName': face['modelName'], 'options': {'minScore': face['minScore']}}, 'recognition': {'modelName': face['modelName']}}}
    e_ocr = {'ocr': {'detection': {'modelName': ocr.get('modelName'), 'options': {'minScore': ocr.get('minDetectionScore', 0.5), 'maxResolution': ocr.get('maxResolution', 736)}},
                     'recognition': {'modelName': ocr.get('modelName'), 'options': {'minScore': ocr.get('minRecognitionScore', 0.8)}}}} if ocr.get('enabled', True) and ocr.get('modelName') else None
    items = sample(a)
    print(f'{len(items)} photos; models: search {clip}, faces {face["modelName"]}, text {ocr.get("modelName") if e_ocr else "off"}')
    text_vecs, failed = {}, False
    for name, url in targets(a, ml['urls']):
        st = {'n': 0, 'err': 0, 'first': None, 'cos': [], 'face_eq': 0, 'face_got': 0, 'face_exp': 0, 'ocr_eq': 0, 'ocr_got': 0, 'ocr_exp': 0}
        lock = threading.Lock()
        try:
            text_vecs[name] = vec(predict(url, e_text, text='a quiet lake at sunset')['clip'])
            first = open(items[0]['file'], 'rb').read()
            for e in (e_clip, e_face, e_ocr):
                if e:
                    predict(url, e, image=first)        # loads the model before the timed run
        except Exception as e:
            print(f'== {name}: NOT REACHABLE or failing: {e!r}'); failed = True; continue

        def work(x):
            res = {}
            try:
                img = open(x['file'], 'rb').read()
                res['cos'] = cos(vec(predict(url, e_clip, image=img)['clip']), x['emb'])
                res['faces'] = len(predict(url, e_face, image=img)['facial-recognition'])
                if e_ocr:
                    res['ocr'] = len(predict(url, e_ocr, image=img)['ocr'].get('text', []))
            except Exception as e:
                with lock:
                    st['err'] += 1; st['first'] = st['first'] or repr(e)
            with lock:
                st['n'] += 1
                if 'cos' in res: st['cos'].append(res['cos'])
                if 'faces' in res: st['face_eq'] += res['faces'] == x['faces']; st['face_got'] += res['faces']; st['face_exp'] += x['faces']
                if 'ocr' in res: st['ocr_eq'] += res['ocr'] == x['ocr']; st['ocr_got'] += res['ocr']; st['ocr_exp'] += x['ocr']
        t0 = time.time()
        with cf.ThreadPoolExecutor(max_workers=a.conc) as ex:
            list(ex.map(work, items))
        wall = time.time() - t0
        c = sorted(st['cos']) or [0.0]
        ok = st['err'] == 0 and c[0] >= a.min_cosine
        failed = failed or not ok
        print(f'== {name}: {"OK" if ok else "CHECK"}; {st["n"]} photos in {wall:.0f} s ({st["n"] / wall:.1f} per second), errors {st["err"]}' + (f' (first: {st["first"]})' if st['first'] else ''))
        print(f'   search embedding vs database: mean cosine {sum(c) / len(c):.5f}, lowest {c[0]:.5f}')
        print(f'   faces: same count in {st["face_eq"]} of {st["n"]} photos; found {st["face_got"]}, stored {st["face_exp"]}')
        if e_ocr:
            print(f'   text: same line count in {st["ocr_eq"]} of {st["n"]} photos; found {st["ocr_got"]} lines, stored {st["ocr_exp"]}')
    names = list(text_vecs)
    for other in names[1:]:
        print(f'text embedding, {names[0]} vs {other}: cosine {cos(text_vecs[names[0]], text_vecs[other]):.6f}')
    print('Face and text counts may differ by a few between a GPU and a CPU. A GPU that finds far fewer text lines than')
    print('the database holds is the half-precision fault described in docs/10-upgrading.md.')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()

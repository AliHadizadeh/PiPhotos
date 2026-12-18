# 4. Machine learning on a GPU machine

Optional. Time: 1 hour. Result: face detection, smart search and OCR run on a computer with an NVIDIA GPU. The Pi keeps thumbnails, metadata and video transcoding, and falls back to its own container when the GPU machine is off.

## 4.1 Why

Measured on a Titan Xp against a loaded Pi 5:

| Task | GPU machine | Pi 5 |
|---|---|---|
| Smart search embedding, one photo | 26 ms | 1.1 s |
| Face detection and recognition, one photo | 40 ms | 2 s |
| Search text encoding | 70 to 90 ms | 400 to 560 ms |

The first pass over 100,000 photos takes one night with the GPU and two weeks without it.

## 4.2 The GPU machine

Any Windows or Linux machine with an NVIDIA card with 8 GB or more of VRAM. Our notes are for Windows 11 with Docker Desktop.

1. Install the NVIDIA driver. For Pascal cards such as the Titan Xp use the 580 series, the last branch that supports them. Check:

```
nvidia-smi
```

2. Install WSL 2, then Docker Desktop with the WSL 2 engine. GPU access is built in. Check:

```
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

3. Create a folder, copy `scripts/ml/docker-compose.gpu-machine.yml` into it as `docker-compose.yml`, and start it:

```
docker compose up -d
docker compose logs -f
```

The first start downloads about 4 GB. Wait for "Application startup complete".

4. Check locally:

```
curl.exe http://localhost:3003/ping
```

Expect `pong`.

## 4.3 Two containers, not one

The compose file starts two containers:

- **GPU container, port 3003**: face detection, smart search and text recognition (OCR).
- **CPU container, port 3004**: the same models without the GPU. It takes a request when the GPU container fails or restarts.

Immich tries the addresses in order, so the GPU container comes first ([4.5](#45-tell-immich)).

With Immich 3 the CPU container had to come first. OCR on CUDA crashed the GPU container when search and faces also ran, and 18 % of requests failed. The model files of Immich 4 ended that for the text model we use, PP-OCRv5_mobile.

**Model files in Immich 4.** Immich 4 downloads new model files by default (`MACHINE_LEARNING_MODEL_REVISION`, default `v2`; the value `main` keeps the earlier files). The results equal the earlier ones, so no job needs a second run. They are faster. One photo here is search, faces and text recognition together:

| Where | Earlier files | Immich 4 files |
|---|---|---|
| GPU container | 3.7 photos per second | 16 photos per second |
| CPU container on the GPU machine | 1.4 | 3.2 |
| The Pi's own container | 0.45 | 0.51 |

On a GPU the new files run at half precision and take more video memory: 7 to 8 GB per card here, against 3 GB before. Watch `nvidia-smi` during the first pass on a smaller card.

**The newer text models.** The PP-OCRv6 models lose text at half precision on our Pascal-era cards. PP-OCRv6_small returned no text for 2.5 % of the photos with text. PP-OCRv6_medium did so for 28 %. The log shows no error. On a CPU both work, and they read 7 % and 18 % more text than PP-OCRv5_mobile. If you want them on such a card, put the CPU container first, or wait for the fix (Immich issue 33536).

## 4.4 Make it reachable from the Pi

1. Give the machine a fixed address in the router.
2. Open the firewall. Docker Desktop opens its ports for the Public profile only. On a home network Windows uses the Private profile, and the Pi's requests time out. Add one rule in an administrator PowerShell:

```powershell
New-NetFirewallRule -DisplayName "Immich ML 3003-3004" -Direction Inbound -Protocol TCP -LocalPort 3003,3004 -Action Allow -Profile Any
```

3. Stop the machine from sleeping while the first pass runs:

```powershell
powercfg /change standby-timeout-ac 0
```

4. Check from the Pi:

```bash
curl http://<gpu-machine>:3003/ping
curl http://<gpu-machine>:3004/ping
```

## 4.5 Tell Immich

Put the GPU machine first and keep the Pi's own container as the last entry. Immich tries the addresses in order and skips a dead one.

```bash
python3 scripts/ml/set_remote_ml.py --api-key-file ~/.config/immich-tools/admin.key \
  --add-url http://<gpu-machine>:3003 --add-url http://<gpu-machine>:3004 \
  --concurrency faceDetection=4 --concurrency smartSearch=4 --concurrency ocr=6
```

The URL order after that: 3003 (GPU), 3004 (CPU), then `http://immich-machine-learning:3003` (the Pi). `--add-url` keeps the order you give.

Check in the GPU container's log that "Available ORT providers" lists `CUDAExecutionProvider` when the first job arrives.

## 4.6 Security

The containers have no authentication. They receive a preview of every photo. Keep the ports on the home network. Never forward them on the router.

## 4.7 Pitfalls we met

- **Sleep loops.** Immich pings the machine-learning addresses. A sleeping Windows machine with "wake on pattern match" wakes up for the ping, sleeps again, and loops. Either keep it awake during the pass, or turn off wake on pattern match in the network adapter's power settings.
- **"fetch failed" lines** in the Immich log a few times an hour under load. These are keep-alive races with the CPU container. Immich retries on the next address. Harmless.
- **Model choice is final.** Pick the search model before the first pass ([chapter 3](03-configure.md)).
- **Version lock.** Upgrade the machine-learning images on the GPU machine together with Immich on the Pi ([chapter 10](10-upgrading.md)). Same major version.
- **Windows restarts.** Docker Desktop runs per user. After a restart of Windows the containers start only when someone signs in. Until then the Pi does the work, and nothing tells you.

## 4.8 When the GPU machine is off

Nothing breaks. Searches and new uploads use the Pi's own container. It is slow but correct. Embeddings from both agree to six decimals.

## 4.9 Check the results

`scripts/ml/ml_check.py` sends the previews of a sample of photos to every machine-learning address, the way Immich does. It compares the answers with what the database already holds. It writes nothing.

```bash
python3 scripts/ml/ml_check.py --api-key-file ~/.config/immich-tools/admin.key
```

For each address it prints the speed, the errors, the similarity of the search embeddings to the stored ones, and the face and text counts against the stored ones:

```
== address 1 (http://<gpu-machine>:3003): OK; 22 photos in 2 s (8.9 per second), errors 0
   search embedding vs database: mean cosine 0.99998, lowest 0.99974
   faces: same count in 22 of 22 photos; found 41, stored 41
   text: same line count in 18 of 22 photos; found 198 lines, stored 196
```

Run it after every upgrade, after a change of a model or of the address order, and after a driver update on the GPU machine. A GPU and a CPU may differ by a few faces or text lines. A GPU address that finds far fewer text lines than the database holds has the half-precision fault of [4.3](#43-two-containers-not-one). The speed of such a small sample says little. On a GPU the first runs are slow: each worker prepares every model for every image shape once. Use `bench_ml.sh` for speed.

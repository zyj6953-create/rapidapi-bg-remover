# Background Removal API (for RapidAPI)

POST an image, get back a transparent-background PNG. Server-side sibling of
bgvia.com (which runs the model in the browser); this one is a sellable API.

- Model: U2NetP (`u2netp.onnx`, 4.4 MB) via onnxruntime CPU — same model
  family rembg uses, without rembg's heavy dependency tree, so it fits a
  512 MB free instance. Swap in `u2net.onnx` (170 MB, better edges) via
  `MODEL_PATH` when hosting has ≥2 GB RAM.
- Auth: `X-RapidAPI-Proxy-Secret` header checked against env
  `RAPIDAPI_PROXY_SECRET` (constant-time compare). RapidAPI injects this
  header on every proxied request; direct callers without it get 403, so
  nobody can bypass the meter by hitting the origin URL.
- Input: multipart `file=`, raw image body, or JSON `{"image_url": "..."}`.
  Max 12 MB, longer side downscaled to 2048 px. JPG/PNG/WebP.
- Output: `image/png`, RGBA.
- `GET /health` is unauthenticated (uptime pings / platform health checks).

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
mkdir -p models
curl -L -o models/u2netp.onnx https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx
RAPIDAPI_PROXY_SECRET=devsecret PORT=7860 .venv/bin/python app.py
curl -H "X-RapidAPI-Proxy-Secret: devsecret" -F file=@photo.jpg \
     localhost:7860/remove-background -o out.png
```

Verified 2026-12-17 on this VM: health OK; no/wrong secret → 403; correct
secret → 200 PNG in ~1 s (400×300 synthetic + 800×800 photo), background
alpha 0, subject alpha ~255. Test artifacts in `tests/`.

## Hosting: zero-cost options (checked 2026-12-17)

| Option | Cost | Specs | Catch |
|---|---|---|---|
| **Render free** (recommended start) | $0, no card | 512 MB RAM, 0.1 CPU, 750 instance-h/mo, 5 GB egress | Sleeps after 15 min idle, ~1 min wake; first request after sleep may time out at RapidAPI — mitigate with an uptime pinger hitting `/health` every 10 min (750 h ≈ one always-awake service) |
| HuggingFace Spaces Docker | CPU Basic hardware free (2 vCPU/16 GB, sleeps 48 h) **but creating a Docker Space now requires PRO $9/mo** (policy changed; free accounts only static + 2 ZeroGPU Gradio) | Best specs if PRO ever bought | Not zero-cost anymore |
| Koyeb | Free instance exists (512 MB/0.1 vCPU, 1 h sleep) **but new accounts must subscribe Pro $29/mo + card** (since Feb 2026, Mistral acquisition) | — | Not zero-cost for new users |
| Modal | Starter $0 + $30/mo compute credit, per-second billing, scale-to-zero | Fast cold starts, real CPU | Payment method required on file; overage billed — set a budget cap. Good upgrade path once revenue exists |
| Cloudflare Workers | Free tier generous | — | Can't run onnxruntime/rembg-class models in Workers; would need Workers AI (paid per inference, no bg-removal model) — not viable |

**Plan: launch on Render free.** u2netp inference on 0.1 CPU will be slow
(est. 5–20 s/image vs ~1 s locally) — acceptable for a free/basic RapidAPI
tier, and the listing can state typical latency. If it earns, move to
Modal (credit covers a lot) or Render paid ($7/mo, 0.5 CPU) and upgrade
the model to u2net/isnet.

## Deploy to Render (free)

1. Push this folder to a GitHub repo.
2. render.com → New → Blueprint → pick the repo (`render.yaml` included),
   or New → Web Service → Docker, plan **Free**.
3. In the service's Environment tab set `RAPIDAPI_PROXY_SECRET` — but you
   get the value from RapidAPI (next section), so deploy first with a
   placeholder, then update.
4. Note the URL: `https://bg-removal-api.onrender.com` (yours will differ).
5. Optional: free uptime pinger (e.g. UptimeRobot) → GET `/health` every
   10 min to avoid the 15-min sleep. This uses ~720 of the 750 free hours.

## List on RapidAPI

1. rapidapi.com → Provider Dashboard → Add New API → name/description,
   category e.g. "Tools" / image processing.
2. Gateway tab: Base URL = your Render URL. Copy the
   `X-RapidAPI-Proxy-Secret` value shown there → paste into Render env
   `RAPIDAPI_PROXY_SECRET` → redeploy/restart. Now only RapidAPI can call it.
3. Endpoints tab: `POST /remove-background`, form-data param `file`
   (type: binary), response type image/png. Add a second variant with
   JSON `image_url` if wanted.
4. Pricing tab: e.g. Basic free 50 req/mo (hard limit), Pro $9.99/mo
   1,000 req, Ultra $29.99/mo 10,000 req — tune after seeing demand.
   RapidAPI keeps 25%, you get 75%, paid via PayPal the following month.
5. Test from the RapidAPI playground, then publish. Keep the origin URL
   out of the public description.

## Env vars

| Var | Default | Meaning |
|---|---|---|
| `RAPIDAPI_PROXY_SECRET` | (unset = open, dev only) | RapidAPI proxy secret |
| `DIRECT_API_KEY` | unset | Optional `X-Api-Key` for your own calls |
| `PORT` | 7860 | Listen port (Render injects its own) |
| `MODEL_PATH` | `models/u2netp.onnx` | Swap model file |
| `MAX_IMAGE_BYTES` | 12582912 | Upload cap |
| `MAX_IMAGE_DIM` | 2048 | Downscale longer side |
| `ORT_THREADS` | 2 | onnxruntime threads (1 on Render free) |

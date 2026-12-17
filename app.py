"""Background-removal API for RapidAPI listing.

POST /remove-background  (multipart file=..., or raw image body, or JSON {"image_url": ...})
  -> PNG with transparent background.
GET  /health -> {"status": "ok", "model": ...}   (no auth, for uptime pings)

Auth: RapidAPI proxy secret. Set RAPIDAPI_PROXY_SECRET in the environment;
every /remove-background request must carry header X-RapidAPI-Proxy-Secret
with that exact value (RapidAPI injects it; end users never see it).
If the env var is unset the endpoint is open (local dev only) and a warning
is logged. Also accepts DIRECT_API_KEY via X-Api-Key for your own testing.

Model: U2NetP (u2netp.onnx, ~4.7 MB) via onnxruntime CPU by default so it
fits a 512 MB free instance. Set MODEL_PATH to a bigger model
(e.g. u2net.onnx / isnet-general-use.onnx) on beefier hosting; the
pre/post-processing below is the standard U2Net pipeline used by rembg.
"""
import asyncio
import hmac
import io
import logging
import os

import httpx
import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from PIL import Image

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bg-api")

MODEL_PATH = os.getenv("MODEL_PATH", os.path.join(os.path.dirname(__file__), "models", "u2netp.onnx"))
PROXY_SECRET = os.getenv("RAPIDAPI_PROXY_SECRET", "")
DIRECT_API_KEY = os.getenv("DIRECT_API_KEY", "")
MAX_BYTES = int(os.getenv("MAX_IMAGE_BYTES", str(12 * 1024 * 1024)))  # 12 MB
MAX_DIM = int(os.getenv("MAX_IMAGE_DIM", "2048"))  # downscale longer side

app = FastAPI(title="Background Removal API", version="1.0.0")
_session: ort.InferenceSession | None = None
_lock = asyncio.Lock()  # one inference at a time: free tiers have ~0.1-2 vCPU


def get_session() -> ort.InferenceSession:
    global _session
    if _session is None:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.getenv("ORT_THREADS", "2"))
        _session = ort.InferenceSession(MODEL_PATH, sess_options=opts,
                                        providers=["CPUExecutionProvider"])
        log.info("model loaded: %s", MODEL_PATH)
    return _session


def check_auth(proxy_secret: str | None, api_key: str | None) -> None:
    if not PROXY_SECRET and not DIRECT_API_KEY:
        log.warning("no RAPIDAPI_PROXY_SECRET set - endpoint is OPEN (dev only)")
        return
    if PROXY_SECRET and proxy_secret and hmac.compare_digest(proxy_secret, PROXY_SECRET):
        return
    if DIRECT_API_KEY and api_key and hmac.compare_digest(api_key, DIRECT_API_KEY):
        return
    raise HTTPException(status_code=403, detail="Forbidden: missing or invalid proxy secret")


def remove_background(img: Image.Image) -> Image.Image:
    """U2Net salient-object pipeline (same as rembg's u2net/u2netp session)."""
    orig_size = img.size
    rgb = img.convert("RGB")
    resized = rgb.resize((320, 320), Image.LANCZOS)
    arr = np.array(resized).astype(np.float32) / 255.0
    arr = (arr - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array(
        [0.229, 0.224, 0.225], dtype=np.float32)
    arr = arr.transpose(2, 0, 1)[None, :, :, :].astype(np.float32)

    sess = get_session()
    pred = sess.run(None, {sess.get_inputs()[0].name: arr})[0][0, 0]
    pred = (pred - pred.min()) / (pred.max() - pred.min() + 1e-8)
    mask = Image.fromarray((pred * 255).astype(np.uint8)).resize(orig_size, Image.LANCZOS)

    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def process_bytes(data: bytes) -> bytes:
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"Image too large (max {MAX_BYTES // (1024*1024)} MB)")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        raise HTTPException(400, "Invalid image file (use JPG, PNG or WebP)")
    if max(img.size) > MAX_DIM:
        img.thumbnail((MAX_DIM, MAX_DIM), Image.LANCZOS)
    result = remove_background(img)
    buf = io.BytesIO()
    result.save(buf, format="PNG")
    return buf.getvalue()


@app.get("/health")
async def health():
    return {"status": "ok", "model": os.path.basename(MODEL_PATH),
            "auth": bool(PROXY_SECRET or DIRECT_API_KEY)}


@app.get("/")
async def root():
    return {"service": "Background Removal API",
            "endpoint": "POST /remove-background (multipart file, raw body, or JSON image_url)",
            "returns": "image/png with transparent background"}


@app.post("/remove-background")
async def remove_bg(
    request: Request,
    file: UploadFile | None = File(default=None),
    x_rapidapi_proxy_secret: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    check_auth(x_rapidapi_proxy_secret, x_api_key)
    if file is not None:
        data = await file.read()
    elif "application/json" in request.headers.get("content-type", ""):
        body = await request.json()
        url = body.get("image_url")
        if not url or not str(url).startswith(("http://", "https://")):
            raise HTTPException(400, "JSON body must contain image_url (http/https)")
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                raise HTTPException(400, f"Could not fetch image_url (HTTP {resp.status_code})")
            data = resp.content
    else:
        data = await request.body()
    if not data:
        raise HTTPException(400, "No image provided")
    async with _lock:
        png = await asyncio.to_thread(process_bytes, data)
    return Response(content=png, media_type="image/png",
                    headers={"Content-Disposition": 'inline; filename="no-background.png"'})


@app.exception_handler(HTTPException)
async def http_exc(_, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "7860")))

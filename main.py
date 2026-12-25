"""
FastAPI + yt-dlp backend for StreamVault 4K.
Deploy on Render.com (Docker runtime) or any container host.
"""

import subprocess
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import yt_dlp

app = FastAPI(title="StreamVault 4K Backend")

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class CheckRequest(BaseModel):
    url: str
    lang: str = "en"
    country: str = "US"
    platform: str = "Web"


class DownloadRequest(BaseModel):
    url: str
    format: str
    lang: str = "en"
    country: str = "US"


@app.get("/")
def health():
    return {"status": "ok"}


@app.post("/v1/dlp/check")
def check_video(req: CheckRequest):
    if not req.url.strip():
        return {"err_code": 400, "err_msg": "URL is required", "data": None}

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "http_headers": {
            "User-Agent": DESKTOP_UA,
            "Referer": req.url,
        },
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(req.url, download=False)
    except Exception as exc:
        return {"err_code": 502, "err_msg": str(exc), "data": None}

    if not info:
        return {"err_code": 502, "err_msg": "No video metadata extracted", "data": None}

    formats = info.get("formats") or ([info] if info.get("format_id") is not None else [])

    download_list, raw_video, raw_audio = [], [], []
    for f in formats:
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        raw_id = f.get("format_id")
        fmt_id = str(raw_id) if raw_id is not None else ""
        height = f.get("height") or 0
        format_note = f.get("format_note") or ""

        if height:
            res_text = f"{height}p"
        elif format_note:
            res_text = str(format_note)
        elif vcodec == "none" and acodec != "none":
            res_text = "audio"
        else:
            res_text = fmt_id or "video"

        entry = {
            "id": fmt_id,
            "ext": str(f.get("ext") or "mp4"),
            "res_text": res_text,
            "filesize": int(f.get("filesize") or f.get("filesize_approx") or 0),
            "vcodec": vcodec,
            "acodec": acodec,
        }

        if vcodec == "none" and acodec != "none":
            raw_audio.append(entry)
        elif acodec == "none" and vcodec != "none":
            raw_video.append(entry)
        else:
            download_list.append(entry)

    return {
        "err_code": 0,
        "err_msg": "",
        "data": {
            "id": str(info.get("id") or ""),
            "title": info.get("title") or "Video",
            "duration": info.get("duration") or 0,
            "thumbnail": info.get("thumbnail") or "",
            "download": download_list,
            "raw_video": raw_video,
            "raw_audio": raw_audio,
        },
    }


@app.post("/v1/dlp/download")
def download_video(req: DownloadRequest):
    if not req.url.strip() or not req.format.strip():
        raise HTTPException(status_code=400, detail="url and format are required")

    cmd = [
        "yt-dlp",
        "--no-warnings",
        "--no-progress",
        "--user-agent", DESKTOP_UA,
        "--referer", req.url,
        "-f", req.format,
        "-o", "-",
        "--",
        req.url,
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to start yt-dlp: {exc}")

    if proc.stdout is None:
        raise HTTPException(status_code=500, detail="Failed to open yt-dlp output stream")

    def stream_chunks():
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

    return StreamingResponse(stream_chunks(), media_type="application/octet-stream")

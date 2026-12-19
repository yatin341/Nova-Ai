import re
import shutil
import uuid
import logging

from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import requests
import main

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse



BASE = Path(__file__).resolve().parent
RUNTIME_DIR = Path("/tmp/nova-ai")

OUT = RUNTIME_DIR / "outputs"
UPLOADS = RUNTIME_DIR / "uploads"
FRONTEND = BASE / "public"

OUT.mkdir(parents=True, exist_ok=True)
UPLOADS.mkdir(parents=True, exist_ok=True)


app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


ALLOWED = {
    ".png", ".jpg", ".jpeg", ".webp",
    ".mp4", ".mov", ".webm"
}



def fail(msg: str) -> dict:
    return {"reply": msg}


def save_upload(f: UploadFile) -> str:
    ext = Path(f.filename or "").suffix.lower()

    if ext not in ALLOWED:
        raise ValueError("Unsupported file type.")

    path = UPLOADS / f"{uuid.uuid4().hex}{ext}"

    with open(path, "wb") as output:
        shutil.copyfileobj(f.file, output)

    return str(path)


def publish(src: str, ext: str) -> str:
    name = f"{uuid.uuid4().hex}{ext}"
    destination = OUT / name

    shutil.copy(src, destination)

    return f"/files/{name}"


def run_video(call) -> Optional[str]:
    before = set(OUT.glob("*.mp4"))

    call()

    files = (set(OUT.glob("*.mp4")) - before) or set(OUT.glob("*.mp4"))

    if not files:
        return None

    latest = max(files, key=lambda p: p.stat().st_mtime)

    return f"/files/{latest.name}"



def get_weather(city: str) -> str:
    city = city.strip()

    if not city:
        return "Please provide a city name."

    response = requests.get(
        f"https://wttr.in/{requests.utils.quote(city)}?format=j1",
        timeout=10,
    )

    response.raise_for_status()

    current = response.json()["current_condition"][0]
    description = current["weatherDesc"][0]["value"].lower()

    return (
        f"It's {current['temp_C']}°C in {city}, "
        f"feels like {current['FeelsLikeC']}°C, "
        f"with {description}."
    )



def is_time_question(text: str) -> bool:
    text = re.sub(r"\s+", " ", text.lower().strip())

    patterns = [
        r"^time$",
        r"\bwhat(?:'s| is) the time\b",
        r"\bwhat time is it\b",
        r"\bcurrent time\b",
        r"\btell me (?:the )?(?:current )?time\b",
        r"\btime right now\b",
        r"\bshow me the time\b",
        r"\bgive me (?:the )?(?:current )?time\b",
    ]

    return any(re.search(pattern, text) for pattern in patterns)


def get_indian_time() -> str:
    return datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).strftime("%I:%M %p")



def detect_intent(text: str, uploaded_file=None):
    value = text.strip()
    low = value.lower()

    image_patterns = [
        r"(?:generate|create|make|draw)\s+(?:me\s+)?"
        r"(?:an?\s+)?(?:photo|picture|image)\s+(?:of|showing)\s+(.+)",

        r"(?:imagine|visualize|picture)\s+(?:a\s+|an\s+|the\s+)?(.+)",

        r"(?:i wish i had|i want|i need)\s+(?:a\s+|an\s+)?"
        r"(?:photo|picture|image)\s+of\s+(.+)",

        r"(?:show me|give me)\s+(?:a\s+|an\s+)?"
        r"(?:photo|picture|image)\s+of\s+(.+)",
    ]

    for pattern in image_patterns:
        match = re.search(pattern, low)

        if match:
            prompt = match.group(1).strip()

            if prompt:
                return "image", prompt

    video_patterns = [
        r"(?:generate|create|make)\s+(?:me\s+)?"
        r"(?:a\s+|an\s+)?video\s+(?:of|showing)\s+(.+)",

        r"(?:i want|i need)\s+(?:a\s+)?video\s+of\s+(.+)",
    ]

    for pattern in video_patterns:
        match = re.search(pattern, low)

        if match:
            prompt = match.group(1).strip()

            if prompt:
                return "video", prompt

    if uploaded_file and uploaded_file.content_type:

        if uploaded_file.content_type.startswith("image/"):

            if re.search(r"\b(animate|bring to life)\b", low):
                return "animate", value

            if re.search(
                r"\b(edit|modify|change|remove|replace|enhance)\b",
                low
            ):
                return "edit-image", value

        if uploaded_file.content_type.startswith("video/"):

            if re.search(
                r"\b(edit|modify|change|trim|enhance)\b",
                low
            ):
                return "edit-video", value

    return "", value




@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/time")
def current_time():
    return {
        "reply": f"The current time in India is {get_indian_time()}."
    }




@app.get("/files/{filename}")
def get_media(filename: str):
    safe_name = Path(filename).name
    file_path = OUT / safe_name

    if not file_path.is_file():
        return {"error": "Media file not found"}

    return FileResponse(file_path)


@app.post("/api/chat")
def chat(
    message: str = Form(""),
    mode: str = Form(""),
    file: Optional[UploadFile] = File(None),
):

    text = message.strip()
    low = text.lower().strip()

    try:

        if not mode and is_time_question(text):
            return {
                "reply": (
                    f"The current time in India is "
                    f"{get_indian_time()}."
                )
            }

        if not mode:

            detected_mode, detected_prompt = detect_intent(text, file)

            if detected_mode:
                mode = detected_mode
                text = detected_prompt
                low = text.lower().strip()

                print(f"Nova detected intent: {mode}")
                print(f"Prompt: {text}")

        if mode == "image":

            path = main.generate_image(text)

            if not path:
                return fail(
                    "Image generation failed. "
                    "Check the server logs."
                )

            return {
                "reply": "Here's your generated image.",
                "media": {
                    "type": "image",
                    "url": publish(path, ".png"),
                },
            }

        if mode == "edit-image":

            if not file:
                return fail("Please attach a photo to edit.")

            path = main.ai_edit_image(
                save_upload(file),
                text
            )

            if not path:
                return fail("Image editing failed.")

            return {
                "reply": "Here's your edited image.",
                "media": {
                    "type": "image",
                    "url": publish(path, ".png"),
                },
            }

        if mode == "video":

            url = run_video(
                lambda: main.client.v1.text_to_video.generate(
                    name="My AI Video",
                    end_seconds=5,
                    aspect_ratio="16:9",
                    resolution="480p",
                    style={"prompt": text},
                    wait_for_completion=True,
                    download_outputs=True,
                    download_directory=str(OUT),
                )
            )

            if not url:
                return fail("Video generation failed.")

            return {
                "reply": "Your video is ready.",
                "media": {
                    "type": "video",
                    "url": url,
                },
            }

        if mode == "animate":

            if not file:
                return fail("Please attach a photo to animate.")

            image_path = save_upload(file)

            url = run_video(
                lambda: main.client.v1.image_to_video.generate(
                    name="Animated Image",
                    end_seconds=5,
                    resolution="480p",
                    assets={"image_file_path": image_path},
                    style={"prompt": text},
                    wait_for_completion=True,
                    download_outputs=True,
                    download_directory=str(OUT),
                )
            )

            if not url:
                return fail("Animation failed.")

            return {
                "reply": "Your photo is now animated.",
                "media": {
                    "type": "video",
                    "url": url,
                },
            }

        if mode == "edit-video":

            if not file:
                return fail("Please attach a video to edit.")

            video_path = save_upload(file)

            url = run_video(
                lambda: main.client.v1.video_to_video.generate(
                    name="Edited Video",
                    assets={
                        "video_file_path": video_path,
                        "video_source": "file",
                    },
                    start_seconds=0,
                    end_seconds=15,
                    style={
                        "art_style": "3D Render",
                        "model": "default",
                        "prompt": text,
                        "prompt_type": "default",
                        "version": "default",
                    },
                    fps_resolution="HALF",
                    wait_for_completion=True,
                    download_outputs=True,
                    download_directory=str(OUT),
                )
            )

            if not url:
                return fail("Video editing failed.")

            return {
                "reply": "Your edited video is ready.",
                "media": {
                    "type": "video",
                    "url": url,
                },
            }

        if mode == "weather":
            return {"reply": get_weather(text)}

        match = re.search(
            r"(?:weather|temperature)\s+(?:in|of|at)\s+(.+)",
            low,
        )

        if match:
            return {
                "reply": get_weather(match.group(1).strip())
            }

        answer = main.aiprocess(text)

        return {
            "reply": answer or "Sorry, I couldn't come up with an answer."
        }

    except Exception:
        logging.exception("Error processing /api/chat")

        return fail(
            "Something went wrong while processing your request. "
            "Please try again or check the server logs."
        )

import asyncio
import base64
import json
import os
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Optional

import aiofiles
import anthropic
from colorthief import ColorThief
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from starlette.requests import Request

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
if not ANTHROPIC_API_KEY:
    raise RuntimeError("ANTHROPIC_API_KEY not set in environment")

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

BASE_DIR = Path(__file__).parent
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Creative Analysis Tool")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

ALLOWED_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_LONG_EDGE = 1568
STAGE1_SEMAPHORE = asyncio.Semaphore(5)

STAGE1_SYSTEM = (
    "You are an expert visual analyst specializing in performance marketing creatives. "
    "Analyze the provided ad image and return ONLY valid JSON — no markdown, no commentary."
)

STAGE1_PROMPT = """Analyze this ad creative and return a JSON object with exactly these fields:
{
  "objects": ["list of key visual objects/elements in the ad"],
  "text_detected": ["all text strings visible in the image"],
  "cta_text": "the call-to-action text if present, or null",
  "colors_perceived": ["top 5 colors you perceive as dominant/meaningful, as hex codes"],
  "mood": "one of: energetic, calm, luxurious, playful, urgent, trustworthy, aspirational, edgy",
  "composition_notes": "brief description of layout, hierarchy, use of space",
  "platform_fit_score": <integer 1-10 for how well this creative fits the declared platform>,
  "platform_fit_reasoning": "one sentence explaining the score"
}

Return ONLY the JSON object. No markdown fences, no explanation."""

STAGE2_SYSTEM = (
    "You are a senior performance creative strategist. "
    "Given per-ad analysis data and business context, synthesize actionable creative strategy. "
    "Return ONLY valid JSON — no markdown, no commentary."
)

def build_stage2_prompt(analyses: list[dict], business_context: str, goals: str) -> str:
    analyses_json = json.dumps(analyses, indent=2)
    return f"""You have analyzed the following ad creatives:

{analyses_json}

Business Context:
{business_context}

Goals:
{goals}

Based on this data, return a JSON object with exactly these fields:
{{
  "recommended_palettes": [
    {{
      "name": "palette name",
      "colors": ["#hex1", "#hex2", "#hex3", "#hex4"],
      "rationale": "why this palette works for the brand/goal"
    }}
  ],
  "winning_objects": ["visual elements that appear in high-performing contexts"],
  "winning_copy_patterns": ["copy patterns, formulas, or styles that appear effective"],
  "platform_insights": {{
    "TikTok": {{
      "whats_working": "what's performing well",
      "gaps": "what's missing or underperforming",
      "format_recommendation": "specific format advice"
    }},
    "Instagram": {{
      "whats_working": "what's performing well",
      "gaps": "what's missing or underperforming",
      "format_recommendation": "specific format advice"
    }},
    "Meta": {{
      "whats_working": "what's performing well",
      "gaps": "what's missing or underperforming",
      "format_recommendation": "specific format advice"
    }}
  }},
  "iteration_suggestions": [
    {{
      "title": "short title",
      "description": "what to create",
      "hypothesis": "why this will perform better",
      "platform": "TikTok | Instagram | Meta | All",
      "priority": "high | medium | low"
    }}
  ]
}}

Provide 5-7 iteration_suggestions sorted by priority (high first).
Provide 3-5 recommended_palettes.
Only include platform_insights for platforms that appear in the ad data.
Return ONLY the JSON object. No markdown fences, no explanation."""


def safe_parse_claude_json(text: str) -> dict:
    """Strip markdown fences and parse JSON safely."""
    text = text.strip()
    # Remove ```json ... ``` or ``` ... ``` wrappers
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = text.strip()
    return json.loads(text)


def rgb_to_hex(rgb: tuple) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def extract_dominant_colors(file_path: str, count: int = 6) -> list[str]:
    try:
        ct = ColorThief(file_path)
        if count == 1:
            color = ct.get_color(quality=1)
            return [rgb_to_hex(color)]
        palette = ct.get_palette(color_count=count, quality=1)
        return [rgb_to_hex(c) for c in palette]
    except Exception:
        return []


def resize_image(file_path: str, max_long_edge: int = MAX_LONG_EDGE) -> str:
    """Resize image so its longest edge <= max_long_edge. Returns same path."""
    with Image.open(file_path) as img:
        w, h = img.size
        if max(w, h) <= max_long_edge:
            return file_path
        scale = max_long_edge / max(w, h)
        new_w, new_h = int(w * scale), int(h * scale)
        img = img.resize((new_w, new_h), Image.LANCZOS)
        # Convert RGBA/P to RGB for JPEG compatibility
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        img.save(file_path)
    return file_path


def image_to_base64(file_path: str) -> tuple[str, str]:
    """Return (base64_data, media_type) for the image."""
    ext = Path(file_path).suffix.lower()
    media_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }
    media_type = media_map.get(ext, "image/jpeg")
    with open(file_path, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode("utf-8")
    return data, media_type


async def analyze_single_image(image_info: dict, platform: str) -> dict:
    """Stage 1: analyze one image with Claude vision. Returns analysis dict."""
    file_path = image_info["file_path"]
    b64_data, media_type = image_to_base64(file_path)

    async with STAGE1_SEMAPHORE:
        loop = asyncio.get_event_loop()
        response = await loop.run_in_executor(
            None,
            lambda: client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=1024,
                system=STAGE1_SYSTEM,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": b64_data,
                                },
                            },
                            {
                                "type": "text",
                                "text": f"Platform: {platform}\n\n{STAGE1_PROMPT}",
                            },
                        ],
                    }
                ],
            ),
        )

    raw = response.content[0].text
    analysis = safe_parse_claude_json(raw)
    analysis["filename"] = image_info["filename"]
    analysis["platform"] = platform
    analysis["dominant_colors"] = image_info["dominant_colors"]
    analysis["thumbnail_url"] = image_info["thumbnail_url"]
    return analysis


async def synthesize_strategy(
    analyses: list[dict], business_context: str, goals: str
) -> dict:
    """Stage 2: text-only synthesis call to Claude."""
    prompt = build_stage2_prompt(analyses, business_context, goals)

    loop = asyncio.get_event_loop()
    response = await loop.run_in_executor(
        None,
        lambda: client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=4096,
            system=STAGE2_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        ),
    )

    raw = response.content[0].text
    return safe_parse_claude_json(raw)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/upload")
async def upload(
    files: list[UploadFile] = File(...),
    platforms: list[str] = Form(...),
):
    """Accept images, validate, resize, extract colors, persist to disk."""
    if len(files) != len(platforms):
        raise HTTPException(
            status_code=400,
            detail="Number of files must match number of platforms",
        )

    results = []
    for file, platform in zip(files, platforms):
        if file.content_type not in ALLOWED_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {file.content_type}. Allowed: JPEG, PNG, GIF, WEBP",
            )

        ext = Path(file.filename or "image").suffix or ".jpg"
        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest_path = UPLOADS_DIR / safe_name

        contents = await file.read()
        async with aiofiles.open(str(dest_path), "wb") as f:
            await f.write(contents)

        # Validate image and resize
        try:
            resize_image(str(dest_path))
        except Exception as e:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Invalid image file: {e}")

        dominant_colors = extract_dominant_colors(str(dest_path), count=6)

        results.append(
            {
                "filename": file.filename,
                "platform": platform,
                "file_path": str(dest_path),
                "thumbnail_url": f"/uploads/{safe_name}",
                "dominant_colors": dominant_colors,
                "media_type": file.content_type,
            }
        )

    return JSONResponse(content=results)


@app.post("/analyze")
async def analyze(request: Request):
    """Run two-stage Claude pipeline and return full analysis JSON."""
    body = await request.json()
    images: list[dict] = body.get("images", [])
    business_context: str = body.get("business_context", "")
    goals: str = body.get("goals", "")

    if not images:
        raise HTTPException(status_code=400, detail="No images provided")
    if not business_context.strip():
        raise HTTPException(status_code=400, detail="Business context is required")

    # Stage 1 — parallel vision analysis
    tasks = [
        analyze_single_image(img, img["platform"])
        for img in images
    ]
    try:
        per_image_analyses = await asyncio.gather(*tasks)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Stage 1 analysis failed: {e}")

    # Stage 2 — strategy synthesis
    try:
        strategy = await synthesize_strategy(
            list(per_image_analyses), business_context, goals
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Stage 2 synthesis failed: {e}")

    return JSONResponse(
        content={
            "per_image": list(per_image_analyses),
            "strategy": strategy,
        }
    )

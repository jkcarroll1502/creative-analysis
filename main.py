import asyncio
import base64
import json
import os
import re
import time
from io import BytesIO
from pathlib import Path

import anthropic
import httpx
from colorthief import ColorThief
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from starlette.requests import Request

load_dotenv()

BASE_DIR = Path(__file__).parent

app = FastAPI(title="Creative Analysis Tool")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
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


def build_stage2_prompt(analyses: list, business_context: str, goals: str) -> str:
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


def _make_anthropic_client(key: str) -> anthropic.Anthropic:
    """Create an Anthropic client with no connection keep-alive to prevent stale connection errors."""
    return anthropic.Anthropic(
        api_key=key,
        http_client=httpx.Client(
            http2=False,
            limits=httpx.Limits(max_keepalive_connections=0, max_connections=20),
            timeout=httpx.Timeout(connect=15.0, read=300.0, write=30.0, pool=15.0),
        ),
    )


def get_client() -> anthropic.Anthropic:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise HTTPException(
            status_code=500,
            detail="ANTHROPIC_API_KEY is not configured. Add it in Vercel → Settings → Environment Variables.",
        )
    return _make_anthropic_client(key)


def safe_parse_claude_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def rgb_to_hex(rgb: tuple) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def extract_dominant_colors(img_bytes: bytes, count: int = 6) -> list:
    try:
        ct = ColorThief(BytesIO(img_bytes))
        if count == 1:
            return [rgb_to_hex(ct.get_color(quality=1))]
        palette = ct.get_palette(color_count=count, quality=1)
        return [rgb_to_hex(c) for c in palette]
    except Exception:
        return []


def process_image_bytes(img_bytes: bytes) -> tuple:
    """Resize to MAX_LONG_EDGE, normalise mode, return (jpeg_bytes, 'image/jpeg')."""
    with Image.open(BytesIO(img_bytes)) as img:
        w, h = img.size
        if max(w, h) > MAX_LONG_EDGE:
            scale = MAX_LONG_EDGE / max(w, h)
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        if img.mode not in ("RGB",):
            img = img.convert("RGB")
        out = BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"


def _call_claude(api_key: str, **kwargs) -> anthropic.types.Message:
    """Create a fresh client per call and retry up to 3 times on any error."""
    last_exc = None
    for attempt in range(3):
        try:
            client = _make_anthropic_client(api_key)
            return client.messages.create(**kwargs)
        except Exception as e:
            last_exc = e
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise last_exc


async def analyze_single_image(
    api_key: str,
    file_bytes: bytes,
    media_type: str,
    filename: str,
    platform: str,
    dominant_colors: list,
) -> dict:
    b64 = base64.standard_b64encode(file_bytes).decode("utf-8")

    async with STAGE1_SEMAPHORE:
        loop = asyncio.get_running_loop()
        response = await loop.run_in_executor(
            None,
            lambda: _call_claude(
                api_key,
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
                                    "data": b64,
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

    analysis = safe_parse_claude_json(response.content[0].text)
    analysis["filename"] = filename
    analysis["platform"] = platform
    analysis["dominant_colors"] = dominant_colors
    return analysis


async def synthesize_strategy(
    api_key: str,
    analyses: list,
    business_context: str,
    goals: str,
) -> dict:
    prompt = build_stage2_prompt(analyses, business_context, goals)
    loop = asyncio.get_running_loop()
    response = await loop.run_in_executor(
        None,
        lambda: _call_claude(
            api_key,
            model="claude-sonnet-4-6",
            max_tokens=4096,
            system=STAGE2_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        ),
    )
    return safe_parse_claude_json(response.content[0].text)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
async def health():
    return {"status": "ok", "api_key_set": bool(os.getenv("ANTHROPIC_API_KEY"))}


@app.post("/analyze")
async def analyze(
    files: list[UploadFile] = File(...),
    platforms: list[str] = Form(...),
    business_context: str = Form(...),
    goals: str = Form(default=""),
):
    """Single endpoint: accept images + context, run two-stage Claude pipeline."""
    if not files:
        raise HTTPException(status_code=400, detail="No images provided")
    if not business_context.strip():
        raise HTTPException(status_code=400, detail="Business context is required")
    if len(files) != len(platforms):
        raise HTTPException(status_code=400, detail="Files and platforms count mismatch")

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY is not configured.")

    # Validate, process and extract colors for each image
    processed = []
    for upload, platform in zip(files, platforms):
        if upload.content_type not in ALLOWED_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{upload.content_type}'. Use JPEG, PNG, GIF or WEBP.",
            )
        raw = await upload.read()
        dominant_colors = extract_dominant_colors(raw)
        try:
            resized_bytes, media_type = process_image_bytes(raw)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not process image '{upload.filename}': {e}")

        processed.append(
            {
                "file_bytes": resized_bytes,
                "media_type": media_type,
                "filename": upload.filename or "image",
                "platform": platform,
                "dominant_colors": dominant_colors,
            }
        )

    # Stage 1 — parallel vision analysis (each call gets its own fresh client)
    tasks = [
        analyze_single_image(
            api_key,
            p["file_bytes"],
            p["media_type"],
            p["filename"],
            p["platform"],
            p["dominant_colors"],
        )
        for p in processed
    ]
    try:
        per_image_analyses = await asyncio.gather(*tasks)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Image analysis failed: {e}")

    # Stage 2 — strategy synthesis (fresh client, independent of stage 1)
    try:
        strategy = await synthesize_strategy(
            api_key, list(per_image_analyses), business_context, goals
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Strategy synthesis failed: {e}")

    return JSONResponse(
        content={"per_image": list(per_image_analyses), "strategy": strategy}
    )

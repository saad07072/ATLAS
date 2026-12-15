from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.security.identity import require_authenticated_user_id
from backend.app.security.rate_limit import rate_limit_general
from backend.app.tools.browser_cdp import browser_cdp_manager
from backend.app.tools.macro_manager import macro_manager
from backend.app.tools.system_tools import get_system_vitals

router = APIRouter(
    prefix="/system",
    tags=["system"],
    dependencies=[
        Depends(require_authenticated_user_id),
        Depends(rate_limit_general),
    ],
)


class SystemVitalsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu_percent: float
    memory_used_gb: float
    memory_total_gb: float
    memory_percent: float
    disk_free_gb: float
    disk_total_gb: float
    disk_percent: float
    battery_percent: int | None = None
    battery_plugged: str | None = None


@router.get("/vitals", response_model=SystemVitalsResponse)
def get_vitals_endpoint() -> SystemVitalsResponse:
    data = get_system_vitals()
    return SystemVitalsResponse(
        cpu_percent=data["cpu_percent"],
        memory_used_gb=data["memory_used_gb"],
        memory_total_gb=data["memory_total_gb"],
        memory_percent=data["memory_percent"],
        disk_free_gb=data["disk_free_gb"],
        disk_total_gb=data["disk_total_gb"],
        disk_percent=data["disk_percent"],
        battery_percent=data["battery_percent"],
        battery_plugged=data["battery_plugged"],
    )


class MacroListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    macros: list[dict[str, Any]]
    is_recording: bool
    active_macro: str | None = None
    buffer_count: int = 0


class MacroRecordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    macro_name: str | None = None


class MacroRecordResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    message: str
    macro_name: str | None = None
    step_count: int = 0


class MacroPlayResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    message: str
    macro_name: str
    executed_steps: list[dict[str, Any]]
    verified: bool


@router.get("/macros", response_model=MacroListResponse)
def list_macros_endpoint() -> MacroListResponse:
    return MacroListResponse(
        macros=macro_manager.list_macros(),
        is_recording=macro_manager.is_recording(),
        active_macro=macro_manager.active_recording_name(),
        buffer_count=macro_manager.buffer_count(),
    )


@router.post("/macros/record", response_model=MacroRecordResponse)
def record_macro_endpoint(payload: MacroRecordRequest) -> MacroRecordResponse:
    act = payload.action.strip().lower()
    if act == "start":
        name = payload.macro_name or "custom_routine"
        saved_key = macro_manager.start_recording(name)
        return MacroRecordResponse(
            status="recording",
            message=f"Macro recording initiated for '{saved_key}', sir.",
            macro_name=saved_key,
            step_count=0,
        )
    elif act in {"stop", "save"}:
        saved = macro_manager.stop_recording()
        if not saved:
            return MacroRecordResponse(
                status="failed",
                message="No active macro recording session was in progress, sir.",
                step_count=0,
            )
        return MacroRecordResponse(
            status="saved",
            message=f"Macro '{saved['name']}' saved successfully with {len(saved.get('steps', []))} steps, sir.",
            macro_name=saved["name"],
            step_count=len(saved.get("steps", [])),
        )
    elif act == "cancel":
        macro_manager.cancel_recording()
        return MacroRecordResponse(
            status="cancelled",
            message="Macro recording session cancelled, sir.",
            step_count=0,
        )
    else:
        raise HTTPException(status_code=400, detail=f"Invalid recording action '{act}'")


@router.post("/macros/{name}/play", response_model=MacroPlayResponse)
def play_macro_endpoint(name: str) -> MacroPlayResponse:
    success, msg, steps = macro_manager.execute_macro(name)
    if not success and not steps:
        raise HTTPException(status_code=404, detail=msg)
    return MacroPlayResponse(
        status="success" if success else "failed",
        message=msg,
        macro_name=name,
        executed_steps=steps,
        verified=success,
    )


@router.delete("/macros/{name}")
def delete_macro_endpoint(name: str) -> dict[str, Any]:
    deleted = macro_manager.delete_macro(name)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Macro '{name}' not found.")
    return {"status": "success", "message": f"Macro '{name}' deleted.", "macro_name": name}


# ==============================================================================
# Browser CDP Management Endpoints
# ==============================================================================

class BrowserCDPStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connected: bool
    endpoint: str | None = None
    browser: str = "Unavailable"
    protocol_version: str | None = None
    user_agent: str | None = None
    error: str | None = None


class BrowserCDPTabModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    title: str
    url: str
    type: str = "page"
    web_socket_debugger_url: str | None = None
    frontend_url: str | None = None


class BrowserCDPTabsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connected: bool
    tab_count: int
    tabs: list[BrowserCDPTabModel]


class BrowserCDPOpenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str


class BrowserCDPEvalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str


class BrowserCDPLaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str | None = None
    port: int = 9222


@router.get("/browser/cdp/status", response_model=BrowserCDPStatusResponse)
def get_browser_cdp_status() -> BrowserCDPStatusResponse:
    info = browser_cdp_manager.get_version()
    return BrowserCDPStatusResponse(
        connected=info.get("connected", False),
        endpoint=info.get("endpoint"),
        browser=info.get("browser", "Unavailable"),
        protocol_version=info.get("protocol_version"),
        user_agent=info.get("user_agent"),
        error=info.get("error"),
    )


@router.get("/browser/cdp/tabs", response_model=BrowserCDPTabsResponse)
def get_browser_cdp_tabs() -> BrowserCDPTabsResponse:
    connected = browser_cdp_manager.is_connected()
    tabs = browser_cdp_manager.list_tabs()
    tab_models = [
        BrowserCDPTabModel(
            id=t.get("id", ""),
            title=t.get("title", ""),
            url=t.get("url", ""),
            type=t.get("type", "page"),
            web_socket_debugger_url=t.get("web_socket_debugger_url"),
            frontend_url=t.get("frontend_url"),
        )
        for t in tabs
    ]
    return BrowserCDPTabsResponse(
        connected=connected,
        tab_count=len(tab_models),
        tabs=tab_models,
    )


@router.post("/browser/cdp/tabs")
def open_browser_cdp_tab(payload: BrowserCDPOpenRequest) -> dict[str, Any]:
    return browser_cdp_manager.open_tab(payload.url)


@router.post("/browser/cdp/tabs/{tab_id}/activate")
def activate_browser_cdp_tab(tab_id: str) -> dict[str, Any]:
    ok = browser_cdp_manager.activate_tab(tab_id)
    if not ok:
        raise HTTPException(status_code=400, detail=f"Could not activate tab '{tab_id}' via CDP.")
    return {"status": "success", "message": f"Activated tab {tab_id}", "tab_id": tab_id}


@router.delete("/browser/cdp/tabs/{tab_id}")
def close_browser_cdp_tab(tab_id: str) -> dict[str, Any]:
    ok = browser_cdp_manager.close_tab(tab_id)
    if not ok:
        raise HTTPException(status_code=400, detail=f"Could not close tab '{tab_id}' via CDP.")
    return {"status": "success", "message": f"Closed tab {tab_id}", "tab_id": tab_id}


@router.post("/browser/cdp/tabs/{tab_id}/reload")
def reload_browser_cdp_tab(tab_id: str) -> dict[str, Any]:
    ok, msg = browser_cdp_manager.reload_tab(tab_id)
    return {"status": "success" if ok else "failed", "message": msg, "tab_id": tab_id}


@router.post("/browser/cdp/tabs/{tab_id}/eval")
def eval_browser_cdp_tab(tab_id: str, payload: BrowserCDPEvalRequest) -> dict[str, Any]:
    res = browser_cdp_manager.evaluate_expression(tab_id, payload.expression)
    return {"status": "success" if "error" not in res else "failed", "response": res}


@router.post("/browser/cdp/launch")
def launch_browser_cdp_endpoint(payload: BrowserCDPLaunchRequest) -> dict[str, Any]:
    ok, msg = browser_cdp_manager.launch_debug_browser(url=payload.url, port=payload.port)
    return {"status": "success" if ok else "failed", "message": msg, "port": payload.port}


# ==============================================================================
# TTS Neural Speech Synthesis Endpoints
# ==============================================================================

class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    voice_preset: str = Field(default="cinematic_british", description="cinematic_british | tactical_crisp | browser")
    voice_id: str | None = None


@router.get("/tts/status")
def get_tts_status() -> dict[str, Any]:
    import importlib.util
    import os
    from backend.app.config.settings import settings

    has_key = bool(settings.elevenlabs_api_key or os.environ.get("ELEVENLABS_API_KEY"))
    has_edge_tts = importlib.util.find_spec("edge_tts") is not None
    if settings.tts_engine == "browser":
        engine = "browser"
    elif has_key:
        engine = "elevenlabs"
    elif has_edge_tts:
        engine = "edge_tts"
    else:
        engine = "browser"

    return {
        "engine": engine,
        "has_elevenlabs": has_key,
        "has_edge_tts": has_edge_tts,
        "default_voice_id": settings.elevenlabs_voice_id,
        "available_presets": [
            {"id": "cinematic_british", "name": "Cinematic British (Neural)", "desc": "Deep, polished British gentleman neural voice"},
            {"id": "tactical_crisp", "name": "Tactical Crisp (Neural)", "desc": "Fast, authoritative operations neural voice"},
            {"id": "browser", "name": "Web Audio / Browser Synthesis", "desc": "Zero-latency native system synthesizer"},
        ],
    }


def _clean_tts_text(raw_text: str) -> str:
    import re

    clean = re.sub(r"```[\s\S]*?```", "Code omitted.", raw_text)
    clean = re.sub(r"`([^`]+)`", r"\1", clean)
    clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", clean)
    clean = re.sub(r"[#*_~>|]+", " ", clean)
    return re.sub(r"\s+", " ", clean).strip()


async def _synthesize_edge_tts(text: str, voice_preset: str, voice_id: str | None) -> bytes | None:
    import asyncio
    import edge_tts

    if voice_id and "Neural" in voice_id:
        edge_voice = voice_id
    elif voice_preset == "tactical_crisp":
        edge_voice = "en-GB-ThomasNeural"
    else:
        edge_voice = "en-GB-RyanNeural"

    rate = "+8%" if voice_preset == "tactical_crisp" else "+3%"
    communicate = edge_tts.Communicate(text[:2000], edge_voice, rate=rate)

    async def _collect() -> bytes:
        audio = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio.extend(chunk["data"])
        return bytes(audio)

    audio_bytes = await asyncio.wait_for(_collect(), timeout=10.0)
    return audio_bytes or None


@router.post("/tts")
async def synthesize_speech(payload: TTSRequest):
    """
    Synthesizes speech using ElevenLabs (if configured) or free Edge Neural TTS,
    falling back gracefully to browser synthesis instructions when offline/requested.
    """
    import asyncio
    import json
    import os
    import urllib.request
    from fastapi.responses import JSONResponse, Response
    from backend.app.config.settings import settings

    api_key = settings.elevenlabs_api_key or os.environ.get("ELEVENLABS_API_KEY")
    clean_text = _clean_tts_text(payload.text)

    if api_key and payload.voice_preset != "browser" and clean_text:
        voice_id = payload.voice_id or settings.elevenlabs_voice_id or "JBFqnCBsd6RMkjVDRZzb"
        if payload.voice_preset == "tactical_crisp":
            voice_id = "onwK4e9ZLuTAKqWW03F9"

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        req_body = json.dumps({
            "text": clean_text[:2000],
            "model_id": "eleven_turbo_v2_5",
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.85,
            }
        }).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=req_body,
            headers={
                "xi-api-key": api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
                "User-Agent": "ATLAS/2.0",
            },
            method="POST",
        )
        try:
            def _fetch_elevenlabs() -> bytes:
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    return resp.read()

            audio_bytes = await asyncio.to_thread(_fetch_elevenlabs)
            return Response(
                content=audio_bytes,
                media_type="audio/mpeg",
                headers={
                    "X-TTS-Engine": "elevenlabs",
                    "X-Voice-Preset": payload.voice_preset,
                    "Cache-Control": "public, max-age=3600",
                },
            )
        except Exception:
            pass

    if payload.voice_preset != "browser" and settings.tts_engine != "browser" and clean_text:
        try:
            audio_bytes = await _synthesize_edge_tts(clean_text, payload.voice_preset, payload.voice_id)
            if audio_bytes:
                return Response(
                    content=audio_bytes,
                    media_type="audio/mpeg",
                    headers={
                        "X-TTS-Engine": "edge-tts",
                        "X-Voice-Preset": payload.voice_preset,
                        "Cache-Control": "public, max-age=3600",
                    },
                )
        except Exception:
            pass

    return JSONResponse(
        status_code=200,
        content={
            "status": "fallback",
            "engine": "browser",
            "voice_preset": payload.voice_preset,
            "lang": "en-GB",
            "pitch": 0.94,
            "rate": 1.03,
            "clean_text": clean_text,
        },
    )



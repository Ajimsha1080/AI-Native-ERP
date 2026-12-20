"""
Text-to-Speech (TTS) API routes.
Streams real-time neural voice audio for ERP agent reasoning and conversational outputs.
"""

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Optional

from packages.ai.tts_service import tts_service
from packages.auth.dependencies import CurrentUser
from packages.billing.plan_limits import PlanLimitEnforcer
from packages.database.tenant_context import TenantDB

router = APIRouter(prefix="/tts", tags=["Text-to-Speech (TTS)"])


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000, description="Text to synthesize into speech")
    voice: Optional[str] = Field(None, description="Voice ID e.g. en-US-AriaNeural, alloy")
    rate: Optional[str] = Field("+0%", description="Speech speed adjustment e.g. +10%, -10%")
    pitch: Optional[str] = Field("+0Hz", description="Speech pitch adjustment e.g. +5Hz, -5Hz")


@router.get("/voices")
async def list_voices():
    """Returns available enterprise neural and OpenAI voice models."""
    return {
        "status": "success",
        "default_voice": tts_service.default_voice,
        "voices": tts_service.list_voices(),
    }


@router.post("/speak")
async def speak_post(
    req: TTSRequest,
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    Synthesizes and streams audio/mpeg speech from JSON payload.
    Enforces the tenant's daily token budget before streaming.
    """
    clean_text = tts_service.sanitize_text(req.text)
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provided text does not contain vocalizable content."
        )

    estimated_tokens = max(1, len(clean_text) // 4)
    reservation_id = await PlanLimitEnforcer.reserve_tokens(
        db,
        current_user.org_id,
        tokens_requested=estimated_tokens,
        user_id=current_user.user_id,
        graph_name="tts",
        prompt=clean_text[:200],
    )
    from packages.billing.usage import LLMUsage, finalize_reservation

    usage = LLMUsage()
    usage.add(estimated_tokens, 0, 0.0)
    await finalize_reservation(
        current_user.org_id,
        reservation_id,
        usage,
        prompt=clean_text[:200],
        response=f"[tts:{req.voice or tts_service.default_voice}]",
        status="completed",
    )

    return StreamingResponse(
        tts_service.stream_speech(text=clean_text, voice=req.voice, rate=req.rate or "+0%", pitch=req.pitch or "+0Hz"),
        media_type="audio/mpeg",
        headers={
            "Content-Disposition": "inline; filename=speech.mp3",
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        }
    )

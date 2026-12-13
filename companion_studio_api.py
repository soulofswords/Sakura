"""Local, Companion-only controls for dialogue, pronunciation and performance."""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from companion_studio_settings import EMOTIONS, PROMPTS, model_key, settings
import secrets
import threading
import time


def router(
    local_check,
    enabled,
    provider_status,
    app_settings,
    model_getter=None,
    model_resolver=None,
    chat=None,
    roles_allowed=None,
):
    api = APIRouter(prefix="/api/companion/studio")

    def guard(request: Request):
        from personal_features import features

        if not local_check(request):
            raise HTTPException(403, "Use Companion controls on this PC.")
        if not enabled() or features().guest():
            raise HTTPException(409, "Companion owner mode is required.")

    guarded = [Depends(guard)]
    from companion_dialogue import DialogueRuntime

    dialogue = DialogueRuntime(model_resolver, model_getter, enabled, roles_allowed)
    reviews = {}
    review_lock = threading.Lock()

    @api.get("/home", dependencies=guarded)
    async def home_status():
        from companion_iot import home

        return await run_in_threadpool(home().status)

    @api.post("/home", dependencies=guarded)
    async def home_configure(payload: dict):
        from companion_iot import home

        try:
            if set(payload) - {"config", "password"}:
                raise ValueError("Unknown smart-home field.")
            return await run_in_threadpool(
                home().configure, payload.get("config", {}), payload.get("password")
            )
        except (TypeError, ValueError) as error:
            raise HTTPException(400, str(error)) from None

    @api.post("/home/review", dependencies=guarded)
    async def review_device(payload: dict):
        from companion_iot import home

        try:
            action = home().prepare(payload.get("id"), payload.get("state"))
        except (TypeError, ValueError) as error:
            raise HTTPException(400, str(error)) from None
        nonce = secrets.token_urlsafe(24)
        with review_lock:
            now = time.monotonic()
            for key, (expires, _) in list(reviews.items()):
                if expires < now:
                    reviews.pop(key, None)
            if len(reviews) >= 20:
                raise HTTPException(
                    429, "Finish or wait for the existing device reviews."
                )
            reviews[nonce] = (now + 60, action)
        return {
            "review_id": nonce,
            "device": action["name"],
            "state": action["state"],
            "expires_in": 60,
        }

    @api.post("/home/run", dependencies=guarded)
    async def run_device(payload: dict):
        from companion_iot import home

        nonce = payload.get("review_id")
        if not isinstance(nonce, str):
            raise HTTPException(400, "Review this device action first.")
        with review_lock:
            reviewed = reviews.pop(nonce, None)
        if not reviewed or reviewed[0] < time.monotonic():
            raise HTTPException(409, "This device review expired or was already used.")
        from native_consent import confirm

        try:
            approved = await run_in_threadpool(confirm, "Change smart-home device", reviewed[1])
        except PermissionError:
            approved = False
        if not approved:
            raise HTTPException(403, "The device action was declined.")
        try:
            return await run_in_threadpool(home().execute, reviewed[1])
        except (TypeError, ValueError) as error:
            raise HTTPException(409, str(error)) from None

    @api.post("/dialogue", dependencies=guarded)
    async def dialogue_reply(request: Request, payload: dict):
        from starlette.responses import StreamingResponse
        import json

        if not chat:
            raise HTTPException(503, "Dialogue is not configured.")
        text = payload.get("text")
        if not isinstance(text, str) or not 0 < len(text) <= 16000:
            raise HTTPException(400, "Enter a bounded conversation message.")

        async def stream():
            try:
                async for event in dialogue.events(payload, request, chat):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            except Exception:
                yield json.dumps(
                    {
                        "type": "error",
                        "error": "The selected conversation model could not reply. Check AI settings.",
                    }
                ) + "\n"

        return StreamingResponse(
            stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store"},
        )

    def available_models():
        return [
            {"id": "current", "label": "Current universal AI", "ready": True},
            *[
                row
                for row in provider_status()
                if row.get("ready") and row.get("id") != "auto"
            ],
        ]

    @api.get("", dependencies=guarded)
    async def get_profile():
        from config import VOICE_PRESETS

        avatar = str(app_settings().get("selected_model", ""))
        return {
            "profile": settings().read(),
            "models": await run_in_threadpool(available_models),
            "role_status": dialogue.last_error,
            "avatar": avatar,
            "avatar_key": model_key(avatar),
            "emotions": EMOTIONS,
            "voices": [
                {"id": p["id"], "name": p["name"], "language": p["language"]}
                for p in VOICE_PRESETS
                if p.get("voice") != "rvc"
            ],
            "voice_capability": "Kokoro maps voice and speed; trained emotional acting requires a compatible voice engine.",
        }

    @api.post("", dependencies=guarded)
    async def save_profile(payload: dict):
        try:
            roles = payload.get("roles", {})
            roles_enabled = (
                roles.get("enabled", settings().read()["roles"]["enabled"])
                if isinstance(roles, dict)
                else False
            )
            if isinstance(roles, dict) and roles_enabled:
                known = {row["id"] for row in await run_in_threadpool(available_models)}
                if any(
                    role in roles and roles[role] not in known
                    for role in ("reaction", "dialogue", "reflection")
                ):
                    raise ValueError("Choose a configured, available AI model.")
            result = await run_in_threadpool(settings().update, payload)
            return {"ok": True, "profile": result}
        except (ValueError, TypeError) as error:
            raise HTTPException(400, str(error)) from None

    @api.get("/prompt-defaults", dependencies=guarded)
    async def prompt_defaults():
        return {"prompts": PROMPTS}

    @api.post("/pronunciation-preview", dependencies=guarded)
    async def pronunciation_preview(payload: dict):
        text = payload.get("text", "")
        language = payload.get("language", "All")
        if (
            not isinstance(text, str)
            or not 0 < len(text) <= 500
            or language not in ("All", "English", "Hindi", "Hinglish")
        ):
            raise HTTPException(
                400, "Preview up to 500 characters in a supported language."
            )
        return {"written": text, "spoken": settings().pronounce(text, language)}

    return api

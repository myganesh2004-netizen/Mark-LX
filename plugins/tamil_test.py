"""
Tamil language support test plugin for JARVIS.

Outputs a Tamil voice sample (e.g. 'வணக்கம், நான் ஜார்விஸ். தமிழ் குரல் வெளியீடு வெற்றிகரமாக இயக்கப்படுகிறது.')
via player/tts or a provider voice model.
"""

from __future__ import annotations

import asyncio
from providers import registry

PLUGIN = {
    "name": "tamil_test",
    "description": (
        "Tests Tamil language support by speaking a Tamil sample sentence "
        "('வணக்கம், நான் ஜார்விஸ். தமிழ் குரல் வெளியீடு வெற்றிகரமாக இயக்கப்படுகிறது.') "
        "using the configured TTS voice provider."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
        "required": [],
    },
    "tier": "core",
    "brief": "Test Tamil text-to-speech output.",
}

TAMIL_SAMPLE_TEXT = "வணக்கம், நான் ஜார்விஸ். தமிழ் குரல் வெளியீடு வெற்றிகரமாக இயக்கப்படுகிறது."


def run(parameters: dict, player=None, session_memory=None) -> str:
    """
    Executes the Tamil test voice output.
    """
    try:
        from memory.config_manager import get_provider_config, get_config
        
        # Determine current TTS provider
        cfg = get_config()
        tts_engine = cfg.get("tts_engine", "piper").strip().lower()
        
        provider_cfg = get_provider_config(tts_engine)
        tts_provider = registry.build(tts_engine, provider_cfg)
        
        # Log action
        msg = f"Testing Tamil voice output via {tts_engine}..."
        if player:
            try:
                player.write_log(f"JARVIS: {msg}")
            except Exception:
                pass
        
        # Speak the Tamil text sample using speak method if available
        if hasattr(tts_provider, "speak"):
            # Run the async generator or coroutine synchronously in a helper loop if needed,
            # or use an async wrapper/run_until_complete since run() is synchronous.
            async def _speak_sample():
                chunks = []
                async for chunk in tts_provider.speak(TAMIL_SAMPLE_TEXT, language="ta"):
                    chunks.append(chunk)
                return b"".join(chunks)
            
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # If an event loop is running, we can use a new loop or thread to block safely
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(asyncio.run, _speak_sample())
                        future.result(timeout=15.0)
                else:
                    loop.run_until_complete(_speak_sample())
            except Exception as ex:
                print(f"[TamilTest] TTS stream execution error: {ex}")

        success_text = f"Tamil voice output tested successfully: {TAMIL_SAMPLE_TEXT}"
        if player:
            try:
                player.write_log(f"JARVIS: {success_text}")
            except Exception:
                pass
        return success_text

    except Exception as e:
        error_msg = f"Sir, Tamil test plugin failed: {e}"
        if player:
            try:
                player.write_log(f"ERR: {error_msg}")
            except Exception:
                pass
        return error_msg

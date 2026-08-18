"""Sonda: ¿qué sesiones de reproducción ve Windows ahora mismo?"""

import asyncio
import sys

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as Manager,
)
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
)


async def main():
    mgr = await Manager.request_async()
    sessions = list(mgr.get_sessions())
    print(f"\n  {len(sessions)} sesión(es) de reproducción\n")
    for s in sessions:
        info = s.get_playback_info()
        status = info.playback_status
        controls = info.controls
        try:
            props = await s.try_get_media_properties_async()
            title = f"{props.artist} — {props.title}".strip(" —")
        except Exception:
            title = "(sin metadatos)"
        print(f"    app:      {s.source_app_user_model_id}")
        print(f"    estado:   {status.name if hasattr(status, 'name') else status}"
              f"  (PLAYING={Status.PLAYING})")
        print(f"    puede pausar: {controls.is_pause_enabled}"
              f" · puede reanudar: {controls.is_play_enabled}")
        print(f"    ahora:    {title}\n")

    current = mgr.get_current_session()
    print(f"  sesión actual: "
          f"{current.source_app_user_model_id if current else 'ninguna'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

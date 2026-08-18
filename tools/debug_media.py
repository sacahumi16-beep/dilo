"""Traza paso a paso la carrera de pausar/reanudar."""

import sys
import time

from dilo import log, media


def estado(mc):
    return {app: st for app, st in mc.describe()}


def main():
    log.start("media_debug.log")
    mc = media.MediaController(enabled=True)
    mc.start()
    time.sleep(0.6)

    print(f"\n  inicio: {estado(mc)}\n")
    if not any(s == "PLAYING" for s in estado(mc).values()):
        print("  Pon música y vuelve a correr esto.\n")
        return 1

    for gap in (0.0, 0.02, 0.1, 0.5):
        print(f"  --- separación de {gap*1000:.0f} ms entre pause y resume ---")
        mc.pause()
        if gap:
            time.sleep(gap)
        mc.resume()
        time.sleep(1.5)
        st = estado(mc)
        marcadas = list(mc.paused_apps)
        ok = any(s == "PLAYING" for s in st.values())
        print(f"      estado: {st}   marcadas como pausadas: {marcadas}")
        print(f"      {'OK, suena' if ok else 'FALLA, quedó muda'}\n")
        if not ok:
            # Dejarlo sonando otra vez para la siguiente ronda.
            mc.paused_apps.extend(st.keys())
            mc.resume()
            time.sleep(1.5)

    mc.stop()
    log.close()
    print("  Traza detallada en media_debug.log\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

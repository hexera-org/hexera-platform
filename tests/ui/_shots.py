# Responsibility: Screenshots for the browser tier: a PNG of the whole page, or of one element, saved where a human
# looks at it (the chat-flow work keeps them under ~/chatflow/shots).
# Boundaries: CDP only (Page.captureScreenshot through the page's own session); nothing here judges the picture.
from __future__ import annotations

import base64
import os
from pathlib import Path

#: where the shots go unless the caller says otherwise (SHOTS_DIR overrides)
SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "chatflow" / "shots")))


def set_viewport(page, width: int = 1600, height: int = 900) -> None:
    """Size the page as a laptop screen (the default headless window is small and squeezes the panel)."""
    page._send("Emulation.setDeviceMetricsOverride",
               {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})


def screenshot(page, name: str, selector: str | None = None, pad: int = 8) -> Path:
    """Save a PNG of the page - or of the first element matching `selector`, `pad` px around it - as SHOTS/name.
    Returns the path."""
    params: dict = {"format": "png", "captureBeyondViewport": False}
    if selector:
        box = page.evaluate(f"""(() => {{ const e = document.querySelector({selector!r}); if (!e) return null;
          const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }})()""")
        assert box, f"nothing to screenshot: {selector}"
        x, y, w, h = box
        params["clip"] = {"x": max(0.0, x - pad), "y": max(0.0, y - pad), "width": w + 2 * pad, "height": h + 2 * pad,
                          "scale": 1}
    got = page._send("Page.captureScreenshot", params, timeout=60)
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / name
    out.write_bytes(base64.b64decode(got["data"]))
    return out

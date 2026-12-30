"""Terminal preview of what a display would show. Talks to a running server.

    python -m tubedisplay.preview                # one-off
    python -m tubedisplay.preview --watch 30     # refresh every 30s
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime

import httpx

RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
CATEGORY_STYLE = {"good": "\033[32m", "minor": "\033[33m", "severe": "\033[31m", "closed": "\033[31;1m"}


def _swatch(bg: str, fg: str, text: str) -> str:
    def rgb(h: str) -> str:
        h = h.lstrip("#")
        return ";".join(str(int(h[i : i + 2], 16)) for i in (0, 2, 4))

    return f"\033[48;2;{rgb(bg)}m\033[38;2;{rgb(fg)}m{text}{RESET}"


def _time(iso: str | None) -> str:
    if not iso:
        return "never"
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")


def render(data: dict) -> str:
    out: list[str] = []
    station, line = data["selection"]["station"], data["selection"]["line"]
    if station:
        out.append(f"{BOLD}{station['name']}{RESET} · {line['name'] if line else 'All lines'}")
    arrivals = data.get("arrivals")
    if arrivals:
        stale = "  (STALE)" if arrivals["stale"] else ""
        out.append(f"{DIM}updated {_time(arrivals['updated_at'])}{stale}{RESET}")
        if not arrivals["arrivals"]:
            out.append(f"  {DIM}No departures{RESET}")
        for a in arrivals["arrivals"]:
            when = a["word"] or f"{a['minutes']} min"
            badge = _swatch(a["colour"], a["text_colour"], f" {a['short']:^4} ")
            extra = "  ".join(
                x
                for x in (
                    f"plat {a['platform']}" if a["platform"] else "",
                    f"{a['cars']} cars" if a["cars"] else "",
                    a["direction"] or "",
                    a["note"] or "",
                    a["location"] or "",
                    "" if a["live"] else "scheduled",
                )
                if x
            )
            out.append(f"  {when:>7}  {badge} {a['destination'][:28]:<28} {DIM}{extra}{RESET}")
    else:
        out.append(f"  Departures unavailable: {data.get('arrivals_error')}")
    out.append("")
    status = data.get("status")
    if not status:
        out.append(f"Service information unavailable: {data.get('status_error')}")
    elif not status["notices"]:
        out.append("Good service")
    for n in (status or {}).get("notices", []):
        out.append(f"{CATEGORY_STYLE.get(n['category'], '')}{n['text']}{RESET}")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("TUBEDISPLAY_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="refresh continuously")
    args = parser.parse_args()

    while True:
        try:
            r = httpx.get(f"{args.url}/api/display", params={"limit": args.limit}, timeout=20)
            r.raise_for_status()
            text = render(r.json())
        except httpx.HTTPError as exc:
            text = f"Could not reach TubeDisplay at {args.url}: {exc}"
        if args.watch:
            sys.stdout.write("\033[2J\033[H")
        print(text, flush=True)
        if not args.watch:
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    main()

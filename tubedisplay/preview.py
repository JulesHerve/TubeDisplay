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


def render(data: dict, show_reasons: bool = True) -> str:
    out: list[str] = []
    status = data.get("status")
    if status:
        s = status["summary"]
        stale = " (STALE)" if status["stale"] else ""
        out.append(f"{BOLD}Line status{RESET}  {s['good']}/{s['total']} good service  "
                   f"{DIM}updated {_time(status['updated_at'])}{stale}{RESET}")
        mode = None
        for line in status["lines"]:
            if line["mode_name"] != mode:
                mode = line["mode_name"]
                out.append(f"  {DIM}{mode}{RESET}")
            style = CATEGORY_STYLE.get(line["category"], "")
            name = " " + line["name"].ljust(19)
            out.append(f"  {_swatch(line['colour'], line['text_colour'], name)} "
                       f"{style}{line['status']}{RESET}")
            if show_reasons and line["reason"]:
                out.append(f"      {DIM}{line['reason']}{RESET}")
    else:
        out.append(f"Line status unavailable: {data.get('status_error')}")

    out.append("")
    sel = data["selection"]
    if sel["station"]:
        line_label = sel["line"]["name"] if sel["line"] else "All lines"
        pos = sel["favourite_index"]
        pos_label = f"  {DIM}[station {pos + 1}/{sel['favourite_count']}]{RESET}" if pos is not None else ""
        out.append(f"{BOLD}{sel['station']['name']}{RESET} · {line_label}{pos_label}")
    arrivals = data.get("arrivals")
    if arrivals:
        if not arrivals["arrivals"]:
            out.append(f"  {DIM}No departures predicted{RESET}")
        for a in arrivals["arrivals"]:
            when = "due" if a["due"] else f"{a['minutes']} min"
            name = " " + a["line_name"][:12].ljust(12)
            out.append(f"  {when:>6}  {_swatch(a['colour'], a['text_colour'], name)} "
                       f"{a['destination'][:28]:<28} {DIM}{a['platform'] or ''}{RESET}")
    elif data.get("arrivals_error"):
        out.append(f"  Arrivals unavailable: {data['arrivals_error']}")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("TUBEDISPLAY_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--disrupted", action="store_true", help="only list disrupted lines")
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="refresh continuously")
    args = parser.parse_args()

    while True:
        try:
            r = httpx.get(f"{args.url}/api/display",
                          params={"limit": args.limit, "disrupted": args.disrupted}, timeout=20)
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

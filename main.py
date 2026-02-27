#!/usr/bin/env python3
"""
Fetches the next 4 Google Calendar events and displays them on a Vestaboard.
Designed to run as a systemd one-shot service on a Raspberry Pi.
"""

import os
import sys
import logging
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

# ── Configuration ────────────────────────────────────────────────────────────

SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")
CALENDAR_ID          = os.getenv("GOOGLE_CALENDAR_ID", "primary")
VESTABOARD_RW_KEY    = os.getenv("VESTABOARD_RW_KEY")
VESTABOARD_URL       = "https://rw.vestaboard.com/"

BOARD_COLS  = 22
BOARD_ROWS  = 6
NUM_EVENTS  = 4   # how many upcoming meetings to show

GOOGLE_SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]

# ── Google Calendar ───────────────────────────────────────────────────────────

def get_upcoming_events(n: int = NUM_EVENTS) -> list[dict]:
    if not SERVICE_ACCOUNT_FILE:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_FILE is not set in .env")

    creds = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=GOOGLE_SCOPES
    )
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)

    now = datetime.now(timezone.utc).isoformat()
    try:
        result = (
            service.events()
            .list(
                calendarId=CALENDAR_ID,
                timeMin=now,
                maxResults=n,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(f"Google Calendar API error: {exc}") from exc

    return result.get("items", [])


# ── Formatting ────────────────────────────────────────────────────────────────

def _parse_event_start(event: dict) -> tuple[bool, datetime]:
    """Return (is_all_day, dt_utc)."""
    raw = event["start"].get("dateTime") or event["start"].get("date")
    if "T" in raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return False, dt.astimezone(timezone.utc)
    else:
        # all-day event: parse date only
        dt = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return True, dt


def _format_event_line(event: dict, width: int = BOARD_COLS) -> str:
    """Produce a single fixed-width board line for one event.

    Layout:  HH:MM TITLE_TRUNCATED          (timed events)
             ALLDY TITLE_TRUNCATED          (all-day events)
    """
    is_all_day, dt = _parse_event_start(event)

    if is_all_day:
        time_tag = "ALLDY"
    else:
        # Convert to local time for display
        local_dt = dt.astimezone()
        time_tag = local_dt.strftime("%H:%M")

    title = event.get("summary") or "No title"
    title = title.upper()

    prefix = time_tag + " "          # 6 chars
    title_width = width - len(prefix)
    title = title[:title_width].ljust(title_width)

    return prefix + title


def build_board_text(events: list[dict]) -> str:
    """Return a 6-line, 22-column string ready to POST to the Vestaboard."""
    lines: list[str] = []

    # Row 1: header with current date
    today = datetime.now().strftime("%a %d %b").upper()   # e.g. "THU 27 FEB"
    header = today.center(BOARD_COLS)
    lines.append(header[:BOARD_COLS])

    # Rows 2-5: one event each
    for event in events[:NUM_EVENTS]:
        lines.append(_format_event_line(event))

    # Pad to BOARD_ROWS if fewer than NUM_EVENTS are available
    while len(lines) < BOARD_ROWS:
        lines.append(" " * BOARD_COLS)

    return "\n".join(lines[:BOARD_ROWS])


# ── Vestaboard ────────────────────────────────────────────────────────────────

def post_to_vestaboard(text: str) -> None:
    if not VESTABOARD_RW_KEY:
        raise RuntimeError("VESTABOARD_RW_KEY is not set in .env")

    headers = {
        "X-Vestaboard-Read-Write-Key": VESTABOARD_RW_KEY,
        "Content-Type": "application/json",
    }
    resp = requests.post(
        VESTABOARD_URL,
        headers=headers,
        json={"text": text},
        timeout=15,
    )
    resp.raise_for_status()
    log.info("Vestaboard updated (status %s)", resp.status_code)


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    log.info("Fetching upcoming events from Google Calendar…")
    events = get_upcoming_events()

    if not events:
        log.warning("No upcoming events found.")
        board_text = build_board_text([])
    else:
        log.info("Found %d event(s).", len(events))
        board_text = build_board_text(events)

    log.info("Board text:\n%s", board_text)
    post_to_vestaboard(board_text)


if __name__ == "__main__":
    main()

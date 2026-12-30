import asyncio
import glob
import json
import os
import time
from datetime import datetime, timedelta, timezone

import websockets
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.environ.get("OPENWATERS_TOKEN", "")

# aisstream.io closed on 31 December 2026. Open Waters speaks the same "language",
# so only the address and the key had to change.
URL = "wss://ais.openwaters.io/v0/stream"
AREA_NAME = "English Channel & southern North Sea"
AREA_BOXES = [
    [[49.0, -6.0], [51.5, 2.0]],    # English Channel
    [[51.0, 1.5], [53.5, 5.0]],     # Dover Strait up to Rotterdam & Amsterdam
]
LISTEN_SECONDS = 600
SILENCE_SECONDS = 60                # nothing for this long = the line is dead, so redial
MIN_POSITIONS = 1000               # a healthy run hears about 3,000 ships; far fewer = the feed is broken
OUTPUT_FILE = "tankers.json"
MEMORY_FILE = "ships.json"         # tankers met before, so a missed ID card doesn't hide a ship
DRAUGHT_GOOD_HOURS = 24            # a depth older than this is out of date: call the ship unsure
FORGET_AFTER_DAYS = 180

# --- The rules of the sieve (kept at the top so they're easy to tweak) ---
MIN_LENGTH_M = 200                 # smaller than this = not a crude tanker
GAS_WORDS = ("GAS", "LNG", "LPG")  # names that suggest a gas carrier
FULL_AT = 80                       # 80%+ of full depth = full
EMPTY_BELOW = 60                   # under 60% = empty


def size_class(length_m):
    """Guess the size class from length, and how deep that size sits when full."""
    if length_m >= 300:
        return "VLCC", 21.0
    if length_m >= 260:
        return "Suezmax", 16.5
    return "Aframax", 14.5


# Ports crews type as names instead of codes
CITY_CODES = {
    "ROTTERDAM": "NLRTM", "AMSTERDAM": "NLAMS", "ANTWERP": "BEANR",
    "LE HAVRE": "FRLEH", "FAWLEY": "GBFAW", "PORT SAID": "EGPSD",
}
# Placeholders that mean "not filled in"
JUNK = {"", "TBA", "TBN", "NA", "N/A", "NONE", "UNKNOWN"}


def clean_destination(text):
    """Tidy crew-typed destinations so the same port is always spelled one way."""
    text = text.strip().upper()
    if ">" in text:                              # 'from>to': keep the 'to'
        text = text.split(">")[-1].strip()
    if "FOR ORDER" in text:                      # 'EU FOR ORDERS', 'FOR ORDER'...
        return "FOR ORDERS"
    if text in CITY_CODES:                       # 'ROTTERDAM' -> 'NLRTM'
        return CITY_CODES[text]
    if text in JUNK or not any(ch.isalpha() for ch in text):
        return "UNKNOWN"                         # 'TBA', '?? ???'
    squashed = text.replace(" ", "")
    if len(squashed) >= 5 and squashed[:5].isalpha() and (len(squashed) == 5 or squashed[5] in "-_/"):
        return squashed[:5]                      # 'FR LEH' -> 'FRLEH', 'NLRTM-BOTLEK' -> 'NLRTM'
    return text                                  # anything else stays as typed, e.g. 'GUYANA'


def judge(draught_m, full_draught_m):
    """Return (% full, status). A draught of 0 means 'not entered', so we can't judge."""
    if not draught_m:
        return None, "unsure"
    pct = min(round(draught_m / full_draught_m * 100), 100)  # our "full" depths are averages, so cap at 100
    if pct >= FULL_AT:
        return pct, "full"
    if pct < EMPTY_BELOW:
        return pct, "empty"
    return pct, "unsure"


def handle_message(msg, positions, id_cards):
    """Write each message into the right notebook, filed under the ship's ID number."""
    kind = msg.get("MessageType")
    meta = msg.get("MetaData", {})
    mmsi = meta.get("MMSI")
    if mmsi is None:
        return

    if kind == "PositionReport":             # "I'm here"
        report = msg["Message"]["PositionReport"]
        positions[mmsi] = {
            "lat": report["Latitude"],
            "lon": report["Longitude"],
            "speed_kn": report["Sog"],       # Sog = speed over ground, in knots
            "last_seen_utc": meta.get("time_utc", ""),
        }

    elif kind == "ShipStaticData":           # the "ID card"
        card = msg["Message"]["ShipStaticData"]
        dim = card["Dimension"]
        id_cards[mmsi] = {
            "name": card["Name"].strip(),
            "type": card["Type"],
            "length_m": dim["A"] + dim["B"],
            "draught_m": card["MaximumStaticDraught"],
            "destination": clean_destination(card["Destination"]),
        }
    # any other kind of message is simply ignored


def is_crude_size(card):
    """The sieve: is this a tanker, big enough for crude, and not carrying gas?"""
    return (80 <= card["type"] <= 89
            and card["length_m"] >= MIN_LENGTH_M
            and not any(word in card["name"].upper() for word in GAS_WORDS))


def load_memory():
    """The guest list: every crude-size tanker met before, filed under its ID number."""
    if not os.path.exists(MEMORY_FILE):
        return {}
    with open(MEMORY_FILE) as f:
        return {int(mmsi): card for mmsi, card in json.load(f).items()}


def update_memory(memory, id_cards, now):
    """Add tonight's ID cards to the guest list, and drop ships not heard from in months."""
    for mmsi, card in id_cards.items():
        if is_crude_size(card):
            memory[mmsi] = {**card, "card_utc": now.isoformat(timespec="seconds")}
        elif card["type"] and card["length_m"]:
            memory.pop(mmsi, None)            # a properly filled-in card says it isn't one after all
    for mmsi in list(memory):
        if now - datetime.fromisoformat(memory[mmsi]["card_utc"]) > timedelta(days=FORGET_AFTER_DAYS):
            del memory[mmsi]


def save_memory(memory):
    with open(MEMORY_FILE, "w") as f:
        json.dump({str(m): memory[m] for m in sorted(memory)}, f, indent=1)


def build_snapshot(positions, memory, now):
    """Put every remembered tanker we have a position for into tankers.json."""
    ships = []
    for mmsi, card in memory.items():
        if mmsi not in positions:
            continue                          # we don't know where it is right now

        # Type and length never change, but depth does: an old reading can't be trusted
        fresh = now - datetime.fromisoformat(card["card_utc"]) <= timedelta(hours=DRAUGHT_GOOD_HOURS)
        draught = card["draught_m"] if fresh else 0

        size, full_draught = size_class(card["length_m"])
        pct, status = judge(draught, full_draught)

        ship = {
            "mmsi": mmsi,
            "name": card["name"],
            "size_class": size,
            "length_m": card["length_m"],
            "draught_m": draught,
            "full_draught_m": full_draught,
            "pct_full": pct,
            "status": status,
            "destination": card["destination"] if fresh else "UNKNOWN",
            "card_utc": card["card_utc"],     # when we last heard its depth and destination
        }
        ship.update(positions[mmsi])          # add lat, lon, speed, last seen
        ships.append(ship)

    counts = {s: sum(1 for x in ships if x["status"] == s)
              for s in ("full", "empty", "unsure")}

    return {
        "updated_utc": now.isoformat(timespec="seconds"),
        "area": AREA_NAME,
        "boxes": AREA_BOXES,
        "counts": counts,
        "ships": ships,
    }

SUMMARY_FILE = "summary.json"


def write_summary():
    """One line per snapshot in history/, for the chart on the project page."""
    rows = []
    for path in sorted(glob.glob("history/*.json")):
        with open(path) as f:
            snap = json.load(f)
        if sum(snap["counts"].values()) == 0:
            continue                      # a broken feed, not an empty sea: leave it off the chart
        rows.append({
            "time_utc": snap["updated_utc"],
            "area": snap.get("area", "English Channel"),
            "full": snap["counts"]["full"],
            "empty": snap["counts"]["empty"],
            "unsure": snap["counts"]["unsure"],
            # Which ships they were, so the chart can count each ship once per day, week or month
            "ships": {s: [x["mmsi"] for x in snap["ships"] if x["status"] == s]
                      for s in ("full", "empty", "unsure")},
        })
    with open(SUMMARY_FILE, "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(row) for row in rows) + "\n]\n")   # one snapshot per line


async def listen_once(kind, heard, positions, id_cards, stop_at, boxes):
    """One phone call to the feed, for one kind of message. Returns when time is up; raises if the line drops."""
    async with websockets.connect(URL) as ws:
        subscription = {
            "APIKey": API_KEY,
            "BoundingBoxes": boxes,
            "FilterMessageTypes": [kind],
        }
        await ws.send(json.dumps(subscription))

        while time.monotonic() < stop_at:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=min(SILENCE_SECONDS, max(1, stop_at - time.monotonic())))
            except asyncio.TimeoutError:
                if time.monotonic() >= stop_at:
                    return                        # time is up, nothing wrong
                # The line can stay open while sending nothing, so hang up and redial
                raise ConnectionError(f"silent for {SILENCE_SECONDS} seconds")

            msg = json.loads(raw)
            if "error" in msg:                    # e.g. a bad API key: give up properly
                raise SystemExit(f"The feed said: {msg['error']}")

            heard[kind] += 1
            try:
                handle_message(msg, positions, id_cards)
            except (KeyError, TypeError, AttributeError):
                continue                          # a damaged message: skip it


async def keep_listening(kind, heard, positions, id_cards, stop_at, boxes=AREA_BOXES):
    """Keep redialling until the time is up; the notebooks survive each hang-up."""
    while time.monotonic() < stop_at:
        try:
            await listen_once(kind, heard, positions, id_cards, stop_at, boxes)
        except (websockets.exceptions.WebSocketException, OSError) as problem:
            print(f"{kind} line dropped ({problem}). Reconnecting in 5 seconds...")
            await asyncio.sleep(5)


async def main():
    if not API_KEY:
        raise SystemExit("No OPENWATERS_TOKEN found. Add it to the repo's Actions secrets (or your .env file).")

    positions = {}
    id_cards = {}
    stop_at = time.monotonic() + LISTEN_SECONDS
    print(f"Listening to the {AREA_NAME} for {LISTEN_SECONDS // 60} minutes...")

    # Two phone lines at once. The free plan allows 50 messages a second on each line, and
    # ships send far more positions than ID cards, so the ID cards get a line to themselves.
    heard = {"PositionReport": 0, "ShipStaticData": 0}
    await asyncio.gather(*(keep_listening(kind, heard, positions, id_cards, stop_at) for kind in heard))
    for kind, count in heard.items():
        print(f"{kind}: {count} messages, {count / LISTEN_SECONDS:.0f} a second")

    # Too few ships means a broken feed. Stop here, so the last good map stays up
    if len(positions) < MIN_POSITIONS:
        raise SystemExit(f"Only heard {len(positions)} positions and {len(id_cards)} ID cards "
                         f"(need {MIN_POSITIONS} positions), so not saving. Is the feed down?")

    now = datetime.now(timezone.utc)
    memory = load_memory()
    update_memory(memory, id_cards, now)
    save_memory(memory)
    snapshot = build_snapshot(positions, memory, now)

    with open(OUTPUT_FILE, "w") as f:
        json.dump(snapshot, f, indent=2)

    # Also keep a dated copy, e.g. history/2026-11-12T09-17.json
    os.makedirs("history", exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M")
    with open(f"history/{stamp}.json", "w") as f:
        json.dump(snapshot, f, indent=2)

    write_summary()

    print(f"\nHeard {len(id_cards)} ships' ID cards and {len(positions)} positions.")
    from_memory = sum(1 for x in snapshot["ships"] if x["mmsi"] not in id_cards)
    print(f"Tankers remembered: {len(memory)}. On the map only thanks to memory: {from_memory}")
    print(f"Crude-size tankers with a position: {len(snapshot['ships'])}")
    print(f"Full: {snapshot['counts']['full']}   Empty: {snapshot['counts']['empty']}   "
          f"Unsure: {snapshot['counts']['unsure']}\n")
    for s in snapshot["ships"]:
        pct = f"{s['pct_full']}%" if s["pct_full"] is not None else "?"
        print(f"{s['name']:<24} {s['size_class']:<8} {pct:>5}  {s['status']:<7} -> {s['destination']}")
    print(f"\nSaved to {OUTPUT_FILE}")

if __name__ == "__main__":
    asyncio.run(main())
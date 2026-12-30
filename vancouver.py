"""Records tankers around Vancouver, Canada's main west coast exit for crude oil.

It only records: every run adds one line to vancouver/log/. Nothing is judged full or empty here,
so the rules can be worked out later from the raw facts. The feed code is shared with collect.py.
"""
import asyncio
import json
import os
import time
from datetime import datetime, timezone

import collect as feed

BOXES = [[[47.9, -125.5], [49.6, -122.2]]]   # open sea to Vancouver, plus the Washington refineries
LISTEN_SECONDS = 600
MIN_POSITIONS = 400                # a healthy run hears about 1,000 ships
MIN_LENGTH_M = 150                 # keep mid-size tankers too: some also load at the terminal
MEMORY_FILE = "vancouver/ships.json"
LOG_FOLDER = "vancouver/log"

# name, south, west, north, east. The first match wins, so the smallest areas come first.
# Exact positions are saved too, so these lines can be redrawn later without losing anything.
AREAS = [
    ("terminal", 49.287, -122.966, 49.2945, -122.935),     # Westridge berths
    ("inlet", 49.27, -123.16, 49.36, -122.84),             # Burrard Inlet: the rest of the harbour
    ("english_bay", 49.26, -123.32, 49.36, -123.16),       # waiting area outside the harbour
    ("washington", 48.40, -122.85, 48.95, -122.40),        # US refineries: not Canadian exports by sea
    ("sea_route", 48.0, -125.5, 48.6, -123.2),             # Juan de Fuca: the way in and out
]


def area_of(lat, lon):
    for name, south, west, north, east in AREAS:
        if south <= lat <= north and west <= lon <= east:
            return name
    return "elsewhere"


def load_memory():
    if not os.path.exists(MEMORY_FILE):
        return {}
    with open(MEMORY_FILE) as f:
        return {int(mmsi): card for mmsi, card in json.load(f).items()}


def update_memory(memory, id_cards, now):
    """Remember every tanker met here, whatever it carries."""
    for mmsi, card in id_cards.items():
        if 80 <= card["type"] <= 89 and card["length_m"] >= MIN_LENGTH_M:
            memory[mmsi] = {**card, "card_utc": now.isoformat(timespec="seconds")}
        elif card["type"] and card["length_m"]:
            memory.pop(mmsi, None)            # a properly filled-in card says it isn't one after all


def build_line(positions, id_cards, memory, now):
    """One run = one line in the log."""
    line = {"time_utc": now.isoformat(timespec="seconds"),
            "feed_ok": len(positions) >= MIN_POSITIONS,      # false = a bad run, NOT an empty sea
            "positions": len(positions), "id_cards": len(id_cards),
            "tankers": [], "unknown_at_terminal": []}
    if not line["feed_ok"]:
        return line
    for mmsi, p in sorted(positions.items()):
        area = area_of(p["lat"], p["lon"])
        spot = {"mmsi": mmsi, "area": area, "lat": round(p["lat"], 4), "lon": round(p["lon"], 4),
                "speed_kn": p["speed_kn"]}
        if mmsi in memory:
            card = memory[mmsi]
            line["tankers"].append({**spot, "name": card["name"], "length_m": card["length_m"],
                                    "draught_m": card["draught_m"], "destination": card["destination"],
                                    "card_utc": card["card_utc"]})   # how old the depth is
        elif area == "terminal" and mmsi not in id_cards:
            line["unknown_at_terminal"].append(spot)         # could be a tanker: its card may come later
    return line


async def main():
    if not feed.API_KEY:
        raise SystemExit("No OPENWATERS_TOKEN found. Add it to the repo's Actions secrets (or your .env file).")
    positions, id_cards = {}, {}
    stop_at = time.monotonic() + LISTEN_SECONDS
    print(f"Listening to Vancouver for {LISTEN_SECONDS // 60} minutes...")
    heard = {"PositionReport": 0, "ShipStaticData": 0}
    await asyncio.gather(*(feed.keep_listening(kind, heard, positions, id_cards, stop_at, BOXES) for kind in heard))

    now = datetime.now(timezone.utc)
    memory = load_memory()
    os.makedirs(LOG_FOLDER, exist_ok=True)
    if len(positions) >= MIN_POSITIONS:       # don't let a broken run touch the memory
        update_memory(memory, id_cards, now)
        with open(MEMORY_FILE, "w") as f:
            json.dump({str(m): memory[m] for m in sorted(memory)}, f, indent=1)
    line = build_line(positions, id_cards, memory, now)
    with open(f"{LOG_FOLDER}/{now:%Y-%m}.jsonl", "a") as f:
        f.write(json.dumps(line) + "\n")

    print(f"Heard {len(id_cards)} ID cards and {len(positions)} positions. Feed OK: {line['feed_ok']}")
    print(f"Tankers remembered: {len(memory)}. Seen this run: {len(line['tankers'])}. "
          f"Unknown ships at the terminal: {len(line['unknown_at_terminal'])}")
    for t in line["tankers"]:
        print(f"{t['name']:<22} {t['length_m']:>4} m  {t['draught_m']:>5} m deep  {t['area']:<12} "
              f"{t['speed_kn']:>5} kn  -> {t['destination']}")


if __name__ == "__main__":
    asyncio.run(main())

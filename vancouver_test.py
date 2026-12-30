"""One-off test: can the ship feed hear Vancouver? Prints what it hears, saves nothing."""
import asyncio, json, os, time
from collections import Counter
import websockets

URL = "wss://ais.openwaters.io/v0/stream"
KEY = os.environ["OPENWATERS_TOKEN"]
MINUTES = 15
BOX = [[47.9, -125.5], [49.6, -122.2]]       # open sea to Vancouver, plus the Washington refineries

# name, south, west, north, east. First match wins, so the smallest areas come first
AREAS = [
    ("Westridge terminal", 49.280, -122.975, 49.300, -122.930),
    ("Burrard Inlet, inner harbour", 49.27, -123.16, 49.36, -122.84),
    ("English Bay anchorage", 49.26, -123.32, 49.36, -123.16),
    ("Washington refineries", 48.40, -122.85, 48.95, -122.40),
    ("Juan de Fuca (way out to sea)", 48.0, -125.5, 48.6, -123.2),
]

def area(lat, lon):
    for name, s, w, n, e in AREAS:
        if s <= lat <= n and w <= lon <= e:
            return name
    return "Elsewhere in the box"

async def main():
    pos, cards, msgs, drops = {}, {}, Counter(), 0
    stop = time.monotonic() + MINUTES * 60
    while time.monotonic() < stop:
        try:
            async with websockets.connect(URL) as ws:
                await ws.send(json.dumps({"APIKey": KEY, "BoundingBoxes": [BOX],
                                          "FilterMessageTypes": ["PositionReport", "ShipStaticData"]}))
                while time.monotonic() < stop:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), timeout=max(1, min(120, stop - time.monotonic()))))
                    except asyncio.TimeoutError:
                        if time.monotonic() >= stop:
                            break
                        raise ConnectionError("silent for 120 seconds")
                    if "error" in m:
                        raise SystemExit(f"The feed said: {m['error']}")
                    kind = m.get("MessageType"); msgs[kind] += 1
                    if "MetaData" not in m or "Message" not in m:
                        if msgs["odd"] < 5:
                            print("RESULT odd message:", json.dumps(m)[:400])
                        msgs["odd"] += 1
                        continue
                    mmsi = m["MetaData"]["MMSI"]; body = m["Message"].get(kind, {})
                    if kind == "PositionReport":
                        pos[mmsi] = (body["Latitude"], body["Longitude"], body["Sog"], m["MetaData"].get("ShipName", "").strip())
                    elif kind == "ShipStaticData":
                        d = body["Dimension"]
                        cards[mmsi] = (body["Name"].strip(), body["Type"], d["A"] + d["B"],
                                       body["MaximumStaticDraught"], body["Destination"].strip())
        except (websockets.exceptions.WebSocketException, OSError) as p:
            drops += 1; print(f"Line dropped ({p}), redialling"); await asyncio.sleep(5)

    print("RESULT messages", dict(msgs), "drops", drops)
    print(f"RESULT ships with a position {len(pos)}, with an ID card {len(cards)}, with both {len(pos.keys() & cards.keys())}")
    where = {i: area(p[0], p[1]) for i, p in pos.items()}
    for name in [a[0] for a in AREAS] + ["Elsewhere in the box"]:
        ids = [i for i in where if where[i] == name]
        print(f"RESULT area {name}: {len(ids)} ships, {sum(i in cards for i in ids)} with ID card")
    print("RESULT --- tankers of any size (type 80-89) ---")
    for i, c in sorted(cards.items(), key=lambda x: -x[1][2]):
        if 80 <= c[1] <= 89:
            p = pos.get(i)
            print(f"RESULT {c[0]:<22} {c[2]:>4} m  draught {c[3]:>5}  -> {c[4]:<20} "
                  + (f"{where[i]} ({p[0]:.3f}, {p[1]:.3f}) {p[2]} kn" if p else "no position"))
    print("RESULT --- everything heard at Westridge ---")
    for i in where:
        if where[i] == "Westridge terminal":
            print("RESULT", pos[i], cards.get(i, "no ID card"))

asyncio.run(main())

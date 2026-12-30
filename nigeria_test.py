"""One-off test: can the ship feed hear Nigeria? Prints what it hears, saves nothing."""
import asyncio, json, os, time
from collections import Counter
import websockets

URL = "wss://ais.openwaters.io/v0/stream"
KEY = os.environ["OPENWATERS_TOKEN"]
MINUTES = 15
GULF = [[-1.0, -6.0], [7.0, 10.0]]            # Gulf of Guinea: Ivory Coast to Cameroon
DOVER = [[50.8, 1.0], [51.3, 2.0]]            # control: always busy

# name, south, west, north, east. First match wins
AREAS = [
    ("NIGERIA Lagos and Lekki (Dangote)", 6.0, 2.70, 6.7, 4.60),
    ("NIGERIA Niger Delta coast (Escravos, Forcados, Brass)", 4.0, 4.60, 6.0, 6.60),
    ("NIGERIA Bonny, Port Harcourt, Qua Iboe, Calabar", 4.0, 6.60, 5.2, 8.60),
    ("NIGERIA offshore fields (Bonga, Agbami, Egina)", 2.8, 3.50, 6.0, 8.30),
    ("Benin and Togo (Cotonou, Lome)", 5.5, 1.00, 6.7, 2.70),
    ("Ghana (Tema, Takoradi)", 4.0, -3.10, 6.2, 1.00),
    ("Ivory Coast (Abidjan)", 4.0, -6.00, 6.0, -3.10),
    ("Cameroon and Equatorial Guinea", 2.0, 8.30, 5.0, 10.00),
    ("Gabon (Libreville, Port-Gentil)", -1.0, 8.30, 2.0, 10.00),
    ("Sao Tome and Principe", -0.2, 6.20, 1.9, 7.70),
]

def area(lat, lon):
    for name, s, w, n, e in AREAS:
        if s <= lat <= n and w <= lon <= e:
            return name
    return "Open sea / elsewhere"

async def listen(label, box, stop, out):
    while time.monotonic() < stop:
        try:
            async with websockets.connect(URL) as ws:
                await ws.send(json.dumps({"APIKey": KEY, "BoundingBoxes": [box]}))   # no filter: every message type
                while time.monotonic() < stop:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), timeout=max(1, stop - time.monotonic())))
                    except asyncio.TimeoutError:
                        break
                    if "error" in m:
                        raise SystemExit(f"RESULT {label}: the feed said: {m['error']}")
                    kind = m.get("MessageType"); out["msgs"][kind] += 1
                    meta = m.get("MetaData")
                    if not meta:
                        continue
                    i = meta.get("MMSI"); lat, lon = meta.get("latitude"), meta.get("longitude")
                    if lat is not None and lon is not None:
                        out["pos"][i] = (lat, lon, (meta.get("ShipName") or "").strip(), meta.get("time_utc", ""))
                    if kind == "ShipStaticData":
                        c = m["Message"][kind]; d = c["Dimension"]
                        out["cards"][i] = (c["Name"].strip(), c["Type"], d["A"] + d["B"], c["MaximumStaticDraught"], c["Destination"].strip())
        except (websockets.exceptions.WebSocketException, OSError) as p:
            print(f"RESULT {label}: line dropped ({p}), redialling"); await asyncio.sleep(5)

async def main():
    new = lambda: {"msgs": Counter(), "pos": {}, "cards": {}}
    gulf, dover = new(), new()
    stop = time.monotonic() + MINUTES * 60
    await asyncio.gather(listen("Gulf of Guinea", GULF, stop, gulf), listen("Dover", DOVER, stop, dover))
    print("RESULT control Dover:", len(dover["pos"]), "ships,", sum(dover["msgs"].values()), "messages")
    print("RESULT Gulf of Guinea:", len(gulf["pos"]), "ships, messages", dict(gulf["msgs"]))
    where = {i: area(p[0], p[1]) for i, p in gulf["pos"].items()}
    for name in [a[0] for a in AREAS] + ["Open sea / elsewhere"]:
        ids = [i for i in where if where[i] == name]
        print(f"RESULT area {name}: {len(ids)} ships, {sum(i in gulf['cards'] for i in ids)} with ID card")
    print("RESULT --- where the signals came from (rounded to half a degree) ---")
    spots = Counter((round(p[0] * 2) / 2, round(p[1] * 2) / 2) for p in gulf["pos"].values())
    for spot, n in spots.most_common(30):
        print("RESULT spot", spot, n)
    print("RESULT --- every signal ---")
    for i, p in list(gulf["pos"].items())[:80]:
        print("RESULT", i, round(p[0], 3), round(p[1], 3), p[2])
    print("RESULT --- every ship in Nigerian areas (max 60) ---")
    for i in [i for i in where if where[i].startswith("NIGERIA")][:60]:
        print("RESULT", i, where[i], gulf["pos"][i], gulf["cards"].get(i, "no ID card"))
    print("RESULT --- tankers anywhere in the Gulf ---")
    for i, c in gulf["cards"].items():
        if 80 <= c[1] <= 89:
            print("RESULT", c, where.get(i))

asyncio.run(main())

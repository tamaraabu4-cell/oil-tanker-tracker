# Oil Tanker Tracker

Which oil tankers are carrying oil right now, and which are sailing empty?

This project listens to the signals ships broadcast about themselves (AIS) and works out whether each tanker is **full (laden)**, **empty (in ballast)** or **unsure**, starting with the English Channel.

## Why it matters

A full tanker sits lower in the water than an empty one. Counting full tankers moving in and out of a region gives an early read on oil supply, weeks before official export figures are published. Commodity traders pay data firms for exactly this.

## How it works

1. **Listen:** connect to the free [Open Waters AIS](https://openwaters.io/ais/) feed and keep only tankers (AIS ship types 80–89).
2. **Filter:** keep crude-size ships (over 200 m) and skip gas carriers.
3. **Judge:** compare how deep each ship sits now with how deep a ship of its size sits when full:

   `% full = draught now ÷ draught when full`

   | Ship size | Rough length | Draught when full |
   |---|---|---|
   | VLCC | ~330 m | ~21 m |
   | Suezmax | ~275 m | ~16.5 m |
   | Aframax | ~245 m | ~14.5 m |

   80% or more = full · under 60% = empty · in between = unsure

4. **Remember:** keep every crude-size tanker met before in `ships.json`, so a ship whose ID card is missed this time still shows up. A remembered depth counts for 24 hours; after that the ship is marked unsure.
5. **Show:** save a snapshot (`tankers.json`) and plot it on a map.

## Status

- [x] Connect to the live feed and list tankers in the English Channel (`listen.py`)
- [x] Add live positions, size and gas filters, % full
- [x] Save `tankers.json` snapshots on a timer (GitHub Actions)
- [x] Map page
- [x] Weekly count of full tankers vs the oil price

## Vancouver recorder

`vancouver.py` listens around Vancouver, Canada's main west coast exit for crude oil, straight after each Channel run. It adds one line per run to `vancouver/log/`: every tanker over 150 m, where it was, how deep it sat and how old that depth reading is. It only records for now. The aim is to count loaded tankers leaving the Westridge terminal and check the count against official export figures.

A line with `"feed_ok": false` means the feed was broken, not that no ships were there.

## Things I've learned from the data

- Most tankers in the Channel are small coastal, fuel and chemical tankers, not crude carriers.
- Gas (LNG) carriers are listed as "tankers" too, but their depth barely changes when loaded, so they need filtering out.
- Draught and destination are typed in by the crew, so the data is messy: a draught of 0 means "not entered", and one port can appear as `LE HAVRE`, `FRLEH` or `FR LEH`.
- Free AIS barely reaches Nigeria: 10 minutes over the whole coast heard 3 messages from 1 ship, against thousands in the English Channel. The data relies on volunteer receivers on land, and there are almost none there.

## Run it yourself

```
python -m venv .venv
source .venv/bin/activate
pip install websockets python-dotenv
```

Create a `.env` file with your free Open Waters token:

```
OPENWATERS_TOKEN=your-token-here
```

Then:

```
python listen.py
```

It listens for 10 minutes (each ship sends its details roughly every 6 minutes) and prints every tanker it hears.

python -m http.server 8000   # then open http://localhost:8000/map.html

## Data

Ship data from [Open Waters AIS](https://openwaters.io/ais/) (free for non-commercial use). Up to 23 December 2026 it came from aisstream.io, which closed on 31 December 2026. Coverage comes mostly from coastal receivers, so ships far out at sea may be missing.

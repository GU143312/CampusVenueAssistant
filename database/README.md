# Shared campus timetable

The two applications use the same SQLite schema and the same booking functions. The fixed demo clock starts at 07:45 on Monday 7 December 2026 (UTC+08). The timetable ends on Sunday 20 December.

## Editing the timetable

Open [Campus Timetable.xlsx](<seed/Campus Timetable.xlsx>). The workbook is the editable source.

| Sheet | What to edit |
| --- | --- |
| Weekly classes | Find a room and time block. Enter **Class** on each teaching day or clear the cell. A mark applies to both weeks. A regular class occupies all 170 minutes including both breaks. |
| Class changes | Enter the original date, room and start, then the replacement date, room and start. Each row moves one 170-minute class. The original slot is released only on the specified date. |
| Dated events | Add one dated row for a meeting, maintenance, cleaning, closure, school event or shared study. Use the actual start and end times. Only shared study takes a seat count. |
| Rooms | Set capacity, access, socket details and equipment. Socket information is advisory. Projector and whiteboard are editable demo assumptions. |
| Demo cases | Read the expected outcomes for the original timetable. Review these examples after changing the data. |

After saving Excel, run from the repository root:

```powershell
uv run --no-project --with openpyxl python database/import_timetable.py
python database/campus_dataset.py --refresh
python database/campus_dataset.py --check
```

The importer validates the workbook and generates `seed/timetable.json` so both applications can initialize offline with standard Python. Commit the workbook and generated seed together. Refresh updates the timetable in a transaction, preserves student bookings, and reports a conflict if an edit would invalidate a confirmed reservation. Resolve the conflict in the workbook and repeat. On another computer with an existing demo database, run the refresh command after pulling the updated seed.

## Database and booking rules

The default local file is `database/local/campus-v2.sqlite`. Both processes must resolve the same path for a joint demo. Use the absolute path in `CAMPUS_DB` to override it. The LangChain-only `AGENT_DB_PATH` takes precedence when set. Existing v1 files keep their original records. `001_campus.sql`, `rooms.json` and `daily_bookings.json` describe the previous baseline.

- `rooms` holds building, capacity, access, equipment, socket information and route notes.
- `timetable` holds dated intervals. A null seat count reserves the whole room. A positive count represents seeded shared study.
- `bookings` records confirmed and cancelled student reservations, purpose, party size and plan identifier. A room change creates one row per leg under the same plan.
- Time intervals are local and half-open. Bookings start on the quarter hour, last at least 30 minutes and finish within 08:00–22:00. Search uses the lowest remaining capacity during the entire requested interval. A discussion requires an empty room. Ordinary users cannot book B404.
- Both apps call `availability.search` to find a full slot or offer a shorter or two-room plan. For a room change, the handover includes packing and estimated travel, rounded up to the next quarter hour (at least 15 minutes). A user must select and confirm the displayed plan. A written plan rechecks all legs in one SQLite transaction. Replaying the same confirmation does not consume more seats.
- Travel estimates use reported stairs and lift waits. For demo routing, ground travel is two minutes between N and B/C, about one minute on other inter-building links, and 80 seconds between the library and teaching wings at ground level. Lift travel uses five seconds per floor, and packing takes two minutes. These are estimates and do not affect the seat counts.

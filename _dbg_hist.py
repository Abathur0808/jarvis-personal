import sqlite3, datetime
db = sqlite3.connect("data/jarvis.db")
db.row_factory = sqlite3.Row
rows = db.execute(
    "SELECT id, user_id, role, text, provider, timestamp_ns FROM messages ORDER BY id DESC LIMIT 40"
).fetchall()
for r in reversed(rows):
    ts = datetime.datetime.fromtimestamp(r["timestamp_ns"]/1e9).strftime("%H:%M:%S")
    print(f'{r["id"]:>5} {ts} {r["user_id"]:<10} {r["role"]:<9} prov={r["provider"] or "-":<8} | {r["text"][:90]!r}')

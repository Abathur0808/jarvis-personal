import sqlite3, json
con = sqlite3.connect('data/jarvis.db')
con.row_factory = sqlite3.Row
print("=== agent_tasks ===")
for r in con.execute("SELECT * FROM agent_tasks"):
    d = dict(r)
    for k, v in d.items():
        if isinstance(v, str) and len(v) > 200:
            d[k] = v[:200] + '...'
    print(json.dumps(d, ensure_ascii=False, default=str)[:800])
    print()
print("=== profiles ===")
for r in con.execute("SELECT user_id, display_name, permissions, is_minor FROM profiles"):
    print(dict(r))

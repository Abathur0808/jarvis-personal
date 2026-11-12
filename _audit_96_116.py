import sqlite3
con = sqlite3.connect('data/jarvis.db')
con.row_factory = sqlite3.Row
for r in con.execute("SELECT id, role, text FROM messages WHERE id BETWEEN 96 AND 116 ORDER BY id"):
    print(f"id={r['id']} [{r['role']}] {r['text'][:160]}")
    print()

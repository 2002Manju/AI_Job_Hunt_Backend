import sqlite3
conn = sqlite3.connect('ai_job_hunt.db')
cursor = conn.cursor()
for stmt in [
    "ALTER TABLE resumes ADD COLUMN label TEXT DEFAULT 'Default'",
    "ALTER TABLE resumes ADD COLUMN is_active INTEGER DEFAULT 1",
]:
    try:
        cursor.execute(stmt)
        conn.commit()
        print(f'OK: {stmt}')
    except sqlite3.OperationalError as e:
        print(f'Skip (may exist): {e}')
conn.close()
print('Migration complete.')

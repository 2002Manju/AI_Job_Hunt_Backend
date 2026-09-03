import sqlite3
conn = sqlite3.connect('ai_job_hunt.db')
cursor = conn.cursor()
try:
    cursor.execute('ALTER TABLE job_preferences ADD COLUMN priority_companies JSON')
    conn.commit()
    print('Added priority_companies column successfully.')
except sqlite3.OperationalError as e:
    print(f'Column may already exist: {e}')
finally:
    conn.close()

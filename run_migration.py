
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

database_url = os.getenv("DATABASE_URL")

if not database_url:
    raise RuntimeError("DATABASE_URL not found in .env")

# Handle SQLAlchemy-style URLs if present
database_url = database_url.replace(
    "postgresql+psycopg://", "postgresql://"
).replace(
    "postgresql+psycopg2://", "postgresql://"
)

# Read migration file
sql_file = Path("03_timetable_session_lock_room.sql")
sql = sql_file.read_text(encoding="utf-8")

# Execute migration
with psycopg.connect(database_url) as conn:
    conn.execute(sql)

print("Migration executed successfully!")

from pathlib import Path

import aiosqlite

MIGRATIONS_DIR = Path(__file__).parent


async def migrate(db: aiosqlite.Connection) -> None:
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY
        )
        """
    )
    cursor = await db.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version")
    row = await cursor.fetchone()
    current = row[0]

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for f in files:
        version = int(f.name.split("_")[0])
        if version <= current:
            continue
        sql = f.read_text()
        await db.executescript(sql)
        await db.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
        await db.commit()

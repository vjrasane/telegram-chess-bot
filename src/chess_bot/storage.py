from pathlib import Path

import aiosqlite
import chess
from pydantic import BaseModel

DEFAULT_DB_PATH = Path("chess_bot.db")


class GameState(BaseModel):
    chat_id: int
    fen: str
    elo: int
    player_color: bool  # chess.WHITE = True, chess.BLACK = False
    move_history: str

    def board(self) -> chess.Board:
        return chess.Board(self.fen)


class Storage:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH):
        self._db_path = db_path
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self._db_path)
        await self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS games (
                chat_id INTEGER PRIMARY KEY,
                fen TEXT NOT NULL,
                elo INTEGER NOT NULL,
                player_color INTEGER NOT NULL DEFAULT 1,
                move_history TEXT NOT NULL DEFAULT ''
            )
            """
        )
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    async def get(self, chat_id: int) -> GameState | None:
        assert self._db
        async with self._db.execute(
            "SELECT chat_id, fen, elo, player_color, move_history FROM games WHERE chat_id = ?",
            (chat_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return GameState(
                chat_id=row[0], fen=row[1], elo=row[2],
                player_color=bool(row[3]), move_history=row[4],
            )

    async def save(self, state: GameState) -> None:
        assert self._db
        await self._db.execute(
            """
            INSERT INTO games (chat_id, fen, elo, player_color, move_history)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                fen = excluded.fen,
                elo = excluded.elo,
                player_color = excluded.player_color,
                move_history = excluded.move_history
            """,
            (state.chat_id, state.fen, state.elo, int(state.player_color), state.move_history),
        )
        await self._db.commit()

    async def delete(self, chat_id: int) -> None:
        assert self._db
        await self._db.execute("DELETE FROM games WHERE chat_id = ?", (chat_id,))
        await self._db.commit()

import asyncio
import shutil
from enum import Enum

import chess
import chess.engine
import httpx
from pydantic import BaseModel, ConfigDict


class Source(Enum):
    CLOUD = "cloud"
    STOCKFISH = "stockfish"
    OPENING = "opening"


class AnalysisResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    move: chess.Move
    score: chess.engine.PovScore
    source: Source


class HintMove(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    move: chess.Move
    source: Source
    score: chess.engine.PovScore | None = None


class CloudEvalPv(BaseModel):
    moves: str
    cp: int | None = None
    mate: int | None = None


class CloudEvalResponse(BaseModel):
    fen: str
    knodes: int
    depth: int
    pvs: list[CloudEvalPv]


class OpeningMove(BaseModel):
    uci: str
    san: str
    white: int
    draws: int
    black: int


class OpeningResponse(BaseModel):
    moves: list[OpeningMove]


MAX_HINTS = 8

LICHESS_CLOUD_EVAL_URL = "https://lichess.org/api/cloud-eval"
LICHESS_OPENING_URL = "https://explorer.lichess.org/masters"


async def _cloud_eval(board: chess.Board) -> AnalysisResult:
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            LICHESS_CLOUD_EVAL_URL,
            params={"fen": board.fen(), "multiPv": 1},
        )
        resp.raise_for_status()
        data = CloudEvalResponse.model_validate(resp.json())

    pv = data.pvs[0]
    uci_move = pv.moves.split()[0]
    move = chess.Move.from_uci(uci_move)

    if pv.mate is not None:
        score = chess.engine.PovScore(chess.engine.Mate(pv.mate), chess.WHITE)
    else:
        score = chess.engine.PovScore(chess.engine.Cp(pv.cp), chess.WHITE)

    return AnalysisResult(move=move, score=score, source=Source.CLOUD)


def elo_to_skill(elo: int) -> int:
    skill = round((elo - 800) * 20 / 2400)
    return max(0, min(20, skill))


def _depth_for_skill(skill: int) -> int:
    depth = round(1 + skill * 19 / 20)
    return max(1, min(20, depth))


async def _stockfish_eval(
    board: chess.Board, stockfish_path: str, skill: int
) -> AnalysisResult:
    transport, engine = await chess.engine.popen_uci(stockfish_path)
    try:
        await engine.configure({"Skill Level": skill})
        depth = _depth_for_skill(skill)
        result = await engine.analyse(board, chess.engine.Limit(depth=depth))
        return AnalysisResult(
            move=result["pv"][0],
            score=result["score"],
            source=Source.STOCKFISH,
        )
    finally:
        await engine.quit()


def find_stockfish() -> str:
    path = shutil.which("stockfish")
    if not path:
        raise RuntimeError("stockfish not found in PATH")
    return path


STOCKFISH_TIMEOUT = 3.0


async def get_best_move(
    board: chess.Board, skill: int = 10, stockfish_path: str | None = None
) -> AnalysisResult:
    stockfish_path = stockfish_path or find_stockfish()

    cloud_task = asyncio.create_task(_cloud_eval(board))
    stockfish_task = asyncio.create_task(_stockfish_eval(board, stockfish_path, skill))

    try:
        result = await asyncio.wait_for(asyncio.shield(stockfish_task), timeout=STOCKFISH_TIMEOUT)
        _suppress(cloud_task)
        return result
    except asyncio.TimeoutError:
        pass

    if cloud_task.done() and cloud_task.exception() is None:
        stockfish_task.cancel()
        return cloud_task.result()

    # Cloud eval failed or pending — wait for Stockfish to finish
    _suppress(cloud_task)
    return await stockfish_task


async def _opening_explorer(board: chess.Board) -> list[HintMove]:
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            LICHESS_OPENING_URL,
            params={"fen": board.fen()},
        )
        resp.raise_for_status()
        data = OpeningResponse.model_validate(resp.json())

    return [
        HintMove(move=chess.Move.from_uci(m.uci), source=Source.OPENING)
        for m in data.moves
    ]


async def _stockfish_hints(
    board: chess.Board, stockfish_path: str, count: int = 3,
) -> list[HintMove]:
    transport, engine = await chess.engine.popen_uci(stockfish_path)
    try:
        await engine.configure({"Skill Level": 20})
        results = await engine.analyse(
            board, chess.engine.Limit(depth=20), multipv=count,
        )
        return [
            HintMove(move=info["pv"][0], source=Source.STOCKFISH, score=info["score"])
            for info in results
        ]
    finally:
        await engine.quit()


async def get_hints(
    board: chess.Board, stockfish_path: str | None = None,
) -> list[HintMove]:
    stockfish_path = stockfish_path or find_stockfish()

    opening_task = asyncio.create_task(_opening_explorer(board))
    engine_task = asyncio.create_task(_stockfish_hints(board, stockfish_path))

    opening_moves: list[HintMove] = []
    try:
        opening_moves = await asyncio.wait_for(opening_task, timeout=3.0)
    except (asyncio.TimeoutError, Exception):
        _suppress(opening_task)

    engine_moves = await engine_task
    engine_by_uci = {m.move.uci(): m for m in engine_moves}

    seen: set[str] = set()
    hints: list[HintMove] = []
    for m in opening_moves:
        uci = m.move.uci()
        if uci in seen:
            continue
        seen.add(uci)
        engine_match = engine_by_uci.get(uci)
        hints.append(HintMove(
            move=m.move,
            source=Source.OPENING,
            score=engine_match.score if engine_match else None,
        ))
    for m in engine_moves:
        uci = m.move.uci()
        if uci not in seen:
            seen.add(uci)
            hints.append(m)

    turn = board.turn

    def sort_key(h: HintMove) -> tuple[int, float]:
        if h.score is not None:
            cp = h.score.pov(turn).score(mate_score=100000)
            return (0, -cp)
        if h.source == Source.OPENING:
            return (0, 0)
        return (1, 0)

    hints.sort(key=sort_key)
    return hints[:MAX_HINTS]


def _suppress(task: asyncio.Task) -> None:
    if task.done():
        task.cancel()
        try:
            task.exception()
        except (asyncio.CancelledError, Exception):
            pass
    else:
        task.cancel()


if __name__ == "__main__":

    async def main():
        board = chess.Board()
        board.push_san("e4")
        board.push_san("e5")

        result = await get_best_move(board, skill=10)
        print(f"Best move: {result.move}")
        print(f"Score: {result.score}")
        print(f"Source: {result.source.value}")

    asyncio.run(main())

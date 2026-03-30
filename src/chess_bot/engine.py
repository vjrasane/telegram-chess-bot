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


class AnalysisResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    move: chess.Move
    score: chess.engine.PovScore
    source: Source


class CloudEvalPv(BaseModel):
    moves: str
    cp: int | None = None
    mate: int | None = None


class CloudEvalResponse(BaseModel):
    fen: str
    knodes: int
    depth: int
    pvs: list[CloudEvalPv]


LICHESS_CLOUD_EVAL_URL = "https://lichess.org/api/cloud-eval"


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

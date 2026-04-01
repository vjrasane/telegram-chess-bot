import chess
import chess.svg
import cairosvg
from chess.svg import Arrow


def render_board(
    board: chess.Board,
    orientation: chess.Color = chess.WHITE,
    size: int = 400,
    arrows: list[Arrow] | None = None,
) -> bytes:
    lastmove = board.peek() if board.move_stack else None
    check = board.king(board.turn) if board.is_check() else None
    svg = chess.svg.board(
        board=board, lastmove=lastmove, check=check, size=size,
        orientation=orientation, arrows=arrows or [],
    )
    return cairosvg.svg2png(bytestring=svg.encode())


if __name__ == "__main__":
    import tempfile

    board = chess.Board()
    board.push_san("e4")
    board.push_san("e5")
    board.push_san("Nf3")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(render_board(board))
        print(f.name)

import chess


class IllegalMoveError(Exception):
    def __init__(self, move_str: str, board: chess.Board):
        self.move_str = move_str
        self.legal_moves = [board.san(m) for m in board.legal_moves]
        super().__init__(f"Illegal move: {move_str}")


def apply_move(board: chess.Board, move_str: str) -> chess.Board:
    try:
        move = board.parse_san(move_str)
    except (chess.InvalidMoveError, chess.IllegalMoveError, chess.AmbiguousMoveError):
        try:
            move = chess.Move.from_uci(move_str)
        except chess.InvalidMoveError:
            raise IllegalMoveError(move_str, board)

    if move not in board.legal_moves:
        raise IllegalMoveError(move_str, board)

    new_board = board.copy()
    new_board.push(move)
    return new_board


if __name__ == "__main__":
    board = chess.Board()

    board = apply_move(board, "e4")
    board = apply_move(board, "e5")
    board = apply_move(board, "Nf3")
    print(board)

    try:
        apply_move(board, "Nf3")
    except IllegalMoveError as e:
        print(f"\n{e}")
        print(f"Legal moves: {', '.join(e.legal_moves)}")

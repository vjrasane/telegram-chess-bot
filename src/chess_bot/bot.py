import os
import random
from io import BytesIO

import chess
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from chess.svg import Arrow

from chess_bot.engine import Source, elo_to_skill, get_best_move, get_hints
from chess_bot.game import IllegalMoveError, apply_move
from chess_bot.render import render_board
from chess_bot.storage import GameState, Storage

ARROW_COLOR_OPENING = "#8B4513"
ARROW_COLOR_ENGINE = "#0000FF"

DEFAULT_ELO = 1000
MAX_MOVE_LEN = 7

storage = Storage()

COLOR_NAMES = {"white": chess.WHITE, "black": chess.BLACK, "w": chess.WHITE, "b": chess.BLACK}


def format_score(result) -> str:
    score = result.score.white()
    if score.is_mate():
        return f"Mate in {score.mate()}"
    cp = score.score()
    return f"{cp / 100:+.2f}"


async def send_board(update: Update, state: GameState, board: chess.Board, caption: str) -> None:
    png = render_board(board, orientation=state.player_color)
    await update.message.reply_photo(photo=BytesIO(png), caption=caption)


def append_move(move_history: str, move: chess.Move) -> str:
    uci = move.uci()
    return f"{move_history} {uci}".strip()


def board_san(board: chess.Board, move: chess.Move) -> str:
    b = board.copy()
    b.pop()
    return b.san(move)


async def send_hints(message, state: GameState, board: chess.Board) -> None:
    hints = await get_hints(board)
    if not hints:
        return
    arrows = []
    book_sans = []
    engine_sans = []
    for hint in hints:
        san = board.san(hint.move)
        color = ARROW_COLOR_OPENING if hint.source == Source.OPENING else ARROW_COLOR_ENGINE
        arrows.append(Arrow(hint.move.from_square, hint.move.to_square, color=color))
        if hint.source == Source.OPENING:
            book_sans.append(san)
        else:
            engine_sans.append(san)
    png = render_board(board, orientation=state.player_color, arrows=arrows)
    parts = []
    if book_sans:
        parts.append("Book: " + ", ".join(book_sans))
    if engine_sans:
        parts.append("Engine: " + ", ".join(engine_sans))
    caption = "\n".join(parts)
    buttons = [
        InlineKeyboardButton(
            text=board.san(hint.move),
            callback_data=f"hint:{hint.move.uci()}",
        )
        for hint in hints
    ]
    markup = InlineKeyboardMarkup([[b] for b in buttons])
    await message.reply_photo(photo=BytesIO(png), caption=caption, reply_markup=markup)


async def play_engine_move(update: Update, state: GameState, board: chess.Board) -> None:
    skill = elo_to_skill(state.elo)
    result = await get_best_move(board, skill=skill)
    board = apply_move(board, result.move.uci())

    state.fen = board.fen()
    state.move_history = append_move(state.move_history, board.peek())
    await storage.save(state)

    eval_str = format_score(result)
    caption = f"{board_san(board, board.peek())} ({eval_str}, {result.source.value})"

    if board.is_game_over():
        await storage.delete(state.chat_id)
        caption += f"\n{_game_over_text(board)}"

    await send_board(update, state, board, caption)


async def play_user_move(update: Update, state: GameState, move_str: str) -> None:
    board = state.board()

    try:
        board = apply_move(board, move_str)
    except IllegalMoveError as e:
        await update.message.reply_text(f"Illegal move: {e.move_str}")
        return

    state.fen = board.fen()
    state.move_history = append_move(state.move_history, board.peek())

    if board.is_game_over():
        await storage.delete(state.chat_id)
        await send_board(update, state, board, _game_over_text(board))
        return

    if state.study:
        await storage.save(state)
        await send_hints(update.message, state, board)
        return

    await play_engine_move(update, state, board)


async def chess_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    args = context.args or []

    state = await storage.get(chat_id)
    game_active = state is not None and not chess.Board(state.fen).is_game_over()

    if args and args[0].lower() == "help":
        if game_active:
            await update.message.reply_text(
                "/chess <move> — play a move (e.g. e4, Nf3, O-O)\n"
                "/chess takeback — undo your last move and the engine's response\n"
                "/chess replace <move> — replace the engine's last move\n"
                "/chess hint — show top move suggestions with arrows\n"
                "/chess study — enter study mode (pick moves for both sides)\n"
                "/chess continue — exit study mode, engine resumes\n"
                "/chess resign — resign the current game\n"
                "/chess help — show this help\n"
                "Alias: /c"
            )
        else:
            await update.message.reply_text(
                "/chess — start a new game (random color, default ELO 1000)\n"
                "/chess <elo> — start with a specific ELO (400-3200)\n"
                "/chess white|black — choose your color\n"
                "/chess <elo> white|black — set ELO and color\n"
                "/chess <move> — start as white and play a move\n"
                "/chess <elo> <move> — start at ELO and play a move\n"
                "/chess help — show this help\n"
                "Alias: /c"
            )
        return

    if not game_active:
        elo = DEFAULT_ELO
        if args and args[0].isdigit():
            elo = max(400, min(3200, int(args[0])))
            args = args[1:]

        player_color = None
        if args and args[0].lower() in COLOR_NAMES:
            player_color = COLOR_NAMES[args[0].lower()]
            args = args[1:]

        # If a move is given, infer color from which side it's legal for
        if args and player_color is None:
            board = chess.Board()
            try:
                board.parse_san(args[0])
                player_color = chess.WHITE
            except (chess.InvalidMoveError, chess.IllegalMoveError, chess.AmbiguousMoveError):
                try:
                    # Check if it's a UCI move for white
                    move = chess.Move.from_uci(args[0])
                    if move in board.legal_moves:
                        player_color = chess.WHITE
                except chess.InvalidMoveError:
                    pass

        if player_color is None:
            player_color = random.choice([chess.WHITE, chess.BLACK])

        board = chess.Board()
        state = GameState(
            chat_id=chat_id, fen=board.fen(), elo=elo,
            player_color=player_color, move_history="",
        )
        await storage.save(state)

        color_name = "White" if player_color == chess.WHITE else "Black"

        if not args:
            if player_color == chess.BLACK:
                await play_engine_move(update, state, board)
            else:
                await send_board(
                    update, state, board,
                    f"New game! ELO {elo}, you play {color_name}. Send /chess <move> to play.",
                )
            return

    board = state.board()

    if not args:
        await send_board(update, state, board, "Your move. Send /chess <move>")
        return

    move_str = args[0]

    if move_str.lower() == "takeback":
        moves = state.move_history.split()
        if len(moves) < 2:
            await update.message.reply_text("No moves to take back.")
            return
        board = chess.Board()
        for uci in moves[:-2]:
            board.push_uci(uci)
        state.fen = board.fen()
        state.move_history = " ".join(moves[:-2])
        await storage.save(state)
        await send_board(update, state, board, "Took back last move. Your turn.")
        return

    if move_str.lower() == "hint":
        if board.turn != state.player_color:
            await update.message.reply_text("It's not your turn.")
            return
        await send_hints(update.message, state, board)
        return

    if move_str.lower() == "study":
        state.study = True
        await storage.save(state)
        await update.message.reply_text("Study mode on. Both sides show suggestions.")
        if board.turn != state.player_color:
            await send_hints(update.message, state, board)
        return

    if move_str.lower() == "continue":
        if not state.study:
            await update.message.reply_text("Not in study mode.")
            return
        state.study = False
        await storage.save(state)
        if board.turn != state.player_color:
            await update.message.reply_text("Study mode off. Engine is thinking...")
            await play_engine_move(update, state, board)
        else:
            await update.message.reply_text("Study mode off. Your turn.")
        return

    if move_str.lower() == "replace":
        if len(args) < 2:
            await update.message.reply_text("Usage: /chess replace <move>")
            return
        moves = state.move_history.split()
        if not moves or board.turn == state.player_color:
            await update.message.reply_text("Nothing to replace — it's your turn.")
            return
        board = chess.Board()
        for uci in moves[:-1]:
            board.push_uci(uci)
        try:
            board = apply_move(board, args[1])
        except IllegalMoveError as e:
            await update.message.reply_text(f"Illegal move: {e.move_str}")
            return
        state.fen = board.fen()
        state.move_history = " ".join(moves[:-1] + [board.peek().uci()])
        await storage.save(state)
        san = board_san(board, board.peek())
        await send_board(update, state, board, f"Replaced engine move with {san}. Your turn.")
        return

    if move_str.lower() == "resign":
        await storage.delete(chat_id)
        await update.message.reply_text("You resigned. Send /chess to start a new game.")
        return

    await play_user_move(update, state, move_str)


def _game_over_text(board: chess.Board) -> str:
    if board.is_checkmate():
        winner = "White" if board.turn == chess.BLACK else "Black"
        return f"Checkmate! {winner} wins."
    if board.is_stalemate():
        return "Stalemate! Draw."
    if board.is_insufficient_material():
        return "Draw — insufficient material."
    if board.is_fifty_moves():
        return "Draw — fifty-move rule."
    if board.is_repetition():
        return "Draw — threefold repetition."
    return "Game over."


async def _apply_callback_move(update: Update, uci: str) -> None:
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id
    state = await storage.get(chat_id)
    if state is None:
        return
    board = state.board()

    try:
        board = apply_move(board, uci)
    except IllegalMoveError:
        return

    state.fen = board.fen()
    state.move_history = append_move(state.move_history, board.peek())

    if board.is_game_over():
        await storage.delete(chat_id)
        png = render_board(board, orientation=state.player_color)
        await query.message.reply_photo(
            photo=BytesIO(png), caption=_game_over_text(board),
        )
        return

    await storage.save(state)

    if state.study:
        await send_hints(query.message, state, board)
        return

    skill = elo_to_skill(state.elo)
    result = await get_best_move(board, skill=skill)
    board = apply_move(board, result.move.uci())

    state.fen = board.fen()
    state.move_history = append_move(state.move_history, board.peek())
    await storage.save(state)

    eval_str = format_score(result)
    caption = f"{board_san(board, board.peek())} ({eval_str}, {result.source.value})"

    if board.is_game_over():
        await storage.delete(state.chat_id)
        caption += f"\n{_game_over_text(board)}"

    png = render_board(board, orientation=state.player_color)
    await query.message.reply_photo(photo=BytesIO(png), caption=caption)


async def hint_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uci = update.callback_query.data.removeprefix("hint:")
    await _apply_callback_move(update, uci)




async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.message.text or "").strip()
    if not text or " " in text or len(text) > MAX_MOVE_LEN:
        return

    chat_id = update.effective_chat.id
    state = await storage.get(chat_id)
    if state is None or chess.Board(state.fen).is_game_over():
        return

    board = state.board()

    try:
        apply_move(board, text)
    except IllegalMoveError:
        return

    await play_user_move(update, state, text)


async def post_init(app: Application) -> None:
    await storage.open()


async def post_shutdown(app: Application) -> None:
    await storage.close()


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")

    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler(["chess", "c"], chess_command))
    app.add_handler(CallbackQueryHandler(hint_callback, pattern=r"^hint:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
    app.run_polling()


if __name__ == "__main__":
    main()

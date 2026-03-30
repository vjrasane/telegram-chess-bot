run:
    python -m chess_bot.bot

test-render:
    xdg-open $(python -m chess_bot.render)

test-engine:
    python -m chess_bot.engine

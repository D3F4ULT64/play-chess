# Play Chess

A desktop chess app where you choose Stockfish's playing strength (Elo) and search depth, then play a complete game against the engine.

## Features

- Click-to-move chessboard with legal-move highlighting.
- Choose Stockfish Elo (1320–3190, subject to the engine build's supported range).
- Choose search depth (1–40 plies).
- Play as White or Black.
- Stockfish runs in a background thread so the window stays responsive.
- Undo a turn, start a new game, and export games as PGN.
- Automatically searches common Stockfish locations, including the Raspberry Pi ARM64 path.

## Requirements

- Python 3.10+
- PySide6
- python-chess
- Stockfish (UCI-compatible build)

## Raspberry Pi OS installation

```bash
git clone https://github.com/D3F4ULT64/play-chess.git
cd play-chess
chmod +x install.sh
./install.sh
```

Then launch:

```bash
source .venv/bin/activate
python main.py
```

The installer creates a virtual environment, installs Python dependencies, and installs the system Stockfish package if it is not already present. You can also use your own Stockfish binary.

## Other Linux distributions

Install Stockfish using your package manager, then:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

If Stockfish is not on PATH, set its executable path:

```bash
STOCKFISH_PATH=/absolute/path/to/stockfish python main.py
```

## Elo and depth

The Elo setting uses Stockfish's `UCI_LimitStrength` and `UCI_Elo` options when the selected engine supports them. This is an approximate playing-strength limit, not a guaranteed human rating. Depth is measured in plies (half-moves); higher depths generally take longer.

## Notes

- Pawn promotion currently defaults to a queen.
- Stockfish is a separate program and is not bundled in this repository.
- Stockfish is distributed under the GNU GPL; see the [official Stockfish site](https://stockfishchess.org/).

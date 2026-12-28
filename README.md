# Play Chess

A PySide6 desktop chess app where you choose Stockfish's playing strength (Elo) and search depth, then play a complete game against the engine. It also includes Groq-powered move-by-move game reviews and a best-move practice mode.

## Features

- Click-to-move chessboard with legal-move highlighting.
- Choose Stockfish Elo (1320–3190, subject to the engine build's supported range).
- Choose search depth (1–40 plies).
- Play as White or Black.
- Stockfish runs in a background thread so the window stays responsive.
- Undo a turn, start a new game, and export games as PGN.
- Automatically searches common Stockfish locations, including Raspberry Pi ARM64 paths.
- **Game Review:** review each move on a separate chessboard window, with a Stockfish best move and a beginner-friendly Groq explanation.
- **Groq setup guide:** opens from the app, then takes you through creating and entering a Groq API key.
- **Best-move practice:** after a complete review, replay against Stockfish while trying to find one of the engine's top choices (moves within 0.35 pawns of the top line). Incorrect attempts are rejected with the top move shown.

## Requirements

- Python 3.10+
- PySide6
- python-chess
- Groq Python SDK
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

## Game Review and Groq API key

1. Play a game so there are moves to review.
2. Click **Game review**.
3. Follow the in-app guide to open the [Groq API Keys page](https://console.groq.com/keys).
4. Create an API key, copy it, and click **Done? Click Here**.
5. Paste the key into the next window and choose **Unlock Game Review**.

The app checks the key with Groq before unlocking reviews. The key is kept in memory for the current app session only; it is not written to a file or committed to GitHub. You will be asked for it again after restarting the app.

Game Review uses the Groq chat completion model `llama-3.3-70b-versatile` and Stockfish to analyse each move. Reviewing a game sends one Groq request per move, so long games can use more API quota. Groq may return a rate-limit error; the review window displays the reset wait reported by the API when available. See the [Groq rate-limit guide](https://console.groq.com/docs/rate-limits).

After every move has been reviewed, **Practice best moves** becomes available. It starts a new game and asks you to find Stockfish's strongest move on each of your turns, while Stockfish replies using the selected Elo and depth. The practice checker uses a full-strength Stockfish search at the selected depth; positions from the completed game review are reused when they match.

## Elo and depth

The Elo setting uses Stockfish's `UCI_LimitStrength` and `UCI_Elo` options when the selected engine supports them. This is an approximate playing-strength limit, not a guaranteed human rating. Depth is measured in plies (half-moves); higher depths generally take longer.

## Notes

- Pawn promotion currently defaults to a queen.
- Stockfish is a separate program and is not bundled in this repository.
- Groq API keys are never saved by this app.
- Stockfish is distributed under the GNU GPL; see the [official Stockfish site](https://stockfishchess.org/).

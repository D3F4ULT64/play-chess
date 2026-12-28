#!/usr/bin/env python3
"""Groq-powered game review and best-move practice windows for Play Chess."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import chess
import chess.engine
from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtGui import QFont, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QLineEdit, QTextBrowser,
)

GROQ_MODEL = "llama-3.3-70b-versatile"
LIGHT = "#F0D9B5"
DARK = "#B58863"
SELECTED = "#F6F669"
LAST_MOVE = "#CDD26A"
LEGAL = "#6D9E59"
PIECES = {
    chess.WHITE: {
        chess.KING: "♔", chess.QUEEN: "♕", chess.ROOK: "♖",
        chess.BISHOP: "♗", chess.KNIGHT: "♘", chess.PAWN: "♙",
    },
    chess.BLACK: {
        chess.KING: "♚", chess.QUEEN: "♛", chess.ROOK: "♜",
        chess.BISHOP: "♝", chess.KNIGHT: "♞", chess.PAWN: "♟",
    },
}


def _engine_config(engine, elo: int | None = None, limited: bool = False):
    options = engine.options
    config = {}
    if "Threads" in options:
        config["Threads"] = max(1, min(4, os.cpu_count() or 1))
    if "Hash" in options:
        config["Hash"] = 256
    if "UCI_LimitStrength" in options:
        config["UCI_LimitStrength"] = bool(limited)
    if elo is not None and "UCI_Elo" in options:
        option = options["UCI_Elo"]
        config["UCI_Elo"] = max(int(option.min), min(int(option.max), int(elo)))
    if config:
        engine.configure(config)


def _parse_duration(value: str) -> float | None:
    value = str(value).strip().lower()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*(ms|s|sec|m|min|h)", value)
    if not matches:
        return None
    total = 0.0
    for amount, unit in matches:
        number = float(amount)
        if unit == "ms":
            total += number / 1000
        elif unit in ("m", "min"):
            total += number * 60
        elif unit == "h":
            total += number * 3600
        else:
            total += number
    return total


def _format_wait(seconds: float | None) -> str:
    if seconds is None:
        return "the reset time shown in your Groq dashboard"
    seconds = max(1, int(seconds + 0.999))
    if seconds < 60:
        return f"{seconds} seconds"
    minutes, remainder = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} minute(s) and {remainder} second(s)"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} hour(s) and {minutes} minute(s)"


def groq_rate_limit_wait(error: Exception) -> str:
    """Read Groq's retry/reset headers and turn them into a friendly countdown."""
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", {}) or {}
    retry_after = headers.get("retry-after")
    if retry_after:
        wait = _parse_duration(retry_after)
        if wait is not None:
            return _format_wait(wait)

    # If no Retry-After is present, use the reset header for the exhausted quota.
    remaining_tokens = headers.get("x-ratelimit-remaining-tokens")
    remaining_requests = headers.get("x-ratelimit-remaining-requests")
    reset_values = []
    if remaining_tokens is not None and str(remaining_tokens).strip() == "0":
        reset_values.append(headers.get("x-ratelimit-reset-tokens"))
    if remaining_requests is not None and str(remaining_requests).strip() == "0":
        reset_values.append(headers.get("x-ratelimit-reset-requests"))
    for candidate in reset_values:
        if candidate:
            wait = _parse_duration(candidate)
            if wait is not None:
                return _format_wait(wait)

    # Some API responses include a suggested wait in their message body.
    message = str(error)
    match = re.search(r"(?:try again in|reset(?:s)? in)\s+([0-9a-zA-Z. ]+(?:ms|s|sec|m|min|h))", message, re.I)
    if match:
        wait = _parse_duration(match.group(1))
        if wait is not None:
            return _format_wait(wait)
    return _format_wait(None)


def _is_rate_limit(error: Exception) -> bool:
    return getattr(error, "status_code", None) == 429 or "ratelimit" in type(error).__name__.lower()


def _safe_engine_path(path: str | None) -> str | None:
    candidates = [
        path,
        os.environ.get("STOCKFISH_PATH"),
        shutil.which("stockfish"),
        "/usr/local/bin/stockfish",
        "/usr/bin/stockfish",
        str(Path.home() / "stockfish19/stockfish/stockfish-linux-arm64-universal"),
        "/opt/stockfish19/stockfish/stockfish-linux-arm64-universal",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _select_best_moves(infos, board: chess.Board, tolerance_cp: int = 35):
    """Return the top engine move plus near-equal alternatives within 0.35 pawns."""
    if isinstance(infos, dict):
        infos = [infos]
    scored = []
    for info in infos or []:
        pv = info.get("pv") or []
        if not pv:
            continue
        score_obj = info.get("score")
        score = None
        if score_obj is not None:
            try:
                score = score_obj.pov(board.turn).score(mate_score=100000)
            except Exception:
                score = None
        scored.append((pv[0], score))
    if not scored:
        raise RuntimeError("Stockfish did not return any candidate moves.")
    top_score = scored[0][1]
    selected = []
    for move, score in scored:
        if top_score is None or score is None or top_score - score <= tolerance_cp:
            selected.append(move)
    return selected or [scored[0][0]]


class BoardPanel(QWidget):
    square_clicked = Signal(int)

    def __init__(self, orientation=chess.WHITE, clickable=False, square_size=58, parent=None):
        super().__init__(parent)
        self.orientation = orientation
        self.clickable = clickable
        self.square_size = square_size
        self.buttons = {}
        self.square_at = {}
        grid = QGridLayout(self)
        grid.setSpacing(2)
        grid.setContentsMargins(0, 0, 0, 0)
        for row in range(8):
            for col in range(8):
                if orientation == chess.WHITE:
                    square = chess.square(col, 7 - row)
                else:
                    square = chess.square(7 - col, row)
                button = QPushButton()
                button.setFixedSize(square_size, square_size)
                button.setFont(QFont("DejaVu Sans", max(19, int(square_size * 0.49))))
                button.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
                button.setEnabled(clickable)
                button.clicked.connect(lambda checked=False, sq=square: self.square_clicked.emit(sq))
                self.buttons[square] = button
                self.square_at[(row, col)] = square
                grid.addWidget(button, row, col)

    def set_position(self, board: chess.Board, last_move=None, selected=None, legal_targets=None, enabled=True):
        legal_targets = set(legal_targets or [])
        for (row, col), square in self.square_at.items():
            button = self.buttons[square]
            piece = board.piece_at(square)
            base = LIGHT if (row + col) % 2 == 0 else DARK
            if square == selected:
                base = SELECTED
            elif square in legal_targets:
                base = LEGAL
            elif last_move and square in (last_move.from_square, last_move.to_square):
                base = LAST_MOVE
            button.setText(PIECES[piece.color][piece.piece_type] if piece else "")
            foreground = "#fff" if piece and piece.color == chess.WHITE else "#151515"
            button.setStyleSheet(
                f"QPushButton {{ background: {base}; color: {foreground}; border: 0; "
                "border-radius: 0; padding: 0; }"
                "QPushButton:hover { border: 2px solid #ffffff; }"
            )
            button.setEnabled(self.clickable and enabled)


class GroqGuideWindow(QMainWindow):
    done_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set up Groq Game Review")
        self.resize(540, 420)
        central = QWidget()
        layout = QVBoxLayout(central)
        title = QLabel("UNLOCK GAME REVIEW")
        title.setStyleSheet("font-size: 24px; font-weight: 800;")
        layout.addWidget(title)
        intro = QLabel(
            "Game Review uses Groq AI to explain every move in your game. "
            "First, create a free Groq account and an API key."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        steps = QLabel(
            "1. Open the Groq Console using the button below.\n"
            "2. Sign in or create your Groq account.\n"
            "3. Open API Keys in the console.\n"
            "4. Click Create API Key, give it a name, and create it.\n"
            "5. Copy the key somewhere safe. You will paste it in the next window."
        )
        steps.setWordWrap(True)
        steps.setStyleSheet("background: #273244; padding: 16px; border-radius: 8px; line-height: 1.5;")
        layout.addWidget(steps)

        link = QPushButton("Open Groq Console")
        link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://console.groq.com/keys")))
        layout.addWidget(link)

        warning = QLabel(
            "Your API key is kept in memory for this app session only. "
            "Play Chess does not save it in the repository or write it to a file. "
            "Move details and board positions are sent to Groq so it can explain the game."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #b8c4d8; font-size: 11px;")
        layout.addWidget(warning)

        done = QPushButton("Done? Click Here")
        done.setStyleSheet(
            "QPushButton { background: #1677e8; color: white; border: 0; "
            "border-radius: 8px; padding: 13px; font-weight: 800; font-size: 15px; }"
            "QPushButton:hover { background: #0d63c7; }"
        )
        done.clicked.connect(self._done)
        layout.addWidget(done)
        self.setCentralWidget(central)
        self.setStyleSheet("QMainWindow, QWidget { background: #17202e; color: #f3f4f6; } QPushButton { background: #34445c; border: 0; border-radius: 6px; padding: 9px; font-weight: 600; }")

    def _done(self):
        self.done_clicked.emit()
        self.close()


class GroqKeyWindow(QMainWindow):
    key_submitted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Enter Groq API Key")
        self.resize(480, 220)
        central = QWidget()
        layout = QVBoxLayout(central)
        title = QLabel("ENTER YOUR GROQ API KEY")
        title.setStyleSheet("font-size: 20px; font-weight: 800;")
        layout.addWidget(title)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.Password)
        self.key_input.setPlaceholderText("gsk_...")
        self.key_input.returnPressed.connect(self._submit)
        layout.addWidget(self.key_input)
        self.message = QLabel("The key is checked with Groq before Game Review unlocks.")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.submit_button = QPushButton("Unlock Game Review")
        self.submit_button.setStyleSheet("QPushButton { background: #1677e8; color: white; padding: 12px; font-weight: 800; }")
        self.submit_button.clicked.connect(self._submit)
        layout.addWidget(self.submit_button)
        self.setCentralWidget(central)
        self.setStyleSheet("QMainWindow, QWidget { background: #17202e; color: #f3f4f6; } QLineEdit { background: #273244; color: white; border: 1px solid #53627a; border-radius: 6px; padding: 10px; }")

    def _submit(self):
        key = self.key_input.text().strip()
        if not key:
            self.message.setText("Paste your Groq API key first.")
            return
        self.submit_button.setEnabled(False)
        self.key_input.setEnabled(False)
        self.message.setText("Checking your API key with Groq…")
        self.key_submitted.emit(key)

    def set_status(self, message: str, success: bool = False):
        self.message.setText(message)
        if not success:
            self.submit_button.setEnabled(True)
            self.key_input.setEnabled(True)
        else:
            self.submit_button.setText("Unlocked")


class GroqValidationWorker(QObject):
    finished = Signal(bool, str)

    def __init__(self, api_key: str):
        super().__init__()
        self.api_key = api_key

    def run(self):
        try:
            from groq import Groq
            client = Groq(api_key=self.api_key, max_retries=0, timeout=20.0)
            # Listing models validates the key without generating a completion.
            client.models.list()
            self.finished.emit(True, "API key verified.")
        except Exception as exc:
            if _is_rate_limit(exc):
                self.finished.emit(False, "LIMIT REACHED. COME BACK IN " + groq_rate_limit_wait(exc) + "\n\nThis is a Groq error")
            else:
                self.finished.emit(False, f"Could not verify the key: {exc}")


class ReviewWorker(QObject):
    completed = Signal(int, str, str, str, object)
    failed = Signal(int, str, bool, str)

    def __init__(self, index: int, fen: str, move_san: str, move_uci: str,
                 api_key: str, engine_path: str, depth: int):
        super().__init__()
        self.index = index
        self.fen = fen
        self.move_san = move_san
        self.move_uci = move_uci
        self.api_key = api_key
        self.engine_path = engine_path
        self.depth = depth

    def run(self):
        engine = None
        try:
            board = chess.Board(self.fen)
            engine = chess.engine.SimpleEngine.popen_uci(self.engine_path)
            _engine_config(engine, limited=False)
            infos = engine.analyse(board, chess.engine.Limit(depth=self.depth), multipv=3)
            best_moves = _select_best_moves(infos, board)
            best_move = best_moves[0]
            best_uci = best_move.uci()
            best_san = board.san(best_move)
            best_moves_san = [board.san(move) for move in best_moves]
            side = "White" if board.turn == chess.WHITE else "Black"
            played_is_best = self.move_uci in {move.uci() for move in best_moves}
            next_board = board.copy()
            played = chess.Move.from_uci(self.move_uci)
            if played not in next_board.legal_moves:
                raise RuntimeError("The saved game contains a move that is not legal in this position.")
            next_board.push(played)

            from groq import Groq
            client = Groq(api_key=self.api_key, max_retries=0, timeout=60.0)
            prompt = (
                f"Review this one chess move for a learner. Move number in the full game: {self.index + 1} ply. "
                f"Side to move: {side}. Played move in SAN: {self.move_san}. "
                f"Stockfish's top move at depth {self.depth}: {best_san}. "
                f"Near-equal best alternatives (within 0.35 pawns): {', '.join(best_moves_san)}. "
                f"Was the played move one of these best choices? {'Yes' if played_is_best else 'No'}. "
                f"Position before the move (FEN): {self.fen}. "
                f"Position after the move (FEN): {next_board.fen()}. "
                "Explain the move in 2 to 4 clear, beginner-friendly sentences. "
                "Say what the move does, whether it matches the engine's top choice, and the most important idea or drawback. "
                "Do not invent tactics or claim a forced win unless the supplied position proves it. "
                "Do not recommend a different move without naming the supplied Stockfish best move."
            )
            completion = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": "You are a patient chess coach. Be accurate, practical, and encouraging."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_completion_tokens=220,
            )
            explanation = (completion.choices[0].message.content or "").strip()
            if not explanation:
                explanation = f"Stockfish's top move was {best_san}. No explanation text was returned."
            self.completed.emit(self.index, explanation, best_uci, best_san, [move.uci() for move in best_moves])
        except Exception as exc:
            limited = _is_rate_limit(exc)
            wait = groq_rate_limit_wait(exc) if limited else ""
            self.failed.emit(self.index, str(exc), limited, wait)
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass


class GameReviewWindow(QMainWindow):
    review_ready = Signal(object)

    def __init__(self, source_board: chess.Board, api_key: str, engine_path: str,
                 depth: int, orientation=chess.WHITE, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Play Chess — Game Review")
        self.resize(930, 690)
        self.api_key = api_key
        self.engine_path = engine_path
        self.depth = max(1, min(40, int(depth)))
        self.orientation = orientation
        self.records = []
        self.worker_thread = None
        self.worker = None
        self.current_index = 0
        self._reported_ready = False
        cursor = source_board.root()
        for move in source_board.move_stack:
            before = cursor.copy()
            san = cursor.san(move)
            cursor.push(move)
            after = cursor.copy()
            self.records.append({
                "fen": before.fen(),
                "move_uci": move.uci(),
                "move_san": san,
                "after_board": after,
                "last_move": move,
                "best_move_uci": None,
                "best_move_san": None,
                "best_moves_uci": None,
                "explanation": None,
                "error": None,
                "error_wait": None,
                "rate_limited": False,
            })

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(18)
        self.board_panel = BoardPanel(orientation, clickable=False, square_size=65)
        outer.addWidget(self.board_panel, 0)

        side = QVBoxLayout()
        heading = QLabel("GAME REVIEW")
        heading.setStyleSheet("font-size: 24px; font-weight: 800; letter-spacing: 1px;")
        side.addWidget(heading)
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("color: #9aa4b2;")
        side.addWidget(self.progress_label)
        self.move_label = QLabel()
        self.move_label.setStyleSheet("font-size: 21px; font-weight: 800;")
        side.addWidget(self.move_label)
        self.best_label = QLabel("Stockfish best move: calculating…")
        self.best_label.setWordWrap(True)
        self.best_label.setStyleSheet("background: #273244; padding: 10px; border-radius: 7px;")
        side.addWidget(self.best_label)
        self.explanation = QTextBrowser()
        self.explanation.setOpenExternalLinks(False)
        self.explanation.setStyleSheet("background: #202c3d; border: 1px solid #39465a; border-radius: 8px; padding: 8px; font-size: 14px;")
        side.addWidget(self.explanation, 1)

        nav = QHBoxLayout()
        self.previous_button = QPushButton("← Previous")
        self.previous_button.clicked.connect(self._previous)
        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(self._retry_current)
        self.next_button = QPushButton("Next →")
        self.next_button.clicked.connect(self._next)
        nav.addWidget(self.previous_button)
        nav.addWidget(self.retry_button)
        nav.addWidget(self.next_button)
        side.addLayout(nav)
        foot = QLabel("Each move is analysed by Stockfish and explained by Groq.")
        foot.setStyleSheet("color: #9aa4b2; font-size: 11px;")
        side.addWidget(foot)
        outer.addLayout(side, 1)
        self.setCentralWidget(central)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #17202e; color: #f3f4f6; }
            QPushButton { background: #34445c; border: 0; border-radius: 6px; padding: 10px; font-weight: 700; }
            QPushButton:hover { background: #435976; }
            QPushButton:disabled { color: #778399; background: #253044; }
        """)
        self._load_current()

    def _load_current(self):
        if not self.records:
            return
        record = self.records[self.current_index]
        self.board_panel.set_position(record["after_board"], record["last_move"], enabled=False)
        self.progress_label.setText(f"Move {self.current_index + 1} of {len(self.records)}")
        side = "White" if record["after_board"].turn == chess.BLACK else "Black"
        self.move_label.setText(f"{side} played {record['move_san']}")
        self.previous_button.setEnabled(self.current_index > 0)
        self.next_button.setEnabled(self.current_index < len(self.records) - 1)
        self.retry_button.setEnabled(False)
        if record["explanation"]:
            self.best_label.setText(f"Stockfish best move: {record['best_move_san']}")
            self.explanation.setPlainText(record["explanation"])
            self._check_all_reviewed()
            return
        if record["error"]:
            if record.get("rate_limited"):
                wait_text = record.get("error_wait") or "the reset time shown in your Groq dashboard"
                self.explanation.setMarkdown(
                    "# LIMIT REACHED. COME BACK IN " + wait_text +
                    "\n\nThis is a Groq error"
                )
            else:
                self.explanation.setPlainText("Review failed:\n" + record["error"])
            self.retry_button.setEnabled(True)
            return
        self.best_label.setText("Stockfish best move: calculating…")
        self.explanation.setPlainText("Groq is reviewing this move…")
        self._start_worker(record)

    def _start_worker(self, record):
        self.retry_button.setEnabled(False)
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.worker_thread = QThread(self)
        self.worker = ReviewWorker(
            self.current_index, record["fen"], record["move_san"], record["move_uci"],
            self.api_key, self.engine_path, self.depth,
        )
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.completed.connect(self._review_completed)
        self.worker.failed.connect(self._review_failed)
        self.worker.completed.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def _review_completed(self, index, explanation, best_uci, best_san, best_moves_uci):
        record = self.records[index]
        record["explanation"] = explanation
        record["best_move_uci"] = best_uci
        record["best_move_san"] = best_san
        record["best_moves_uci"] = best_moves_uci
        record["error"] = None
        record["error_wait"] = None
        record["rate_limited"] = False
        if index == self.current_index:
            self.best_label.setText(f"Stockfish best move: {best_san}")
            self.explanation.setPlainText(explanation)
            self.previous_button.setEnabled(self.current_index > 0)
            self.next_button.setEnabled(self.current_index < len(self.records) - 1)
        self._check_all_reviewed()

    def _review_failed(self, index, error, rate_limited, wait):
        record = self.records[index]
        record["error"] = error
        record["error_wait"] = wait
        record["rate_limited"] = rate_limited
        if index != self.current_index:
            return
        if rate_limited:
            wait_text = wait or "the reset time shown in your Groq dashboard"
            self.explanation.setMarkdown(
                "# LIMIT REACHED. COME BACK IN " + wait_text +
                "\n\nThis is a Groq error"
            )
        else:
            self.explanation.setPlainText("Review failed:\n" + error)
        self.retry_button.setEnabled(True)
        self.previous_button.setEnabled(self.current_index > 0)
        self.next_button.setEnabled(self.current_index < len(self.records) - 1)

    def _check_all_reviewed(self):
        if self._reported_ready:
            return
        if self.records and all(item["explanation"] and item["best_move_uci"] for item in self.records):
            self._reported_ready = True
            data = [
                {
                    "fen": item["fen"],
                    "best_move_uci": item["best_move_uci"],
                    "best_move_san": item["best_move_san"],
                    "best_moves_uci": item.get("best_moves_uci") or [item["best_move_uci"]],
                    "move_san": item["move_san"],
                }
                for item in self.records
            ]
            self.review_ready.emit(data)

    def _retry_current(self):
        record = self.records[self.current_index]
        record["error"] = None
        record["error_wait"] = None
        record["rate_limited"] = False
        self._load_current()

    def _previous(self):
        if self.current_index > 0:
            self.current_index -= 1
            self._load_current()

    def _next(self):
        if self.current_index < len(self.records) - 1:
            self.current_index += 1
            self._load_current()


class BestMoveWorker(QObject):
    finished = Signal(str, str, object)
    failed = Signal(str)

    def __init__(self, fen: str, engine_path: str, depth: int):
        super().__init__()
        self.fen, self.engine_path, self.depth = fen, engine_path, depth

    def run(self):
        engine = None
        try:
            board = chess.Board(self.fen)
            engine = chess.engine.SimpleEngine.popen_uci(self.engine_path)
            _engine_config(engine, limited=False)
            infos = engine.analyse(board, chess.engine.Limit(depth=self.depth), multipv=3)
            best_moves = _select_best_moves(infos, board)
            best_move = best_moves[0]
            self.finished.emit(
                best_move.uci(), board.san(best_move), [move.uci() for move in best_moves]
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass


class PracticeEngineWorker(QObject):
    finished = Signal(str, str)
    failed = Signal(str)

    def __init__(self, fen: str, engine_path: str, elo: int, depth: int):
        super().__init__()
        self.fen, self.engine_path, self.elo, self.depth = fen, engine_path, elo, depth

    def run(self):
        engine = None
        try:
            board = chess.Board(self.fen)
            engine = chess.engine.SimpleEngine.popen_uci(self.engine_path)
            _engine_config(engine, elo=self.elo, limited=True)
            result = engine.play(board, chess.engine.Limit(depth=self.depth))
            if result.move is None:
                raise RuntimeError("Stockfish did not return a move.")
            self.finished.emit(result.move.uci(), f"Stockfish played at Elo {self.elo}, depth {self.depth}.")
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass


class BestMovePracticeWindow(QMainWindow):
    """Play Stockfish while requiring a move from the reviewed best-move set."""

    def __init__(self, engine_path: str, elo: int, depth: int, human_color=chess.WHITE,
                 review_data=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Play Chess — Best-Move Practice")
        self.resize(870, 690)
        self.engine_path = _safe_engine_path(engine_path)
        self.elo = int(elo)
        self.depth = int(depth)
        self.human_color = human_color
        self.review_best = {item["fen"]: item for item in (review_data or [])}
        self.board = chess.Board()
        self.selected = None
        self.legal_targets = []
        self.last_move = None
        self.expected_uci = None
        self.expected_san = None
        self.expected_moves_uci = set()
        self.busy = False
        self.worker_thread = None
        self.worker = None

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(18)
        self.board_panel = BoardPanel(human_color, clickable=True, square_size=65)
        self.board_panel.square_clicked.connect(self._square_clicked)
        outer.addWidget(self.board_panel)

        side = QVBoxLayout()
        title = QLabel("BEST-MOVE PRACTICE")
        title.setStyleSheet("font-size: 23px; font-weight: 800;")
        side.addWidget(title)
        intro = QLabel("Play against Stockfish. Your move must be one of Stockfish's best choices for the position.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #aebbd0;")
        side.addWidget(intro)
        self.status = QLabel("Preparing the best move…")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(72)
        self.status.setStyleSheet("font-size: 15px; font-weight: 700; padding: 12px; background: #273244; border-radius: 8px;")
        side.addWidget(self.status)
        self.best_label = QLabel("Best move: calculating…")
        self.best_label.setWordWrap(True)
        self.best_label.setStyleSheet("color: #aebbd0;")
        side.addWidget(self.best_label)
        self.new_game_button = QPushButton("Restart practice")
        self.new_game_button.clicked.connect(self._restart)
        side.addWidget(self.new_game_button)
        side.addStretch(1)
        outer.addLayout(side, 1)
        self.setCentralWidget(central)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #17202e; color: #f3f4f6; }
            QPushButton { background: #34445c; border: 0; border-radius: 6px; padding: 10px; font-weight: 700; }
            QPushButton:hover { background: #435976; }
        """)
        self._refresh()
        if self.human_color == chess.BLACK:
            self._engine_move()
        else:
            self._prepare_expected_move()

    def _restart(self):
        if self.busy:
            return
        self.board.reset()
        self.selected = None
        self.legal_targets = []
        self.last_move = None
        self.expected_uci = None
        self.expected_san = None
        self.expected_moves_uci = set()
        self._refresh()
        if self.human_color == chess.BLACK:
            self._engine_move()
        else:
            self._prepare_expected_move()

    def _refresh(self):
        self.board_panel.set_position(
            self.board, self.last_move, self.selected, self.legal_targets,
            enabled=not self.busy and not self.board.is_game_over() and self.board.turn == self.human_color,
        )

    def _prepare_expected_move(self):
        if self.board.is_game_over():
            self._finish_game()
            return
        cached = self.review_best.get(self.board.fen())
        if cached and cached.get("best_move_uci"):
            self.expected_uci = cached["best_move_uci"]
            self.expected_san = cached.get("best_move_san")
            self.expected_moves_uci = set(cached.get("best_moves_uci") or [self.expected_uci])
            try:
                self.expected_san = self.board.san(chess.Move.from_uci(self.expected_uci))
            except Exception:
                pass
            self.status.setText("Your turn. Find Stockfish's best move.")
            self.best_label.setText("Best move: hidden — choose a move.")
            self.busy = False
            self._refresh()
            return
        self.busy = True
        self.expected_uci = None
        self.expected_san = None
        self.expected_moves_uci = set()
        self.status.setText("Stockfish is calculating the best move for this position…")
        self.best_label.setText("Best move: calculating…")
        self._refresh()
        self.worker_thread = QThread(self)
        self.worker = BestMoveWorker(self.board.fen(), self.engine_path, self.depth)
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._best_move_ready)
        self.worker.failed.connect(self._worker_failed)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def _best_move_ready(self, uci, san, allowed_uci):
        self.busy = False
        self.expected_uci = uci
        self.expected_san = san
        self.expected_moves_uci = set(allowed_uci or [uci])
        self.status.setText("Your turn. Find Stockfish's best move.")
        self.best_label.setText("Best move: hidden — choose a move.")
        self._refresh()

    def _worker_failed(self, error):
        self.busy = False
        self.status.setText("Stockfish error: " + error)
        self._refresh()

    def _square_clicked(self, square):
        if self.busy or self.board.is_game_over() or self.board.turn != self.human_color:
            return
        piece = self.board.piece_at(square)
        if self.selected is None:
            if piece and piece.color == self.human_color:
                self.selected = square
                self.legal_targets = [move.to_square for move in self.board.legal_moves if move.from_square == square]
        else:
            candidate = chess.Move(self.selected, square)
            if self.board.piece_at(self.selected) and self.board.piece_at(self.selected).piece_type == chess.PAWN and chess.square_rank(square) in (0, 7):
                candidate.promotion = chess.QUEEN
            if candidate in self.board.legal_moves:
                self._check_player_move(candidate)
            elif piece and piece.color == self.human_color:
                self.selected = square
                self.legal_targets = [move.to_square for move in self.board.legal_moves if move.from_square == square]
            else:
                self.selected = None
                self.legal_targets = []
        self._refresh()

    def _check_player_move(self, move):
        if not self.expected_uci:
            self.status.setText("Wait for Stockfish to finish calculating.")
            return
        if move.uci() not in self.expected_moves_uci:
            best = self.expected_san or self.board.san(chess.Move.from_uci(self.expected_uci))
            self.status.setText(f"Try again! Best move from game review: {best}.")
            self.best_label.setText(f"Best move from game review: {best}")
            self.selected = None
            self.legal_targets = []
            return
        self.board.push(move)
        self.last_move = move
        self.selected = None
        self.legal_targets = []
        self.expected_uci = None
        self.expected_san = None
        self._refresh()
        if self.board.is_game_over():
            self._finish_game()
        else:
            self._engine_move()

    def _engine_move(self):
        if not self.engine_path:
            self._worker_failed("Stockfish executable not found.")
            return
        self.busy = True
        self.status.setText("Stockfish is thinking…")
        self._refresh()
        self.worker_thread = QThread(self)
        self.worker = PracticeEngineWorker(self.board.fen(), self.engine_path, self.elo, self.depth)
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._engine_finished)
        self.worker.failed.connect(self._worker_failed)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def _engine_finished(self, uci, message):
        self.busy = False
        move = chess.Move.from_uci(uci)
        if move in self.board.legal_moves:
            self.board.push(move)
            self.last_move = move
        self.selected = None
        self.legal_targets = []
        self.status.setText(message)
        self._refresh()
        if self.board.is_game_over():
            self._finish_game()
        elif self.board.turn == self.human_color:
            self._prepare_expected_move()

    def _finish_game(self):
        outcome = self.board.outcome()
        if outcome:
            self.busy = False
            self.status.setText("Practice finished — " + outcome.result() + " · " + outcome.termination.name.replace("_", " ").title())
            self._refresh()

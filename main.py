#!/usr/bin/env python3
"""Play Chess — a desktop chess GUI powered by Stockfish."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import chess
import chess.pgn
import chess.engine
from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
    QGroupBox, QFormLayout,
)

from game_review import (
    GroqGuideWindow, GroqKeyWindow, GroqValidationWorker,
    GameReviewWindow, BestMovePracticeWindow,
)

APP_NAME = "Play Chess"
PIECES = {
    chess.WHITE: {chess.KING:"♔", chess.QUEEN:"♕", chess.ROOK:"♖", chess.BISHOP:"♗", chess.KNIGHT:"♘", chess.PAWN:"♙"},
    chess.BLACK: {chess.KING:"♚", chess.QUEEN:"♛", chess.ROOK:"♜", chess.BISHOP:"♝", chess.KNIGHT:"♞", chess.PAWN:"♟"},
}
LIGHT = "#F0D9B5"
DARK = "#B58863"
SELECTED = "#F6F669"
LAST_MOVE = "#CDD26A"
LEGAL = "#6D9E59"
MIN_ELO, MAX_ELO = 1320, 3190


def find_stockfish() -> str | None:
    candidates = [
        os.environ.get("STOCKFISH_PATH"),
        shutil.which("stockfish"),
        "/usr/local/bin/stockfish",
        "/usr/bin/stockfish",
        str(Path.home() / "stockfish19/stockfish/stockfish-linux-arm64-universal"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


class EngineWorker(QObject):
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
            options = engine.options
            config = {}
            if "Threads" in options:
                config["Threads"] = max(1, min(4, os.cpu_count() or 1))
            if "Hash" in options:
                config["Hash"] = 256
            if "UCI_LimitStrength" in options:
                config["UCI_LimitStrength"] = True
            if "UCI_Elo" in options:
                elo_option = options["UCI_Elo"]
                self.elo = max(int(elo_option.min), min(int(elo_option.max), self.elo))
                config["UCI_Elo"] = self.elo
            engine.configure(config)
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


class ChessWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Play Chess — Stockfish")
        self.resize(820, 700)
        self.engine_path = find_stockfish()
        self.board = chess.Board()
        self.human_color = chess.WHITE
        self.selected = None
        self.legal_targets = []
        self.last_move = None
        self.history = []
        self.busy = False
        self.worker_thread = None
        self.worker = None
        self.squares = {}
        self.groq_api_key = None
        self._pending_groq_key = None
        self.validation_thread = None
        self.validation_worker = None
        self.review_data = None
        self.review_signature = None
        self._build_ui()
        self._refresh()

    def _build_ui(self):
        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(18)

        board_panel = QWidget()
        board_layout = QGridLayout(board_panel)
        board_layout.setSpacing(2)
        board_layout.setContentsMargins(0, 0, 0, 0)
        for row in range(8):
            for col in range(8):
                square = chess.square(col, 7-row)
                button = QPushButton()
                button.setFixedSize(66, 66)
                button.setFont(QFont("DejaVu Sans", 34))
                button.setCursor(Qt.PointingHandCursor)
                button.clicked.connect(lambda checked=False, sq=square: self._square_clicked(sq))
                self.squares[square] = button
                board_layout.addWidget(button, row, col)
        outer.addWidget(board_panel, 0)

        side = QVBoxLayout()
        title = QLabel("PLAY CHESS")
        title.setStyleSheet("font-size: 25px; font-weight: 800; letter-spacing: 2px;")
        side.addWidget(title)
        subtitle = QLabel("Your opponent is Stockfish.")
        subtitle.setStyleSheet("color: #9aa4b2;")
        side.addWidget(subtitle)

        settings = QGroupBox("GAME SETTINGS")
        form = QFormLayout(settings)
        self.elo = QSpinBox()
        self.elo.setRange(MIN_ELO, MAX_ELO)
        self.elo.setSingleStep(50)
        self.elo.setValue(1600)
        self.elo.setSuffix(" Elo")
        self.depth = QSpinBox()
        self.depth.setRange(1, 40)
        self.depth.setValue(15)
        self.depth.setSuffix(" plies")
        self.color = QComboBox()
        self.color.addItems(["White (you)", "Black (you)"])
        self.color.currentIndexChanged.connect(self._color_changed)
        form.addRow("Stockfish strength", self.elo)
        form.addRow("Search depth", self.depth)
        form.addRow("Play as", self.color)
        side.addWidget(settings)

        self.engine_label = QLabel()
        self.engine_label.setWordWrap(True)
        self.engine_label.setStyleSheet("color: #9aa4b2; font-size: 11px;")
        side.addWidget(self.engine_label)

        self.status = QLabel("Your move.")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(48)
        self.status.setStyleSheet("font-size: 15px; font-weight: 600; padding: 10px; background: #273244; border-radius: 8px;")
        side.addWidget(self.status)

        actions = QHBoxLayout()
        self.new_game = QPushButton("New game")
        self.new_game.clicked.connect(self._new_game)
        self.undo = QPushButton("Undo")
        self.undo.clicked.connect(self._undo)
        actions.addWidget(self.new_game)
        actions.addWidget(self.undo)
        side.addLayout(actions)

        self.save = QPushButton("Save game (PGN)")
        self.save.clicked.connect(self._save_pgn)
        side.addWidget(self.save)

        self.review_button = QPushButton("Game review")
        self.review_button.clicked.connect(self._open_game_review)
        side.addWidget(self.review_button)

        self.practice_button = QPushButton("Practice best moves")
        self.practice_button.clicked.connect(self._open_best_move_practice)
        self.practice_button.setEnabled(False)
        side.addWidget(self.practice_button)

        help_text = QLabel("Click a piece, then a highlighted square.\nChange Elo and depth before starting a new game.")
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color: #9aa4b2; font-size: 11px;")
        side.addWidget(help_text)
        side.addStretch(1)
        outer.addLayout(side, 1)
        self.setCentralWidget(root)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #17202e; color: #f3f4f6; }
            QGroupBox { border: 1px solid #39465a; border-radius: 8px; margin-top: 12px; padding: 12px 8px 8px; font-weight: 700; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #aebbd0; }
            QSpinBox, QComboBox { background: #273244; border: 1px solid #46556c; border-radius: 5px; padding: 6px; min-width: 110px; }
            QPushButton { background: #34445c; border: 0; border-radius: 6px; padding: 9px; font-weight: 600; }
            QPushButton:hover { background: #435976; }
            QPushButton:disabled { color: #778399; background: #253044; }
        """)
        if self.engine_path:
            self.engine_label.setText(f"Engine found: {self.engine_path}")
        else:
            self.engine_label.setText("Stockfish not found. Install it or set STOCKFISH_PATH.")

    def _color_changed(self, index):
        if not self.history:
            self.human_color = chess.WHITE if index == 0 else chess.BLACK

    def _new_game(self):
        if self.busy:
            return
        self._reset_review_data()
        self.board.reset()
        self.history.clear()
        self.selected = None
        self.last_move = None
        self.human_color = chess.WHITE if self.color.currentIndex() == 0 else chess.BLACK
        self._refresh()
        if self.board.turn != self.human_color:
            self._engine_move()

    def _square_clicked(self, square):
        if self.busy or self.board.is_game_over() or self.board.turn != self.human_color:
            return
        piece = self.board.piece_at(square)
        if self.selected is None:
            if piece and piece.color == self.human_color:
                self.selected = square
                self.legal_targets = [m.to_square for m in self.board.legal_moves if m.from_square == square]
        else:
            candidate = chess.Move(self.selected, square)
            if self.board.piece_at(self.selected).piece_type == chess.PAWN and chess.square_rank(square) in (0, 7):
                candidate.promotion = chess.QUEEN
            if candidate in self.board.legal_moves:
                self._play_human(candidate)
            elif piece and piece.color == self.human_color:
                self.selected = square
                self.legal_targets = [m.to_square for m in self.board.legal_moves if m.from_square == square]
            else:
                self.selected = None
                self.legal_targets = []
        self._refresh()

    def _play_human(self, move):
        self._reset_review_data()
        self.history.append(self.board.copy())
        self.last_move = move
        self.board.push(move)
        self.selected = None
        self.legal_targets = []
        self._refresh()
        if not self.board.is_game_over():
            self._engine_move()
        else:
            self._show_result()

    def _engine_move(self):
        if not self.engine_path:
            QMessageBox.critical(self, "Stockfish not found", "Install Stockfish and try again.\nOn Raspberry Pi OS: sudo apt install stockfish")
            return
        self.busy = True
        self.status.setText("Stockfish is thinking…")
        self._refresh()
        self.worker_thread = QThread()
        self.worker = EngineWorker(self.board.fen(), self.engine_path, self.elo.value(), self.depth.value())
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._engine_finished)
        self.worker.failed.connect(self._engine_failed)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def _engine_finished(self, uci, message):
        self.busy = False
        self._reset_review_data()
        move = chess.Move.from_uci(uci)
        if move in self.board.legal_moves:
            self.history.append(self.board.copy())
            self.last_move = move
            self.board.push(move)
        self.status.setText(message)
        self._refresh()
        if self.board.is_game_over():
            self._show_result()

    def _engine_failed(self, error):
        self.busy = False
        self.status.setText("Stockfish error.")
        QMessageBox.critical(self, "Engine error", error)
        self._refresh()

    def _undo(self):
        if self.busy or not self.history:
            return
        self._reset_review_data()
        # Undo a complete turn when possible.
        self.board = self.history.pop()
        if self.history and self.board.turn != self.human_color:
            self.board = self.history.pop()
        self.last_move = self.board.peek() if self.board.move_stack else None
        self.selected = None
        self._refresh()

    def _show_result(self):
        outcome = self.board.outcome()
        if outcome:
            self.status.setText("Game over — " + outcome.result() + " · " + outcome.termination.name.replace("_", " ").title())

    def _reset_review_data(self):
        self.review_data = None
        self.review_signature = None
        if hasattr(self, "practice_button"):
            self.practice_button.setEnabled(False)

    def _open_game_review(self):
        if self.busy:
            QMessageBox.information(self, "Game in progress", "Wait for Stockfish to finish its move before reviewing.")
            return
        if not self.board.move_stack:
            QMessageBox.information(self, "No moves yet", "Play at least one move before opening Game Review.")
            return
        if not self.engine_path:
            QMessageBox.critical(self, "Stockfish not found", "Game Review needs Stockfish. Install it or set STOCKFISH_PATH.")
            return
        if self.groq_api_key:
            self._launch_game_review()
            return
        self.guide_window = GroqGuideWindow(self)
        self.guide_window.done_clicked.connect(self._open_groq_key_window)
        self.guide_window.show()

    def _open_groq_key_window(self):
        self.key_window = GroqKeyWindow(self)
        self.key_window.key_submitted.connect(self._validate_groq_key)
        self.key_window.show()

    def _validate_groq_key(self, key):
        self._pending_groq_key = key
        self.validation_thread = QThread(self)
        self.validation_worker = GroqValidationWorker(key)
        self.validation_worker.moveToThread(self.validation_thread)
        self.validation_thread.started.connect(self.validation_worker.run)
        self.validation_worker.finished.connect(self._groq_key_validated)
        self.validation_worker.finished.connect(self.validation_thread.quit)
        self.validation_thread.finished.connect(self.validation_worker.deleteLater)
        self.validation_thread.finished.connect(self.validation_thread.deleteLater)
        self.validation_thread.start()

    def _groq_key_validated(self, valid, message):
        if not valid:
            self.key_window.set_status(message)
            return
        self.groq_api_key = self._pending_groq_key
        self._pending_groq_key = None
        self.key_window.set_status("API key verified. Game Review is unlocked!", success=True)
        self.key_window.close()
        self._launch_game_review()

    def _launch_game_review(self):
        self.review_signature = (
            self.board.fen(),
            tuple(move.uci() for move in self.board.move_stack),
        )
        self.review_window = GameReviewWindow(
            self.board.copy(stack=True), self.groq_api_key, self.engine_path,
            self.depth.value(), self.human_color, self,
        )
        self.review_window.review_ready.connect(self._on_review_ready)
        self.review_window.show()

    def _on_review_ready(self, review_data):
        current_signature = (
            self.board.fen(),
            tuple(move.uci() for move in self.board.move_stack),
        )
        if self.review_signature != current_signature:
            self._reset_review_data()
            QMessageBox.information(
                self, "Game changed",
                "The main game changed while the review was open. Review the current game again before starting best-move practice.",
            )
            return
        self.review_data = review_data
        self.practice_button.setEnabled(True)
        self.status.setText("Game review complete. Best-move practice is unlocked!")

    def _open_best_move_practice(self):
        if not self.review_data:
            QMessageBox.information(
                self, "Review your game first",
                "Complete a Game Review first. The practice mode uses its Stockfish best moves.",
            )
            return
        self.practice_window = BestMovePracticeWindow(
            self.engine_path, self.elo.value(), self.depth.value(),
            self.human_color, self.review_data, self,
        )
        self.practice_window.show()

    def _save_pgn(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save game", "game.pgn", "PGN files (*.pgn)")
        if not path:
            return
        game = chess.pgn.Game.from_board(self.board)
        game.headers["Event"] = "Play Chess vs Stockfish"
        game.headers["White"] = "You" if self.human_color else "Stockfish"
        game.headers["Black"] = "Stockfish" if self.human_color else "You"
        game.headers["Result"] = self.board.result(claim_draw=True)
        with open(path, "w", encoding="utf-8") as handle:
            print(game, file=handle, end="\n\n")
        self.status.setText(f"Saved PGN: {path}")

    def _refresh(self):
        legal = set(self.legal_targets) if self.selected is not None else set()
        for square, button in self.squares.items():
            piece = self.board.piece_at(square)
            row, col = 7 - chess.square_rank(square), chess.square_file(square)
            base = LIGHT if (row + col) % 2 == 0 else DARK
            if square == self.selected:
                base = SELECTED
            elif square in legal:
                base = LEGAL
            elif self.last_move and square in (self.last_move.from_square, self.last_move.to_square):
                base = LAST_MOVE
            button.setText(PIECES[piece.color][piece.piece_type] if piece else "")
            fg = "#fff" if piece and piece.color == chess.WHITE else "#151515"
            button.setStyleSheet(f"QPushButton {{ background: {base}; color: {fg}; border: 0; border-radius: 0; padding: 0; }} QPushButton:hover {{ border: 2px solid #ffffff; }}")
            button.setEnabled(not self.busy and not self.board.is_game_over() and self.board.turn == self.human_color)
        if self.board.is_check():
            self.status.setText(("White" if self.board.turn else "Black") + " is in check.")
        elif self.board.is_game_over():
            self._show_result()
        elif not self.busy:
            self.status.setText("Your move." if self.board.turn == self.human_color else "Stockfish to move.")
        self.undo.setEnabled(bool(self.history) and not self.busy)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = ChessWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

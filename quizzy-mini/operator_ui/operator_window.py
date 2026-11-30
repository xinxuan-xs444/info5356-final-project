"""Tk window for running Quizzy Mini without typing into the log terminal."""

import math
import tkinter as tk
from queue import Queue
from tkinter import ttk

from game.game_controller import Attempt, GameState

COMMANDS = (
    "Setup: mode name | mode team | intro [TEAM ...] | player SEAT TEAM NAME | start\n"
    "Play: buzz SEAT | answer NUMBER | correct | incorrect | skip\n"
    "Session: status | pause | resume | reset | quit"
)


def game_display(game) -> tuple[str, str, str]:
    """Return the stage, timing details, and the current question for the operator."""
    stage = game.state.name.replace("_", " ").title()
    if game.sudden_death and game.state is not GameState.END:
        stage = f"Sudden death · {stage}"
    now = game.clock() if game.paused_at is None else game.paused_at
    details = []
    if game.paused_at is not None:
        details.append("Paused")
    if game.game_deadline is not None:
        minutes, seconds = divmod(math.ceil(game.remaining_game_time()), 60)
        details.append(f"Game: {minutes}:{seconds:02d}")
    if game.phase_deadline is not None:
        details.append(f"Stage: {max(0, math.ceil(game.phase_deadline - now))} s")
    elif game.state in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH, GameState.JUDGE):
        details.append("Waiting for the spoken prompt to finish")
    seats = game.eligible_seats()
    if seats:
        details.append("Eligible seats: " + ", ".join(map(str, seats)))
    if game.state is GameState.JUDGE and game.round.player is not None:
        player = game.round.player
        details.append(f"Answering: {player.name} (seat {player.seat_id})")
    if game.state is GameState.END:
        details.append(f"{game.winner.title()} team wins!" if game.winner else "Game over")

    question = ""
    if game.round is not None:
        show_follow_up = game.round.attempt is Attempt.MINI and game.state is not GameState.SOLUTION
        question = game.round.question["mini_question" if show_follow_up else "question"]
    return stage, "  ·  ".join(details), question


class OperatorWindow:
    def __init__(self) -> None:
        self.commands = Queue()
        self.root = tk.Tk()
        try:
            self.root.title("Quizzy Mini — Operator Console")
            self.root.geometry("680x430")
            self.root.minsize(510, 370)
            self.root.protocol("WM_DELETE_WINDOW", self._request_quit)
            self._build()
        except Exception:
            self.close()
            raise

    def _build(self) -> None:
        self._stage = tk.StringVar(master=self.root)
        self._details = tk.StringVar(master=self.root)
        self._question = tk.StringVar(master=self.root)
        self._message = tk.StringVar(master=self.root)
        self._command = tk.StringVar(master=self.root)

        body = ttk.Frame(self.root, padding=18)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)

        ttk.Label(body, textvariable=self._stage, font=("Segoe UI", 21, "bold")).grid(row=0, sticky="w")
        details = ttk.Label(body, textvariable=self._details)
        details.grid(row=1, sticky="ew", pady=(2, 14))
        ttk.Separator(body).grid(row=2, sticky="ew", pady=(0, 12))
        ttk.Label(body, text="Current question", font=("Segoe UI", 10, "bold")).grid(row=3, sticky="w")
        question = ttk.Label(body, textvariable=self._question, font=("Segoe UI", 16), justify="left")
        question.grid(row=4, sticky="new", pady=(4, 10))
        commands = ttk.Label(body, text=COMMANDS, justify="left")
        commands.grid(row=5, sticky="ew", pady=(0, 14))

        entry_row = ttk.Frame(body)
        entry_row.grid(row=6, sticky="ew")
        entry_row.columnconfigure(0, weight=1)
        self._entry = ttk.Entry(entry_row, textvariable=self._command)
        self._entry.grid(row=0, column=0, sticky="ew")
        self._entry.bind("<Return>", self._submit)
        ttk.Button(entry_row, text="Send", command=self._submit).grid(row=0, column=1, padx=(8, 0))
        feedback = ttk.Label(body, textvariable=self._message, justify="left")
        feedback.grid(row=7, sticky="ew", pady=(8, 0))

        def resize(event):
            for label in (details, question, commands, feedback):
                label.configure(wraplength=max(1, event.width - 36))

        body.bind("<Configure>", resize)
        self._entry.focus_set()

    def _submit(self, event=None) -> None:
        command = self._command.get().strip()
        if command:
            self.commands.put(command)
            self._command.set("")
            self.show_message(f"> {command}")
        self._entry.focus_set()

    def _request_quit(self) -> None:
        self.commands.put("quit")

    def show_message(self, message: str) -> None:
        self._message.set(message)

    def pump(self, game) -> None:
        for variable, text in zip((self._stage, self._details, self._question), game_display(game)):
            if variable.get() != text:
                variable.set(text)
        self.root.update()

    def close(self) -> None:
        self.root.destroy()

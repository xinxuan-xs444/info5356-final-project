"""Tk window for running Quizzy Mini without typing into the log terminal."""

import math
import tkinter as tk
from queue import Queue
from tkinter import messagebox, ttk

from game.game_controller import Attempt, GameState

COMMANDS = (
    "Setup: mode name | mode team | intro [TEAM ...] | player SEAT TEAM NAME | start\n"
    "Play: buzz SEAT | answer NUMBER | correct | incorrect | skip\n"
    "Session: status | pause | resume | reset | quit"
)


def game_display(game) -> tuple[str, str, str]:
    """Return the stage, timing details, and the current question for the operator."""
    stage = game.state.name.replace("_", " ").title()
    if getattr(game, "sudden_death", False) and game.state is not GameState.END:
        stage = f"Sudden death · {stage}"
    now = game.timer_now() if hasattr(game, "timer_now") else (
        game.clock() if game.paused_at is None else game.paused_at
    )
    details = []
    if game.state is GameState.INTRODUCE and hasattr(game, "player_count"):
        details.append(f"{game.player_count} players")
    if game.paused_at is not None:
        details.append("Paused")
    if game.game_deadline is not None:
        minutes, seconds = divmod(math.ceil(game.remaining_game_time()), 60)
        details.append(f"Game: {minutes}:{seconds:02d}")
    if game.phase_deadline is not None:
        details.append(f"Stage: {max(0, math.ceil(game.phase_deadline - now))} s")
    elif game.state in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH, GameState.JUDGE):
        details.append("Waiting for the spoken prompt to finish")
    if game.state is GameState.REVIEW:
        details.append("Awaiting operator confirmation")
    elif game.state is GameState.SOLUTION and getattr(game, "explaining_solution", False):
        details.append("Timers held during the explanation")
    seats = game.eligible_seats()
    if seats:
        details.append("Eligible seats: " + ", ".join(map(str, seats)))
    if game.state is GameState.JUDGE and game.round.player is not None:
        player = game.round.player
        details.append(f"Answering: {player.name} (seat {player.seat_id})")
    if game.state is GameState.END:
        result = getattr(game, "result", None)
        winner = getattr(game, "winner", None)
        if result is not None:
            details.append("Summit reached" if result.completed else "Time expired")
        else:
            details.append(f"{winner.title()} team wins!" if winner else "Game over")

    question = ""
    if game.round is not None:
        show_follow_up = game.round.attempt is Attempt.MINI and game.state is not GameState.SOLUTION
        question = game.round.question["mini_question" if show_follow_up else "question"]
    return stage, "  ·  ".join(details), question


class OperatorWindow:
    def __init__(self, commands=None, *, help_text=COMMANDS, review_inputs=False) -> None:
        self.commands = Queue() if commands is None else commands
        self.help_text = help_text
        self.review_inputs = review_inputs
        self.root = tk.Tk()
        try:
            self.root.title("Quizzy Mini — Operator Console")
            self.root.geometry("720x570" if self.review_inputs else "680x430")
            self.root.minsize(510, 490 if self.review_inputs else 370)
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
        commands = ttk.Label(body, text=self.help_text, justify="left")
        commands.grid(row=6, sticky="ew", pady=(0, 14))

        entry_row = ttk.Frame(body)
        entry_row.grid(row=7, sticky="ew")
        entry_row.columnconfigure(0, weight=1)
        self._entry = ttk.Entry(entry_row, textvariable=self._command)
        self._entry.grid(row=0, column=0, sticky="ew")
        self._entry.bind("<Return>", self._submit)
        ttk.Button(entry_row, text="Send", command=self._submit).grid(row=0, column=1, padx=(8, 0))
        feedback = ttk.Label(body, textvariable=self._message, justify="left")
        feedback.grid(row=8, sticky="ew", pady=(8, 0))

        wrapped = [details, question, commands, feedback]
        if self.review_inputs:
            review = ttk.Frame(body, padding=(0, 2, 0, 10))
            review.grid(row=5, sticky="ew")
            self._review_text = tk.StringVar(master=self.root)
            heard = ttk.Label(review, textvariable=self._review_text, justify="left")
            heard.pack(anchor="w", pady=(0, 6))
            wrapped.append(heard)
            actions = ttk.Frame(review)
            actions.pack(fill="x")
            self._confirm = self._button(actions, "Confirm", "confirm")
            self._reject = self._button(actions, "Reject", "reject")
            self._start = self._button(actions, "Start climb", "start")
            self._reset_rankings = ttk.Button(actions, text="Reset rankings", command=self._request_rankings_reset)
            self._reset_rankings.pack(side="right")

        def resize(event):
            for label in wrapped:
                label.configure(wraplength=max(1, event.width - 36))

        body.bind("<Configure>", resize)
        self._entry.focus_set()

    def _button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=lambda: self.commands.put(command))
        button.pack(side="left", padx=(0, 6))
        return button

    def _show_review(self, game):
        review = game.answer_review
        name = game.heard_team_name
        setup = game.state is GameState.INTRODUCE
        if review is not None:
            if review.value is not None:
                parsed = f"Number: {review.value:g}"
            elif review.interpretation == "dont_know":
                parsed = "No answer"
            else:
                parsed = "No number recognized. Enter answer NUMBER or reject."
            message = f'Heard: “{review.transcript}”\n{parsed}'
        elif name:
            message = f'Heard team name: “{name}”'
        elif setup and game.team_name:
            message = f"Confirmed team name: {game.team_name}"
        else:
            message = "Waiting for the team name." if setup else "No spoken answer awaiting review."
        if message != self._review_text.get():
            self._review_text.set(message)
        can_review = game.paused_at is None and (name is not None or review is not None)
        can_confirm = can_review and (review is None or review.interpretation != "unparsed")
        self._confirm.configure(state="normal" if can_confirm else "disabled")
        self._reject.configure(state="normal" if can_review else "disabled")
        self._start.configure(state="normal" if setup and game.team_name and not name else "disabled")

    def _submit(self, event=None) -> None:
        command = self._command.get().strip()
        if command:
            self.commands.put(command)
            self._command.set("")
            self.show_message(f"> {command}")
        self._entry.focus_set()

    def _request_rankings_reset(self):
        if messagebox.askyesno("Reset rankings", "Delete all saved climb results?", parent=self.root):
            self.commands.put("clear rankings")

    def _request_quit(self) -> None:
        self.commands.put("quit")

    def show_message(self, message: str) -> None:
        self._message.set(message)

    def pump(self, game) -> None:
        for variable, text in zip((self._stage, self._details, self._question), game_display(game)):
            if variable.get() != text:
                variable.set(text)
        if self.review_inputs:
            self._show_review(game)
        self.root.update()

    def close(self) -> None:
        self.root.destroy()

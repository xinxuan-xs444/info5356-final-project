"""Keyboard input and operator overrides for the active quiz."""

import logging
import math
from queue import Empty, Queue
from threading import Event, Thread

import config
from game.game_controller import GameController, GameState

logger = logging.getLogger(__name__)
HELP = (
    "mode name|team | intro [TEAM TEAM TEAM TEAM [TEAM]] | player SEAT red|blue NAME | start | buzz SEAT | "
    "answer NUMBER | correct | incorrect | skip | status | pause | resume | reset | quit"
)


class OperatorConsole:
    help_text = HELP
    title = "Quizzy Mini's Math Showdown"

    def __init__(self, game: GameController, *, on_tick=None, ask_name=None, is_speaking=None) -> None:
        self.game = game
        self.on_tick = on_tick
        self.ask_name = ask_name
        self.is_speaking = is_speaking or (lambda: False)
        self._intro_waiting = False
        self._intro_seats = []
        self._intro_welcomed = False
        self._intro_request = None
        self._intro_results = Queue()
        self.window = None

    def notify(self, message: str) -> None:
        print(message, flush=True)
        if self.window is not None:
            self.window.show_message(message)

    def run(self, window=None, *, commands=None) -> None:
        self.window = window
        if commands is None:
            commands = Queue() if window is None else window.commands

        def read_commands() -> None:
            try:
                while True:
                    command = input()
                    commands.put(command)
                    if command.strip().lower() == "quit":
                        return
            except EOFError:
                commands.put("quit")

        print(self.title)
        print(self.help_text)
        if window is None:
            Thread(target=read_commands, daemon=True).start()
        try:
            while True:
                if window is not None:
                    window.pump(self.game)
                try:
                    command = commands.get(timeout=0.05)
                except Empty:
                    pass
                else:
                    if not self.execute(command):
                        return
                self.game.update()
                self.poll_introductions()
                if self.on_tick is not None:
                    self.on_tick()
        finally:
            self.cancel_introductions()
            self.window = None

    def introduce_players(self, argument: str) -> None:
        game = self.game
        if game.state is not GameState.INTRODUCE:
            raise ValueError("Introduce players before starting the game.")
        if self.ask_name is None:
            raise ValueError("Voice introductions need a microphone. Use player SEAT red|blue NAME.")
        if self._intro_waiting and not argument:
            self._intro_waiting = False
            self.poll_introductions()
            return
        teams = argument.lower().split() if argument else ["red", "red", "blue", "blue"]
        if (not config.MIN_PLAYERS <= len(teams) <= config.MAX_PLAYERS
                or any(team not in game.teams for team in teams)
                or any(teams.count(team) < 2 for team in game.teams)):
            raise ValueError("Use intro followed by four or five teams in seat order, with at least two per team.")
        if any(seat > len(teams) or teams[seat - 1] != player.team for seat, player in game.players.items()):
            raise ValueError("The team order must match the seats already registered.")
        if self._intro_request is not None or (self._intro_seats and not self._intro_waiting):
            raise ValueError("Introductions are already in progress.")
        self._intro_waiting = False
        self._intro_seats = [
            (seat, team) for seat, team in enumerate(teams, start=1) if seat not in game.players
        ]
        if self._intro_seats and not self._intro_welcomed:
            self._intro_welcomed = True
            game.say(
                "Hello, students! I'm Quizzy Mini, your math teacher. "
                "We're going to play a team math quiz called Quizzy Mini's Math Showdown. "
                "When I say buzz open, raise your hand to answer. The first team to five points wins. "
                "Before we start, let's introduce ourselves."
            )
        self.poll_introductions()

    def cancel_introductions(self) -> None:
        self._intro_waiting = False
        self._intro_seats.clear()
        if self._intro_request is not None:
            self._intro_request[2].set()

    def poll_introductions(self) -> None:
        if self._intro_request is not None:
            try:
                name = self._intro_results.get_nowait()
            except Empty:
                return
            seat, team, canceled = self._intro_request
            self._intro_request = None
            if not canceled.is_set() and seat not in self.game.players:
                if name:
                    self.register_player(seat, team, name)
                else:
                    self._intro_seats.insert(0, (seat, team))
                    self._intro_waiting = True
                    self.notify(f"Name not captured. Type player {seat} {team} NAME, or type intro to retry this seat.")

        if self._intro_waiting or self.is_speaking():
            return
        while self._intro_seats:
            seat, team = self._intro_seats.pop(0)
            if seat in self.game.players:
                continue
            canceled = Event()
            self._intro_request = (seat, team, canceled)
            self.game.emit("look_at_seat", seat=seat)
            self.notify(f"Asking player {seat} ({team}). To type the name, use player {seat} {team} NAME.")
            Thread(target=self._capture_name, args=(seat, canceled), daemon=True).start()
            return

    def _capture_name(self, seat: int, canceled: Event) -> None:
        name = None
        try:
            name = self.ask_name(seat, canceled)
        except Exception:
            logger.exception("Could not hear player %s", seat)
        finally:
            self._intro_results.put(name)

    def register_player(self, seat: int, team: str, name: str) -> None:
        game = self.game
        if game.state is not GameState.INTRODUCE:
            raise ValueError("Register players before starting")
        if self._intro_request is not None and seat == self._intro_request[0]:
            if team != self._intro_request[1]:
                raise ValueError(f"Player {seat} is assigned to {self._intro_request[1]}.")
        planned_team = next((color for number, color in self._intro_seats if number == seat), team)
        if team != planned_team:
            raise ValueError(f"Player {seat} is assigned to {planned_team}.")
        player = game.players.get(seat)
        if player is None:
            game.add_player(name, seat, team)
            confirmation = f"Player {seat} ({team}): {name}"
        else:
            if player.team != team or not name.strip():
                raise ValueError("Enter a name and keep the player's registered team.")
            player.name = name.strip()
            confirmation = f"Player {seat} ({team}) updated: {player.name}"
        if self._intro_request is not None and seat == self._intro_request[0]:
            self._intro_request[2].set()
        if self._intro_waiting and seat == self._intro_seats[0][0]:
            self._intro_waiting = False
        self.notify(confirmation)
        game.say(f"Nice to meet you, {name.split()[0]}!")

    def execute(self, command: str) -> bool:
        action, _, argument = command.strip().partition(" ")
        action = action.lower()
        argument = argument.strip()
        game = self.game
        accepted = True
        try:
            if action == "quit":
                return False
            if action == "mode":
                if game.state is not GameState.INTRODUCE or argument not in (
                    config.ADDRESSING_NAME, config.ADDRESSING_TEAM
                ):
                    raise ValueError("Choose mode name or mode team before start")
                game.addressing_mode = argument
            elif action == "intro":
                self.introduce_players(argument)
            elif action == "player":
                seat, team, name = argument.split(maxsplit=2)
                self.register_player(int(seat), team.lower(), name)
            elif action == "start":
                if self._intro_seats or (self._intro_request is not None and not self._intro_request[2].is_set()):
                    raise ValueError("Wait for introductions to finish, or type the remaining names.")
                game.start()
            elif action == "buzz":
                if not argument:
                    raise ValueError("Enter the seat number, for example: buzz 2")
                seat = int(argument)
                if game.request_manual_buzz(seat):
                    self.notify(f"Manual buzz accepted for seat {seat}.")
                else:
                    self.notify(f"Manual buzz for seat {seat} queued until this window opens.")
            elif action == "answer":
                answer = float(argument)
                if not math.isfinite(answer):
                    raise ValueError("Enter a finite number")
                accepted = game.answer(answer)
            elif action in ("correct", "incorrect"):
                accepted = game.answer(judgment=action == "correct")
            elif action in ("skip", "pause", "resume", "reset"):
                if action == "reset":
                    self.cancel_introductions()
                    self._intro_welcomed = False
                accepted = getattr(game, action)() is not False
            elif action == "status":
                now = game.clock() if game.paused_at is None else game.paused_at
                lines = [f"State: {game.state.name}{' (paused)' if game.paused_at is not None else ''}"]
                for label, deadline in (("Game", game.game_deadline), ("Phase", game.phase_deadline)):
                    if deadline is not None:
                        lines.append(f"{label}: {max(0, deadline - now):.1f}s remaining")
                seats = game.eligible_seats()
                if seats:
                    lines.append(f"Eligible seats: {', '.join(map(str, seats))}")
                lines.append(f"RED: {game.teams['red'].score} | BLUE: {game.teams['blue'].score}")
                self.notify("\n".join(lines))
            elif action:
                self.notify(self.help_text)
        except ValueError as error:
            self.notify(str(error))
            return True

        if not accepted:
            self.notify("That command is unavailable in the current state.")
        elif action in ("buzz", "answer", "correct", "incorrect", "skip", "pause", "resume", "reset"):
            logger.info("Manual command: %s %s", action, argument)
        return True

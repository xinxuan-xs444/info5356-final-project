"""Keyboard input and operator overrides for the active quiz."""

import logging
import math
import sys
from queue import Empty, Queue
from threading import Thread

import config
from game.game_controller import GameController, GameState

logger = logging.getLogger(__name__)
HELP = (
    "mode name|team | teams SEAT red|blue [SEAT red|blue ...] | introduce | "
    "player SEAT red|blue NAME | intro SEAT red|blue | start | buzz SEAT | "
    "answer NUMBER | correct | incorrect | skip | status | pause | resume | reset | quit"
)


class OperatorConsole:
    def __init__(self, game: GameController, *, on_tick=None, speech=None) -> None:
        self.game = game
        self.on_tick = on_tick
        self.speech = speech  # optional: lets "intro"/"introduce" ask for a name out loud
        self._seat_teams: dict[int, str] = {}  # seat -> color, set by "teams", used by "introduce"

    def run(self) -> None:
        commands = Queue()

        def read_commands() -> None:
            # Plain stdin reads, not the input() builtin: once any Tkinter window exists in
            # this process (the scoreboard), input() tries to pump Tcl's event loop while it
            # waits for a keystroke so GUI windows stay responsive -- safe on the main thread,
            # but this runs on a background thread, and that combination hard-crashes the
            # process (Tcl_Panic: "Notifier not initialized"). sys.stdin.readline() never
            # touches Tcl, so it's safe here regardless of whether a Tk window is open.
            while True:
                line = sys.stdin.readline()
                if line == "":  # EOF (stdin closed), not just a blank line
                    commands.put("quit")
                    return
                command = line.rstrip("\n")
                commands.put(command)
                if command.strip().lower() == "quit":
                    return

        print("Quizzy Mini's Math Showdown")
        print(HELP)
        Thread(target=read_commands, daemon=True).start()
        while True:
            self.game.update()
            if self.on_tick is not None:
                self.on_tick()
            try:
                command = commands.get(timeout=0.05)
            except Empty:
                continue
            if not self.execute(command):
                return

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
            elif action == "player":
                seat, team, name = argument.split(maxsplit=2)
                game.add_player(name, int(seat), team)
                if self.speech is not None:
                    # Always greet from the name actually registered, so a voice-assisted
                    # "intro" that got corrected by hand still gets the right name spoken.
                    self.speech.say(f"Nice to meet you, {name.strip().split()[0]}!")
            elif action == "intro":
                seat_text, team = argument.split(maxsplit=1)
                seat = int(seat_text)
                if game.state is not GameState.INTRODUCE:
                    raise ValueError("Register players before starting")
                if seat in game.players:
                    raise ValueError(f"Seat {seat} is already registered")
                if team.lower() not in game.teams:
                    raise ValueError("Provide a team color (red or blue)")
                if self.speech is None:
                    raise ValueError("No speech service available; use: player SEAT COLOR NAME")
                # announce=False: don't let Quizzy greet a name that might be mis-heard --
                # the operator reviews it below and only "player ..." (typed or copied as-is)
                # actually registers it and triggers the real greeting.
                heard = self.speech.ask_name(seat, announce=False)
                if heard:
                    print(f'Heard: {heard!r}. If that is right, run: player {seat} {team} {heard}')
                    print("If not, run the same command with the correct name instead.")
                else:
                    print(f"Didn't catch a name for seat {seat}. Run: player {seat} {team} <name>")
            elif action == "teams":
                tokens = argument.split()
                if not tokens or len(tokens) % 2 != 0:
                    raise ValueError("Usage: teams SEAT red|blue [SEAT red|blue ...]")
                if game.state is not GameState.INTRODUCE:
                    raise ValueError("Assign teams before starting")
                mapping: dict[int, str] = {}
                for i in range(0, len(tokens), 2):
                    seat = int(tokens[i])
                    color = tokens[i + 1].lower()
                    if not 1 <= seat <= config.MAX_PLAYERS:
                        raise ValueError(f"Choose seats from 1 to {config.MAX_PLAYERS}")
                    if color not in game.teams:
                        raise ValueError("Provide a team color (red or blue)")
                    mapping[seat] = color
                self._seat_teams = mapping
                print("Teams set: " + ", ".join(f"seat {s}={c}" for s, c in sorted(mapping.items())))
            elif action == "introduce":
                if game.state is not GameState.INTRODUCE:
                    raise ValueError("Register players before starting")
                if self.speech is None:
                    raise ValueError("No speech service available; use: player SEAT COLOR NAME")
                if not self._seat_teams:
                    raise ValueError("Assign teams first, e.g.: teams 1 red 2 red 3 blue 4 blue")
                seats = sorted(s for s in self._seat_teams if s not in game.players)
                if not seats:
                    print("Everyone in the team list is already registered.")
                else:
                    self.speech.say(
                        "Hi, I'm Quizzy! Before we begin, I'd love to meet all of you. "
                        "Let's go around the table."
                    )
                    for seat in seats:
                        team = self._seat_teams[seat]
                        heard = self.speech.ask_name(
                            seat, announce=False, prompt=f"Player {seat}, what's your name?"
                        )
                        if heard:
                            print(f'Heard seat {seat}: {heard!r}. '
                                  f'If that is right, run: player {seat} {team} {heard}')
                        else:
                            print(f"Didn't catch a name for seat {seat}. Run: player {seat} {team} <name>")
                    print("Review each line above, then run the player commands (edit any wrong name).")
            elif action == "start":
                game.start()
            elif action == "buzz":
                accepted = game.buzz(int(argument), override=True)
            elif action == "answer":
                answer = float(argument)
                if not math.isfinite(answer):
                    raise ValueError("Enter a finite number")
                accepted = game.answer(answer)
            elif action in ("correct", "incorrect"):
                accepted = game.answer(judgment=action == "correct")
            elif action in ("skip", "pause", "resume", "reset"):
                accepted = getattr(game, action)() is not False
            elif action == "status":
                now = game.clock() if game.paused_at is None else game.paused_at
                print(f"State: {game.state.name}{' (paused)' if game.paused_at is not None else ''}")
                for label, deadline in (("Game", game.game_deadline), ("Phase", game.phase_deadline)):
                    if deadline is not None:
                        print(f"{label}: {max(0, deadline - now):.1f}s remaining")
                seats = game.eligible_seats()
                if seats:
                    print(f"Eligible seats: {', '.join(map(str, seats))}")
                game.publish_scores()
            elif action:
                print(HELP)
        except ValueError as error:
            print(error)
            return True

        if not accepted:
            print("That command is unavailable in the current state.")
        elif action in ("buzz", "answer", "correct", "incorrect", "skip", "pause", "resume", "reset"):
            logger.info("Manual command: %s %s", action, argument)
        return True

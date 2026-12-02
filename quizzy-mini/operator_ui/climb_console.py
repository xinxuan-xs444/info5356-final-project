"""Operator commands and spoken-input review for the cooperative climb."""

import logging
from queue import Empty
from threading import Event, Thread

from game.game_controller import GameState
from operator_ui.operator_console import OperatorConsole
from speech.speech import ANSWER, DONT_KNOW

log = logging.getLogger(__name__)

CLIMB_COMMANDS = (
    "Setup: intro | players COUNT | team COUNT NAME | start\n"
    "Review: confirm | reject | answer NUMBER\n"
    "Play: buzz SEAT | correct | incorrect | skip\n"
    "Session: status | pause | resume | reset | clear rankings | quit"
)


class ClimbConsole(OperatorConsole):
    title = "Quizzy Mini's Mountain Climb"
    help_text = CLIMB_COMMANDS

    def __init__(self, game, *, ask_team_name=None, seat_capacity=5, **options):
        super().__init__(game, **options)
        self.ask_team_name = ask_team_name
        self.seat_capacity = seat_capacity
        self._name_request = None

    def introduce_players(self, argument=""):
        if self.game.state is not GameState.INTRODUCE:
            raise ValueError("Ask for the team name before starting.")
        if self._name_request is not None:
            raise ValueError("Quizzy is already asking for the team name.")
        self.game.heard_team_name = None
        if self.ask_team_name is None:
            self.game.say(
                "Hey everyone, I'm Quizzy Mini! Welcome to Quizzy Mini's Mountain Climb -- "
                "you're going to help me test your math skills and climb three mountains "
                "together today. Before we start, tell me: what's your team name?"
            )
            self.notify("Enter the name here with team COUNT NAME.")
            return
        canceled = Event()
        self._name_request = canceled
        Thread(target=self._capture_team_name, args=(canceled,), daemon=True).start()

    def _capture_team_name(self, canceled):
        name = None
        try:
            name = self.ask_team_name(canceled)
        except Exception as error:
            log.warning("Could not hear the team name: %s", error)
        finally:
            self._intro_results.put((canceled, name))

    def cancel_introductions(self):
        if self._name_request is not None:
            self._name_request.set()
            self._name_request = None

    def poll_introductions(self):
        while True:
            try:
                request, name = self._intro_results.get_nowait()
            except Empty:
                return
            if request is not self._name_request:
                continue
            self._name_request = None
            self.game.heard_team_name = name
            if name:
                self.notify(f"Heard team name: {name}. Confirm it or type team COUNT NAME to replace it.")
            else:
                self.notify("Name not captured. Use intro to retry or type team COUNT NAME.")

    def receive_answer(self, heard):
        if self.game.review_answer(seat=heard.seat, window_id=heard.window_id,
                                   transcript=heard.text, interpretation=heard.kind, value=heard.value):
            parsed = f"{heard.value:g}" if heard.kind == ANSWER else (
                "No answer" if heard.kind == DONT_KNOW else "No number recognized")
            self.notify(f"Heard: {heard.text} | Interpreted as: {parsed}. Confirm, reject, or type answer NUMBER.")
            return True
        return False

    def confirm_team(self, name, count):
        self.game.configure_team(name, count)
        self.cancel_introductions()
        self.game.say(f"Nice to meet you, {self.game.team_address}! "
                      "You'll climb three mountains together. Raise your hand when you're ready to answer.")

    def confirm(self):
        game = self.game
        if game.heard_team_name:
            self.confirm_team(game.heard_team_name, game.player_count)
            self.notify(f"Team name confirmed: {game.team_name}. Start the climb when ready.")
        elif game.answer_review is not None:
            review = game.answer_review
            if review.interpretation == ANSWER:
                accepted = game.answer(review.value)
            elif review.interpretation == DONT_KNOW:
                accepted = game.answer(judgment=False)
            else:
                raise ValueError("No number recognized. Enter answer NUMBER or reject and listen again.")
            if not accepted:
                raise ValueError("That answer cannot be accepted now. Check the game timer and stage.")
            self.notify("Spoken answer confirmed.")
        else:
            raise ValueError("There is no spoken input to confirm.")

    def reject(self):
        if self.game.heard_team_name:
            self.introduce_players()
        elif self.game.reject_answer():
            self.notify("Answer discarded. Listening again.")
        else:
            raise ValueError("There is no spoken input to reject in the current stage.")

    def set_player_count(self, argument):
        if self.game.state is not GameState.INTRODUCE:
            raise ValueError("Set the player count before starting the climb.")
        if argument not in ("4", "5"):
            raise ValueError("Choose 4 or 5 players.")
        count = int(argument)
        if count > self.seat_capacity:
            raise ValueError("Load a five-seat calibration before choosing five players.")
        return count

    def execute(self, command):
        action, _, argument = command.strip().partition(" ")
        action, argument = action.lower(), argument.strip()
        try:
            if action == "team":
                fields = argument.split(maxsplit=1)
                if len(fields) != 2:
                    raise ValueError("Enter team COUNT NAME, for example, team 4 Peak Seekers.")
                count, name = fields
                self.confirm_team(name, self.set_player_count(count))
                self.notify(f"{self.game.team_address} · {self.game.player_count} players")
            elif action == "players":
                self.game.player_count = self.set_player_count(argument)
                self.notify(f"Player count: {self.game.player_count}")
            elif action == "start":
                if self._name_request is not None or self.game.heard_team_name:
                    raise ValueError("Confirm the spoken team name or enter a replacement before starting.")
                self.game.start()
            elif action == "intro":
                self.introduce_players()
            elif action == "confirm":
                self.confirm()
            elif action == "reject":
                self.reject()
            elif action == "status":
                self.notify(f"{self.game.state.name} · {self.game.progress}/5 steps · "
                            f"{int(self.game.elapsed_time())}s elapsed")
            elif action == "clear" and argument.lower() == "rankings":
                if not self.game.clear_rankings():
                    raise ValueError("The rankings are unavailable.")
                self.notify("Rankings cleared.")
            elif action == "reset":
                self.cancel_introductions()
                self.game.reset()
                self.introduce_players()
            else:
                return super().execute(command)
        except ValueError as error:
            self.notify(str(error))
        return True

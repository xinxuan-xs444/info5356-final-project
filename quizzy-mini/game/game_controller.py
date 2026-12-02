"""Run the two-team quiz without depending on terminal or hardware I/O."""

import math
import time
from dataclasses import dataclass
from enum import Enum, auto

import config
from game.player import Player, Team
from game.question_bank import QuestionBank


class GameState(Enum):
    INTRODUCE = auto()
    ASK = auto()
    THINK = auto()
    BUZZ_OPEN = auto()
    CALL = auto()
    JUDGE = auto()
    STEAL = auto()
    HINT_THINK = auto()
    SOLUTION = auto()
    FOLLOW_UP_ASK = auto()
    FOLLOW_UP_THINK = auto()
    TEACH = auto()
    SCORE = auto()
    END = auto()
    REVIEW = auto()
    OPENING = auto()


class Attempt(Enum):
    FIRST = auto()
    STEAL = auto()
    HINT = auto()
    MINI = auto()


@dataclass
class Round:
    question: dict
    attempt: Attempt = Attempt.FIRST
    first_team: str | None = None
    player: Player | None = None
    last_mistake: tuple[dict, float] | None = None


class GameController:
    def __init__(self, question_bank=None, *, clock=time.monotonic, emit=None, is_speaking=None):
        self.question_bank = question_bank if question_bank is not None else QuestionBank()
        self.clock = clock
        self.is_speaking = is_speaking or (lambda: False)
        self.emit = emit if emit is not None else lambda event, **payload: None
        self.addressing_mode = config.ADDRESSING_NAME
        self.reset()

    def reset(self) -> None:
        self.state = GameState.INTRODUCE
        self.teams = {color: Team(color) for color in ("red", "blue")}
        self.players: dict[int, Player] = {}
        self.round: Round | None = None
        self.game_deadline: float | None = None
        self.phase_deadline: float | None = None
        self._last_beep: int | None = None
        self._pending_manual_buzz: int | None = None
        self.paused_at: float | None = None
        self.sudden_death = False
        self.winner: str | None = None
        self.question_bank.reset()
        self.emit("reset")
        self.publish_scores()

    def add_player(self, name: str, seat: int, color: str) -> None:
        if self.state is not GameState.INTRODUCE:
            raise ValueError("Register players before starting")
        if not 1 <= seat <= config.MAX_PLAYERS or seat in self.players:
            raise ValueError(f"Choose an unused seat from 1 to {config.MAX_PLAYERS}")
        color = color.lower()
        if color not in self.teams or not name.strip():
            raise ValueError("Provide a name and a team color (red or blue)")
        team = self.teams[color]
        if len(team.players) >= (config.MAX_PLAYERS + 1) // 2:
            raise ValueError("That team is full")
        player = Player(f"P{seat:02}", name.strip(), seat, color)
        self.players[seat] = player
        team.players.append(player)

    def start(self) -> None:
        if self.state is not GameState.INTRODUCE:
            raise ValueError("Reset before starting another game")
        if not config.MIN_PLAYERS <= len(self.players) <= config.MAX_PLAYERS:
            raise ValueError(f"Register {config.MIN_PLAYERS} or {config.MAX_PLAYERS} players")
        if any(len(team.players) < config.MIN_PLAYERS // 2 for team in self.teams.values()):
            raise ValueError("Register at least two players on each team")
        if self.addressing_mode not in (config.ADDRESSING_NAME, config.ADDRESSING_TEAM):
            raise ValueError("Choose name or team addressing")
        self.game_deadline = self.clock() + config.GAME_DURATION
        self.publish_scores()
        self.next_question()

    def transition(self, state: GameState, duration: float | None = None) -> None:
        self.state = state
        self._pending_manual_buzz = None
        self.phase_deadline = None if duration is None else self.clock() + duration
        self.emit("state", state=state.name)

    def say(self, text: str) -> None:
        self.emit("say", text=text)

    def publish_scores(self) -> None:
        self.emit("score", scores={color: team.score for color, team in self.teams.items()})

    def get_player_address(self, player: Player) -> str:
        if self.addressing_mode == config.ADDRESSING_NAME:
            return player.name.split()[0]
        return f"{player.team.title()} team"

    def leading_team(self) -> str | None:
        red, blue = self.teams["red"].score, self.teams["blue"].score
        if red == blue:
            return None
        return "red" if red > blue else "blue"

    def next_question(self) -> None:
        if self.finish_if_time_expired(self.clock()):
            return
        question = self.question_bank.next_question(sudden_death=self.sudden_death)
        if question is None and not self.sudden_death and self.leading_team() is None:
            self.start_sudden_death()
            question = self.question_bank.next_question(sudden_death=True)
        if question is None:
            self.finish(self.leading_team())
            return
        is_next = self.round is not None
        self.round = Round(question)
        self.transition(GameState.ASK)
        if is_next:
            self.say("Next question.")
        self.emit("question", question=question["question"], difficulty=question["difficulty"])
        self.say(question["question"])
        if not self.is_speaking():
            self.start_thinking()

    def start_thinking(self) -> None:
        self._last_beep = None
        self.transition(GameState.THINK, config.THINK_DURATION)
        self.say(f"Discuss for {config.THINK_DURATION} seconds.")

    def open_buzz(self, state: GameState, prompt: str = "Buzz open!") -> None:
        self.transition(state)
        if state is not GameState.BUZZ_OPEN:
            self.emit("buzz_prepare")
        self.say(prompt)
        self.arm_interaction()

    def arm_interaction(self) -> None:
        if self.phase_deadline is not None or self.is_speaking():
            return
        if self.state in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH):
            self.phase_deadline = self.clock() + config.HINT_BUZZ_DURATION
            self.emit("buzz_open", seats=self.eligible_seats())
            if self._pending_manual_buzz is not None:
                self.buzz(self._pending_manual_buzz, override=True)
        elif self.state is GameState.JUDGE:
            self.phase_deadline = self.clock() + config.ANSWER_DURATION
            self.emit("answer_open", seat=self.round.player.seat_id, timeout=config.ANSWER_DURATION)
        elif self.state is GameState.HINT_THINK:
            self.phase_deadline = self.clock() + config.HINT_THINK_DURATION
        elif self.state is GameState.SOLUTION:
            self.ask_follow_up()
        elif self.state is GameState.FOLLOW_UP_ASK:
            self.transition(GameState.FOLLOW_UP_THINK, config.FOLLOW_UP_THINK_DURATION)

    def eligible_seats(self) -> tuple[int, ...]:
        if self.phase_deadline is None or self.state not in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH):
            return ()
        if self.state is GameState.STEAL:
            return tuple(sorted(
                seat for seat, player in self.players.items()
                if player.team != self.round.first_team
            ))
        return tuple(sorted(self.players))

    def request_manual_buzz(self, seat: int) -> bool:
        """Accept an operator buzz now, or reserve it for this window once it opens."""
        if seat not in self.players:
            raise ValueError(f"Seat {seat} is not registered.")
        if self.paused_at is not None:
            raise ValueError("Resume the game before entering a buzz.")
        if self.state not in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH):
            raise ValueError("Wait for the buzz window. Use status to check the current phase.")
        if self.state is GameState.STEAL and self.players[seat].team == self.round.first_team:
            raise ValueError("Only the opposing team can buzz during a steal.")
        if self.phase_deadline is not None:
            if not self.buzz(seat, override=True):
                raise ValueError("That buzz window has already closed.")
            return True
        if self._pending_manual_buzz is not None:
            raise ValueError(f"A buzz for seat {self._pending_manual_buzz} is already queued.")
        self._pending_manual_buzz = seat
        return False

    def buzz(self, seat: int, *, override: bool = False) -> bool:
        if self.paused_at is not None:
            return False
        if self.state not in (GameState.BUZZ_OPEN, GameState.STEAL, GameState.TEACH):
            return False
        window = (self.state, self.phase_deadline)
        self.update()
        if self.phase_deadline is None or (self.state, self.phase_deadline) != window:
            return False
        player = self.players.get(seat)
        if player is None:
            return False
        if (self.state is GameState.STEAL or not override) and seat not in self.eligible_seats():
            return False
        self.round.player = player
        if self.round.attempt is Attempt.FIRST:
            self.round.first_team = player.team
        self.transition(GameState.CALL)
        self.emit("look_at_seat", seat=seat)
        self.say(f"{self.get_player_address(player)}, what's your answer?")
        self.transition(GameState.JUDGE)
        self.arm_interaction()
        return True

    def check_answer(self, answer) -> bool:
        field = "mini_answer" if self.round.attempt is Attempt.MINI else "answer"
        if isinstance(answer, bool):
            return False
        try:
            return math.isclose(float(answer), self.round.question[field], rel_tol=0, abs_tol=1e-6)
        except (TypeError, ValueError, OverflowError):
            return False

    def answer(self, value=None, *, judgment: bool | None = None) -> bool:
        self.update()
        if self.paused_at is not None or self.state is not GameState.JUDGE or self.phase_deadline is None:
            return False
        self.round.player.answers_given += 1
        correct = self.check_answer(value) if judgment is None else judgment
        if not correct and not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
            question = self.round.question
            if self.round.attempt is Attempt.MINI:
                question = {**question, "question": question["mini_question"],
                            "answer": question["mini_answer"], "solution": [],
                            "hint": "Try applying the same ratio to the new numbers."}
            self.round.last_mistake = (question, float(value))
        self.judge(correct)
        return True

    def judge(self, correct: bool, *, timed_out: bool = False) -> None:
        attempt = self.round.attempt
        if timed_out:
            self.say("Time is up.")
        else:
            self.emit("answer_feedback", correct=correct)
        if not correct and self.sudden_death:
            other = "blue" if self.round.player.team == "red" else "red"
            self.finish(other)
            self.explain_last_mistake()
            return
        if attempt is Attempt.FIRST and not correct:
            self.round.attempt = Attempt.STEAL
            other = "blue" if self.round.first_team == "red" else "red"
            self.open_buzz(GameState.STEAL, f"{other.title()} team, buzz now to steal!")
            return
        if correct:
            self.transition(GameState.SCORE)
            color = self.round.player.team
            self.teams[color].add_point()
            self.publish_scores()
            self.explain_last_mistake()
            if self.sudden_death or self.teams[color].score >= config.WIN_SCORE:
                self.finish(color)
            else:
                self.next_question()
        elif attempt is Attempt.MINI:
            self.say(f"The practice answer is {self.round.question['mini_answer']}.")
            self.explain_last_mistake()
            self.next_question()
        elif attempt is Attempt.STEAL:
            self.start_teaching()
        else:
            self.show_solution()

    def explain_last_mistake(self) -> None:
        mistake = self.round.last_mistake
        if mistake is not None:
            self.round.last_mistake = None
            question, value = mistake
            self.emit("explain_wrong_answer", question=question, value=value)

    def start_teaching(self, *, timed_out: bool = False) -> None:
        self.round.attempt = Attempt.HINT
        if timed_out:
            self.emit("hint_timeout_buzzer")  # a sound effect, not spoken words
            self.say("Time's over - I'll give you guys a hint!")
        self.say(f"Hint: {self.round.question['hint']}")
        self.say(f"Take {config.HINT_THINK_DURATION} seconds to work it out.")
        self.transition(GameState.HINT_THINK)
        self.arm_interaction()

    def show_solution(self) -> None:
        self.round.attempt = Attempt.MINI
        self.transition(GameState.SOLUTION)
        for step in self.round.question["solution"]:
            self.say(step)
        self.arm_interaction()

    def ask_follow_up(self) -> None:
        self.transition(GameState.FOLLOW_UP_ASK)
        question = self.round.question["mini_question"]
        self.emit("follow_up_question", question=question)
        self.say(f"Follow-up question. You'll have {config.FOLLOW_UP_THINK_DURATION} seconds to think.")
        self.say(question)
        self.arm_interaction()

    def finish_if_time_expired(self, now: float) -> bool:
        if self.game_deadline is None or now < self.game_deadline:
            return False
        leader = self.leading_team()
        if leader is not None:
            self.finish(leader)
            return True
        self.start_sudden_death()
        return False

    def start_sudden_death(self) -> None:
        self.game_deadline = None
        self.sudden_death = True
        self.say("Tie game! Sudden death. Answer correctly to win. A wrong answer or timeout gives the other team the win.")

    def update(self) -> None:
        if self.paused_at is not None or self.state in (GameState.INTRODUCE, GameState.END):
            return
        now = self.clock()
        # Once the worked solution starts, finish its follow-up before ending on time.
        in_follow_up = self.round is not None and self.round.attempt is Attempt.MINI
        if not in_follow_up and self.game_deadline is not None and now >= self.game_deadline:
            if not self.finish_if_time_expired(now):
                self.next_question()
            return
        if self.state is GameState.ASK:
            if not self.is_speaking():
                self.start_thinking()
            return
        if self.phase_deadline is None:
            self.arm_interaction()
            return
        if now < self.phase_deadline:
            if self.state is GameState.THINK:
                seconds_left = math.ceil(self.phase_deadline - now)
                if seconds_left <= 3 and seconds_left != self._last_beep:
                    self._last_beep = seconds_left
                    self.emit("countdown_beep")
            return
        if self.state is GameState.THINK:
            self.open_buzz(GameState.BUZZ_OPEN)
        elif self.state in (GameState.HINT_THINK, GameState.FOLLOW_UP_THINK):
            self.open_buzz(GameState.TEACH, "Buzz open to both teams!")
        elif self.state in (GameState.BUZZ_OPEN, GameState.STEAL):
            self.start_teaching(timed_out=True)
        elif self.state is GameState.JUDGE:
            self.judge(False, timed_out=True)
        elif self.round.attempt is Attempt.HINT:
            self.show_solution()
        else:
            self.say(f"The practice answer is {self.round.question['mini_answer']}.")
            self.explain_last_mistake()
            self.next_question()

    def skip(self) -> bool:
        if self.state in (GameState.INTRODUCE, GameState.END) or self.paused_at is not None:
            return False
        self.next_question()
        return True

    def remaining_game_time(self) -> float:
        if self.game_deadline is None:
            return config.GAME_DURATION if self.state is GameState.INTRODUCE else 0.0
        now = self.clock() if self.paused_at is None else self.paused_at
        return max(0.0, self.game_deadline - now)

    def pause(self) -> bool:
        self.update()
        if self.state in (GameState.INTRODUCE, GameState.END) or self.paused_at is not None:
            return False
        self.paused_at = self.clock()
        return True

    def resume(self) -> bool:
        if self.paused_at is None:
            return False
        elapsed = self.clock() - self.paused_at
        if self.game_deadline is not None:
            self.game_deadline += elapsed
        if self.phase_deadline is not None:
            self.phase_deadline += elapsed
        self.paused_at = None
        return True

    def finish(self, winner: str | None) -> None:
        self.winner = winner
        self.game_deadline = None
        self.transition(GameState.END)
        self.say(f"{winner.title()} team wins!" if winner else "The game ends in a draw.")
        if winner is not None:
            self.emit("victory", team=winner)

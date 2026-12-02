"""Exercise the game rules using an injected clock."""

import random
import unittest

import config
from game.game_controller import Attempt, GameController, GameState
from game.question_bank import QuestionBank


class GameTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.events = []
        self.game = GameController(
            QuestionBank(rng=random.Random(7)),
            clock=lambda: self.now,
            emit=lambda event, **data: self.events.append((event, data)),
        )

    def start(self):
        for seat, name, color in [(1, "Maya Chen", "red"), (2, "Alex", "blue"),
                                  (3, "Sam", "red"), (4, "Emma", "blue")]:
            self.game.add_player(name, seat, color)
        self.game.start()

    def advance(self, duration):
        self.now += duration
        self.game.update()

    def test_reading_finishes_before_countdown_and_beeps_on_final_seconds(self):
        speaking = True
        self.game.is_speaking = lambda: speaking
        self.start()
        self.advance(6)
        self.assertEqual(self.game.state, GameState.ASK)
        self.assertIsNone(self.game.phase_deadline)

        speaking = False
        self.advance(0)
        self.assertEqual(self.game.phase_deadline, self.now + config.THINK_DURATION)
        self.advance(config.THINK_DURATION - 4)
        self.assertNotIn(("countdown_beep", {}), self.events)
        for count in (1, 2, 3):
            self.advance(1)
            self.advance(0)
            self.assertEqual(self.events.count(("countdown_beep", {})), count)
        self.advance(1)
        self.assertEqual(self.game.state, GameState.BUZZ_OPEN)
        self.assertEqual(self.events.count(("countdown_beep", {})), 3)
        self.assertEqual(self.events[-4:], [
            ("countdown_beep", {}),
            ("state", {"state": "BUZZ_OPEN"}),
            ("say", {"text": "Buzz open!"}),
            ("buzz_open", {"seats": (1, 2, 3, 4)}),
        ])

    def test_personalized_feedback_waits_until_the_round_is_resolved(self):
        self.start()
        self.advance(config.THINK_DURATION)
        question = self.game.round.question
        wrong_answer = question["answer"] + 1
        self.assertTrue(self.game.buzz(1))
        self.assertTrue(self.game.answer(wrong_answer))
        self.assertEqual(self.game.state, GameState.STEAL)
        self.assertFalse(any(event == "explain_wrong_answer" for event, _ in self.events))
        self.assertTrue(self.game.buzz(2))
        self.assertTrue(self.game.answer(question["answer"]))
        self.assertIn(("explain_wrong_answer", {"question": question, "value": wrong_answer}), self.events)
        self.assertEqual(self.game.teams["blue"].score, 1)

    def test_question_bank(self):
        bank = self.game.question_bank
        questions = bank.get_questions()
        self.assertEqual(len(questions), config.QUESTION_COUNT)
        medium_total = sum(1 for q in questions if q["difficulty"] == "medium")
        hard_total = sum(1 for q in questions if q["difficulty"] == "hard")
        regular = list(iter(bank.next_question, None))
        sudden_death = list(iter(lambda: bank.next_question(sudden_death=True), None))
        self.assertEqual([q["difficulty"] for q in regular],
                          ["easy"] * config.EASY_OPENING_QUESTIONS + ["medium"] * medium_total)
        self.assertEqual([q["difficulty"] for q in sudden_death], ["hard"] * hard_total)
        self.assertEqual(len(regular + sudden_death), len({q["id"] for q in regular + sudden_death}))

    def test_steal_restricts_teams_until_the_next_question(self):
        self.start()
        self.assertFalse(self.game.buzz(1))
        self.advance(config.THINK_DURATION)
        self.assertTrue(self.game.buzz(1))
        self.assertFalse(self.game.buzz(2))
        self.game.answer(-999)
        self.assertEqual(self.game.state, GameState.STEAL)
        self.assertFalse(self.game.buzz(3, override=True))
        self.assertTrue(self.game.buzz(2))
        self.game.answer(self.game.round.question["answer"])
        self.assertEqual(self.game.teams["blue"].score, 1)
        self.advance(config.THINK_DURATION)
        self.assertEqual(self.game.eligible_seats(), (1, 2, 3, 4))

    def test_question_is_said_once(self):
        self.start()
        question = self.game.round.question["question"]
        self.assertEqual(self.events.count(("say", {"text": question})), 1)

    def test_steal_opens_immediately_and_hints_on_timeout(self):
        self.start()
        self.game.players[2].answers_given = 1
        self.advance(config.THINK_DURATION)
        self.assertTrue(self.game.buzz(1))
        self.events.clear()
        self.game.answer(-999)
        self.assertEqual(self.game.state, GameState.STEAL)
        self.assertEqual(self.game.phase_deadline, self.now + config.HINT_BUZZ_DURATION)
        self.assertEqual(
            self.events[:5],
            [("answer_feedback", {"correct": False}), ("state", {"state": "STEAL"}),
             ("buzz_prepare", {}), ("say", {"text": "Blue team, buzz now to steal!"}),
             ("buzz_open", {"seats": (2, 4)})],
        )
        for seat in (1, 3):
            self.assertFalse(self.game.buzz(seat))
            self.assertFalse(self.game.buzz(seat, override=True))
        self.advance(config.HINT_BUZZ_DURATION - 1)
        self.assertEqual(self.game.state, GameState.STEAL)
        self.advance(1)
        self.assertEqual(self.game.round.attempt, Attempt.HINT)
        self.assertIn(("say", {"text": f"Hint: {self.game.round.question['hint']}"}), self.events)

    def test_same_player_can_buzz_on_consecutive_questions(self):
        self.start()
        for score in (1, 2):
            self.advance(config.THINK_DURATION)
            self.assertIn(1, self.game.eligible_seats())
            self.assertTrue(self.game.buzz(1))
            self.assertTrue(self.game.answer(judgment=True))
            self.assertEqual(self.game.teams["red"].score, score)

    def test_console_queues_manual_buzz_during_the_opening_announcement(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from operator_ui.operator_console import OperatorConsole

        self.start()
        self.game.is_speaking = lambda: True
        self.advance(config.THINK_DURATION)
        self.assertIsNone(self.game.phase_deadline)
        console = OperatorConsole(self.game)
        with redirect_stdout(StringIO()) as output:
            console.execute("buzz 1")
        self.assertIn("queued", output.getvalue())
        self.assertIsNone(self.game.round.player)
        self.game.is_speaking = lambda: False
        self.advance(0)
        self.assertEqual(self.game.state, GameState.JUDGE)
        self.assertEqual(self.game.round.player.seat_id, 1)
        self.assertEqual(self.game.phase_deadline, self.now + config.ANSWER_DURATION)

    def test_steal_calls_player_before_opening_answer_window(self):
        self.start()
        self.advance(config.THINK_DURATION)
        self.game.buzz(2)
        self.game.answer(judgment=False)
        self.assertEqual(self.game.eligible_seats(), (1, 3))
        self.events.clear()
        self.assertTrue(self.game.buzz(3))
        self.assertEqual(self.events, [
            ("state", {"state": "CALL"}),
            ("look_at_seat", {"seat": 3}),
            ("say", {"text": "Sam, what's your answer?"}),
            ("state", {"state": "JUDGE"}),
            ("answer_open", {"seat": 3, "timeout": config.ANSWER_DURATION}),
        ])

    def test_teaching_and_timeouts(self):
        self.start()
        self.advance(config.THINK_DURATION)
        self.game.buzz(1)
        self.advance(config.ANSWER_DURATION)
        self.assertEqual(self.game.state, GameState.STEAL)
        self.game.buzz(2)
        self.game.answer(judgment=False)
        self.assertEqual(self.game.state, GameState.HINT_THINK)
        self.assertEqual(self.game.round.attempt, Attempt.HINT)
        self.advance(config.HINT_THINK_DURATION)
        self.assertEqual(self.game.state, GameState.TEACH)
        question = self.game.round.question
        self.advance(config.HINT_BUZZ_DURATION)
        self.assertEqual(self.game.round.attempt, Attempt.MINI)
        self.assertIn(("say", {"text": question["mini_question"]}), self.events)
        self.assertEqual(self.game.state, GameState.FOLLOW_UP_THINK)
        self.advance(config.FOLLOW_UP_THINK_DURATION)
        self.game.buzz(3)
        self.game.answer(question["mini_answer"])
        self.assertEqual(self.game.teams["red"].score, 1)
        self.assertEqual(self.game.teams["blue"].score, 0)
        self.assertIn(("score", {"scores": {"red": 1, "blue": 0}}), self.events)
        self.assertEqual(self.game.state, GameState.THINK)

    def test_follow_up_waits_for_solution_and_question_audio_before_thinking(self):
        self.start()
        question = self.game.round.question
        self.game.is_speaking = lambda: True
        self.events.clear()
        self.game.show_solution()
        self.advance(20)
        self.assertEqual(self.game.state, GameState.SOLUTION)
        self.assertNotIn(("follow_up_question", {"question": question["mini_question"]}), self.events)

        def emit(event, **data):
            self.events.append((event, data))
            if event == "say":
                self.game.is_speaking = lambda: True

        self.game.emit = emit
        self.game.is_speaking = lambda: False
        self.advance(0)
        self.assertEqual(self.game.state, GameState.FOLLOW_UP_ASK)
        self.assertIn(("follow_up_question", {"question": question["mini_question"]}), self.events)
        self.advance(20)
        self.assertIsNone(self.game.phase_deadline)

        self.game.is_speaking = lambda: False
        self.advance(0)
        self.assertEqual(self.game.state, GameState.FOLLOW_UP_THINK)
        self.advance(config.FOLLOW_UP_THINK_DURATION - 1)
        self.assertFalse(self.game.buzz(1))
        self.assertFalse(any(kind == "buzz_open" for kind, _ in self.events))
        self.advance(1)
        self.assertEqual(self.game.state, GameState.TEACH)
        self.assertIsNone(self.game.phase_deadline)
        self.game.is_speaking = lambda: False
        self.advance(0)
        self.assertEqual(self.game.phase_deadline, self.now + config.HINT_BUZZ_DURATION)

    def test_game_deadline_allows_active_follow_up_to_finish(self):
        self.start()
        self.game.teams["red"].add_point()
        self.game.show_solution()
        self.game.game_deadline = self.now + 1
        self.advance(config.FOLLOW_UP_THINK_DURATION)
        self.assertEqual(self.game.state, GameState.TEACH)
        self.advance(config.HINT_BUZZ_DURATION)
        self.assertEqual(self.game.state, GameState.END)
        self.assertEqual(self.game.winner, "red")

    def test_next_main_question_has_a_spoken_transition(self):
        self.start()
        self.assertNotIn(("say", {"text": "Next question."}), self.events)
        self.events.clear()
        self.assertTrue(self.game.skip())
        self.assertLess(self.events.index(("say", {"text": "Next question."})),
                        self.events.index(("say", {"text": self.game.round.question["question"]})))

    def test_hint_gives_time_to_calculate_then_accepts_all_players(self):
        self.start()
        self.advance(config.THINK_DURATION)
        self.assertTrue(self.game.buzz(1))
        self.game.answer(judgment=False)
        self.assertTrue(self.game.buzz(2))
        self.events.clear()
        self.game.answer(judgment=False)

        self.advance(config.HINT_THINK_DURATION - 1)
        self.assertEqual(self.game.state, GameState.HINT_THINK)
        self.assertFalse(self.game.buzz(1))
        self.assertFalse(self.game.buzz(2, override=True))
        self.assertFalse(any(event == "buzz_open" for event, _ in self.events))

        self.advance(1)
        self.assertEqual(self.game.phase_deadline, self.now + config.HINT_BUZZ_DURATION)
        self.assertIn(("buzz_open", {"seats": (1, 2, 3, 4)}), self.events)
        self.assertTrue(self.game.buzz(1))
        self.assertTrue(self.game.answer(self.game.round.question["answer"]))
        self.assertEqual(self.game.teams["red"].score, 1)

    def test_five_points(self):
        self.start()
        for seat in [1, 3, 1, 3, 1]:
            self.advance(config.THINK_DURATION)
            self.assertTrue(self.game.buzz(seat))
            self.game.answer(self.game.round.question["answer"])
        self.assertEqual(self.game.teams["red"].score, config.WIN_SCORE)
        self.assertEqual(self.game.state, GameState.END)
        self.assertEqual(self.game.winner, "red")

    def test_deadline_sudden_death(self):
        self.start()
        question_id = self.game.round.question["id"]
        self.advance(config.GAME_DURATION)
        self.assertTrue(self.game.sudden_death)
        self.assertEqual(self.game.round.question["difficulty"], "hard")
        self.assertNotEqual(self.game.round.question["id"], question_id)
        self.advance(config.THINK_DURATION)
        self.game.buzz(2)
        self.game.answer(self.game.round.question["answer"])
        self.assertEqual(self.game.winner, "blue")

    def test_tie_after_regular_questions_goes_to_a_hard_question(self):
        self.start()
        for _ in range(8):
            self.assertTrue(self.game.skip())
        self.assertTrue(self.game.sudden_death)
        self.assertEqual(self.game.round.question["difficulty"], "hard")
        self.assertIsNone(self.game.game_deadline)

    def test_wrong_answer_in_sudden_death_awards_victory_without_a_steal(self):
        for seat, winner in ((1, "blue"), (2, "red")):
            with self.subTest(seat=seat):
                self.game.reset()
                self.start()
                self.advance(config.GAME_DURATION)
                self.advance(config.THINK_DURATION)
                self.assertTrue(self.game.buzz(seat))
                self.events.clear()
                self.assertTrue(self.game.answer(self.game.round.question["answer"] + 1))
                self.assertEqual(self.game.state, GameState.END)
                self.assertEqual(self.game.winner, winner)
                self.assertIn(("victory", {"team": winner}), self.events)
                self.assertNotIn(("state", {"state": "STEAL"}), self.events)
                self.assertEqual([team.score for team in self.game.teams.values()], [0, 0])

    def test_sudden_death_timeout_after_buzz_awards_opposing_team_victory(self):
        self.start()
        self.advance(config.GAME_DURATION)
        self.advance(config.THINK_DURATION)
        self.assertTrue(self.game.buzz(1))
        self.advance(config.ANSWER_DURATION)
        self.assertEqual(self.game.state, GameState.END)
        self.assertEqual(self.game.winner, "blue")

    def test_requires_four_players_and_two_per_team(self):
        self.game.add_player("Maya", 1, "red")
        self.game.add_player("Sam", 2, "red")
        self.game.add_player("Riley", 3, "red")
        with self.assertRaisesRegex(ValueError, "Register 4 or 5 players"):
            self.game.start()
        self.game.add_player("Emma", 4, "blue")
        with self.assertRaisesRegex(ValueError, "at least two players on each team"):
            self.game.start()
        self.game.add_player("Alex", 5, "blue")
        self.game.start()
        self.assertEqual(self.game.state, GameState.THINK)

    def test_five_players_can_buzz_and_steal(self):
        for larger_team, other_team in (("red", "blue"), ("blue", "red")):
            with self.subTest(larger_team=larger_team):
                self.game.reset()
                for seat in (1, 3, 5):
                    self.game.add_player(f"Player {seat}", seat, larger_team)
                for seat in (2, 4):
                    self.game.add_player(f"Player {seat}", seat, other_team)
                self.game.start()
                self.assertEqual([team.score for team in self.game.teams.values()], [0, 0])
                self.advance(config.THINK_DURATION)
                self.assertEqual(self.game.eligible_seats(), (1, 2, 3, 4, 5))
                self.assertTrue(self.game.buzz(2))
                self.assertTrue(self.game.answer(judgment=False))
                self.assertEqual(self.game.eligible_seats(), (1, 3, 5))
                self.assertTrue(self.game.buzz(5))
                self.assertTrue(self.game.answer(judgment=True))
                self.assertEqual(self.game.teams[larger_team].score, 1)

    def test_addressing_pause_override_skip_and_reset(self):
        self.start()
        player = self.game.players[1]
        self.assertEqual(self.game.get_player_address(player), "Maya")
        self.game.addressing_mode = config.ADDRESSING_TEAM
        self.assertEqual(self.game.get_player_address(player), "Red team")
        self.assertTrue(self.game.pause())
        self.advance(config.GAME_DURATION)
        self.assertTrue(self.game.resume())
        self.advance(config.THINK_DURATION)
        self.game.buzz(1, override=True)
        self.game.answer(judgment=True)
        self.assertEqual(self.game.teams["red"].score, 1)
        question_id = self.game.round.question["id"]
        self.assertTrue(self.game.skip())
        self.assertNotEqual(self.game.round.question["id"], question_id)
        self.game.reset()
        self.assertEqual(self.game.state, GameState.INTRODUCE)
        self.assertFalse(self.game.players)
        self.assertEqual(self.game.teams["red"].score, 0)

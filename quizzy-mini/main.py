"""Launch the integrated quiz or the keyboard-only simulation."""

import argparse
import logging
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue

from game.game_controller import GameController, GameState
from operator_ui.operator_console import OperatorConsole

log = logging.getLogger(__name__)


def terminal_output(event, **data) -> None:
    if event == "say":
        print(data["text"])
    elif event == "answer_feedback":
        print("Correct!" if data["correct"] else "That's incorrect...")
    elif event == "state":
        print(f"[{data['state']}]")
    elif event == "score":
        print(f"RED: {data['scores']['red']} | BLUE: {data['scores']['blue']}")
    elif event == "buzz_open":
        print("Buzz window active. Eligible seats: " + ", ".join(map(str, data["seats"])), flush=True)
    elif event == "question":
        print(f"Difficulty: {data['difficulty'].title()}")


def create_game(*, speech=None, vision=None, robot=None, board=None,
                buzzes=None, answers=None, countdown_beep=None) -> GameController:
    """Route controller events to the available adapters on the game thread."""
    camera_ready = True

    def output(event, **data):
        nonlocal camera_ready
        if event in ("question", "follow_up_question"):
            camera_ready = robot is None or robot.look_neutral()
            if board is not None:
                board.show_question(data["question"])
        if vision is not None and event in ("state", "reset"):
            vision.close_buzz()
            next_result(buzzes)
        if event in ("state", "reset", "answer_open"):
            next_result(answers)
        terminal_output(event, **data)
        if speech is not None:
            speech.handle_event(event, **data)
        if event == "countdown_beep":
            if countdown_beep is None:
                print("\a", end="", flush=True)
            else:
                countdown_beep()
        elif event == "buzz_prepare":
            # Prepare the camera and finish the gesture before the game starts the timer.
            camera_ready = robot is None or robot.look_neutral()
            if robot is not None:
                robot.wiggle_antennas()
        elif event == "buzz_open" and vision is not None:
            if camera_ready:
                start_adapter("Vision buzz window", lambda: vision.open_buzz(data["seats"]))
            else:
                log.warning("Vision buzz window unavailable: robot could not face forward. Use keyboard buzz.")
        elif event == "look_at_seat" and robot is not None:
            robot.look_at_seat(data["seat"])
        elif event == "score":
            if board is not None:
                board.update(data["scores"])
            if robot is not None:
                for team, score in data["scores"].items():
                    robot.set_score(team, score)
        elif event == "victory" and robot is not None:
            robot.celebrate_victory(data["team"])
        elif event == "reset":
            if board is not None:
                board.reset()
            if robot is not None:
                robot.reset()

    is_speaking = (lambda: speech.is_speaking) if speech is not None else None
    game = GameController(emit=output, is_speaking=is_speaking)
    if speech is not None:
        speech.question_provider = lambda: game.round.question if game.round else None
    return game


def next_result(results):
    if results is not None:
        try:
            return results.get_nowait()
        except Empty:
            pass
    return None


def start_adapter(name, start):
    try:
        return start()
    except Exception as error:
        log.warning("%s unavailable (%s). Keyboard controls are available.", name, error)
        return None


def start_vision(stack, mini, args, on_buzz):
    from vision import ReachyMiniSource, SeatMap, VisionService, WebcamSource, YoloPoseEstimator

    seats = SeatMap.load(args.seats, right_to_left=True)
    estimator = YoloPoseEstimator()
    source = ReachyMiniSource(mini) if mini is not None else WebcamSource(args.camera)
    try:
        service = VisionService(source, estimator, seats, on_buzz=on_buzz)
    except BaseException:
        source.close()
        raise
    stack.callback(service.stop)
    service.start()
    log.info("Vision started. Seats from camera left to right: %s", seats.seat_ids)
    return service


def run_integrated(args) -> None:
    from robot_motion import RobotMotion
    from speech import apply_answer, build_speech_service
    from speech.tts import ReachyMiniPlayer

    def connect_robot():
        from reachy_mini import ReachyMini

        options = {} if args.host is None else {
            "host": args.host, "connection_mode": "network",
        }
        return stack.enter_context(ReachyMini(**options))

    def start_speech():
        service = build_speech_service(mini=mini, on_answer=answers.put)
        stack.callback(service.stop)
        return service.start()

    def start_board():
        from scoreboard import Scoreboard

        board = Scoreboard()
        stack.callback(board.close)
        return board

    buzzes, answers = Queue(), Queue()
    with ExitStack() as stack:
        mini = start_adapter("Reachy Mini", connect_robot)
        # Idle head motion would move the camera out of its calibrated position during buzzing.
        robot = stack.enter_context(RobotMotion(mini=mini, dry_run=mini is None,
                                               idle_interval=float("inf")))
        board = start_adapter("Scoreboard", start_board)
        speech = start_adapter("Speech", start_speech)
        vision = start_adapter("Vision", lambda: start_vision(stack, mini, args, buzzes.put))
        preview = None
        if args.vision_preview and vision is not None:
            from vision.viz import VisionPreview

            preview = start_adapter("Vision preview", lambda: stack.enter_context(VisionPreview(vision)))

        countdown_beep = None
        if mini is not None:
            import numpy as np

            player = ReachyMiniPlayer(mini)
            rate = 16000
            seconds = np.arange(rate // 8) / rate
            tone = (0.18 * np.sin(2 * np.pi * 880 * seconds)
                    * np.sin(8 * np.pi * seconds) ** 2).astype(np.float32)

            def countdown_beep():
                try:
                    player.play(tone, rate, wait=False)
                except Exception as error:
                    log.warning("Countdown tone failed (%s)", error)
                    print("\a", end="", flush=True)

        game = create_game(speech=speech, vision=vision, robot=robot, board=board,
                           buzzes=buzzes, answers=answers, countdown_beep=countdown_beep)

        def poll_adapters():
            buzz = next_result(buzzes)
            if buzz is not None:
                if game.buzz(buzz.seat):
                    log.info("Vision accepted the buzz from seat %s", buzz.seat)
                else:
                    log.info("Vision buzz from seat %s rejected in %s; eligible seats: %s",
                             buzz.seat, game.state.name, game.eligible_seats())
                    vision.reopen()
            answer = next_result(answers)
            if answer is not None:
                apply_answer(game, answer)
            if board is not None:
                status = None
                if game.state is GameState.END:
                    status = f"{game.winner.title()} team wins!" if game.winner else "Game over"
                elif game.sudden_death:
                    status = "Sudden death"
                board.show_game_time(game.remaining_game_time(), status=status)
                board.pump()
            if preview is not None:
                preview.pump()

        def ask_player_name(seat, canceled):
            return speech.ask_name(seat, cancel=canceled, greet=False,
                                   on_listening=lambda: print(f"Listening for player {seat} now.", flush=True))

        ask_name = ask_player_name if speech is not None and speech.listener is not None else None
        is_speaking = (lambda: speech.is_speaking) if speech is not None else None
        def start_operator_window():
            from operator_ui.operator_window import OperatorWindow

            window = OperatorWindow()
            stack.callback(window.close)
            return window

        operator = OperatorConsole(game, on_tick=poll_adapters, ask_name=ask_name, is_speaking=is_speaking)
        window = None if args.operator_terminal else start_adapter("Operator window", start_operator_window)
        operator.run(window)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyboard-only", action="store_true", help="run without hardware or audio")
    parser.add_argument("--seats", type=Path, default=Path(__file__).with_name("seats.json"),
                        help="path to the calibrated vision seat map")
    parser.add_argument("--host", help="Reachy Mini IP or hostname for a wireless connection")
    parser.add_argument("--operator-terminal", action="store_true", help="enter operator commands in the terminal")
    parser.add_argument("--vision-preview", action="store_true", help="show live seat and hand-raise detection")
    parser.add_argument("--camera", type=int, default=0, help="webcam index without Reachy Mini")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    try:
        if args.keyboard_only:
            OperatorConsole(create_game()).run()
        else:
            run_integrated(args)
    except KeyboardInterrupt:
        print("\nGame console closed.")


if __name__ == "__main__":
    main()

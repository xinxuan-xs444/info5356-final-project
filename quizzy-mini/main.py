"""Launch the integrated quiz or the keyboard-only simulation."""

import argparse
import logging
import sys
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from queue import Empty, Queue

import config
from game.climb import ClimbGame
from game.climb_ranking import ClimbRanking
from game.game_controller import GameController
from operator_ui.climb_console import CLIMB_COMMANDS, ClimbConsole

log = logging.getLogger(__name__)


def terminal_output(event, **data) -> None:
    if event == "say":
        print(data["text"])
    elif event == "answer_feedback":
        if data["correct"]:
            print("Correct!")
        elif "value" in data:
            print(f"{data['value']:.15g} is incorrect.")
        else:
            print("That's incorrect...")
    elif event == "state":
        print(f"[{data['state']}]")
    elif event == "score":
        print(f"RED: {data['scores']['red']} | BLUE: {data['scores']['blue']}")
    elif event == "buzz_open":
        print("Buzz window active. Eligible seats: " + ", ".join(map(str, data["seats"])), flush=True)
    elif event == "question":
        print(f"Difficulty: {data['difficulty'].title()}")


def create_game(*, speech=None, vision=None, robot=None, board=None,
                buzzes=None, answers=None, controller=GameController):
    """Route controller events to the available adapters on the game thread."""
    camera_ready = True

    def output(event, **data):
        nonlocal camera_ready
        if event in ("question", "follow_up_question"):
            camera_ready = robot is None or robot.look_neutral()
            if board is not None:
                board.show_question(data["question"])
        if event == "look_neutral":
            camera_ready = robot is None or robot.look_neutral()
        if vision is not None and event in ("state", "reset"):
            vision.close_buzz()
            clear_results(buzzes)
        if event in ("state", "reset", "answer_open"):
            clear_results(answers)
        terminal_output(event, **data)
        if speech is not None:
            speech.handle_event(event, **data)
        if event == "buzz_prepare":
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
    game = controller(emit=output, is_speaking=is_speaking)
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


def clear_results(results):
    while next_result(results) is not None:
        pass


def start_adapter(name, start):
    try:
        return start()
    except Exception as error:
        log.warning("%s unavailable (%s). Keyboard controls are available.", name, error)
        return None


def session_log_path(args, name):
    """Path for this run's <name> JSONL event log under --log-dir, or None if --no-log
    was passed. Creates the log directory (and nothing else) on first use."""
    if args.no_log:
        return None
    args.log_dir.mkdir(parents=True, exist_ok=True)
    return args.log_dir / f"{args.session_id}_{name}.jsonl"


def start_vision(stack, mini, args, on_buzz):
    from vision import ReachyMiniSource, SeatMap, VisionService, WebcamSource, YoloPoseEstimator

    seats = SeatMap.load(args.seats, right_to_left=True)
    estimator = YoloPoseEstimator()
    use_robot_camera = mini is not None and args.vision_source != "webcam"
    source = ReachyMiniSource(mini) if use_robot_camera else WebcamSource(args.camera)
    try:
        service = VisionService(source, estimator, seats, on_buzz=on_buzz,
                                event_log=session_log_path(args, "vision_events"))
    except BaseException:
        source.close()
        raise
    stack.callback(service.stop)
    service.start()
    log.info("Vision started. Seats from camera left to right: %s", seats.seat_ids)
    return service


def run_integrated(args) -> None:
    from robot_motion import RobotMotion
    from speech import build_speech_service

    def connect_robot():
        from reachy_mini import ReachyMini

        options = {} if args.host is None else {
            "host": args.host, "connection_mode": "network",
        }
        return stack.enter_context(ReachyMini(**options))

    def start_speech():
        service = build_speech_service(mini=mini, on_answer=answers.put, review_inputs=True)
        stack.callback(service.stop)
        return service.start()

    buzzes, answers, commands = Queue(), Queue(), Queue()
    with ExitStack() as stack:
        mini = start_adapter("Reachy Mini", connect_robot)
        if mini is not None:
            from speech.tts import set_robot_volume

            set_robot_volume(mini)
        if not args.no_log:
            log.info("Session logs will be written to %s", args.log_dir)
        # Idle head motion would move the camera out of its calibrated position during buzzing.
        robot_log = session_log_path(args, "robot_events")
        robot = stack.enter_context(RobotMotion(mini=mini, dry_run=mini is None,
                                               idle_interval=float("inf"),
                                               event_log=str(robot_log) if robot_log else None))
        speech = start_adapter("Speech", start_speech)
        vision = start_adapter("Vision", lambda: start_vision(stack, mini, args, buzzes.put))
        preview = None
        if args.vision_preview and vision is not None:
            from vision.viz import VisionPreview

            preview = start_adapter("Vision preview", lambda: stack.enter_context(VisionPreview(vision)))

        ranking = ClimbRanking(Path(__file__).with_name("quizzy-climb.sqlite3"))
        stack.callback(ranking.close)
        seat_capacity = config.MAX_PLAYERS
        if vision is not None and 5 not in vision.seat_map.seat_ids:
            seat_capacity = 4

        def start_climb_window():
            from climb_window import ClimbWindow

            window = ClimbWindow(commands, ranking)
            stack.callback(window.close)
            return window

        climb_window = start_adapter("Game window", start_climb_window)
        game = create_game(speech=speech, vision=vision, robot=robot, buzzes=buzzes, answers=answers,
                           controller=partial(ClimbGame, ranking=ranking))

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
                operator.receive_answer(answer)
            if climb_window is not None:
                climb_window.pump(game)
            if preview is not None:
                preview.pump()

        ask_name = speech.ask_team_name if speech is not None and speech.listener is not None else None

        def start_operator_window():
            from operator_ui.operator_window import OperatorWindow

            window = OperatorWindow(commands=commands, help_text=CLIMB_COMMANDS, review_inputs=True)
            stack.callback(window.close)
            return window

        operator = ClimbConsole(game, on_tick=poll_adapters, ask_team_name=ask_name,
                                seat_capacity=seat_capacity)
        stack.callback(operator.cancel_introductions)
        window = None if args.operator_terminal else start_adapter("Operator window", start_operator_window)
        operator.introduce_players()
        operator.run(window, commands=commands)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyboard-only", action="store_true", help="run without hardware or audio")
    parser.add_argument("--seats", type=Path, default=Path(__file__).with_name("seats.json"),
                        help="path to the calibrated vision seat map")
    parser.add_argument("--host", help="Reachy Mini IP or hostname for a wireless connection")
    parser.add_argument("--operator-terminal", action="store_true", help="enter operator commands in the terminal")
    parser.add_argument("--vision-preview", action=argparse.BooleanOptionalAction, default=True,
                        help="show live seat and hand-raise detection")
    parser.add_argument("--camera", type=int, default=0, help="webcam index without Reachy Mini")
    parser.add_argument("--vision-source", choices=("auto", "webcam", "robot"), default="auto",
                        help="auto: robot camera if connected, else webcam (default). "
                             "webcam: force the laptop/--camera webcam even with a robot connected "
                             "(e.g. testing against a MuJoCo-simulated body with real vision).")
    parser.add_argument("--log-dir", type=Path, default=Path(__file__).with_name("logs"),
                        help="directory for this session's vision/robot event JSONL logs")
    parser.add_argument("--no-log", action="store_true", help="disable session event logging")
    args = parser.parse_args()
    args.session_id = time.strftime("%Y%m%d-%H%M%S")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    try:
        if args.keyboard_only:
            ClimbConsole(create_game(controller=ClimbGame)).run()
        else:
            run_integrated(args)
    except KeyboardInterrupt:
        print("\nGame console closed.")


if __name__ == "__main__":
    main()

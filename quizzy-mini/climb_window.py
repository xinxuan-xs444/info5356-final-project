"""Player-facing climbing game, question display, and local leaderboard."""

import math
import time
import tkinter as tk
from tkinter import ttk

from game.climb import STEPS
from game.game_controller import GameState

BG = "#102b29"
PANEL = "#173936"
SOLUTION_ROW = "#204540"
INK = "#f2f5e9"
MINT = "#a9dcc1"
ROUTE = "#edce82"
WARNING = "#ff6969"
POINTS = ((.06, .93), (.20, .59), (.35, .82), (.49, .41), (.64, .73), (.81, .18))
PEAKS = (
    ("EASY", "#59796c", "#48685c"),
    ("MEDIUM", "#668b80", "#4b7269"),
    ("HARD", "#7b9e94", "#537d76"),
)


def format_time(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


class ClimbWindow:
    def __init__(self, commands, ranking):
        self.commands = commands
        self.ranking = ranking
        self.root = tk.Tk()
        self.root.title("Quizzy Mini · Mountain Climb")
        self.root.geometry("1080x700")
        self.root.minsize(760, 600)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", lambda: self.commands.put("quit"))
        self._result = None
        self._rankings_revision = 0
        self._shown_solution = None
        self._step_labels = []
        self._draw_key = None
        self._height = self._from_height = self._target_height = 0.0
        self._animation_start = time.monotonic()
        try:
            self._build()
            self._refresh_ranking()
        except Exception:
            self.close()
            raise

    def _label(self, parent, text="", *, size=12, color=INK, bg=BG, bold=False, **options):
        return tk.Label(parent, text=text, bg=bg, fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"), **options)

    def _build(self):
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 12))
        rank = tk.Frame(body, bg=PANEL, width=200)
        self._rank_panel = rank
        rank.pack(side="left", fill="y")
        rank.pack_propagate(False)
        self._label(rank, "Rankings", size=23, bg=PANEL, bold=True).pack(
            fill="x", padx=10, pady=(16, 12)
        )
        rank_rows = tk.Frame(rank, bg=PANEL)
        rank_rows.pack(fill="both", expand=True, padx=(9, 5), pady=(0, 12))
        scrollbar = ttk.Scrollbar(rank_rows, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self._rank_canvas = tk.Canvas(rank_rows, bg=PANEL, highlightthickness=0,
                                      yscrollcommand=scrollbar.set)
        self._rank_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self._rank_canvas.yview)
        self._rank_cards = tk.Frame(self._rank_canvas, bg=PANEL)
        self._rank_cards_id = self._rank_canvas.create_window((0, 0), anchor="nw", window=self._rank_cards)
        self._rank_names = []
        self._rank_cards.bind("<Configure>", self._update_rank_scroll)
        self._rank_canvas.bind("<Configure>", self._resize_rank_cards)
        for widget in (self._rank_canvas, self._rank_cards):
            widget.bind("<MouseWheel>", self._scroll_ranks)

        center = tk.Frame(body, bg=BG)
        center.pack(side="left", fill="both", expand=True, padx=(14, 0))
        content = tk.Frame(center, bg=BG)
        content.place(relx=.5, rely=0, relwidth=.80, relheight=.94, anchor="n")
        content.columnconfigure(0, weight=3, uniform="header")
        content.columnconfigure(1, weight=2, uniform="header")
        content.rowconfigure(1, weight=1)
        self._header = self._label(content, "Team name", size=34, bold=True, bg=PANEL)
        self._header.grid(row=0, column=0, sticky="nsew", padx=(0, 5), ipady=7)
        self._timer = self._label(content, "0:00", size=40, bold=True, bg=PANEL)
        self._timer.grid(row=0, column=1, sticky="nsew", padx=(5, 0), ipady=7)
        content.bind("<Configure>", self._resize_header)

        self._mountain = tk.Canvas(content, bg="#204541", highlightthickness=0, height=1, width=1)
        self._mountain.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        self._mountain.bind("<Configure>", lambda event: setattr(self, "_draw_key", None))

        prompt = tk.Frame(self.root, bg=PANEL)
        prompt.pack(fill="x", padx=28, pady=(0, 10))
        self._question = self._label(prompt, size=30, bold=True, justify="center", bg=PANEL)
        self._question.pack(fill="x", padx=20, pady=(13, 4))
        self._hint = self._label(prompt, size=21, color=ROUTE, justify="center", bg=PANEL)
        self._build_solution_panel(prompt)
        self._hint.pack(fill="x", padx=20, pady=(0, 13))
        self._status = self._label(self.root, size=13, color=MINT)
        self._status.pack(fill="x", padx=24, pady=(0, 14))
        self.root.bind("<Configure>", self._resize_labels)

    def _build_solution_panel(self, prompt):
        self._solution = tk.Frame(prompt, bg=PANEL)
        header = tk.Frame(self._solution, bg=PANEL)
        header.pack(fill="x", pady=(0, 8))
        self._label(header, "Worked solution", size=20, bg=PANEL, bold=True).pack(side="left")
        self._solution_answer = self._label(header, size=17, color=ROUTE, bold=True)
        self._solution_answer.pack(side="right", ipadx=10, ipady=3)
        self._solution_steps = tk.Frame(self._solution, bg=PANEL)
        self._solution_steps.pack(fill="x")

    def _resize_header(self, event):
        compact = event.width < 440
        self._header.configure(wraplength=max(1, int(event.width * .6) - 32),
                               font=("Segoe UI", 25 if compact else 34, "bold"))
        self._timer.configure(font=("Segoe UI", 32 if compact else 40, "bold"))

    def _resize_labels(self, event):
        if event.widget is self.root:
            self._rank_panel.configure(width=max(218, int(event.width * .19)))
            for label in (self._question, self._hint, self._status):
                label.configure(wraplength=max(1, event.width - 104))
            for label in self._step_labels:
                label.configure(wraplength=max(1, event.width - 164),
                                font=("Segoe UI", 14 if event.width < 900 else 17))

    def _resize_rank_cards(self, event):
        self._rank_canvas.itemconfigure(self._rank_cards_id, width=event.width)
        for name in self._rank_names:
            name.configure(wraplength=max(60, event.width - 106))

    def _update_rank_scroll(self, event):
        self._rank_canvas.configure(scrollregion=self._rank_canvas.bbox("all"))

    def _scroll_ranks(self, event):
        self._rank_canvas.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def _refresh_ranking(self):
        for card in self._rank_cards.winfo_children():
            card.destroy()
        self._rank_names.clear()
        rows = self.ranking.top()
        if not rows:
            self._label(self._rank_cards, "No results yet.", bg=PANEL, color=MINT).pack(pady=8)
        for climb in rows:
            card = tk.Frame(self._rank_cards, bg=BG, highlightbackground="#587b70", highlightthickness=1)
            card.pack(fill="x", padx=(0, 3), pady=(0, 8))
            card.columnconfigure(1, weight=1)

            badge = self._label(card, f"#{climb.rank}", size=11, color=ROUTE, bold=True)
            badge.grid(row=0, column=0, sticky="nw", padx=(6, 3), pady=(7, 0))
            name = self._label(card, climb.team, size=14, bold=True, justify="left", anchor="w",
                               wraplength=max(60, self._rank_canvas.winfo_width() - 106))
            name.grid(row=0, column=1, sticky="nw", pady=(5, 0))
            self._rank_names.append(name)
            elapsed = self._label(card, format_time(climb.seconds), size=14, bold=True)
            elapsed.grid(row=0, column=2, sticky="ne", padx=(2, 7), pady=(5, 0))
            count = self._label(card, f"{climb.correct_answers}/{len(STEPS)} correct", size=11, color=MINT)
            count.grid(row=1, column=1, columnspan=2, sticky="w", pady=(1, 7))
            for widget in (card, badge, name, elapsed, count):
                widget.bind("<MouseWheel>", self._scroll_ranks)

    def _show_prompt(self, game):
        solution = game.worked_solution
        if solution is not None:
            if solution is not self._shown_solution:
                self._question.pack_forget()
                self._hint.pack_forget()
                self._render_solution(solution)
                self._solution.pack(fill="x", padx=20, pady=12)
                self._shown_solution = solution
            return

        if self._shown_solution is not None:
            self._solution.pack_forget()
            self._question.pack(fill="x", padx=20, pady=(13, 4))
            self._shown_solution = None
        self._question.configure(text=game.round.question["question"] if game.round else "")
        hint = game.round.question["hint"] if game.round and game.retry else ""
        self._hint.configure(text=f"Hint: {hint}" if hint else "")
        if hint and not self._hint.winfo_manager():
            self._hint.pack(fill="x", padx=20, pady=(0, 13))
        elif not hint and self._hint.winfo_manager():
            self._hint.pack_forget()

    def _render_solution(self, solution):
        self._solution_answer.configure(text=f"Answer   {solution.answer}")
        width = self.root.winfo_width()
        step_size = 14 if width < 900 else 17
        for row in self._solution_steps.winfo_children():
            row.destroy()
        self._step_labels.clear()
        for index, step in enumerate(solution.steps, 1):
            row = tk.Frame(self._solution_steps, bg=SOLUTION_ROW)
            row.pack(fill="x", pady=(0, 4))
            self._label(row, f"{index:02}", size=13, color=MINT, bg=SOLUTION_ROW, bold=True).pack(
                side="left", anchor="n", padx=(10, 12), pady=3
            )
            label = self._label(row, step, size=step_size, bg=SOLUTION_ROW, anchor="w", justify="left",
                                wraplength=max(1, width - 164))
            label.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=3)
            self._step_labels.append(label)

    def pump(self, game):
        now = time.monotonic()
        remaining = game.remaining_game_time()
        warning = game.result is None and game.game_deadline is not None and remaining <= 15
        timer_color = WARNING if warning and int(now * 2) % 2 == 0 else INK
        team = game.heard_team_name or game.team_name or "Team name"
        self._header.configure(text=team)
        self._timer.configure(text=format_time(game.elapsed_time()), fg=timer_color)
        self._show_prompt(game)
        status = {
            GameState.INTRODUCE: ("Team name awaiting confirmation." if game.heard_team_name
                                  else "Get your team name ready."),
            GameState.OPENING: "Listen to the game introduction.",
            GameState.ASK: "Listen to the question.",
            GameState.BUZZ_OPEN: "Raise your hand to answer.",
            GameState.CALL: "Quizzy is calling on your team.",
            GameState.JUDGE: "Say your answer.",
            GameState.REVIEW: "Waiting for the operator to confirm your answer.",
            GameState.HINT_THINK: "Listen to the hint.",
            GameState.SOLUTION: "Listen to the worked solution." if game.explaining_solution else "",
            GameState.END: "",
        }.get(game.state, "")
        if game.phase_deadline is not None and game.state in (
            GameState.BUZZ_OPEN, GameState.CALL, GameState.JUDGE, GameState.REVIEW
        ):
            clock = game.timer_now()
            seconds = max(0, math.ceil(min(game.phase_deadline, game.game_deadline) - clock))
            status += f"   {seconds} s left"
        self._status.configure(text="Paused" if game.paused_at is not None else status)
        if game.result is not self._result or game.rankings_revision != self._rankings_revision:
            self._result = game.result
            self._rankings_revision = game.rankings_revision
            self._refresh_ranking()

        if game.progress != self._target_height:
            self._from_height = self._height if game.progress else 0.0
            self._target_height = game.progress
            self._animation_start = now
        mix = min(1.0, (now - self._animation_start) / .72)
        self._height = self._from_height + (self._target_height - self._from_height) * (1 - (1 - mix) ** 2)
        canvas = self._mountain
        size = (canvas.winfo_width(), canvas.winfo_height())
        key = (*size, round(self._height, 3), game.progress, game.result, mix >= 1)
        if key != self._draw_key:
            self._draw_key = key
            self._draw(*size, game.progress, game.result, mix)
        self.root.update()

    def _draw(self, w, h, progress, result, motion):
        if min(w, h) < 10:
            return
        cv = self._mountain
        cv.delete("all")
        points = [(x * w, y * h) for x, y in POINTS]
        outline = points + [(.98 * w, .95 * h)]
        cv.create_oval(.21 * w, .14 * h, .29 * w, .25 * h, fill="#dfc789", outline="")
        for index, (label, face, shade) in enumerate(PEAKS):
            left, summit, right = outline[2 * index:2 * index + 3]
            lx, ly = left
            px, py = summit
            rx, ry = right
            cv.create_polygon(lx, ly, px, py, rx, ry, rx + .05 * w, h, lx - .07 * w, h,
                              fill=face, outline="")
            cv.create_polygon(px, py, rx, ry, rx + .05 * w, h, px - .025 * w, h,
                              fill=shade, outline="")
            if index:
                cv.create_polygon(px - .04 * w, py + .11 * h, px, py, px + .04 * w, py + .11 * h,
                                  px + .01 * w, py + .08 * h, px - .01 * w, py + .12 * h,
                                  fill="#d2e4da", outline="")
            cv.create_text(px, py + .16 * h, text=label, fill=INK, font=("Segoe UI", 10, "bold"))

        cv.create_line(*(value for point in points for value in point), fill="#b0c8b6",
                       width=3, dash=(4, 5))
        step = min(len(points) - 2, int(self._height))
        fraction = self._height - step
        x, y = (start + (end - start) * fraction for start, end in zip(points[step], points[step + 1]))
        if self._height > 0:
            climbed = points[:int(self._height) + 1] + [(x, y)]
            cv.create_line(*(value for point in climbed for value in point), fill=ROUTE, width=3)
        for index, (px, py) in enumerate(points):
            color = ROUTE if index <= self._height else MINT
            cv.create_oval(px - 4, py - 4, px + 4, py + 4, fill=color, outline=BG, width=2)

        self._draw_climber(cv, x, y, motion)
        if result and motion >= 1:
            self._draw_result(cv, w, h, progress, result)
        elif not result:
            cv.create_text(.04 * w, .07 * h, anchor="nw", text=f"{progress}/{len(STEPS)} correct",
                           fill=INK, font=("Segoe UI", 13, "bold"))

    def _draw_climber(self, cv, x, y, motion):
        stride = math.sin(motion * 6 * math.pi) if motion < 1 else 0
        cy = y - 2 - 2 * abs(stride)
        cv.create_oval(x - 6, cy - 32, x + 6, cy - 20, fill="#efbe96", outline=BG, width=2)
        cv.create_line(x, cy - 20, x, cy - 10, fill="#f9a35b", width=5, capstyle="round")
        cv.create_line(x - 6, cy - 16 + 5 * stride, x, cy - 16, x + 7, cy - 19 - 5 * stride,
                       fill="#f9a35b", width=4, capstyle="round")
        cv.create_line(x - 5 + 5 * stride, y - 2, x, cy - 10, x + 6 - 5 * stride, y - 2,
                       fill="#f9a35b", width=5, capstyle="round")

    def _draw_result(self, cv, w, h, progress, result):
        height = min(225, .67 * h, max(100, .45 * h))
        cx = .50 * w
        top = (h - height) / 2
        cv.create_rectangle(.18 * w, top, .82 * w, top + height, fill=BG, outline=MINT, width=2,
                            tags="result_card")
        title = "Summit reached!" if result.completed else "Time’s up"
        cv.create_text(cx, top + .20 * height, text=title, fill=ROUTE if result.completed else WARNING,
                       font=("Segoe UI", min(19, int(height * .16)), "bold"))
        cv.create_text(cx, top + .53 * height, text=format_time(result.seconds),
                       fill=INK, font=("Segoe UI", min(32, int(height * .25)), "bold"))
        rank = f"Rank #{result.rank}   ·   " if result.rank is not None else ""
        cv.create_text(cx, top + .82 * height, text=f"{rank}{progress}/{len(STEPS)} correct",
                       fill=MINT, font=("Segoe UI", min(14, int(height * .115)), "bold"))

    def close(self):
        self.root.destroy()

"""Builds the Week 3 LinkedIn carousel: outputs/event_tracking_carousel.pdf (10 pages, 1080 x 1350, 4:5).

Same look as the Week 1 and Week 2 carousels: navy bookends, blue/orange, big statements,
progress bar. Every number on it comes from post_notes.md (testing, not live traffic).
Run:  python make_carousel.py [preview_dir]
"""
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Ellipse, FancyArrowPatch, FancyBboxPatch

OUT = Path("outputs")
SURFACE, INK, INK2, INK3, RULE = "#fcfcfb", "#0b0b0b", "#52514e", "#8a8984", "#e8e7e3"
NAVY, NAVY2, BLUE_DK, BLUE, ORANGE = "#0d366b", "#163f77", "#184f95", "#3987e5", "#eb6834"
TINT_BLUE, TINT_ORANGE, MIST, GREEN = "#eef4fc", "#fdf0ea", "#b9cbe6", "#1e8e3e"
REPO = "github.com/danish13-stack/martech-event-tracking"
ASPECT = 7.2 / 9  # figure width / height: keeps circles round in figure coordinates

mpl.rcParams.update({"font.family": ["Segoe UI", "Segoe UI Symbol", "DejaVu Sans"], "text.color": INK,
                     "figure.facecolor": SURFACE, "savefig.facecolor": SURFACE, "pdf.fonttype": 42})


# ---------------------------------------------------------------- building blocks (as in Week 2)
def rect(fig, x, y, w, h, color, r=0.0, z=0, edge="none", lw=0, ls="solid"):
    style = f"round,pad=0,rounding_size={r}" if r else "square,pad=0"
    fig.patches.append(FancyBboxPatch((x, y), w, h, boxstyle=style, transform=fig.transFigure,
                                      facecolor=color, edgecolor=edge, linewidth=lw, linestyle=ls, zorder=z))


def circle(fig, cx, cy, r, color, z=1):
    fig.patches.append(Ellipse((cx, cy), 2 * r, 2 * r * ASPECT, transform=fig.transFigure,
                               facecolor=color, edgecolor="none", zorder=z))


def arrow(fig, x0, y0, x1, y1, color=INK3):
    fig.patches.append(FancyArrowPatch((x0, y0), (x1, y1), transform=fig.transFigure, color=color,
                                       arrowstyle="-|>,head_width=6,head_length=8", lw=2.5))


def dark(fig):
    rect(fig, 0, 0, 1, 1, NAVY, z=-10)


def pill(fig, text, x, y, fill, ink="white", size=11):
    t = fig.text(x + 0.018, y, text.upper(), fontsize=size, fontweight="bold", color=ink, va="center")
    fig.canvas.draw()
    bb = t.get_window_extent().transformed(fig.transFigure.inverted())
    rect(fig, x, y - 0.019, bb.width + 0.036, 0.038, fill, r=0.019, z=-1)


def big_index(fig, text, color):
    fig.text(0.95, 0.985, text, fontsize=150, fontweight="bold", color=color, ha="right", va="top", zorder=-5)


def title(fig, text, y=0.83, size=34, color=INK):
    fig.text(0.08, y, text, fontsize=size, fontweight="bold", va="top", linespacing=1.12, color=color)


def body(fig, text, y, size=16, color=INK2, x=0.08, weight="normal", ha="left"):
    fig.text(x, y, text, fontsize=size, color=color, va="top", linespacing=1.45, fontweight=weight, ha=ha)


def progress(fig, n, total, on_dark=False):
    gap, x0, x1, y = 0.006, 0.08, 0.92, 0.035
    w = (x1 - x0 - gap * (total - 1)) / total
    for i in range(total):
        done = i < n
        col = (ORANGE if done else "#2b4f86") if on_dark else (BLUE_DK if done else RULE)
        rect(fig, x0 + i * (w + gap), y, w, 0.006, col, r=0.003)
    fig.text(0.92, 0.065, f"{n}/{total}", ha="right", va="center", fontsize=10,
             color=MIST if on_dark else INK3)


def badge(fig, cx, cy, ok, r=0.024, z=2):
    circle(fig, cx, cy, r, GREEN if ok else ORANGE, z=z)
    fig.text(cx, cy, "✓" if ok else "✕", fontsize=r * 700, fontweight="bold", color="white",
             ha="center", va="center", zorder=z + 1)


def numbered(fig, i, x, y, col=BLUE_DK):
    circle(fig, x, y, 0.036, col)
    fig.text(x, y, str(i), fontsize=22, fontweight="bold", color="white", ha="center", va="center", zorder=3)


def example(fig, text, y, h=0.105, on_dark=False):
    """An everyday comparison, so the idea lands without any tracking jargon."""
    accent = ORANGE if on_dark else BLUE_DK
    rect(fig, 0.08, y, 0.84, h, NAVY2 if on_dark else TINT_BLUE, r=0.018)
    rect(fig, 0.08, y, 0.014, h, accent, r=0.006)
    fig.text(0.12, y + h - 0.022, "IN REAL LIFE", fontsize=11, fontweight="bold", color=accent, va="center")
    fig.text(0.12, y + h - 0.038, text, fontsize=14.5, color="white" if on_dark else INK, va="top",
             linespacing=1.3)


# ---------------------------------------------------------------- slides
def cover(fig):
    """The hook: the wrong assumption, the surprise, and a picture of the missing event."""
    dark(fig)
    pill(fig, "\"Paste the tracking snippet. Done.\"", 0.08, 0.90, ORANGE)
    fig.text(0.08, 0.845, "Then my most\nimportant click\nvanished.", fontsize=54, fontweight="bold",
             color="white", va="top", linespacing=1.02)
    # three events of one visit: the middle one never arrived
    w, gap, y, h = 0.26, 0.03, 0.315, 0.19
    tiles = [("Visited\nmy site", True), ("Clicked\na project", False), ("Opened the\ncalculator", True)]
    for i, (label, arrived) in enumerate(tiles):
        x = 0.08 + i * (w + gap)
        if arrived:
            rect(fig, x, y, w, h, BLUE, r=0.02)
        else:
            rect(fig, x, y, w, h, NAVY, r=0.02, edge=ORANGE, lw=2.5, ls=(0, (4, 3)))
        fig.text(x + w / 2, y + h * 0.66, "✓" if arrived else "?", fontsize=40, fontweight="bold",
                 color="white" if arrived else ORANGE, ha="center", va="center")
        fig.text(x + w / 2, y + 0.06, label, fontsize=14, fontweight="bold", ha="center", va="center",
                 color="white" if arrived else ORANGE, linespacing=1.15)
    body(fig, "No error. No warning. Just gone.", 0.28, size=19, color="white", weight="bold")
    rect(fig, 0.08, 0.085, 0.25, 0.05, "white", r=0.025)
    fig.text(0.205, 0.11, "Swipe  →", fontsize=15, fontweight="bold", color=NAVY, ha="center", va="center")


def problem(fig):
    pill(fig, "The problem", 0.08, 0.90, BLUE_DK)
    title(fig, "One action.\nThree names.", size=40)
    body(fig, "You sign up on a food delivery app. The app, website\nand email teams each log it their own way:",
         0.695, size=15.5)
    names = ["\"Sign Up\"", "\"signup_complete\"", "\"user_registered\""]
    for i, name in enumerate(names):
        y = 0.535 - i * 0.09
        rect(fig, 0.08, y, 0.52, 0.068, TINT_ORANGE, r=0.014)
        fig.text(0.34, y + 0.034, name, fontsize=17, fontweight="bold", color=ORANGE, ha="center", va="center")
        arrow(fig, 0.62, y + 0.034, 0.7, y + 0.034)
        fig.text(0.72, y + 0.034, f"row {i + 1}", fontsize=16, fontweight="bold", color=INK2, va="center")
    rect(fig, 0.08, 0.215, 0.84, 0.085, TINT_BLUE, r=0.016)
    fig.text(0.5, 0.2575, "3 rows in the dashboard.  1 real sign-up.", fontsize=18, fontweight="bold",
             color=BLUE_DK, ha="center", va="center")
    example(fig, "Three cashiers each write up the same bill.\nThe owner thinks sales tripled.", 0.085)


def built(fig):
    pill(fig, "What I built", 0.08, 0.90, BLUE_DK)
    title(fig, "A mini Segment,\nfrom scratch")
    steps = [("Tracking plan", "The guest list: only these 8 events get in."),
             ("Tracking script", "Like the Mixpanel snippet: notes every click."),
             ("Server", "The bouncer: checks each event against the list."),
             ("Dashboard", "Like a Mixpanel report: who came, from where.")]
    ys = [0.665, 0.555, 0.445, 0.275]  # extra room after step 3 for the server's two exits
    for i, ((head, sub), y) in enumerate(zip(steps, ys)):
        numbered(fig, i + 1, 0.115, y - 0.028)
        fig.text(0.19, y + 0.002, head, fontsize=19, fontweight="bold", va="top")
        fig.text(0.19, y - 0.04, sub, fontsize=14.5, color=INK2, va="top")
    # the server's two exits, under step 3
    rect(fig, 0.19, 0.318, 0.33, 0.05, TINT_BLUE, r=0.012)
    fig.text(0.355, 0.343, "✓ accepted → stored", fontsize=13.5, fontweight="bold", color=BLUE_DK,
             ha="center", va="center")
    rect(fig, 0.54, 0.318, 0.38, 0.05, TINT_ORANGE, r=0.012)
    fig.text(0.73, 0.343, "✕ rejected → with a reason", fontsize=13.5, fontweight="bold", color=ORANGE,
             ha="center", va="center")
    rect(fig, 0.08, 0.1, 0.84, 0.085, TINT_BLUE, r=0.018)
    fig.text(0.5, 0.1425, "No Google Analytics, no Mixpanel. Built it myself.", fontsize=17, fontweight="bold",
             color=BLUE_DK, ha="center", va="center")


def plan(fig):
    pill(fig, "The plan", 0.08, 0.90, BLUE_DK)
    title(fig, "The tracking plan\nis a product spec")
    body(fig, "8 events, all named \"Object Action\":", 0.675, size=15.5)
    chips = ["Page Viewed", "Calculator Opened", "Notebook Clicked", "Contact Clicked"]
    for i, chip in enumerate(chips):
        x, y = 0.08 + (i % 2) * 0.43, 0.585 - (i // 2) * 0.075
        rect(fig, x, y, 0.41, 0.058, TINT_BLUE, r=0.014)
        fig.text(x + 0.205, y + 0.029, chip, fontsize=15.5, fontweight="bold", color=BLUE_DK,
                 ha="center", va="center")
    fig.text(0.08, 0.455, "What I chose NOT to track", fontsize=18, fontweight="bold", va="center")
    skipped = [("Every slider move", "about 50 events a visit, no decision"),
               ("Scroll depth", "nothing I'd do differently"),
               ("\"Session Started\"", "worked out later, not fired")]
    for i, (head, why) in enumerate(skipped):
        y = 0.385 - i * 0.075
        badge(fig, 0.105, y, False, r=0.02)
        fig.text(0.145, y, head, fontsize=16, fontweight="bold", va="center")
        fig.text(0.92, y, why, fontsize=13, color=INK3, va="center", ha="right")
    example(fig, "A restaurant menu. If a dish isn't on it, the kitchen\ndoesn't cook it, however often people ask.",
            0.085)


def reject(fig):
    pill(fig, "In testing", 0.08, 0.90, BLUE_DK)
    title(fig, "Reject at the door.\nDon't clean later.")
    stats = [("13", "fired", NAVY), ("10", "accepted", BLUE), ("3", "rejected", ORANGE), ("0", "lost", GREEN)]
    for i, (n, label, col) in enumerate(stats):
        x = 0.08 + i * 0.215
        fig.text(x, 0.64, n, fontsize=42, fontweight="bold", color=col, va="center")
        fig.text(x, 0.585, label, fontsize=14, color=INK2, va="center")
    cards = [("\"Sign Up\"", "not in the tracking plan"),
             ("sample_size = \"1,200\"", "expected a number, got text"),
             ("Notebook Clicked", "destination is required")]
    for i, (what, why) in enumerate(cards):
        y = 0.455 - i * 0.105
        rect(fig, 0.08, y - 0.04, 0.84, 0.085, TINT_ORANGE, r=0.016)
        rect(fig, 0.08, y - 0.04, 0.014, 0.085, ORANGE, r=0.006)
        fig.text(0.12, y + 0.016, what, fontsize=16.5, fontweight="bold", va="center")
        fig.text(0.12, y - 0.018, why, fontsize=14, color=ORANGE, va="center", fontweight="bold")
    example(fig, "A sign-up form that says \"Enter a valid phone number\"\ninstead of quietly saving junk.", 0.085)


def lesson_click(fig):
    dark(fig)
    big_index(fig, "01", NAVY2)
    pill(fig, "Lesson 1", 0.08, 0.90, ORANGE)
    title(fig, "The click that leaves\nyour page vanishes first", color="white", size=31)
    body(fig, "My visitor clicked through to my calculator.\nThat click never arrived.", 0.685, size=16,
         color=MIST)
    lanes = [("Sent as the page closes", "lost", False), ("Sent the moment they click", "3 of 3 arrived", True)]
    for i, (how, result, ok) in enumerate(lanes):
        y = 0.52 - i * 0.14
        rect(fig, 0.08, y - 0.05, 0.84, 0.11, NAVY2, r=0.02)
        rect(fig, 0.08, y - 0.05, 0.022, 0.11, GREEN if ok else ORANGE, r=0.008)
        fig.text(0.13, y + 0.018, how, fontsize=17, fontweight="bold", color="white", va="center")
        fig.text(0.13, y - 0.022, result, fontsize=15, fontweight="bold", va="center",
                 color="#7fd39a" if ok else ORANGE)
        badge(fig, 0.86, y + 0.005, ok, r=0.026)
    example(fig, "A \"Buy on Amazon\" button on a review site. The visitor\nleaves before the click is saved.",
            0.2, on_dark=True)
    rect(fig, 0.08, 0.1, 0.84, 0.075, NAVY2, r=0.016)
    fig.text(0.11, 0.1375, "Fix: send it on click, not on page exit.", fontsize=15.5,
             fontweight="bold", color="white", va="center")


def lesson_button(fig):
    big_index(fig, "02", TINT_BLUE)
    pill(fig, "Lesson 2", 0.08, 0.90, BLUE_DK)
    title(fig, "My calculator has no\n\"Calculate\" button")
    body(fig, "Like a bank's EMI calculator: it opens with a sample\nloan already filled in. Opening it isn't using it.",
         0.675, size=16)
    rows = [("Naive tracking", "Every visitor \"calculates\"\non page load, before touching it", False),
            ("My rule", "Count it only when the visitor\nchanges an input", True)]
    for i, (head, sub, ok) in enumerate(rows):
        y = 0.495 - i * 0.16
        rect(fig, 0.08, y - 0.065, 0.84, 0.13, TINT_BLUE if ok else TINT_ORANGE, r=0.018)
        badge(fig, 0.13, y, ok, r=0.028)
        fig.text(0.19, y + 0.03, head, fontsize=18, fontweight="bold", va="center",
                 color=GREEN if ok else ORANGE)
        fig.text(0.19, y - 0.022, sub, fontsize=14.5, color=INK, va="center", linespacing=1.3)
    rect(fig, 0.08, 0.1, 0.84, 0.085, NAVY, r=0.018)
    fig.text(0.5, 0.1425, "Ask: which action actually shows intent?", fontsize=17, fontweight="bold",
             color="white", ha="center", va="center")


def lesson_identity(fig):
    dark(fig)
    big_index(fig, "03", NAVY2)
    pill(fig, "Lesson 3", 0.08, 0.90, ORANGE)
    title(fig, "One person,\nthree websites", color="white")
    sites = [("Portfolio", "my website"), ("Calculator", "separate app"), ("GitHub", "the code")]
    w, gap, y, h = 0.24, 0.06, 0.53, 0.12
    for i, (site, how) in enumerate(sites):
        x = 0.08 + i * (w + gap)
        rect(fig, x, y, w, h, BLUE, r=0.018)
        fig.text(x + w / 2, y + 0.075, site, fontsize=16, fontweight="bold", color="white", ha="center",
                 va="center")
        fig.text(x + w / 2, y + 0.035, how, fontsize=13, color=TINT_BLUE, ha="center", va="center")
        if i < 2:
            arrow(fig, x + w + 0.008, y + h / 2, x + w + gap - 0.008, y + h / 2, color=MIST)
    fig.text(0.5, 0.48, "= 1 visitor, 1 visit", fontsize=22, fontweight="bold", color="white", ha="center",
             va="center")
    rect(fig, 0.08, 0.225, 0.84, 0.17, NAVY2, r=0.02)
    rect(fig, 0.08, 0.225, 0.022, 0.17, ORANGE, r=0.008)
    fig.text(0.13, 0.35, "The trap", fontsize=15, fontweight="bold", color=ORANGE, va="center")
    fig.text(0.13, 0.285, "The visitor ID rides along in the link, like a\nmovie ticket's QR code. Forward it, and everyone\n"
             "who opens it becomes the same \"person\".", fontsize=14.5, color="white",
             va="center", linespacing=1.35)
    rect(fig, 0.08, 0.1, 0.84, 0.075, NAVY2, r=0.016)
    fig.text(0.11, 0.1375, "Fix: the link ID expires in 2 minutes, like an OTP.", fontsize=15.5,
             fontweight="bold", color="white", va="center")


def plot_twist(fig):
    pill(fig, "Plot twist", 0.08, 0.90, ORANGE)
    title(fig, "My calculator\nfalls asleep")
    body(fig, "Free hosting naps when nobody visits. Like a shop with its\nshutter down, new visitors meet this first:",
         0.675, size=15.5)
    steps = [("Page Viewed", "tracked", True), ("\"Zzzz… wake it up?\"", "invisible to tracking", False),
             ("Calculator Opened", "tracked", True)]
    for i, (name, note, seen) in enumerate(steps):
        y = 0.52 - i * 0.12
        if seen:
            rect(fig, 0.08, y - 0.04, 0.84, 0.08, TINT_BLUE, r=0.016)
        else:
            rect(fig, 0.08, y - 0.04, 0.84, 0.08, SURFACE, r=0.016, edge=ORANGE, lw=2.5, ls=(0, (4, 3)))
        fig.text(0.115, y, name, fontsize=17, fontweight="bold", va="center", color=INK if seen else ORANGE)
        fig.text(0.89, y, note, fontsize=13.5, va="center", ha="right", color=BLUE_DK if seen else ORANGE,
                 fontweight="bold")
        if i < 2:
            arrow(fig, 0.5, y - 0.043, 0.5, y - 0.077)
    rect(fig, 0.08, 0.1, 0.84, 0.115, TINT_ORANGE, r=0.018)
    fig.text(0.5, 0.1575, "Some of my \"drop-off\" isn't lost interest.\nIt's a wall my tracking can't see.",
             fontsize=16, fontweight="bold", color=ORANGE, ha="center", va="center", linespacing=1.35)


def cta(fig):
    dark(fig)
    pill(fig, "The PM calls", 0.08, 0.90, ORANGE)
    calls = [("Choose what NOT to track", "A short menu, cooked well"),
             ("Reject bad data at the door", "Like \"Enter a valid phone number\""),
             ("Send clicks on click", "Not as the door shuts behind them")]
    for i, (head, sub) in enumerate(calls):
        y = 0.80 - i * 0.115
        numbered(fig, i + 1, 0.115, y - 0.028, col=ORANGE)
        fig.text(0.19, y + 0.002, head, fontsize=19, fontweight="bold", va="top", color="white")
        fig.text(0.19, y - 0.04, sub, fontsize=14.5, color=MIST, va="top")
    body(fig, "Code, tracking plan and setup guide:", 0.43, size=16, color=MIST)
    rect(fig, 0.08, 0.31, 0.84, 0.09, "white", r=0.02)
    fig.text(0.5, 0.355, REPO, fontsize=15, fontweight="bold", color=NAVY, ha="center", va="center")
    fig.text(0.08, 0.24, "Next week: which post\nreally drove the click?", fontsize=24,
             fontweight="bold", color=ORANGE, va="top", linespacing=1.15)


for f in (cover, lesson_click, lesson_identity, cta):
    f.on_dark = True

# 10 pages: hook → problem → what I built → the plan → reject at the door → 3 lessons → plot twist → PM calls
ORDER = [cover, problem, built, plan, reject, lesson_click, lesson_button, lesson_identity, plot_twist, cta]

if __name__ == "__main__":
    import sys
    preview = Path(sys.argv[1]) if len(sys.argv) > 1 else None   # optional: folder for per-page PNG previews
    OUT.mkdir(exist_ok=True)
    pdf_path = OUT / "event_tracking_carousel.pdf"
    with PdfPages(pdf_path) as pdf:
        for n, draw in enumerate(ORDER, 1):
            fig = plt.figure(figsize=(7.2, 9), dpi=150)
            draw(fig)
            progress(fig, n, len(ORDER), on_dark=getattr(draw, "on_dark", False))
            pdf.savefig(fig, dpi=150)
            if preview:
                preview.mkdir(parents=True, exist_ok=True)
                fig.savefig(preview / f"{n:02d}.png")
            plt.close(fig)
    print(f"wrote {pdf_path} ({len(ORDER)} pages)")

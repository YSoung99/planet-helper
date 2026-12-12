"""Session EXP goal and hunting-time break reminder: pure logic, no Qt."""
import re

BREAK_CHOICES = (0, 30, 50, 60, 90)  # minutes of hunting time; 0 = off
MAX_GOAL = 10**13


def parse_goal(text):
    """'3억', '5000만', '3억 5000만', '1.5억', '3,000,000,00' -> int EXP, or None when invalid."""
    s = re.sub(r'[\s,]', '', str(text or ''))
    if not s:
        return None
    # The optional unit groups also cover an unadorned integer. Keep the
    # integer path exact and treat oversized pasted numbers as invalid input.
    m = re.fullmatch(r'(?:(\d+(?:\.\d+)?)억)?(?:(\d+(?:\.\d+)?)만)?(\d+)?', s)
    if not m:
        return None
    eok, man, rest = m.groups()
    try:
        value = int(rest or 0)
        if eok or man:
            value = round(float(eok or 0) * 10**8 + float(man or 0) * 10**4 + value)
    except (ValueError, OverflowError):
        return None
    return value if 0 < value <= MAX_GOAL else None


def format_goal(value):
    """300000000 -> '3억', 350000000 -> '3.5억', 50000000 -> '5000만'."""
    if value >= 10**8:
        eok = f'{value / 1e8:.2f}'.rstrip('0').rstrip('.')
        return f'{eok}억'
    if value >= 10**4:
        return f'{value / 1e4:,.0f}만'
    return f'{value:,}'


def goal_percent(gained, goal):
    return max(0, int(gained * 100 // goal))


def goal_chip_text(gained, goal):
    if gained >= goal:
        return '목표 달성 ✓'
    return f'목표 {format_goal(goal)} · {goal_percent(gained, goal)}%'


class GoalAlerts:
    """Tracks the goal/break state per measurement (session_id) and returns notices to show once."""

    def __init__(self, default_goal=None, break_minutes=0):
        self.default_goal = default_goal
        self.break_minutes = break_minutes
        self.goal = default_goal
        self.sid = None
        self.had_data = False
        self.goal_fired = False
        self.breaks_done = 0

    def set_goal(self, goal, gained):
        self.goal = goal
        self.goal_fired = bool(goal) and gained >= goal  # raising a met goal's target re-arms; lowering never fires late

    def set_break(self, minutes, hunted):
        self.break_minutes = minutes
        self.breaks_done = int(hunted // (minutes * 60)) if minutes else 0

    def update(self, sid, has_data, gained, hunted, live):
        """Called every tick. `live` = measuring a fresh (not restored) session. Returns notice strings."""
        if sid != self.sid:
            # A goal set before any data was measured carries into the next measurement.
            if self.sid is not None and self.had_data:
                self.goal = self.default_goal
            self.sid = sid
            # Whatever was already reached or elapsed (restored records, update hand-off) never fires again.
            self.goal_fired = bool(self.goal) and gained >= self.goal
            self.breaks_done = int(hunted // (self.break_minutes * 60)) if self.break_minutes else 0
        self.had_data = has_data
        notices = []
        if self.goal and live and not self.goal_fired and gained >= self.goal:
            self.goal_fired = True
            notices.append(f'목표 {format_goal(self.goal)} EXP 달성!')
        if self.break_minutes and live:
            count = int(hunted // (self.break_minutes * 60))
            if count > self.breaks_done:
                self.breaks_done = count
                notices.append(f'사냥 {count * self.break_minutes}분 · 잠깐 쉬어갈까요?')
        return notices


def goal_chip_text_short(gained, goal):
    """Compact-window variant: the target is left to the tooltip so the chips row keeps its width."""
    return '목표 ✓' if gained >= goal else f'목표 {goal_percent(gained, goal)}%'

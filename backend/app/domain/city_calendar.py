"""Names the days around now, so that nobody has to count them.

Banks here rest on Friday and Saturday, and on holidays that their notices announce. Customers
ask about "tomorrow" or "the day after". A language model is poor at counting days, so code
does it. Which days are working days is not decided here: it stands in each bank's documents.
"""

from datetime import datetime, timedelta

_NAMES = {-1: "Yesterday", 0: "Today", 1: "Tomorrow", 2: "The day after tomorrow"}
DAYS_AHEAD = 8  # reaches past a weekend and the whole week after it


def days_around(now: datetime) -> str:
    """One line a day, from yesterday on, each with its weekday and its date."""
    lines = []
    for ahead in range(-1, DAYS_AHEAD + 1):
        day = now + timedelta(days=ahead)
        name = _NAMES.get(ahead, f"In {ahead} days")
        lines.append(f"{name}: {day:%A} {day.day} {day:%B %Y}")
    return "\n".join(lines)

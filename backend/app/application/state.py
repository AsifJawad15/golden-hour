"""The working memory of a case, kept in the database so any restart can pick it up.

The workflow is a loop over facts, not a script: each time something happens it looks at
the current facts and works out what is still missing. This is the little it must remember
between two looks.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields
from typing import Any


@dataclass(slots=True)
class CaseState:
    """What a case must remember between two looks."""

    disputed: list[str] = field(default_factory=list)  # transfers the theft consists of
    duplicate_of: str | None = None  # the case that already deals with this payment
    file_refs: list[str] = field(default_factory=list)  # read from the caller's files
    file_amounts: list[int] = field(default_factory=list)
    report_file_ok: list[str] = field(default_factory=list)  # police reports that match records
    people: list[str] = field(default_factory=list)  # names the callers mentioned
    callers: list[str] = field(default_factory=list)  # names of those who wrote
    amounts: list[int] = field(default_factory=list)  # amounts they spoke of
    resting: dict[str, int] = field(default_factory=dict)  # stolen money per account
    story_points: int = 0
    story_why: str = ""
    story_judged: bool = False
    read_again: int = 0  # how often we tried to replace a reading by key words
    quarrel_confirmed: bool = False  # the caller's later words and the model both say so
    account_id: str | None = None  # release or identity check: the account in question
    freeze_id: str | None = None  # release: the freeze to judge
    freezes_lifted: list[str] = field(default_factory=list)
    settled_at: str | None = None  # city time since when nothing is left to do
    next_check_at: str | None = None  # city time of the next look without an event
    corrections_used: list[dict[str, Any]] = field(default_factory=list)
    noted: dict[str, str] = field(default_factory=dict)  # what was last written to the record
    rule_changes: int = 0  # makes confirm requests after a rule change distinct

    @classmethod
    def load(cls, raw: dict[str, Any] | None) -> "CaseState":
        """Read the state back. Fields from an older version of the code are ignored.

        The copy matters: if both shared their lists, a change would also change the stored
        original, and the database layer would see nothing to save.
        """
        known = {f.name for f in fields(cls)}
        return cls(**{k: deepcopy(v) for k, v in (raw or {}).items() if k in known})

    def dump(self) -> dict[str, Any]:
        """The state as plain JSON, for the database."""
        return asdict(self)

    def is_news(self, topic: str, value: str) -> bool:
        """True the first time a topic has this value, so the record isn't repetitive."""
        if self.noted.get(topic) == value:
            return False
        self.noted[topic] = value
        return True

"""Builds README.md (what GitHub shows) from the .mmd files. Run it after changing a diagram."""

from pathlib import Path

HERE = Path(__file__).parent
PAGES = {
    "00-full-system": ("The whole system", "Everything on one page. The numbers 1 to 8 match the diagrams below. Orange is work done by a language model, blue is plain code, green is stored data."),
    "01-event-intake": ("1. Taking an event in", "We store first and answer at once. The same event twice does nothing, and a restart loses nothing."),
    "02-understand-message": ("2. Understanding a message", "The model only reads. Code checks that every id and amount really stands in the message."),
    "03-theft-decision": ("3 and 4. Deciding about a theft", "Evidence for and against adds up. When unsure we freeze first, because a freeze can be undone and lost money can't."),
    "04-follow-the-money": ("4. Following the money: an example", "Only stolen money is frozen, never a whole account. At an honest shop the trail ends."),
    "05-bank-rules": ("5. Finding the right bank rule", "Old, replaced and invented documents are set aside, each with a reason."),
    "06-act-safely": ("6. Acting when a bank may not answer", "No answer is neither yes nor no. We ask the bank before sending a freeze twice."),
    "07-release-request": ("Giving frozen money back", "Owning the account is not enough. The records must support the story."),
    "08-who-sees-what": ("8. Who sees what", "Checked on the server at every request, so suspending a bank works at once."),
    "09-database": ("What we store", "Postgres is the only memory. Everything needed to explain a case is here."),
    "10-deployment": ("Where it runs", "One container and one database."),
}


def main() -> None:
    """Write one Markdown page with a heading, one sentence and the drawing for each diagram."""
    parts = ["# Diagrams\n\nStart with the whole system, then open the part you want to understand.\n"]
    for name, (title, sentence) in PAGES.items():
        drawing = (HERE / f"{name}.mmd").read_text(encoding="utf-8").strip()
        parts.append(f"## {title}\n\n{sentence}\n\n```mermaid\n{drawing}\n```\n")
    (HERE / "README.md").write_text("\n".join(parts), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()

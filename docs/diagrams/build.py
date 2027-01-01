"""Build the GitHub guide from the image files and the original Mermaid diagrams."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGES = {
    "00-full-system": "System overview",
    "01-event-intake": "Event intake and duplicate handling",
    "02-understand-message": "Message and PDF interpretation",
    "03-theft-decision": "Evidence and freeze decisions",
    "04-follow-the-money": "An 85,000 taka transfer across three banks",
    "05-bank-rules": "Choosing the applicable bank rule",
    "06-act-safely": "Timeouts and safe retries",
    "07-release-request": "Deciding whether to release funds",
    "08-who-sees-what": "Who sees a shared case",
    "09-database": "PostgreSQL records and relationships",
    "10-deployment": "Deployment and recovery",
}


def main() -> None:
    """Show readable illustrations first, with each detailed flow available on demand."""
    parts = [
        "# Golden Hour system diagrams\n",
        (
            "Follow a report from the first message to a bank decision. "
            "For a short walkthrough, open the [system map](visual/00-full-system.svg), "
            "the [money trail](visual/04-follow-the-money.svg) and "
            "the [shared case](visual/08-who-sees-what.svg).\n"
        ),
        (
            "**[Open the complete 11-page PDF](visual/golden-hour.pdf)** "
            " · [Image files](visual/) · [Architecture notes](../architecture.md)\n"
        ),
        "| View | Diagram | Files |",
        "| --- | --- | --- |",
    ]
    for stem, title in PAGES.items():
        parts.append(
            f"| {stem[:2]} | [{title}](#{stem}) | [SVG](visual/{stem}.svg) · "
            f"[PNG](visual/{stem}.png) · [Mermaid]({stem}.mmd) |"
        )
    for stem, title in PAGES.items():
        diagram = (HERE / f"{stem}.mmd").read_text(encoding="utf-8").strip()
        parts.append(
            f'\n<a id="{stem}"></a>\n\n## {stem[:2]} · {title}\n\n'
            f"[![{title}](visual/{stem}.svg)](visual/{stem}.png)\n\n"
            f"<details>\n<summary>Detailed Mermaid diagram</summary>\n\n"
            f"```mermaid\n{diagram}\n```\n\n</details>\n"
        )
    parts.append(
        "## Updating the diagrams\n\n"
        "The `.mmd` files describe the detailed flows. The page layouts and examples "
        "are maintained separately in [visuals.py](visuals.py). Update both when a flow "
        "changes. Use Python 3.10 or newer and run these commands from the repository root. "
        "The drawing libraries are for documentation only.\n\n"
        "```sh\npython -m pip install reportlab PyMuPDF\n"
        "python docs/diagrams/visuals.py\npython docs/diagrams/build.py\n```\n"
    )
    (HERE / "README.md").write_text("\n".join(parts), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()

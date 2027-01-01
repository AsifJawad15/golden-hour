"""Draw the presentation diagrams. The Mermaid sources remain available for implementation detail.

Run with Python 3.10+, reportlab and PyMuPDF. Coordinates are measured from the top left.
The SVG, PNG and bookmarked PDF all use the same drawing instructions.
"""

import itertools
from html import escape
from math import hypot
from pathlib import Path

import pymupdf
from build import PAGES
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

HERE = Path(__file__).resolve().parent
OUT = HERE / "visual"
BOOK = OUT / "golden-hour.pdf"
W, H = 1440, 960
NAVY = "#102D42"
INK = "#102D42"
TEXT = "#334E60"
MUTED = "#516B79"
LINK = "#537486"
BORDER = "#C7D6DC"
WHITE = "#FFFFFF"
PAPER = "#FAFCFC"
TEAL = "#006D65"
BLUE = "#215EA2"
GOLD = "#975206"
RED = "#A13733"
PLUM = "#624098"
TINT = {
    TEAL: "#DEF4EE",
    BLUE: "#E7F1FC",
    GOLD: "#FFF0D7",
    RED: "#FDEAE7",
    PLUM: "#F1ECFB",
    NAVY: "#E9F0F3",
}
FILES = list(PAGES)


class Page:
    def __init__(self, pdf, num, topic, title, summary, source):
        self.p = pdf
        self.file = FILES[num]
        pdf.bookmarkPage(self.file)
        pdf.addOutlineEntry(f"{num:02}   {title}", self.file)
        self.svg = [
            (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
                f'viewBox="0 0 {W} {H}" role="img" aria-labelledby="title desc">'
            ),
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(summary)}</desc>',
            '<g font-family="Arial, Liberation Sans, Helvetica, sans-serif">',
        ]
        self.rect(0, 0, W, H, PAPER)
        self.rect(0, 0, W, 8, NAVY)
        self.rect(0, 0, 188, 8, "#FFB338")
        self.dot(72, 50, 14, "#F4A82C")
        self.rect(55, 51, 34, 15, PAPER)
        self.line([(53, 52), (91, 52)], NAVY, 3)
        self.line([(60, 59), (84, 59)], NAVY, 3)
        self.txt(106, 57, "GOLDEN HOUR", 20, INK, True)
        self.txt(302, 57, " /    BYTE CITY     /    MISSION 02", 16, MUTED, True)
        self.txt(1298, 56, topic.upper(), 17, TEAL, True, "end")
        self.rect(1320, 29, 64, 39, NAVY, 9)
        self.txt(1352, 56, f"{num:02}", 22, WHITE, True, "middle")
        self.txt(54, 119, title, 47, INK, True, limit=1325)
        self.txt(56, 158, summary, 23, TEXT, limit=1328)
        self.line([(56, 185), (1384, 185)], BORDER, 1.5)
        self.line([(56, 902), (1384, 902)], BORDER, 1.5)
        self.txt(56, 935, "CODE", 15, TEAL, True)
        self.txt(122, 936, source, 17, MUTED, limit=1050)
        self.txt(
            1384,
            936,
            f"RUET CSE FEST    /    {num + 1:02} OF 11",
            15,
            MUTED,
            True,
            "end",
        )

    def rect(self, x, y, w, h, color, r=0, edge=None, sw=1.5):
        self.p.setFillColor(HexColor(color))
        if edge:
            self.p.setStrokeColor(HexColor(edge))
        self.p.setLineWidth(sw)
        self.p.roundRect(x, H - y - h, w, h, r, stroke=int(bool(edge)), fill=1)
        self.svg.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" '
            f'fill="{color}" stroke="{edge or "none"}" stroke-width="{sw}"/>'
        )

    def dot(self, x, y, r, color):
        self.p.setFillColor(HexColor(color))
        self.p.circle(x, H - y, r, fill=1, stroke=0)
        self.svg.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}"/>')

    def txt(self, x, y, s, size=20, color=TEXT, bold=False, align="start", limit=None):
        font = "Helvetica-Bold" if bold else "Helvetica"
        if limit:
            scale = limit / max(1, stringWidth(s, font, size))
            if scale < 0.90:
                print(f"{self.file}  {scale:.2f}  {s}")
            size = min(size, int(size * scale * 10) / 10)
        width = stringWidth(s, font, size)
        left = x - {"start": 0, "middle": 0.5, "end": 1}[align] * width
        assert left >= 0 and left + width <= W and size <= y <= H, (self.file, s)
        self.p.setFont(font, size)
        self.p.setFillColor(HexColor(color))
        self.p.drawString(left, H - y, s)
        self.svg.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{700 if bold else 400}" text-anchor="{align}">{escape(s)}</text>'
        )

    def line(self, pts, color=LINK, sw=3, arrow=False, dashed=False):
        paths = self.p.beginPath()
        paths.moveTo(pts[0][0], H - pts[0][1])
        for x, y in pts[1:]:
            paths.lineTo(x, H - y)
        self.p.setStrokeColor(HexColor(color))
        self.p.setLineJoin(1)
        self.p.setLineWidth(sw)
        self.p.setDash([8, 6] if dashed else [])
        self.p.drawPath(paths)
        self.p.setDash([])
        coords = " ".join(f"{x},{y}" for x, y in pts)
        dash = ' stroke-dasharray="8 6"' if dashed else ""
        self.svg.append(
            f'<polyline points="{coords}" fill="none" stroke="{color}" '
            f'stroke-width="{sw}" stroke-linejoin="round"{dash}/>'
        )
        if arrow:
            x, y = pts[-1]
            u, v = pts[-2]
            dx, dy = x - u, y - v
            d = hypot(dx, dy)
            u, v = 12 * dx / d, 12 * dy / d
            tri = [
                (x, y),
                (x - u + v * 0.55, y - v - u * 0.55),
                (x - u - v * 0.55, y - v + u * 0.55),
            ]
            path = self.p.beginPath()
            path.moveTo(x, H - y)
            for a, b in tri[1:]:
                path.lineTo(a, H - b)
            path.close()
            self.p.setFillColor(HexColor(color))
            self.p.drawPath(path, stroke=0, fill=1)
            coords = " ".join(f"{a},{b}" for a, b in tri)
            self.svg.append(f'<polygon points="{coords}" fill="{color}"/>')

    def arrow(self, *pts, c=LINK, dash=False):
        self.line(pts, c, 3, True, dash)

    def label(self, x, y, text, c=TEAL):
        self.txt(x, y, text.upper(), 17, c, True)

    def box(
        self, x, y, w, h, title, lines="", c=TEAL, *, solid=False, fill=False, fs=20
    ):
        self.rect(
            x,
            y,
            w,
            h,
            c if solid else TINT[c] if fill else WHITE,
            14,
            None if solid or fill else BORDER,
        )
        if not solid:
            self.rect(x, y + 16, 5, h - 32, c, 2)
        lines = lines.split("|") if lines else []
        mid = y + h / 2
        top = mid + 8 - len(lines) * (fs + 7) / 2
        self.txt(x + 22, top, title, 24, WHITE if solid else c, True, limit=w - 42)
        for i, s in enumerate(lines):
            self.txt(
                x + 22,
                top + 32 + i * (fs + 6),
                s,
                fs,
                WHITE if solid else TEXT,
                limit=w - 42,
            )

    def band(self, y, title, sentence, c=NAVY):
        self.rect(56, y, 1328, 76, c, 12)
        self.txt(82, y + 47, title, 22, WHITE, True, limit=295)
        self.line([(386, y + 18), (386, y + 58)], "#86ADA9", 1.5)
        self.txt(412, y + 46, sentence, 21, WHITE, limit=944)

    def end(self):
        (OUT / f"{self.file}.svg").write_text(
            "\n".join(self.svg + ["</g></svg>", ""]), encoding="utf-8", newline="\n"
        )
        self.p.showPage()


def overview(pdf):
    p = Page(
        pdf,
        0,
        "System map",
        "From a customer report to a bank action",
        "Byte City supplies events and bank records. Golden Hour checks the evidence and acts without waiting for a click.",
        "backend/app/main.py    /    application/handler.py    /    workers/supervisor.py",
    )
    # The upper path enters the service. The lower path returns to the city.
    p.label(56, 221, "01   /   Receive events")
    p.label(750, 221, "02 - 03   /   Read and investigate")
    xs = [56, 403, 750, 1097]
    for y in [319, 535]:
        for x in xs[:-1]:
            if y == 319:
                p.arrow((x + 287, y), (x + 345, y))
            else:
                p.arrow((x + 347, y), (x + 289, y))
    p.arrow((1240, 392), (1240, 460))
    p.box(
        56,
        246,
        287,
        146,
        "Byte City",
        "Messages, PDFs,|bank results and|rule changes",
        NAVY,
        solid=True,
    )
    p.box(
        403,
        246,
        287,
        146,
        "Event intake",
        "Check the key.|Store the event.|Return HTTP 200.",
        BLUE,
    )
    p.box(
        750,
        246,
        287,
        146,
        "Read and verify",
        "AI extracts intent and|IDs. Code checks them|against the source.",
        GOLD,
        fill=True,
    )
    p.box(
        1097,
        246,
        287,
        146,
        "Build the case",
        "Group related reports.|Find the payment in|the bank records.",
        BLUE,
    )
    p.box(
        1097,
        462,
        287,
        146,
        "Trace and score",
        "Follow each transfer.|Weigh evidence for|and against theft.",
        BLUE,
    )
    p.box(
        750,
        462,
        287,
        146,
        "Apply bank rules",
        "Choose valid rules.|Identify missing proof|or approval.",
        BLUE,
    )
    p.box(
        403,
        462,
        287,
        146,
        "Outbox worker",
        "Save the decision|and action together.|Reuse its key on retry.",
        TEAL,
        fill=True,
    )
    p.box(
        56,
        462,
        287,
        146,
        "City API",
        "Ask, watch, freeze|or release. Results|return as events.",
        NAVY,
        solid=True,
    )
    p.arrow((198, 462), (198, 394), c=TEAL, dash=True)
    p.txt(216, 434, "Result", 18, TEAL, True)
    p.txt(1222, 434, "04 - 06   /   Decide and act", 18, MUTED, True, "end")
    p.label(56, 667, "Case record and access")
    p.arrow((545, 608), (545, 643), (393, 643), (393, 693), c=TEAL)
    p.txt(
        568,
        650,
        "Save each step, then close with an outcome, caller reply and bank report.",
        19,
        TEAL,
        True,
    )
    p.box(
        56,
        695,
        395,
        170,
        "PostgreSQL",
        "Stores events, steps, evidence,|actions, outcomes and model cost.|Workers resume from these rows.",
        TEAL,
        fill=True,
    )
    p.box(
        522,
        695,
        395,
        170,
        "Portal API",
        "Check the session, bank status|and case membership. Remove|details the viewer cannot see.",
        PLUM,
    )
    p.box(
        989,
        695,
        395,
        170,
        "Admin and bank views",
        "Admins review system activity.|Officers see their own cases,|notices and corrections.",
        PLUM,
        fill=True,
    )
    p.arrow((451, 780), (520, 780))
    p.arrow((917, 780), (987, 780))
    p.end()


def intake(pdf):
    p = Page(
        pdf,
        1,
        "Event intake",
        "Acknowledge the event before processing it",
        "For a normal event, HTTP 200 means the inbox has a durable copy. The case may still be waiting for a worker.",
        "backend/app/api/events.py    /    workers/inbox_store.py    /    workers/inbox.py",
    )
    xs = [154, 487, 858, 1247]
    for x, name, c in zip(
        xs,
        ["Byte City", "POST /events", "PostgreSQL", "Inbox worker"],
        [NAVY, BLUE, TEAL, PLUM],
    ):
        p.rect(x - 98, 213, 196, 54, c, 10)
        p.txt(x, 248, name, 22, WHITE, True, "middle")
        p.line([(x, 267), (x, 635)], "#9AB2BE", 2, dashed=True)

    def step(a, b, y, s, c=BLUE, dashed=False):
        p.arrow((xs[a], y), (xs[b], y), c=c, dash=dashed)
        p.txt(
            (xs[a] + xs[b]) / 2,
            y - 13,
            s,
            20,
            c,
            True,
            "middle",
            abs(xs[b] - xs[a]) - 26,
        )

    step(0, 1, 326, "1   Send run ID + event no.")
    step(1, 2, 390, "2   Check key and mask phones")
    step(2, 1, 456, "3   Save or identify duplicate", TEAL, True)
    step(1, 0, 524, "4   HTTP 200 within 5 s", TEAL, True)
    step(2, 3, 585, "5   Read pending events", PLUM)
    p.box(
        935,
        305,
        449,
        157,
        "Duplicate or new run?",
        "Same number and identical content|means no second job. Changed content|under a reused run ID starts a new run.",
        NAVY,
        fill=True,
    )
    p.rect(138, 586, 605, 38, PAPER)
    p.txt(
        154,
        612,
        "Byte City can send more events while the worker processes this one.",
        19,
        MUTED,
    )
    p.box(
        56,
        652,
        425,
        136,
        "DONE",
        "The case workflow handled|the event successfully.",
        TEAL,
        fill=True,
    )
    p.box(
        507,
        652,
        425,
        136,
        "PENDING",
        "An early result may wait up to|10 city minutes for its action.",
        GOLD,
        fill=True,
    )
    p.box(
        959,
        652,
        425,
        136,
        "FAILED",
        "Show failures to admins. Allow up to|3 attempts, or 10 for BANK_JOINED.",
        RED,
        fill=True,
    )
    p.band(
        813,
        "After a restart",
        "Resume unfinished work and fetch missing events from the city inbox.",
    )
    p.end()


def reading(pdf):
    p = Page(
        pdf,
        2,
        "Message routing",
        "What does the caller need?",
        "The model reads Bangla, Banglish and English. Code checks the extracted details and chooses a workflow.",
        "backend/app/infrastructure/llm/reader.py    /    llm/checks.py    /    application/handler.py",
    )
    p.label(56, 224, "Input")
    p.label(453, 224, "Read and validate")
    p.label(943, 224, "Route by intent")
    p.box(
        56,
        248,
        330,
        134,
        "Customer message",
        "Text, payment reference,|amount or a short reply.",
        NAVY,
        solid=True,
    )
    p.box(
        56,
        426,
        330,
        155,
        "PDF attachment",
        "Use the text layer when|sufficient. Send scans for|visual reading.",
        NAVY,
        solid=True,
    )
    p.box(
        453,
        248,
        411,
        162,
        "Structured model output",
        "Extract intent, IDs, amounts|and a summary. The reader|cannot call a bank.",
        GOLD,
        fill=True,
    )
    p.box(
        453,
        478,
        411,
        175,
        "Check the evidence",
        "Compare the extracted fields|with the source where possible.|Remove unsupported claims|and record a warning.",
        BLUE,
    )
    p.arrow((386, 315), (451, 315))
    p.arrow((386, 501), (418, 501), (418, 360), (451, 360))
    p.arrow((658, 410), (658, 476))
    p.box(
        56,
        700,
        808,
        164,
        "When a model is unavailable",
        "Try the next available model. If none answers in time, use fixed rules|with lower confidence. Preserve the uncertainty in the case record.",
        GOLD,
        fill=True,
    )
    p.arrow((658, 700), (658, 655), c=GOLD, dash=True)
    p.line([(864, 565), (904, 565)], BLUE)
    p.line([(904, 303), (904, 809)], BLUE)
    for i, (title, sub, c) in enumerate(
        [
            ("Theft or dispute", "Find and trace the payment.", BLUE),
            ("Release request", "Verify the source of the funds.", TEAL),
            ("Another person's account", "Check identity before disclosure.", RED),
            ("Banking question", "Use bank documents and notices.", PLUM),
            ("Thanks or spam", "Send a short, fixed response.", NAVY),
        ]
    ):
        cy = 303 + i * 126.5
        p.arrow((904, cy), (941, cy), c=BLUE)
        p.box(943, cy - 55, 441, 110, title, sub, c, fill=True)
    p.end()


def theft(pdf):
    p = Page(
        pdf,
        3,
        "Theft decision",
        "When is a freeze justified?",
        "A score belongs to one account. A report starts an investigation, but does not by itself authorize a freeze.",
        "backend/app/application/theft_case.py    /    domain/signals.py    /    application/freezing.py",
    )
    for x in [456, 920]:
        p.arrow((x, 295), (x + 60, 295))
    p.box(
        56,
        215,
        400,
        156,
        "1    Identify the payment",
        "Match a reference or a unique fit.|If several payments fit, ask the|caller for the transaction ID.",
        BLUE,
    )
    p.box(
        518,
        215,
        402,
        156,
        "2    Follow each transfer",
        "Group reports about the same|payment. Link separate cases|that share a suspect.",
        BLUE,
    )
    p.box(
        982,
        215,
        402,
        156,
        "3    Score each account",
        "Add signed reasons. A model's|view of the story can shift the|score by at most 15 points.",
        NAVY,
        solid=True,
    )
    p.box(
        56,
        403,
        648,
        132,
        "Evidence supporting theft",
        "New payer, unusual amount, rapid onward payments,|many unfamiliar recipients or independent victims.",
        RED,
        fill=True,
    )
    p.box(
        728,
        403,
        656,
        132,
        "Evidence against theft",
        "A previous relationship, steady trade, a legitimate|agent or a regular payment can lower the score.",
        TEAL,
        fill=True,
    )
    p.label(56, 577, "Decision bands")
    p.txt(
        270,
        577,
        "A goods dispute without a clear suspect goes to clarification before any freeze.",
        20,
        TEXT,
    )
    for x, w, band, c, title, lines in [
        (
            56,
            411,
            "LOW    /    0 - 34",
            TEAL,
            "Do not start a freeze",
            "At 23 to 34, ask for details unless|the account is protected. Explain|a refusal if evidence stays weak.",
        ),
        (
            485,
            466,
            "MIDDLE    /    35 - 64",
            GOLD,
            "Protect and investigate",
            "If rules allow, hold the traced amount.|Ask how it happened. Lift a mistaken|hold when the evidence changes.",
        ),
        (
            969,
            415,
            "HIGH    /    65+",
            RED,
            "Request a targeted freeze",
            "Apply the bank's evidence rules.|Limit the request to stolen funds|still at that account.",
        ),
    ]:
        p.rect(x, 600, w, 184, TINT[c], 14)
        p.txt(x + 24, 635, band, 18, c, True)
        p.txt(x + 24, 677, title, 25, INK, True, limit=w - 42)
        for i, s in enumerate(lines.split("|")):
            p.txt(x + 24, 711 + i * 25, s, 20, TEXT, limit=w - 42)
    p.band(
        810,
        "Reassess on new facts",
        "A model opinion alone cannot lift an existing hold if the payment facts still justify it.",
    )
    p.end()


def money(pdf):
    p = Page(
        pdf,
        4,
        "Worked example",
        "Where did the 85,000 taka go?",
        "A fictional theft across three banks. Each branch accounts for the money that arrived at that account.",
        "backend/app/domain/tracing.py    /    application/closing.py    /    api/case_detail.py",
    )
    p.label(56, 223, "Reported transfer")
    p.label(503, 223, "Recipient accounts")
    p.label(1020, 223, "Outcome at each branch")
    # Route each split with a visible junction and a separate amount at the destination.
    p.box(
        56,
        284,
        337,
        128,
        "Victim at BCB",
        "85,000 taka reported stolen",
        NAVY,
        solid=True,
    )
    p.arrow((225, 412), (225, 490), c=NAVY)
    p.txt(242, 461, "85,000", 21, NAVY, True)
    p.box(
        56,
        492,
        337,
        135,
        "Account A   /   BCB",
        "Sends 83,000 onward.|Keeps 2,000.",
        BLUE,
    )
    p.line([(393, 559), (448, 559), (448, 312)], BLUE)
    p.arrow((448, 312), (501, 312), c=BLUE)
    p.dot(448, 515, 5, BLUE)
    p.arrow((448, 515), (501, 515), c=BLUE)
    p.line([(448, 559), (448, 714)], BLUE)
    p.dot(448, 559, 5, BLUE)
    p.box(503, 253, 353, 119, "Account B   /   NEON", "Receives 50,000", BLUE)
    p.box(503, 455, 353, 119, "Account C   /   DOEL", "Receives 33,000", BLUE)
    p.arrow((856, 312), (1018, 312), c=GOLD)
    p.line([(856, 515), (940, 515)], BLUE)
    p.dot(940, 515, 5, BLUE)
    p.arrow((940, 515), (940, 453), (1018, 453), c=RED)
    p.arrow((940, 515), (940, 592), (1018, 592), c=TEAL)
    p.arrow((448, 714), (1018, 714), c=TEAL)
    p.txt(529, 699, "Remaining balance at A", 19, TEAL, True)
    p.box(
        1020,
        250,
        364,
        124,
        "50,000   /   Temporary hold",
        "Awaiting a copy of the|police report.",
        GOLD,
        fill=True,
    )
    p.box(
        1020,
        398,
        364,
        110,
        "20,000   /   Cashed out",
        "No longer in the account.",
        RED,
        fill=True,
    )
    p.box(
        1020,
        539,
        364,
        106,
        "13,000   /   Frozen at C",
        "33,000 less the cash-out.",
        TEAL,
        fill=True,
    )
    p.box(
        1020,
        663,
        364,
        103,
        "2,000   /   Frozen at A",
        "The part that never left.",
        TEAL,
        fill=True,
    )
    p.txt(
        56,
        790,
        "A separate 150 taka grocery purchase uses the owner's funds. The merchant is outside the theft trail.",
        19,
        MUTED,
    )
    p.rect(56, 812, 1328, 72, NAVY, 12)
    p.txt(82, 858, "85,000", 30, WHITE, True)
    p.txt(232, 857, "=", 30, WHITE, True)
    for x, s, c in [
        (298, "15,000 frozen at A + C", "#8FE5D3"),
        (661, "50,000 temporary", "#FFDA93"),
        (1054, "20,000 cashed out", "#FFC4B9"),
    ]:
        p.txt(x, 856, s, 24, c, True)
    for x in [601, 982]:
        p.txt(x, 858, "+", 30, WHITE, True)
    p.end()


def rules(pdf):
    p = Page(
        pdf,
        5,
        "Bank rules",
        "Which rule applies to this request?",
        "A portal notice can change an answer about opening hours. Only an applicable official rule can authorize a freeze.",
        "backend/app/domain/rulebook.py    /    infrastructure/documents/library.py    /    application/freezing.py",
    )
    for x in [336, 685, 1034]:
        p.arrow((x, 295), (x + 67, 295))
    for x, title, lines, c in [
        (
            56,
            "1    Check quotes",
            "Match the extracted|wording to the original|bank document.",
            GOLD,
        ),
        (
            405,
            "2    Check issuer",
            "Accept the five banks|and the City Banking|Office within scope.",
            BLUE,
        ),
        (
            754,
            "3    Check dates",
            "Exclude future,|replaced or withdrawn|provisions.",
            BLUE,
        ),
        (
            1103,
            "4    Resolve ties",
            "A circular takes priority|over a manual. Then|use the later date.",
            TEAL,
        ),
    ]:
        p.box(x, 215, 281, 164, title, lines, c, fill=True)
    p.label(56, 420, "Examples from the bank manuals")
    p.txt(
        1384, 420, "A new circular can replace one provision.", 19, MUTED, False, "end"
    )
    table(
        p,
        440,
        [56, 231, 658, 1384],
        ["BANK", "CONDITION", "WHAT THE WORKFLOW REQUESTS"],
        [
            (
                "BCB",
                "More than 100,000 taka",
                "Get approval. Submit one request per account.",
            ),
            (
                "DOEL",
                "50,000 taka per request",
                "Split requests only under the bank's per-request cap.",
            ),
            (
                "NEON",
                "More than 25,000 taka",
                "Seek the police report. Use a temporary hold if eligible.",
            ),
            (
                "OHB",
                "23:30 to 06:00",
                "Use the NIGHT channel and include the account check.",
            ),
            (
                "SKY",
                "Limited account history",
                "Supply the trace and a statement from the caller.",
            ),
        ],
        56,
    )
    p.band(
        810,
        "When a rule changes",
        "Recheck affected holds. Retry a rejected request only if its basis or proof changes.",
    )
    p.end()


def table(p, y, cols, heads, rows, h):
    widths = [b - a for a, b in itertools.pairwise(cols)]
    for i, row in enumerate([heads] + rows):
        fill = NAVY if not i else (WHITE if i % 2 else "#EDF3F5")
        p.rect(cols[0], y, cols[-1] - cols[0], h, fill)
        for j, (x, w, s) in enumerate(zip(cols, widths, row)):
            text = s.split("|")
            for k, line in enumerate(text):
                p.txt(
                    x + 19,
                    y + h / 2 + 7 + 25 * (k - (len(text) - 1) / 2),
                    line,
                    17 if not i else 20,
                    WHITE if not i else TEAL if not j else TEXT,
                    not i or not j,
                    limit=w - 36,
                )
        y += h
    p.line([(cols[0], y), (cols[-1], y)], BORDER, 1.5)


def outbox(pdf):
    p = Page(
        pdf,
        6,
        "Action delivery",
        "What if the bank never answers?",
        "Save each action before sending it. A timeout leaves the result unknown, so check what happened before retrying.",
        "backend/app/workers/outbox.py    /    infrastructure/db/tables.py    /    application/freezing.py",
    )
    p.label(56, 226, "Normal delivery")
    for x in (349, 694, 1039):
        p.arrow((x, 319), (x + 50, 319))
    for x, title, lines, c in [
        (56, "QUEUED", "Save the decision and|action in one transaction.", NAVY),
        (401, "Send request", "Mark SENDING on the|row. Use its stable key.", BLUE),
        (746, "STARTED", "The city accepted it.|Wait for the result.", BLUE),
        (1091, "DONE", "Record the result, even|when the bank says no.", TEAL),
    ]:
        p.box(x, 250, 293, 138, title, lines, c, fill=True)
    p.line([(548, 388), (548, 433), (254, 433)], LINK)
    p.line([(548, 433), (1182, 433)], LINK)
    for x in (254, 720, 1182):
        p.arrow((x, 433), (x, 473))
    p.dot(548, 433, 5, LINK)
    p.box(
        56,
        475,
        396,
        143,
        "503   /   Still queued",
        "The bank is down. Wait and|try again with the same key.",
        BLUE,
    )
    p.box(
        487,
        475,
        465,
        143,
        "504 or crash   /   UNKNOWN",
        "The request may have succeeded.|Check the city's case record first.",
        GOLD,
        fill=True,
    )
    p.box(
        987,
        475,
        397,
        143,
        "Final refusal   /   FAILED",
        "Record the reason. Stop if the|case or the run has ended.",
        RED,
        fill=True,
    )
    p.arrow((720, 618), (720, 665), c=GOLD)
    p.box(
        56,
        667,
        396,
        128,
        "Match found",
        "Adopt the action or its result.|Do not send a second freeze.",
        TEAL,
        fill=True,
    )
    p.box(
        487,
        667,
        465,
        128,
        "Unresolved freeze",
        "Ask the bank for its list of requests.|Does this freeze already exist?",
        GOLD,
    )
    p.box(
        987,
        667,
        397,
        128,
        "Confirmed absent",
        "Return to QUEUED. Reuse the|original idempotency key.",
        BLUE,
        fill=True,
    )
    p.arrow((487, 731), (454, 731), c=TEAL)
    p.arrow((952, 731), (985, 731), c=BLUE)
    p.band(
        815,
        "Other action types",
        "If no matching city action is found, retry a non-freeze request with the original key.",
    )
    p.end()


def release(pdf):
    p = Page(
        pdf,
        7,
        "Release requests",
        "Should the hold be lifted?",
        "Ownership establishes who is asking. Payment history, supporting documents and bank policy determine the outcome.",
        "backend/app/domain/access.py    /    domain/release.py    /    application/release_case.py",
    )
    p.box(
        56,
        217,
        377,
        149,
        "1    Check identity",
        "For another person's account,|check a code and recent activity.|If verification fails, share nothing.",
        NAVY,
        solid=True,
    )
    p.box(
        480,
        217,
        414,
        149,
        "2    Find the frozen payment",
        "Ask how the money was earned.|Compare the caller's own words|with the transfer memo.",
        BLUE,
    )
    p.box(
        941,
        217,
        443,
        149,
        "3    Weigh the evidence",
        "Add the reasons for and against|release. Keep the explanation|with the decision.",
        BLUE,
    )
    for x in (433, 894):
        p.arrow((x, 291), (x + 45, 291))
    p.txt(
        56,
        403,
        "SIM change within 72 hours? A one-time code alone cannot establish identity.",
        21,
        RED,
        True,
    )
    p.label(56, 457, "Examples supporting release")
    p.label(735, 457, "Examples against release", RED)
    for origin, c, rows in [
        (
            56,
            TEAL,
            [
                ("+45", "Steady trade and a payment of the usual size"),
                ("+40", "The payer paid in at least two earlier months"),
                ("+50", "An invoice or payslip matches the exact amount"),
            ],
        ),
        (
            735,
            RED,
            [
                ("-50", "Strong evidence of theft"),
                ("-25", "The payer reported this payment as stolen"),
                ("-30", "The document names another sum or transfer"),
            ],
        ),
    ]:
        for i, (points, why) in enumerate(rows):
            y = 478 + i * 59
            p.rect(origin, y, 649, 52, TINT[c], 8)
            p.txt(origin + 23, y + 34, points, 23, c, True)
            p.txt(origin + 102, y + 33, why, 20, TEXT, limit=525)
    p.line([(56, 681), (1384, 681)], BORDER, 1.5)
    p.label(56, 718, "Decision")
    p.txt(
        204,
        718,
        "A transfer receipt alone does not establish why the payment was made.",
        20,
        TEXT,
    )
    p.box(
        56,
        744,
        425,
        136,
        "30 points or more",
        "Check the bank's release rule.|Lift only with the required proof.",
        TEAL,
        fill=True,
    )
    p.box(
        507,
        744,
        425,
        136,
        "Missing evidence",
        "Ask once for a useful document|if it could change the decision.",
        GOLD,
        fill=True,
    )
    p.box(
        959,
        744,
        425,
        136,
        "Evidence against release",
        "Keep the hold. Explain the reason|and what could change it.",
        RED,
        fill=True,
    )
    p.end()


def privacy(pdf):
    p = Page(
        pdf,
        8,
        "Access control",
        "Who can see a shared case?",
        "The server checks every request. Two bank officers can follow the same transfer without sharing customer identities.",
        "backend/app/api/dependencies.py    /    api/visibility.py    /    api/case_detail.py",
    )
    for x in (345, 690, 1035):
        p.arrow((x, 289), (x + 54, 289))
    for x, title, lines, c in [
        (56, "Valid session?", "No session or expired|session returns 401.", NAVY),
        (401, "Access active?", "Pending or suspended|officers get no cases.", PLUM),
        (746, "Bank involved?", "If no case_banks entry|exists, return 404.", PLUM),
        (1091, "Filter fields", "Render only what this|viewer may see.", TEAL),
    ]:
        p.box(x, 215, 293, 145, title, lines, c, fill=True)
    p.label(56, 412, "Example   /   50,000 taka moves from BCB to NEON")
    table(
        p,
        441,
        [56, 346, 697, 1043, 1384],
        ["VIEWER", "BCB ACCOUNT", "NEON ACCOUNT", "CASE INFORMATION"],
        [
            (
                "BCB officer",
                "Own account details|and caller's words",
                "Bank and last two digits|of the account only",
                "Path, time, amount|and filtered reasons",
            ),
            (
                "NEON officer",
                "Bank and last two digits.|No caller text or names.",
                "Own account details|and bank history",
                "Path, time, amount|and filtered reasons",
            ),
            ("Unrelated bank", "Hidden", "Hidden", "404 / Not found"),
            (
                "Platform admin",
                "No customer names|or message text",
                "No customer names|or message text",
                "All cases, failures|and model costs",
            ),
        ],
        69,
    )
    p.band(
        809,
        "Bank suspension",
        "Portal access stops on the next request. Automated case handling continues.",
    )
    p.end()


def storage(pdf):
    p = Page(
        pdf,
        9,
        "PostgreSQL",
        "How a case can be reconstructed",
        "The database keeps both the evidence and the decisions. This map groups the 21 tables by their role.",
        "backend/app/infrastructure/db/tables.py    /    backend/migrations    /    backend/app/api/case_detail.py",
    )
    p.box(
        56,
        216,
        390,
        130,
        "runs",
        "One local run ID separates|the city's events and cases.",
        NAVY,
        solid=True,
    )
    p.box(
        524,
        216,
        390,
        130,
        "cases",
        "Each case records its status,|score and final outcome.",
        TEAL,
        solid=True,
    )
    p.box(
        992,
        216,
        392,
        130,
        "bank_tenants",
        "Approval and suspension|define the bank's access.",
        PLUM,
        solid=True,
    )
    p.arrow((446, 281), (522, 281))
    p.arrow((642, 346), (642, 396), c=TEAL)
    p.arrow((250, 346), (250, 396), c=BLUE)
    p.arrow((1188, 346), (1188, 396), c=PLUM)
    p.txt(266, 379, "Within a run", 17, BLUE, True)
    p.txt(659, 379, "Linked to a case", 17, TEAL, True)
    p.txt(1204, 379, "Portal activity", 17, PLUM, True)

    def group(x, w, c, rows):
        p.rect(x, 398, w, 388, TINT[c], 14)
        for j, (title, desc) in enumerate(rows):
            y = 398 + (j + 0.5) * 388 / len(rows)
            p.txt(x + 22, y - 5, title, 21, c, True, limit=w - 42)
            p.txt(x + 22, y + 20, desc, 18, TEXT, limit=w - 42)
            if j:
                top = 398 + j * 388 / len(rows)
                p.line([(x + 22, top), (x + w - 22, top)], BORDER, 1)

    group(
        56,
        390,
        BLUE,
        [
            ("inbox_events", "Event number, payload hash and state"),
            ("messages", "Source text and linked case, if known"),
            ("bank_documents", "Base rules and changes for a run"),
            ("document_withdrawals", "Rules removed during the run"),
        ],
    )
    group(
        470,
        500,
        TEAL,
        [
            (
                "case_steps  /  evidence",
                "Ordered reasons, actions and supporting material",
            ),
            (
                "case_accounts  /  money_hops",
                "Account scores and the path of the money",
            ),
            ("freezes  /  outbox_actions", "Holds, request keys and bank replies"),
            ("case_banks  /  case_links", "Who has access and which cases are related"),
            ("llm_calls  /  corrections", "Model usage and feedback from officers"),
        ],
    )
    group(
        992,
        392,
        PLUM,
        [
            ("users", "Officer role and individual access"),
            ("user_sessions", "Session hash and expiry time"),
            ("notices", "Bank-authored answers and updates"),
            ("audit_entries", "Administrative actions and timestamps"),
        ],
    )
    p.band(
        809,
        "Read the timeline",
        "Follow case_steps in order, then match each decision to its evidence and bank result.",
    )
    p.end()


def hosting(pdf):
    p = Page(
        pdf,
        10,
        "Deployment",
        "One service and a persistent database",
        "Railway runs one FastAPI process. It serves the React build, handles events and runs the background workers.",
        "Dockerfile    /    railway.json    /    backend/app/main.py    /    backend/app/workers/supervisor.py",
    )
    p.label(56, 225, "Build and start")
    for x, title, detail, c in [
        (56, "GitHub", "One repository", NAVY),
        (402, "Docker build", "React assets and Python", BLUE),
        (748, "Alembic", "Upgrade the DB schema", TEAL),
        (1094, "Readiness", "GET /health returns 200", TEAL),
    ]:
        p.box(x, 248, 290, 112, title, detail, c, fill=True)
        if x < 1000:
            p.arrow((x + 290, 304), (x + 344, 304))
    p.label(56, 416, "Clients")
    p.label(487, 416, "Railway   /   1 replica")
    p.label(1050, 416, "External services")
    p.rect(487, 441, 468, 344, TINT[BLUE], 15)
    p.box(
        510,
        464,
        422,
        145,
        "FastAPI + React",
        "POST /events and portal API|Inbox, outbox and catch-up loops|One Uvicorn worker",
        NAVY,
        solid=True,
    )
    p.box(
        510,
        662,
        422,
        100,
        "PostgreSQL",
        "Events, cases, actions and sessions",
        TEAL,
        solid=True,
    )
    p.arrow((672, 609), (672, 660), c=TEAL)
    p.arrow((770, 662), (770, 611), c=TEAL)
    p.box(
        56,
        441,
        333,
        147,
        "City event sender",
        "Test Runner locally or|Evaluator during judging.|Authenticated events.",
        BLUE,
    )
    p.box(
        56,
        638,
        333,
        147,
        "Web browsers",
        "Admins and bank officers|use HTTPS and a session|cookie on the same site.",
        PLUM,
    )
    p.arrow((389, 510), (508, 510))
    p.arrow((389, 711), (438, 711), (438, 572), (508, 572))
    p.box(
        1050,
        441,
        334,
        147,
        "City API",
        "Look up transfers, send|actions and close cases.|Use the configured key.",
        BLUE,
    )
    p.box(
        1050,
        638,
        334,
        147,
        "Model APIs",
        "Gemini reads text and files.|Optional Groq fallback for|text requests only.",
        GOLD,
        fill=True,
    )
    p.arrow((932, 510), (1048, 510))
    p.arrow((932, 572), (1002, 572), (1002, 711), (1048, 711), c=GOLD)
    p.band(
        810,
        "On restart",
        "Run migrations, resume unfinished rows and fetch events missed while the service was down.",
    )
    p.end()


def main():
    OUT.mkdir(exist_ok=True)
    diagrams = [
        overview,
        intake,
        reading,
        theft,
        money,
        rules,
        outbox,
        release,
        privacy,
        storage,
        hosting,
    ]
    assert len(diagrams) == len(FILES)
    pdf = Canvas(str(BOOK), pagesize=(W, H), invariant=1, pageCompression=1)
    pdf.setAuthor("Golden Hour")
    pdf.setTitle("Golden Hour | System diagrams")
    for draw in diagrams:
        draw(pdf)
    pdf.save()
    with pymupdf.open(BOOK) as book:
        assert len(book) == len(diagrams) == len(book.get_toc())
        for page, stem in zip(book, FILES):
            assert "GOLDEN HOUR" in page.get_text()
            page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(OUT / f"{stem}.png")
    print(f"{len(FILES)} diagrams in SVG and PNG, plus {BOOK.name}")


if __name__ == "__main__":
    main()

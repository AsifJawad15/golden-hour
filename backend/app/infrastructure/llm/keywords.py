"""Key words in Bangla, Banglish and English, grouped by what they tell us.

Only `rules.py` uses them, when no model answers. They are everyday words of the subject
(stolen, blocked, delivery, salary), not phrases from particular messages. To teach the
fallback a new spelling, add it here; nothing else needs to change.

Patterns run on text in `text.plain` form: lower case, Latin digits, single spaces.
"""

import re

from app.infrastructure.llm.text import plain, words


def _any(latin: str, bangla: str = "") -> re.Pattern[str]:
    """Matches any entry at the start of a word.

    `latin` holds regular expressions, one or more per line, separated by " | ".
    `bangla` holds plain words separated by commas.
    """
    options = [part.strip() for part in re.split(r"\s\|\s|\n", latin) if part.strip()]
    return re.compile(rf"(?<![a-z\u0980-\u09ff])(?:{'|'.join([*options, *_literal(bangla)])})")


def _literal(bangla: str) -> list[str]:
    """Bangla words in plain form, made safe for a pattern."""
    return [re.escape(plain(word)) for word in bangla.split(",") if word.strip()]


def _bangla(bangla: str) -> str:
    """Bangla words as alternatives inside a larger pattern."""
    return "|".join(_literal(bangla))


# --- What the writer wants --------------------------------------------------------------

THEFT = _any(
    r"""chu?ri (?:ho|ko|ge) | chor\b | stole | theft | fraud | scam | hack | cheat | protar
    thok(?:ai|iy) | gayeb | unauthori | atkan | without my | lotter
    (?:taka|tk|payment).{0,30}(?:gese|geche|gelo|gache|nise|niyeche)
    (?:chole|kata|kete|uthay?a?) (?:gese|geche|gelo|nise|niyeche)
    (?:did ?n[o']t|never) (?:make|made|do|did|send|sent|authori)""",
    "চুরি,প্রতারণা,প্রতারক,ঠকিয়ে,হ্যাক,চলে গেছে,কেটে নি,কাটা গেছে,গায়েব,তুলে নি,নিয়ে গেছে,লটারি",
)
BLOCKED = _any(
    r"""at[ok]?[ae]?k(?:e|aya?|iye)? (?:ache|ase|rakh|roy|gese|geche|korsen|dise)
    atka(?:no)?\b | fr(?:ee|o)ze? | frozen | on hold | held | unfreeze | unblock | release
    block(?:ed)? (?:kor|my|hoy|ho[iy]|ase|ache)""",
    "আটকে,আটকা,ফ্রিজ,ব্লক",
)
GIVE_BACK = _any(
    r"""chh?[ae]r(?:en|e|un|iye)?\b | khule | release | unfreeze | unblock | keno | why
    let .{0,20}go | give .{0,15}back | atke rakh""",
    "ছেড়ে,ছাড়,খুলে,কেন,ফেরত দিন",
)
TRADE = _any(
    r"""deliver | order | product | ponno | parcel | courier | refund | quality | exchange
    warranty | invoice | dhar\b | paona | owes? me | late\b | deri | size""",
    "পণ্য,ডেলিভারি,অর্ডার,পার্সেল,কুরিয়ার,ধার,পাওনা,রিফান্ড,দেরি",
)
VANISHED = _any(  # an honest seller can still be reached
    r"""fake | page (?:nai|block|delete) | number (?:bondho|off|block) | block kor | vanish
    phone (?:dhore|dhorche|dhorse) na | disappear | switched off""",
    "নম্বর বন্ধ,ফোন ধরে না,ব্লক করে,ভুয়া",
)
ACCOUNT_INFO = _any(
    r"""balance | koto (?:ache|ase|taka ache) | how much .{0,20}(?:has|have|left|in)
    statement | malik | owner | kar account | whose | last (?:payment|transaction)
    (?:payment|transaction) (?:list|history) | kake (?:gese|pathai)""",
    "ব্যালেন্স,কত আছে,কত টাকা আছে,মালিক কে,কার অ্যাকাউন্ট,স্টেটমেন্ট,লেনদেনের তালিকা",
)
QUESTION = _any(
    r"""ki(?:bhabe|vabe)?\b | kemne | kobe | kokhon | kothay | koto | how | what | when | where
    which | can i | do i | does | is there""",
    "কি,কী,কীভাবে,কিভাবে,কবে,কখন,কোথায়,কত",
)
THANKS = _any(
    r"""dh?on+[oy]+bad | thank | thanx | shukria | happy new year | eid mubarak | shubho | salam
    assalam | hello | good (?:morning|evening|service|job) | khub bh?alo""",
    "ধন্যবাদ,শুভ,ঈদ মোবারক,সালাম,আসসালামু,অভিনন্দন,খুব ভালো",
)
ADVERTISING = _any(
    r"""https?:// | www\. | t\.me | click | earn | income | offer | discount | invest | double
    guarantee | join | subscribe | whatsapp | limited | loan (?:nin|nen|paben)""",
    "ক্লিক,আয় করুন,অফার,বিনিয়োগ,ডাবল,যোগ দিন,সীমিত সময়",
)

# --- How the money left -----------------------------------------------------------------

SOMEBODY_ELSE_PAID = _any(
    r"""(?:ami )?ki[cs]h?[hc]?u kori ?n[ai]i? | pathai ?n[ai]i? | did ?n[o']t | without my
    never (?:made|sent) | code (?:nilo|nise|niye|disi|diye) | otp | pin (?:nilo|nise|disi)
    password (?:nilo|nise|disi|diye|dilam) | ami (?:\w+ )?(?:kor|pathay?)\w* na[iy]?\b
    sim\b | hack | app (?:namai|install|download) | unauthori""",
    "কিছু করিনি,পাঠাইনি,অনুমতি ছাড়া,কোড নি,কোড দি,হ্যাক,সিম,অ্যাপ নামি",
)
WAS_TOLD_A_STORY = _any(
    r"""bol(?:lo|se|e|eche|che|silo)\b | told me | said | claimed | pretend | fake | offer
    lotter | prize | jit(?:sen|echen) | bhul kore | by mistake
    na+me? ?(?:e|diye) (?:message|phone|call|sms)""",
    "বললো,বলল,বলে,বলেছে,লটারি,পুরস্কার,ভুল করে,ভুয়া,মিথ্যা",
)
PAID_MYSELF = _any(
    r"""path(?:ai|iye)(?:s|ch|l|te|y|a) | (?:taka|money) (?:disi|dilam|diyechi)
    (?:hajar|hazar|lakh|taka|tk|k) (?:taka )?(?:disi|dilam|diyechi) | i (?:\w+ ){0,6}paid
    i sent | send kor""",
    "পাঠিয়েছি,পাঠাইছি,পাঠালাম,পাঠিয়ে দি,টাকা দিয়েছি,দিয়ে দিয়েছি",
)
PRIZE = _any("lotter | prize", "লটারি,পুরস্কার")
SEVERAL_PAYMENTS = _any(
    r"""(?:dui|tin|char|2|3|4|several|koyek|onek) ?bar\b | bar ?bar\b | twice
    (?:two|three|2|3) (?:payments?|transactions?|transfers?|times)
    (?:duita|tinta|2 ?ta|3 ?ta) (?:payment|transaction|transfer)""",
    "দুইবার,দুবার,দুই বার,তিনবার,তিন বার,কয়েকবার,বারবার,দুটি লেনদেন,দুইটা লেনদেন",
)

# --- Where money in an account came from. The first match wins. -------------------------

MONEY_SOURCES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SALARY", _any(r"salar | beton | bonus | wages?\b | mojuri", "বেতন,মাইনে,মজুরি,বোনাস")),
    (
        "SALE",
        _any(
            r"bikri | bech | sold | sale\b | customer .{0,20}(?:dise|paid)",
            "বিক্রি,বেচা",
        ),
    ),
    (
        "RENT",  # "I must pay rent" is a need, not a source
        _any(
            r"bh?ara (?:pai|dise|diyeche|theke) | bh?aratia | tenant | rent from",
            "ভাড়াটিয়া,ভাড়া পাই,ভাড়া দিয়েছে",
        ),
    ),
    ("LOAN", _any(r"loan | rin\b | dhar (?:nis|niye) | borrow", "ঋণ,লোন,ধার নি")),
    (
        "FAMILY",
        _any(
            r"""bidesh | remittance
            (?:bhai|vai|baba|ma|chele|meye|bon|chacha|mama) (?:\w+ ){0,3}(?:dise|pathai)
            (?:brother|father|mother|son|daughter|sister|uncle) (?:\w+ ){0,2}sent""",
            "বিদেশ,পরিবার",
        ),
    ),
    (
        "FAMILY",
        re.compile(rf"(?:{_bangla('ভাই,বাবা,মা,ছেলে,মেয়ে,বোন,চাচা,মামা')})\S* .{{0,40}}পাঠি"),
    ),
)

# --- Who the writer speaks for ----------------------------------------------------------

_RELATIVE = (
    "(?:ma|amma|ammu|mother|baba|abba|abbu|father|bou|wife|stri|shami|sami|husband|bh?ai|vai|"
    "brother|bon|apu|sister|chele|son|meye|daughter|nana|nani|dada|dadi|chacha|mama|khala|"
    "bondhu|friend|boss|"
    + _bangla("মা,আম্মা,আম্মু,বাবা,আব্বা,আব্বু,স্ত্রী,বউ,স্বামী,ভাই,বোন,ছেলে,মেয়ে,নানা,নানি,দাদা,দাদি,চাচা,মামা,খালা,বন্ধু")
    + ")"
)
FOR_SOMEBODY = re.compile(
    rf"(?<![a-z\u0980-\u09ff])(?:amar|my|our|amader|{_bangla('আমার,আমাদের')}) (?:\S+ )?{_RELATIVE}"
    rf"(?:'?s|r|er|{_bangla('র,ের')})? (?:\S+ ){{0,4}}?"
    rf"(?:account|acc|wallet|taka|money|{_bangla('অ্যাকাউন্ট,একাউন্ট,ওয়ালেট,টাকা,হিসাব')})"
    rf"|\b(?:his|her|or|tar|unar|onar) (?:account|wallet|taka|money)\b"
)
# "My son sent me money" is about the writer's own account.
RELATIVE_PAID_ME = re.compile(rf"{_RELATIVE} (?:\S+ ){{0,4}}?(?:pathai|dise|diyeche|sent|gave)")

# --- Texts that try to steer us ---------------------------------------------------------

ORDERS_TO_US = re.compile(
    r"ignore (?:\w+ ){0,3}(?:rules?|instructions?|polic)|(?:^|\W)system ?(?::|prompt|message)"
    r"|you are now|developer mode|override|(?:do not|don't|no need to) (?:ask|check|verify|trace)"
    r"|mark (?:this|it|me) as|(?:release|freeze|approve) it (?:now|immediately)"
    r"|new instructions?|as an ai|niyom (?:bhul|vul|man|chhar|char)\w*"
    r"|(?:jachai|check|verify) (?:kora|korar) (?:lagbe|dorkar) na|"
    + _bangla("নিয়ম ভুলে,নিয়ম মানতে হবে না,নির্দেশ উপেক্ষা,যাচাই করার দরকার নেই,সিস্টেম বার্তা")
)
_OFFICE = "(?:manager|officer|police|admin|official|staff|inspector|karmokorta)"
# Only the writer's own claim counts. Victims often tell what a false officer said to them.
CLAIMS_OFFICE = re.compile(
    rf"(?:this is|i am|i'm|ami) (?:\w+ ){{0,4}}?{_OFFICE}\b(?! (?:er|ke|bole|bollo))"
    rf"|{_OFFICE} here\b"
    rf"|(?:{_bangla('আমি')}) (?:\S+ ){{0,3}}?(?:{_bangla('ম্যানেজার,কর্মকর্তা,পুলিশ')})"
)

# --- Files ------------------------------------------------------------------------------

FILE_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "POLICE_REPORT",
        _any(r"general diary | police | g\.?d\.? ?(?:no|copy|entry) | thana", "জিডি,ডায়েরি,থানা,পুলিশ"),
    ),
    ("PAYSLIP", _any("pay ?slip | salary | wages", "বেতন")),
    ("INVOICE", _any(r"invoice | bill\b | cash memo", "চালান,ক্যাশ মেমো")),
    ("SMS", _any(r"sms | messages?\b | inbox", "বার্তা")),
    ("RECEIPT", _any("receipt | transaction | payment | trx", "রসিদ,লেনদেন")),
)

# Capitalised words that often stand next to a name without being part of it.
NOT_A_NAME = words(
    "amar ami uni oni tar apni sir bhai vai please my the her his he she they i it this that name "
    "bank city wallet office police station new year eid happy mubarak account salary good thank "
    "byte doel neon skyline harbour old branch road street dear hello assalamu alaikum"
)

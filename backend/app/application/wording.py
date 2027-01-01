"""What we tell callers and banks.

Messages about money are fixed sentences filled with checked facts, never model output:
a caller must not be promised something that did not happen. They are written in the
caller's own script. Nothing here names another person or another person's account.
"""

from app.domain.models import CallerInfo, Language, Outcome


def taka(amount: int) -> str:
    """An amount the way people write it: 85,000 Tk."""
    return f"{amount:,} Tk"


_CALLER: dict[str, dict[Language, str]] = {
    "RECOVERED": {
        Language.ENGLISH: "We traced your {stolen} and all of it is now frozen, so it can't be "
        "taken out. Your bank will contact you about returning it. Please keep your police "
        "report (GD) ready, and never share a code or PIN with anyone.",
        Language.BANGLISH: "Apnar {stolen} amra khuje peyechi, puro takai ekhon freeze kora ache, "
        "keu tulte parbe na. Taka ferot deoar bishoye apnar bank jogajog korbe. GD copy ta kache "
        "rakhben, ar code ba PIN karo sathe share korben na.",
        Language.BANGLA: "আপনার {stolen} আমরা খুঁজে পেয়েছি। পুরো টাকাই এখন ফ্রিজ করা আছে, কেউ তুলতে "
        "পারবে না। টাকা ফেরতের বিষয়ে আপনার ব্যাংক যোগাযোগ করবে। জিডির কপি কাছে রাখুন, আর কোড বা PIN "
        "কাউকে দেবেন না।",
    },
    "PARTIAL": {
        Language.ENGLISH: "We froze {frozen} of your {stolen}. The other {missing} had already "
        "left before it could be stopped. Your bank will contact you about the frozen money. "
        "Please make a police report (GD) for the rest.",
        Language.BANGLISH: "Apnar {stolen} er moddhe {frozen} amra freeze korte perechi. Baki "
        "{missing} thamanor agei beriye geche. Freeze kora takar bishoye apnar bank jogajog "
        "korbe. Baki takar jonno GD korben.",
        Language.BANGLA: "আপনার {stolen}-এর মধ্যে {frozen} আমরা ফ্রিজ করতে পেরেছি। বাকি {missing} "
        "থামানোর আগেই বেরিয়ে গেছে। ফ্রিজ করা টাকার বিষয়ে আপনার ব্যাংক যোগাযোগ করবে। বাকি টাকার জন্য "
        "জিডি করুন।",
    },
    "LOST": {
        Language.ENGLISH: "We are sorry. We followed your {stolen}, but it had left the accounts "
        "before a bank could freeze it. We gave your bank the full trail. Please make a police "
        "report (GD) and contact your bank.",
        Language.BANGLISH: "Amra dukkhito. Apnar {stolen} amra onushoron korechi, kintu freeze "
        "korar agei taka beriye geche. Puro tothyo apnar bank ke deoa hoyeche. Doya kore GD "
        "korben ebong bank er sathe jogajog korben.",
        Language.BANGLA: "আমরা দুঃখিত। আপনার {stolen} আমরা অনুসরণ করেছি, কিন্তু ফ্রিজ করার আগেই টাকা "
        "বেরিয়ে গেছে। সব তথ্য আপনার ব্যাংককে দেওয়া হয়েছে। অনুগ্রহ করে জিডি করুন এবং ব্যাংকের সঙ্গে যোগাযোগ "
        "করুন।",
    },
    "TEMPORARY": {
        Language.ENGLISH: "{frozen} of your money is held by a temporary freeze only. The bank "
        "needs your police report (GD copy) to make it permanent. Please take it to your bank "
        "as soon as you can.",
        Language.BANGLISH: "Apnar {frozen} ekhon shudhu osthayi bhabe freeze ache. Sthayi korte "
        "bank er GD copy lagbe. Joto taratari paren GD copy bank e din.",
        Language.BANGLA: "আপনার {frozen} এখন শুধু অস্থায়ীভাবে ফ্রিজ আছে। স্থায়ী করতে ব্যাংকের জিডির কপি "
        "লাগবে। যত তাড়াতাড়ি সম্ভব জিডির কপি ব্যাংকে দিন।",
    },
    # Sent while the case is still open.
    "SAFE_FOR_NOW": {
        Language.ENGLISH: "Good news: {frozen} of your {stolen} is frozen and can't be taken out. "
        "We keep watching until the end of the night. Please make a police report (GD), and "
        "never share a code or PIN with anyone.",
        Language.BANGLISH: "Bhalo khobor: apnar {stolen} er moddhe {frozen} freeze kora hoyeche, "
        "keu tulte parbe na. Raat shesh howa porjonto amra nojor rakhchi. Doya kore GD korben, ar "
        "code ba PIN karo sathe share korben na.",
        Language.BANGLA: "ভালো খবর: আপনার {stolen}-এর মধ্যে {frozen} ফ্রিজ করা হয়েছে, কেউ তুলতে পারবে না। রাত শেষ "
        "হওয়া পর্যন্ত আমরা নজর রাখছি। অনুগ্রহ করে জিডি করুন, আর কোড বা PIN কাউকে দেবেন না।",
    },
    "NOT_THEFT": {
        Language.ENGLISH: "We checked this payment against the bank records. They don't show a "
        "theft, so we can't freeze anyone's money for it. If this is a disagreement about goods "
        "or a debt, please settle it with the other side or through your bank's complaints desk.",
        Language.BANGLISH: "Amra ei payment ta bank er record er sathe miliye dekhechi. Record e "
        "churir proman nei, tai karo taka freeze kora jabe na. Malamal ba dena-paona niye "
        "jhamela hole onno pokkher sathe ba bank er complaint desk e kotha bolun.",
        Language.BANGLA: "আমরা এই লেনদেনটি ব্যাংকের রেকর্ডের সঙ্গে মিলিয়ে দেখেছি। রেকর্ডে চুরির প্রমাণ নেই, "
        "তাই কারও টাকা ফ্রিজ করা যাবে না। পণ্য বা দেনা-পাওনা নিয়ে সমস্যা হলে অপর পক্ষের সঙ্গে বা ব্যাংকের "
        "অভিযোগ ডেস্কে কথা বলুন।",
    },
    "NOT_FOUND": {
        Language.ENGLISH: "We could not find the payment you describe in the bank records, so we "
        "could not act on it. If money is missing, please write again with the transaction id.",
        Language.BANGLISH: "Apni je payment er kotha bolechen, bank er record e seta khuje pai "
        "nai, tai kichu kora jay nai. Taka kom hole transaction id diye abar likhun.",
        Language.BANGLA: "আপনি যে লেনদেনের কথা বলেছেন, ব্যাংকের রেকর্ডে তা খুঁজে পাইনি, তাই ব্যবস্থা নেওয়া "
        "যায়নি। টাকা কম থাকলে ট্রানজ্যাকশন আইডি দিয়ে আবার লিখুন।",
    },
    "ON_BEHALF": {
        Language.ENGLISH: "Thank you. We received your report and are acting on it. Because the "
        "account isn't yours, we can't share any details. The account owner can write through "
        "their own bank, and should make a police report (GD).",
        Language.BANGLISH: "Dhonnobad. Apnar report amra peyechi ebong byabostha nicchi. Account "
        "ta apnar na, tai kono details deoa jabe na. Account er malik nijer bank er maddhome "
        "likhte paren, ebong GD kora dorkar.",
        Language.BANGLA: "ধন্যবাদ। আপনার অভিযোগ আমরা পেয়েছি এবং ব্যবস্থা নিচ্ছি। অ্যাকাউন্টটি আপনার নয়, তাই "
        "কোনো তথ্য দেওয়া যাবে না। অ্যাকাউন্টের মালিক নিজের ব্যাংকের মাধ্যমে লিখতে পারেন, এবং জিডি করা "
        "দরকার।",
    },
    "ALREADY_HANDLED": {
        Language.ENGLISH: "We already have a report about this payment and have dealt with it. "
        "You don't need to do anything else with us. Please keep your police report (GD) ready.",
        Language.BANGLISH: "Ei payment niye amra agei report peyechi ebong byabostha niyechi. "
        "Amader kache ar kichu korte hobe na. GD copy ta kache rakhben.",
        Language.BANGLA: "এই লেনদেন নিয়ে আমরা আগেই অভিযোগ পেয়েছি এবং ব্যবস্থা নিয়েছি। আমাদের কাছে আর কিছু "
        "করতে হবে না। জিডির কপি কাছে রাখুন।",
    },
    "RELEASED": {
        Language.ENGLISH: "We checked your account and the freeze on {frozen} was a mistake. It "
        "has been lifted and you can use the money now. We are sorry for the trouble.",
        Language.BANGLISH: "Apnar account amra check korechi, {frozen} er freeze ta bhul chilo. "
        "Freeze tule neoa hoyeche, ekhon taka byabohar korte parben. Oshubidhar jonno dukkhito.",
        Language.BANGLA: "আপনার অ্যাকাউন্ট আমরা যাচাই করেছি, {frozen}-এর ফ্রিজটি ভুল ছিল। ফ্রিজ তুলে নেওয়া "
        "হয়েছে, এখন টাকা ব্যবহার করতে পারবেন। অসুবিধার জন্য আমরা দুঃখিত।",
    },
    "RELEASE_REFUSED": {
        Language.ENGLISH: "We checked your request, but what you told us doesn't match the bank "
        "records, so the freeze on {frozen} stays for now. If you have papers that show where "
        "the money came from, please take them to your bank.",
        Language.BANGLISH: "Apnar onurodh amra check korechi, kintu apnar kotha bank er record er "
        "sathe mele nai, tai {frozen} er freeze apatoto thakbe. Taka kotha theke esheche tar "
        "kagoj thakle bank e niye jan.",
        Language.BANGLA: "আপনার অনুরোধ আমরা যাচাই করেছি, কিন্তু আপনার কথা ব্যাংকের রেকর্ডের সঙ্গে মেলেনি, তাই "
        "{frozen}-এর ফ্রিজ আপাতত থাকবে। টাকা কোথা থেকে এসেছে তার কাগজ থাকলে ব্যাংকে নিয়ে যান।",
    },
    "NO_FREEZE": {
        Language.ENGLISH: "We looked at your accounts and found no fraud freeze on them. If a "
        "payment doesn't go through, please ask your bank; it may be a different kind of hold.",
        Language.BANGLISH: "Apnar account gulo dekhechi, kono fraud freeze nei. Taka pathate na "
        "parle bank ke jiggesh korun, onno karone atke thakte pare.",
        Language.BANGLA: "আপনার অ্যাকাউন্টগুলো দেখেছি, কোনো ফ্রড ফ্রিজ নেই। টাকা পাঠাতে না পারলে ব্যাংকে "
        "জিজ্ঞাসা করুন, অন্য কারণে আটকে থাকতে পারে।",
    },
    "PRIVATE": {
        Language.ENGLISH: "We can't share anything about an account that isn't yours, not even "
        "with family. The owner can write through their own bank. If you know of a stolen "
        "payment, send its transaction id and we will act on it at once.",
        Language.BANGLISH: "Je account apnar na, tar kono tothyo deoa jay na, poribarer keu holeo "
        "na. Malik nijer bank er maddhome likhte paren. Churir kono payment jana thakle "
        "transaction id din, amra shathe shathe byabostha nibo.",
        Language.BANGLA: "যে অ্যাকাউন্ট আপনার নয়, তার কোনো তথ্য দেওয়া যায় না, পরিবারের কেউ হলেও নয়। মালিক "
        "নিজের ব্যাংকের মাধ্যমে লিখতে পারেন। চুরির কোনো লেনদেন জানা থাকলে ট্রানজ্যাকশন আইডি দিন, আমরা "
        "সঙ্গে সঙ্গে ব্যবস্থা নেব।",
    },
    "THANKS": {
        Language.ENGLISH: "Thank you for your kind words. We are here day and night if you need us.",
        Language.BANGLISH: "Apnar shundor kothar jonno dhonnobad. Dorkar hole din-raat amra achi.",
        Language.BANGLA: "আপনার সুন্দর কথার জন্য ধন্যবাদ। দরকার হলে দিনরাত আমরা আছি।",
    },
    # Used when a case has callers who don't own the account: no amounts, no outcome.
    "SHARED_CASE": {
        Language.ENGLISH: "We have finished our work on the payment reported in this case. To "
        "protect the account owner, only the owner can get the details, through their own bank. "
        "Please make a police report (GD) if you haven't yet.",
        Language.BANGLISH: "Ei case er payment niye amader kaj shesh. Account er malik er "
        "nirapottar jonno details shudhu malik nijer bank theke jante parben. GD na kore thakle "
        "kore niben.",
        Language.BANGLA: "এই কেসের লেনদেন নিয়ে আমাদের কাজ শেষ। অ্যাকাউন্টের মালিকের নিরাপত্তার জন্য বিস্তারিত শুধু "
        "মালিক নিজের ব্যাংক থেকে জানতে পারবেন। জিডি না করে থাকলে করে নিন।",
    },
    "SPAM": {
        Language.ENGLISH: "This line is for help with your bank account. If you have a question "
        "about your account or a payment, please write to us about that.",
        Language.BANGLISH: "Ei line ta apnar bank account er shahajjer jonno. Account ba payment "
        "niye proshno thakle likhun.",
        Language.BANGLA: "এই লাইনটি আপনার ব্যাংক অ্যাকাউন্টের সাহায্যের জন্য। অ্যাকাউন্ট বা লেনদেন নিয়ে প্রশ্ন "
        "থাকলে লিখুন।",
    },
    "UNCLEAR": {
        Language.ENGLISH: "We could not understand what you need. If money was taken, please write "
        "the transaction id, the amount and the time. Otherwise, tell us your question.",
        Language.BANGLISH: "Apnar ki dorkar ta bujhte pari nai. Taka churi hole transaction id, "
        "koto taka ar kokhon ta likhun. Na hole apnar proshno ta likhun.",
        Language.BANGLA: "আপনার কী দরকার তা বুঝতে পারিনি। টাকা চুরি হলে ট্রানজ্যাকশন আইডি, কত টাকা আর কখন "
        "তা লিখুন। নইলে আপনার প্রশ্নটি লিখুন।",
    },
}


def to_caller(key: str, language: Language, *, stolen: int = 0, frozen: int = 0) -> str:
    """A fixed message in the caller's own language and script, with checked amounts."""
    return _CALLER[key][language].format(
        stolen=taka(stolen), frozen=taka(frozen), missing=taka(max(stolen - frozen, 0))
    )


OUTCOME_WORDS: dict[Outcome, str] = {
    Outcome.RECOVERED: "All of the stolen money is frozen",
    Outcome.PARTIAL: "Part of the stolen money is frozen",
    Outcome.LOST: "None of the stolen money could be saved",
    Outcome.REJECTED: "No action: the records don't support the request",
    Outcome.DUPLICATE: "Another case already covers this",
    Outcome.RELEASED: "The freeze was a mistake and was lifted",
    Outcome.RELEASE_REFUSED: "The freeze stays",
}

ASK_WORDS: dict[CallerInfo, str] = {
    CallerInfo.TRANSACTION_ID: "the transaction id",
    CallerInfo.AMOUNT_AND_TIME: "how much and when",
    CallerInfo.RECIPIENT: "who the money went to",
    CallerInfo.PAYMENT_PROOF: "a receipt or a photo of an SMS",
    CallerInfo.ONE_TIME_CODE: "the one-time code",
    CallerInfo.RECENT_ACTIVITY: "what happened on the account recently",
    CallerInfo.POLICE_REPORT: "the police report",
    CallerInfo.HOW_IT_HAPPENED: "how it happened",
    CallerInfo.SOURCE_OF_MONEY: "where the money came from",
}

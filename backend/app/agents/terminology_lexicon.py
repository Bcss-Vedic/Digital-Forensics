"""Centralized, extensible Bag-of-Words & Multilingual Terminology Lexicon.

Derived from `consolidated-list.txt` (controlled substance names, alternative names,
abbreviations, and Hindi/Hinglish colloquial/logistics/payment terms).

FORENSIC RULE:
A keyword, slang term, or abbreviation in this lexicon NEVER constitutes proof of
criminal or drug-related activity. Every entry MUST carry benign alternative meanings,
and all matches require surrounding conversation context and human examiner review.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TerminologyEntry:
    """Single lexicon entry with aliases, candidate meanings, and benign alternatives."""

    term: str
    category: str
    language: str
    aliases: tuple[str, ...] = field(default_factory=tuple)
    possible_meanings: tuple[str, ...] = field(default_factory=tuple)
    benign_alternatives: tuple[str, ...] = field(default_factory=tuple)


# Core colloquial, packaging, substance-slang, logistics, and payment entries
TERMINOLOGY_LEXICON: dict[str, TerminologyEntry] = {
    # --- Colloquial / Address ---
    "bhai": TerminologyEntry(
        term="bhai",
        category="colloquial_address",
        language="Hindi/Urdu (transliterated)",
        aliases=("bhai", "bhaiya", "bro"),
        possible_meanings=("Brother / friend / informal address",),
        benign_alternatives=("Everyday polite or friendly greeting among peers or colleagues.",),
    ),
    # --- Packaging & Quantity ---
    "packet": TerminologyEntry(
        term="packet",
        category="packaging_quantity",
        language="English / Hinglish",
        aliases=("packet", "package", "pkt", "pkts", "packets", "pack"),
        possible_meanings=("Small wrapped parcel or pouch", "Courier package"),
        benign_alternatives=("Standard retail item, snacks, documents, or e-commerce parcel.",),
    ),
    "pudiya": TerminologyEntry(
        term="pudiya",
        category="packaging_quantity",
        language="Hindi (transliterated)",
        aliases=("pudiya", "pudiyan", "pudi", "puria"),
        possible_meanings=("Small paper-folded packet",),
        benign_alternatives=("Traditional paper-wrapped spices, paan/supari, or herbal medicine.",),
    ),
    "gram": TerminologyEntry(
        term="gram",
        category="packaging_quantity",
        language="English / Hinglish",
        aliases=("gram", "grams", "gm", "gms"),
        possible_meanings=("Weight measurement in grams",),
        benign_alternatives=("Cooking ingredients, gold/jewelry weight, coffee, or shipping weight.",),
    ),
    "tola": TerminologyEntry(
        term="tola",
        category="packaging_quantity",
        language="Hindi/Urdu (transliterated)",
        aliases=("tola", "tolas", "tolaa"),
        possible_meanings=("Traditional South Asian weight unit (~11.66 grams)",),
        benign_alternatives=("Commonly used for gold, silver, perfume/attar, or spices.",),
    ),
    "piece": TerminologyEntry(
        term="piece",
        category="packaging_quantity",
        language="English / Hinglish",
        aliases=("piece", "pieces", "pc", "pcs"),
        possible_meanings=("Individual unit or item count",),
        benign_alternatives=("Standard retail/wholesale unit count for any merchandise.",),
    ),
    # --- Substance / Slang & Hindi Colloquial ---
    "maal": TerminologyEntry(
        term="maal",
        category="substance_slang",
        language="Hindi/Urdu (transliterated)",
        aliases=("maal", "mal"),
        possible_meanings=("Goods, merchandise, or unspecified item",),
        benign_alternatives=("Routine commercial stock, clothing, electronics, or shop inventory.",),
    ),
    "stuff": TerminologyEntry(
        term="stuff",
        category="substance_slang",
        language="English",
        aliases=("stuff", "stuf"),
        possible_meanings=("Unspecified items or material",),
        benign_alternatives=("General everyday word for personal belongings or supplies.",),
    ),
    "score": TerminologyEntry(
        term="score",
        category="substance_slang",
        language="English",
        aliases=("score", "scored", "scoring"),
        possible_meanings=("Obtain or acquire an item",),
        benign_alternatives=("Sports score, exam marks, music score, or video game points.",),
    ),
    "green": TerminologyEntry(
        term="green",
        category="substance_slang",
        language="English / Hinglish",
        aliases=("green", "hara", "hari", "kala"),
        possible_meanings=("Color descriptor or informal herbal/resin reference",),
        benign_alternatives=("Color of clothing, vegetables, traffic light, or ink/folder.",),
    ),
    "cannabis": TerminologyEntry(
        term="cannabis",
        category="substance_slang",
        language="English / Hindi (transliterated)",
        aliases=("cannabis", "charas", "hashish", "ganja", "bong", "joint", "thc", "dronabinol", "hhc"),
        possible_meanings=("Cannabis / cannabis resin or smoking paraphernalia reference",),
        benign_alternatives=("News article, medical/botanical discussion, song lyrics, or joint (anatomy/carpentry).",),
    ),
    "heroin": TerminologyEntry(
        term="heroin",
        category="substance_slang",
        language="English / Hindi (transliterated)",
        aliases=("heroin", "smack", "chitta", "chita", "brown_sugar"),
        possible_meanings=("Opioid/heroin or regional slang reference",),
        benign_alternatives=("News/awareness discussion, song lyrics, or literal brown sugar (baking/grocery).",),
    ),
    "opium": TerminologyEntry(
        term="opium",
        category="substance_slang",
        language="English / Hindi (transliterated)",
        aliases=("opium", "chandu", "madak", "poppy"),
        possible_meanings=("Opium or poppy derivative reference",),
        benign_alternatives=("Personal name ('Chandu'), culinary poppy seeds (khus-khus), or historical discussion.",),
    ),
    "cocaine": TerminologyEntry(
        term="cocaine",
        category="substance_slang",
        language="English",
        aliases=("cocaine", "coke", "cok", "coca"),
        possible_meanings=("Cocaine or coca derivative reference",),
        benign_alternatives=("Coca-Cola / soft drink ('coke'), metallurgical coke, or news discussion.",),
    ),
    "powder": TerminologyEntry(
        term="powder",
        category="substance_slang",
        language="English",
        aliases=("powder", "dust"),
        possible_meanings=("Fine powder substance",),
        benign_alternatives=("Protein powder, talcum, spices, flour, or cosmetics.",),
    ),
    "ice": TerminologyEntry(
        term="ice",
        category="substance_slang",
        language="English",
        aliases=("ice", "crystal", "glass"),
        possible_meanings=("Crystalline substance or literal ice",),
        benign_alternatives=("Frozen water, beverages, jewelry/glassware, or screen protector.",),
    ),
    "mdma": TerminologyEntry(
        term="mdma",
        category="substance_slang",
        language="English",
        aliases=("mdma", "ecstasy", "mda", "methylone"),
        possible_meanings=("Synthetic entactogen/stimulant reference",),
        benign_alternatives=("Emotional state ('ecstasy'), music/festival reference, or medical literature.",),
    ),
    "lsd": TerminologyEntry(
        term="lsd",
        category="substance_slang",
        language="English",
        aliases=("lsd", "lsd-25", "lysergide", "stp", "dom"),
        possible_meanings=("Hallucinogen reference",),
        benign_alternatives=("Technical acronym (Limited Slip Differential, Document Object Model), or personal name.",),
    ),
    "mephedrone": TerminologyEntry(
        term="mephedrone",
        category="substance_slang",
        language="English / Hinglish",
        aliases=("mephedrone", "meow", "4-mmc", "4-mec", "4-cmc", "clephedrone"),
        possible_meanings=("Synthetic cathinone reference",),
        benign_alternatives=("Pet/cat sound ('meow'), chat joke, or chemistry literature.",),
    ),
    "methamphetamine": TerminologyEntry(
        term="methamphetamine",
        category="substance_slang",
        language="English",
        aliases=("methamphetamine", "metamfetamine", "amfetamine", "amphetamine", "methcathinone"),
        possible_meanings=("Amphetamine-class stimulant reference",),
        benign_alternatives=("Medical/prescription ADHD discussion or news/educational content.",),
    ),
    # --- Logistics & Handoff ---
    "drop": TerminologyEntry(
        term="drop",
        category="logistics_handoff",
        language="English",
        aliases=("drop", "dropoff", "drop-off", "deliver", "delivery", "parcel", "courier"),
        possible_meanings=("Physical handoff or delivery of an item",),
        benign_alternatives=("Routine courier delivery, ride-share drop-off, or food delivery.",),
    ),
    "pickup": TerminologyEntry(
        term="pickup",
        category="logistics_handoff",
        language="English",
        aliases=("pickup", "pick-up", "collect", "uthana"),
        possible_meanings=("Collecting an item or person from a location",),
        benign_alternatives=("Picking up a parcel, friend, laundry, or office supplies.",),
    ),
    "location": TerminologyEntry(
        term="location",
        category="logistics_handoff",
        language="English / Hinglish",
        aliases=("location", "loc", "pin", "spot", "point", "gate", "warehouse"),
        possible_meanings=("Meeting or handoff coordinates/place",),
        benign_alternatives=("Normal navigation pin for meeting friends or deliveries.",),
    ),
    # --- Payment & Pricing ---
    "rate": TerminologyEntry(
        term="rate",
        category="payment_pricing",
        language="English / Hinglish",
        aliases=("rate", "price", "bhav", "daam", "hisab", "khata"),
        possible_meanings=("Unit price, accounting balance, or quotation",),
        benign_alternatives=("Standard retail pricing, shopkeeper khata, or business invoicing.",),
    ),
    "ledger": TerminologyEntry(
        term="ledger",
        category="payment_pricing",
        language="English",
        aliases=("ledger", "ledgers", "book", "khata"),
        possible_meanings=("Accounting book / financial record", "Inventory log"),
        benign_alternatives=("Routine business bookkeeping or shop inventory tracking.",),
    ),
    "cash": TerminologyEntry(
        term="cash",
        category="payment_pricing",
        language="English / Hinglish",
        aliases=("cash", "rokda", "upi", "gpay", "paytm", "phonepe", "advance"),
        possible_meanings=("Payment method or settlement",),
        benign_alternatives=("Ordinary household, rent, or commercial payment.",),
    ),
}

# Controlled substance & pharmaceutical reference names from consolidated-list.txt (Section 1 & 2)
CONSOLIDATED_SUBSTANCE_NAMES: tuple[str, ...] = (
    "acetorphine", "acetyldihydrocodeine", "acetylmethadol", "alfentanil", "allylprodine",
    "alphacetylmethadol", "alphameprodine", "alphamethadol", "alphaprodine", "anileridine",
    "amobarbital", "amfepramone", "aminorex", "amineptine", "allobarbital", "alprazolam",
    "benzethidine", "benzylmorphine", "betacetylmethadol", "betameprodine", "betamethadol",
    "betaprodine", "bezitramide", "brolamfetamine", "buprenorphine", "butalbital",
    "butobarbital", "brotizolam", "bromazepam", "barbital", "benzfetamine", "benzphetamine",
    "benzylpiperazine", "butyrfentanyl", "carfentanil", "carisoprodol", "cathine",
    "cathinone", "codeine", "codoxime", "clonitazene", "clonazepam", "clobazam",
    "clonazolam", "clorazepate", "clotiazepam", "cloxazolam", "chlordiazepoxide",
    "camazepam", "cyclobarbital", "cyclopropylfentanyl", "desomorphine", "dextromoramide",
    "dextropropoxyphene", "diampromide", "diethylthiambutene", "difenoxin", "dihydrocodeine",
    "dihydromorphine", "dihydroetorphine", "dimenoxadol", "dimepheptanol",
    "dimethylthiambutene", "dioxaphetyl", "diphenoxylate", "dipipanone", "drotebanol",
    "ecgonine", "ethylmethylthiambutene", "ethylmorphine", "etonitazene", "etorphine",
    "etoxeridine", "etonitazepyne", "etazene", "etizolam", "ethylone", "ethylphenidate",
    "eutylone", "fenetylline", "fentanyl", "flunitrazepam", "flurazepam", "fludiazepam",
    "flubromazolam", "flubromazepam", "flualprazolam", "glutethimide", "ghb",
    "hydrocodone", "hydromorphinol", "hydromorphone", "hydroxypethidine",
    "hexahydrocannabinol", "isomethadone", "isotonitazene", "ketobemidone", "ketamine",
    "levomethorphan", "levomoramide", "levophenacylmorphan", "levorphanol",
    "levamfetamine", "levomethamphetamine", "loprazolam", "lorazepam", "lormetazepam",
    "methadone", "methyldesorphine", "methyldihydromorphine", "metopon", "morpheridine",
    "morphine", "mppp", "myrophine", "metazocine", "mescaline", "methaqualone",
    "mecloqualone", "methylphenidate", "mdpv", "methoxetamine", "mxe", "methiopropamine",
    "mpa", "methoxyacetylfentanyl", "metonitazene", "nicocodine", "nicodicodine",
    "nicomorphine", "noracymethadol", "norcodeine", "norlevorphanol", "normethadone",
    "normorphine", "norpipanone", "nordazepam", "nimetazepam", "nitrazepam", "oripavine",
    "ocfentanil", "oxycodone", "oxymorphone", "oxazepam", "oxazolam", "pethidine",
    "pepap", "phenadoxone", "phenampromide", "phenazocine", "phenomorphan",
    "phenoperidine", "pholcodine", "piminodine", "piritramide", "proheptazine",
    "properidine", "propiram", "phencyclidine", "pcp", "phenmetrazine", "pentazocine",
    "pentobarbital", "pemoline", "phendimetrazine", "phenobarbital", "phentermine",
    "pinazepam", "pipradrol", "prazepam", "pyrovalerone", "psilocybine", "psilocine",
    "psilotsin", "protonitazene", "parahexyl", "pma", "pmma", "pentedrone",
    "rolicyclidine", "racemethorphan", "racemoramide", "racemorphan", "remifentanil",
    "secobarbital", "secbutabarbital", "sufentanil", "tenamfetamine", "tenocyclidine",
    "tilidine", "trimeperidine", "tramadol", "thebacon", "thebaine", "thiofentanyl",
    "tetrazepam", "temazepam", "triazolam", "vinylbital", "zipeprol", "zolpidem",
    "eticyclidine", "lefetamine", "dexamfetamine", "dexamphetamine", "diethylpropion",
)

for _substance in CONSOLIDATED_SUBSTANCE_NAMES:
    if _substance not in TERMINOLOGY_LEXICON:
        TERMINOLOGY_LEXICON[_substance] = TerminologyEntry(
            term=_substance,
            category="controlled_substance_reference",
            language="English / Pharmacological",
            aliases=(_substance,),
            possible_meanings=(f"Reference to controlled or pharmaceutical substance '{_substance}'",),
            benign_alternatives=(
                "Legitimate medical prescription, pharmacy/hospital record, academic/chemistry text, or news article.",
            ),
        )


def get_terminology_lexicon() -> dict[str, TerminologyEntry]:
    """Return the configured bag-of-words terminology lexicon."""
    return TERMINOLOGY_LEXICON


def expand_query_with_lexicon(query: str) -> str:
    """Expand a search query with related lexicon terms for better Qdrant semantic mapping."""
    q_lower = query.lower()
    tokens = set(re.findall(r"[a-z0-9_-]+", q_lower))
    expansions: list[str] = []

    category_triggers = {
        "payment_pricing": {"pay", "payment", "price", "money", "cost", "cash", "rate", "hisab"},
        "logistics_handoff": {"deliver", "delivery", "pickup", "drop", "handoff", "courier", "parcel", "meet"},
        "packaging_quantity": {"quantity", "weight", "gram", "packet", "pudiya", "tola", "pack"},
        "substance_slang": {"drug", "drugs", "slang", "maal", "stuff", "powder", "peddler", "substance"},
    }

    matched_categories = {
        cat for cat, triggers in category_triggers.items() if tokens & triggers
    }

    by_category: dict[str, list[str]] = {}
    for entry in TERMINOLOGY_LEXICON.values():
        if entry.category in matched_categories or (tokens & set(entry.aliases)):
            by_category.setdefault(entry.category, []).extend(entry.aliases[:2])

    for cat_terms in by_category.values():
        expansions.extend(list(dict.fromkeys(cat_terms))[:8])

    if not expansions:
        return query
    deduped = list(dict.fromkeys(expansions))[:30]
    return f"{query} ({' '.join(deduped)})"

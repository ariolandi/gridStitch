"""Предложения за еквивалентни кодове (между брандове) по цвят, покритие и нюанс.
Това са ЕВРИСТИКИ по имената на цветовете, не официални съответствия: винаги се маркират като непроверени."""
import re

FAMILIES = [("червен", "red|siam|ruby|червен|бордо|burgundy"), ("оранжев", "orange|оранж|tangerine|salmon|сьомга"), ("жълт", "yellow|жълт|lemon|canary"),
            ("топаз", "topaz|топаз|amber|кехлибар"), ("зелен", "green|зелен|emerald|смарагд|olive|маслин|peridot|перидот|lime"),
            ("син", "blue|син|navy|cobalt|sapphire|сапфир|montana|capri"), ("тюркоаз", "turquoise|тюркоаз|aqua|аква|teal"),
            ("лилав", "purple|lilac|violet|лилав|лила|морав|amethyst|аметист|fuchsia|фуксия"), ("розов", "pink|розов|rose|роза"),
            ("бял", "white|бял|opal|опал|alabaster"), ("черен", "black|черн|jet|moss"), ("сив", "gr[ae]y|сив|smoky|smokey|графит"),
            ("кафяв", "brown|кафяв|cinnamon|coffee|chocolate|шоколад"), ("златен", "gold|злат"), ("сребърен", "silver|сребр|сребро"),
            ("меден", "copper|мед|бронз|bronze"), ("кристал", "crystal|кристал|clear|прозрачен|transparent")]
FINISHES = [("SL", r"сребърен отвор|silver\s*-?lined|silverlined"), ("мат", r"мат|matte|frosted|satin"), ("ирис", r"ирис|iris"),
            ("рейнбоу", r"рейнбоу|rainbow|\bab\b"), ("галв", r"galvanized|duracoat|галван|електрик"), ("прозр", r"transparent|прозрачен")]
SHADES = [("светъл", r"светл|светъл|light|\blt\b|pale"), ("тъмен", r"тъмн|тъмен|dark|\bdk\b|deep")]

def sig(text):
    t = re.sub(r"\([^)]*\)", " ", (text or "").lower())
    fin = []
    for name, pat in FINISHES:
        if re.search(pat, t): fin.append(name); t = re.sub(pat, " ", t)
    shade = [n for n, p in SHADES if re.search(p, t)]
    for _, p in SHADES: t = re.sub(p, " ", t)
    fam = [n for n, p in FAMILIES if re.search(p, t)]
    return tuple(fam), tuple(fin), tuple(shade)

def generate(db):
    """Добавя нови предложения (отхвърлените и потвърдените не се пипат). Връща броя нови записи."""
    prods = {}
    for color, brand, code in db.execute("SELECT color, brand, code FROM materials WHERE category='seed bead' AND color IS NOT NULL ORDER BY id"):
        prods.setdefault(color, set()).add((brand, code))
    S = {c: sig(c) for c in prods}
    brands = {c: {b for b, _ in v} for c, v in prods.items()}
    names = list(prods)
    added = 0
    for i, p in enumerate(names):
        for q in names[i + 1:]:
            (fp, ffp, sp), (fq, ffq, sq) = S[p], S[q]
            if not fp or fp != fq or ffp != ffq or brands[p] & brands[q]: continue   # без общ бранд: иначе би били два различни кода на един бранд
            note = "по цвят, покритие и нюанс" if sp == sq else "по цвят и покритие; нюансът се различава — провери"
            pair = " || ".join(sorted((p, q)))
            for target, other in ((p, q), (q, p)):
                for b, c in sorted(prods[other]):
                    cur = db.execute("INSERT OR IGNORE INTO equivalents(color_key,brand,code,status,pair,source_color,note) VALUES(?,?,?,'suggested',?,?,?)",
                                     (target, b, c, pair, other, note))
                    added += cur.rowcount
    return added

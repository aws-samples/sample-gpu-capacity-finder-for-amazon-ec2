"""Which EC2 instance types this deployment covers, and which of them get Spot placement scores.

Two sets, each decided in one place so every consumer agrees:

* The page set (tracked): every accelerator instance family by the AWS naming rule, a name that
  starts with "g", "p" or "trn" followed by the generation number (g4dn, g5, g6e, g7e, p4d, p5en,
  p6-b200, p7-rubin, trn2, trn3, and families EC2 adds later); the Trainium families count from
  PAGE_MIN_GENERATION (trn1 is left out). Other names (gr6, inf2, vt1, dl1) are left out. The supply
  matrix, prices, quotas, test launches and Spot score alerts use it. The probe role's IAM condition
  cannot express "a digit follows", so it uses WILDCARDS ("g*", "p*", "trn*") and the API's guard
  enforces the rule before any launch request.
* The Spot score set (scored): the tracked types that the Spot score patterns select. AWS restricts
  how many different Spot placement score requests an account can make, and every scored family
  costs one request per accelerator count and per 10 Regions that sell it (score_groups), so only
  these types get scores. Two modes:
  - auto (the default of a deployment): the score updater picks the families once a day with
    auto_patterns: per letter, the newest `generations` generations that EC2 offers, from the
    minimum generation of the letter, minus the excluded types.
  - manual: the deploy setting `spotScoreFamilies` lists the patterns (instance-type patterns such
    as "p5.*"); DEFAULT_SPOT_SCORE_PATTERNS when no list is given.
  A pattern that starts with "!" excludes the types it matches.

Capacity Blocks use neither set: they follow each Region's own detected list
(capacity_blocks.supported_types).
"""
import fnmatch
import re

# The page set: a family name of the letters "g", "p" or "trn", then the generation number.
GPU_FAMILY_RE = re.compile(r"^(g|p|trn)(\d+)")
# The oldest generation of a letter that the page covers (a letter without an entry: every one).
PAGE_MIN_GENERATION = {"trn": 2}
# The instance-type wildcards that cover the page set, for an EC2 filter and the probe IAM
# condition. They are wider than the rule (g* also matches gr6, trn* also matches trn1), so
# callers narrow with tracked().
WILDCARDS = ("g*", "p*", "trn*")
# The default Spot score set: g6e, g7, g7e, p5, p5e, p5en, p6-b200, p6-b300. Each pattern names one
# family with every size: "g7.*" matches g7.xlarge but not g7e.xlarge (the dot comes right after
# the family name).
DEFAULT_SPOT_SCORE_PATTERNS = ("g6e.*", "g7.*", "g7e.*", "p5.*", "p5e.*", "p5en.*", "p6-b200.*", "p6-b300.*")
# A pattern that names one family with every size: "p6-b200.*" -> "p6-b200".
_WHOLE_FAMILY_RE = re.compile(r"^([a-z][a-z0-9-]*)\.\*$")
# The cache tag of offering items built for the page set (see cache_tag).
_PAGE_SET_TAG = "gpu:g*,p*,trn*"


def family_of(itype):
    """The family part of an instance type name ("g6e.xlarge" -> "g6e"); a bare family stays itself."""
    return itype.split(".", 1)[0]


def generation(itype):
    """(letter, generation number) of an instance type or family name ("g6e.xlarge" -> ("g", 6),
    "trn2.48xlarge" -> ("trn", 2)); None for a name outside the naming rule (gr6, inf2, m5)."""
    found = GPU_FAMILY_RE.match(family_of(itype)) if isinstance(itype, str) else None
    return (found.group(1), int(found.group(2))) if found else None


def tracked(itype):
    """True when the instance type (or bare family name) is in the page set: an accelerator family
    by the naming rule (and, for Trainium, from PAGE_MIN_GENERATION). The single check every
    consumer shares."""
    found = generation(itype)
    return bool(found) and found[1] >= PAGE_MIN_GENERATION.get(found[0], 0)


def filter_values():
    """The instance-type values for an EC2 `DescribeInstanceTypeOfferings` filter and for the probe
    IAM condition: wide enough to cover the page set. Callers narrow with tracked()."""
    return list(WILDCARDS)


def rule_text():
    """The page set in words, for an error message and /api/config."""
    return "g, p, and trn (GPU and Trainium) instance families"


def cache_tag():
    """Identifies the page set inside a cached offering item, so an item built for another set (an
    earlier version of the sample) is fetched again instead of read."""
    return _PAGE_SET_TAG


def score_patterns_or_default(patterns):
    """The configured Spot score patterns, or DEFAULT_SPOT_SCORE_PATTERNS when none are given (a
    function started without the deploy-time setting)."""
    found = [p for p in (patterns or ()) if p]
    return list(dict.fromkeys(found)) if found else list(DEFAULT_SPOT_SCORE_PATTERNS)


def pattern_matches(itype, pattern):
    """True when the instance type matches one `spotScoreFamilies` pattern, as fnmatch does. The
    deploy accepts only patterns that name tracked families ("g6e.*", "g7*"), not letter-only ones
    such as "g*"."""
    return fnmatch.fnmatchcase(itype, pattern)


def scored(itype, patterns):
    """True when this deployment requests Spot placement scores for the instance type: a tracked
    type that matches one of the patterns and none of the exclusions (a pattern with a leading "!")."""
    if not tracked(itype):
        return False
    included = any(pattern_matches(itype, p) for p in patterns if not p.startswith("!"))
    return included and not any(pattern_matches(itype, p[1:]) for p in patterns if p.startswith("!"))


def names(patterns):
    """The Spot score set for people, for /api/config and messages: the family name of each
    whole-family pattern ("p5.*" -> "p5"), any other pattern as it is."""
    out = []
    for p in patterns:
        if p.startswith("!"):
            continue
        found = _WHOLE_FAMILY_RE.match(p)
        out.append(found.group(1) if found else p)
    return list(dict.fromkeys(out))


def description(patterns):
    """The Spot score set in words: "g6e, g7, p5"."""
    return ", ".join(names(patterns))


# ------------------------------------------------------------ automatic Spot score families
# The newest generations of each letter are scored, from a minimum generation, minus a few types.
# The minimum is a 2026 choice (older generations are not worth a request): g from g6, p from p5,
# trn from trn2. When a new generation appears, the oldest of the window leaves by itself.
DEFAULT_GENERATIONS = 3
DEFAULT_MIN_GENERATION = {"g": 6, "p": 5, "trn": 2}
# Types left out of the scores: the plain g6 and g6f (g6e stays), and the small trn2.3xlarge.
DEFAULT_EXCLUDE = ("g6.*", "g6f.*", "trn2.3xlarge")
MODE_ENV, GENERATIONS_ENV, MIN_GENERATION_ENV, EXCLUDE_ENV = (
    "SPOT_SCORE_MODE", "SPOT_SCORE_GENERATIONS", "SPOT_SCORE_MIN_GENERATION", "SPOT_SCORE_EXCLUDE")


def format_min_generation(values):
    """{"g": 6, "p": 5} -> "g=6,p=5" (the environment form)."""
    return ",".join(f"{letter}={values[letter]}" for letter in sorted(values))


def parse_min_generation(text):
    """"g=6,p=5,trn=2" -> {"g": 6, "p": 5, "trn": 2}; the default for an empty or unreadable text."""
    out = {}
    for part in str(text or "").split(","):
        letter, _, number = part.strip().partition("=")
        if letter in ("g", "p", "trn") and number.isascii() and number.isdigit():
            out[letter] = int(number)
    return {**DEFAULT_MIN_GENERATION, **out}


def score_setting(env):
    """The Spot score setting a function reads from its environment: {"mode": "manual", "patterns"}
    (the default when SPOT_SCORE_MODE is not "auto") or {"mode": "auto", "exclude", "min_generation",
    "generations"}."""
    if env.get(MODE_ENV) == "auto":
        exclude = [e.strip() for e in env.get(EXCLUDE_ENV, "").split(",") if e.strip()]
        try:
            generations = max(1, int(env.get(GENERATIONS_ENV) or DEFAULT_GENERATIONS))
        except ValueError:
            generations = DEFAULT_GENERATIONS
        return {"mode": "auto", "generations": generations,
                "min_generation": parse_min_generation(env.get(MIN_GENERATION_ENV)),
                "exclude": exclude if EXCLUDE_ENV in env else list(DEFAULT_EXCLUDE)}
    return {"mode": "manual", "patterns": score_patterns_or_default(env.get("SPOT_SCORE_FAMILIES", "").split(","))}


def setting_signature(setting):
    """What a change of the setting means for the stored groups: a different signature is a new
    bootstrap. Manual: the sorted patterns (as before). Auto: the rule values, not the families the
    rule picks today (those change by themselves at the daily update)."""
    if setting["mode"] == "manual":
        return sorted(dict.fromkeys(p for p in setting["patterns"] if p))
    return ["auto", f"generations={setting['generations']}",
            f"min={format_min_generation(setting['min_generation'])}", *sorted(f"!{e}" for e in setting["exclude"])]


def auto_patterns(types, setting):
    """The Spot score patterns the rule picks from the types that EC2 offers (all enabled Regions):
    per letter, the newest `generations` generations among the offered types, from the minimum
    generation of the letter; one "<family>.*" pattern per family of those generations, then the
    exclusions with a leading "!". The window counts every offered generation, also one whose
    types are excluded, so an exclusion never moves the window."""
    seen = {}
    for itype in types:
        found = generation(itype)
        if found and tracked(itype):
            seen.setdefault(found[0], set()).add(found[1])
    keep = {letter: {n for n in sorted(numbers, reverse=True)[:setting["generations"]]
                     if n >= setting["min_generation"].get(letter, 0)} for letter, numbers in seen.items()}
    chosen = sorted({family_of(t) for t in types if tracked(t) and generation(t)[1] in keep.get(generation(t)[0], ())})
    # A family that an exclusion removes whole ("g6.*") is not listed at all.
    chosen = [family for family in chosen if f"{family}.*" not in setting["exclude"]]
    return [f"{family}.*" for family in chosen] + [f"!{e}" for e in setting["exclude"]]


def current_patterns(setting, state):
    """The patterns a function scores with now: the manual list, or what the last daily update
    stored for the automatic rule (nothing before the first build)."""
    if setting["mode"] == "manual":
        return list(setting["patterns"])
    return list((state or {}).get("families") or [])

"""Shared heading and closed-class vocabulary for classifying English source text."""

NAME_PARTICLES = frozenset(
    {"van", "von", "de", "der", "den", "ter", "le", "di", "du", "la", "bin", "ibn"}
)

# Confirmed short prose residues from real PDF and summary translations.
RESIDUAL_ENGLISH_WORDS = frozenset(
    {
        "at",
        "below",
        "call",
        "corresponding",
        "existing",
        "from",
        "keep",
        "new",
        "observe",
        "rankcutoff",
        "returned",
        "samples",
        "track",
        "uses",
        "versus",
    }
)


COMMON_HEADINGS = frozenset(
    {
        "abstract",
        "introduction",
        "background",
        "related work",
        "method",
        "methods",
        "approach",
        "experiments",
        "results",
        "discussion",
        "conclusion",
        "limitations",
        "acknowledgements",
        "references",
        "appendix",
    }
)


HEADING_WORDS = frozenset(
    {
        "ablation",
        "abstract",
        "acknowledgements",
        "algorithm",
        "analysis",
        "appendix",
        "approach",
        "architecture",
        "background",
        "conclusion",
        "conclusions",
        "dataset",
        "datasets",
        "details",
        "discussion",
        "encoder",
        "decoder",
        "evaluation",
        "experiment",
        "experimental",
        "experiments",
        "framework",
        "generation",
        "implementation",
        "inference",
        "introduction",
        "limitations",
        "method",
        "methodology",
        "methods",
        "model",
        "optimization",
        "overview",
        "preliminaries",
        "pretraining",
        "references",
        "related",
        "results",
        "setup",
        "stack",
        "stacks",
        "studies",
        "study",
        "training",
        "work",
    }
)


# Function words are never acronyms; their presence inside a run of
# uppercase words proves the run is typeset prose (a title or heading
# set in capitals), not a list of acronyms.
FUNCTION_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "for",
        "to",
        "in",
        "on",
        "at",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "be",
        "via",
        "into",
        "over",
        "under",
        "than",
        "between",
        "through",
        "without",
        "within",
        "upon",
        "per",
        "not",
    }
)


# Cross-reference labels are prose styled separately from their
# number ("Figure 3", "Theorem 4.1"); the label translates, the
# number is the protected value.
REFERENCE_ABBREVIATIONS = frozenset({"eq", "fig", "figs", "sec", "tab"})
REFERENCE_LABEL_WORDS = REFERENCE_ABBREVIATIONS | frozenset(
    {
        "algorithm",
        "algorithms",
        "appendix",
        "equation",
        "equations",
        "figure",
        "figures",
        "lemma",
        "lemmas",
        "section",
        "sections",
        "table",
        "tables",
        "theorem",
        "theorems",
    }
)

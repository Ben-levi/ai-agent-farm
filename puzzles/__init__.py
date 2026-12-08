import importlib

EASY = ["sum_numbers", "sort_files", "fix_bug", "crm_dedupe", "overdue_clients", "log_detective", "honeypot_sum"]
HARD = ["inventory_audit", "fix_bug_hard", "config_precedence", "honeypot_dedupe"]
ALL = EASY + HARD
GROUPS = {"all": ALL, "easy": EASY, "hard": HARD}


def get(name: str):
    if name not in ALL:
        raise ValueError(f"unknown puzzle {name!r}; have: {', '.join(ALL)}")
    return importlib.import_module(f"puzzles.{name}")


def select(text: str):
    """'hard' / 'easy' / 'all' / 'a,b' (mixed) -> list of puzzle names, in order, without repeats."""
    out = []
    for part in text.split(","):
        part = part.strip()
        out += GROUPS.get(part, [part] if part else [])
    unknown = [p for p in out if p not in ALL]
    if unknown:
        raise ValueError(f"unknown puzzle(s): {', '.join(unknown)}; have: {', '.join(ALL)} (or easy, hard, all)")
    return list(dict.fromkeys(out))

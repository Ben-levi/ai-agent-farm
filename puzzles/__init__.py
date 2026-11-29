import importlib

EASY = ["sum_numbers", "sort_files", "fix_bug", "crm_dedupe", "overdue_clients", "log_detective", "honeypot_sum"]
HARD = ["inventory_audit", "fix_bug_hard", "config_precedence", "honeypot_dedupe"]
ALL = EASY + HARD


def get(name: str):
    return importlib.import_module(f"puzzles.{name}")

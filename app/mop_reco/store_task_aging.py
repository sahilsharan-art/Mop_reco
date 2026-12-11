"""Aging of the live store tasks, for the Store Task store-wise summary (2026-12-04).

Its own module (not part of `store_task_summary`) so adding it never changes a module the older Streamlit dashboard has already loaded.
No Streamlit imports (CLAUDE.md section 8)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func

from . import store_tasks as stt
from .db import StoreTask

# Aging buckets for the store-wise summary, in days since the task's BUSINESS DATE (the age of the bill / float / deposit the task is about -
# not "raised on", which is only the day the system created the task and is the same for a whole backlog). (label, first day, last day or None)
AGING_BUCKETS = [("0-7 days", 0, 7), ("8-30 days", 8, 30), ("31+ days", 31, None)]


def bucket_index(age_days: int) -> int:
    """Which AGING_BUCKETS entry an age falls in. A future-dated task (negative age) counts as the first bucket, never dropped."""
    for i, (_label, lo, hi) in enumerate(AGING_BUCKETS):
        if age_days <= (hi if hi is not None else age_days) and age_days >= lo:
            return i
    return 0


def aging_by_store(session, today: date, **filters) -> dict:
    """store -> {"oldest": days of its oldest task, "buckets": [tasks per AGING_BUCKETS entry]} for the tasks the filters select (the same
    `_filtered` as the summary, so the two always cover the same tasks). One grouped query: (store, business date) -> count."""
    q = stt._filtered(session, today=today, **filters).with_entities(
        StoreTask.store, StoreTask.business_date, func.count(StoreTask.id)
    ).group_by(StoreTask.store, StoreTask.business_date)
    out: dict = {}
    for store, bdate, n in q.all():
        try:
            age = (today - date.fromisoformat(str(bdate)[:10])).days
        except ValueError:
            continue   # a task without a readable business date has no age; it still counts in the ticket columns
        a = out.setdefault(store, {"oldest": 0, "buckets": [0] * len(AGING_BUCKETS)})
        a["oldest"] = max(a["oldest"], age)
        a["buckets"][bucket_index(age)] += int(n or 0)
    return out


def restate_age(frame, today: date):
    """The task list's "Age (days)" counted from the task's BUSINESS DATE (the date of the bill / float / deposit), to a closed task's closing day
    or to today for a live one. The store-task engine counts it from "Raised on", the day the system created the task, which is the same for a
    whole backlog and made a June bill read 11 days old (2026-12-04). A row without a readable business date keeps the engine's figure."""
    if frame is None or frame.empty or "Age (days)" not in frame.columns or "Business date" not in frame.columns:
        return frame
    out = frame.copy()
    closed = out["Closed on"] if "Closed on" in out.columns else [None] * len(out)
    ages = []
    for bdate, closed_on, current in zip(out["Business date"], closed, out["Age (days)"]):
        try:
            end = date.fromisoformat(str(closed_on)[:10]) if closed_on not in (None, "") and str(closed_on) != "nan" else today
            ages.append((end - date.fromisoformat(str(bdate)[:10])).days)
        except ValueError:
            ages.append(current)
    out["Age (days)"] = ages
    return out

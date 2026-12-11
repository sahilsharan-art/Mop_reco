"""CMS Reco read top to bottom (2026-12-05).

`cms_blocks.blocks_frame` lays the chain out wide: five columns per date side by side, so a period of 228 dates is over a thousand columns and a
store can only be followed by scrolling sideways. These two frames are the same chain read DOWN the page:

* `store_summary` - one row per store for the whole window: Opening (the first block's), Deposit and the two CMS columns added up, Closing (the last
  block's), and a check that the row adds up (Opening + Deposit - CMS same day - CMS next day = Closing, to the paisa).
* `store_days` - one store's blocks, one row per date, oldest first.

Both take the SAME `cms_blocks.Model` (with the overrides already applied) that the wide grid uses, so the figures cannot differ. A pure module:
no Streamlit, no database (CLAUDE.md section 8). Its own module so adding it never changes one the older dashboard has loaded.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

COLUMNS = ["opening", "deposit", "cms_same_day", "cms_next_day", "closing"]


def _r(x) -> float:
    return round(float(x), 2) + 0.0          # + 0.0: a rounded -0.0 never shows as "-0.00"


def store_summary(model, date_from: str, date_to: str) -> pd.DataFrame:
    """One row per store: opening of the first block, flows summed over the window, closing of the last block, and `check` (0.00 when it adds up)."""
    a, b = model.window(date_from, date_to)
    if a == b:
        return pd.DataFrame(columns=["store"] + COLUMNS + ["check"])
    opening = model.opening[a]
    deposit = model.deposit[a:b].sum(axis=0)
    same = model.cms1[a:b].sum(axis=0)
    nxt = model.cms2[a:b].sum(axis=0)
    closing = model.closing[b - 1]
    frame = pd.DataFrame({
        "store": model.stores,
        "opening": np.round(opening, 2),
        "deposit": np.round(deposit, 2),
        "cms_same_day": np.round(same, 2),
        "cms_next_day": np.round(nxt, 2),
        "closing": np.round(closing, 2),
    })
    frame["check"] = np.round(opening + deposit - same - nxt - closing, 2) + 0.0
    return frame


def total_row(frame: pd.DataFrame) -> dict:
    """The column totals under the stores. Opening and closing ARE added across stores (each is one store's balance at one date, the same date for
    every store), unlike across dates."""
    if frame.empty:
        return {"store": "TOTAL", **{c: 0.0 for c in COLUMNS}, "check": 0.0}
    out = {"store": "TOTAL"}
    for c in COLUMNS + ["check"]:
        out[c] = _r(frame[c].sum())
    return out


def store_days(model, store: str, date_from: str, date_to: str) -> pd.DataFrame:
    """One store, one row per date in the window, oldest first. A date on which nothing moved and no balance is carried (all five figures zero) is
    left out and counted in `attrs['quiet_days']`, so the list is the days that carry something and nothing is hidden silently."""
    a, b = model.window(date_from, date_to)
    if store not in model.stores or a == b:
        out = pd.DataFrame(columns=["date"] + COLUMNS)
        out.attrs["quiet_days"] = 0
        return out
    s = model.stores.index(store)
    frame = pd.DataFrame({
        "date": model.dates[a:b],
        "opening": np.round(model.opening[a:b, s], 2),
        "deposit": np.round(model.deposit[a:b, s], 2),
        "cms_same_day": np.round(model.cms1[a:b, s], 2),
        "cms_next_day": np.round(model.cms2[a:b, s], 2),
        "closing": np.round(model.closing[a:b, s], 2),
    })
    quiet = (frame[COLUMNS].abs().sum(axis=1) == 0)
    out = frame[~quiet].reset_index(drop=True)
    out.attrs["quiet_days"] = int(quiet.sum())
    return out

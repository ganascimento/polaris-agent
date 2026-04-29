from __future__ import annotations

from pathlib import Path

import pandas as pd

_MAX_SAMPLE_ROWS = 30
_MAX_SAMPLE_CHARS = 6000


def read_tabular(path: Path) -> pd.DataFrame:
    """Dispatch by extension; return a string-typed DataFrame.

    CSV uses sep=None + python engine for `,` vs `;` auto-detection. XLSX uses
    openpyxl. ODS uses odf. All read as `dtype=str` and `keep_default_na=False`
    where applicable, to keep raw values intact for the LLM stage.
    """
    suffix = path.suffix.lower()
    if suffix == ".csv":
        # Empty file (0 bytes) → return empty DataFrame; caller turns this into
        # SpreadsheetParseError("empty"). pandas.read_csv with sep=None tries
        # to sniff the dialect from a sample line and raises EmptyDataError /
        # csv.Error on truly empty input — handle both as "no data".
        if path.stat().st_size == 0:
            return pd.DataFrame()
        try:
            df = pd.read_csv(
                path,
                sep=None,
                engine="python",
                dtype=str,
                keep_default_na=False,
            )
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
    elif suffix == ".xlsx":
        df = pd.read_excel(path, dtype=str, engine="openpyxl")
    elif suffix == ".ods":
        df = pd.read_excel(path, dtype=str, engine="odf")
    else:
        from polaris.ingestion.parsers.spreadsheet import SpreadsheetParseError

        raise SpreadsheetParseError(f"unsupported extension {suffix}")
    df.columns = [str(c).strip() for c in df.columns]
    return df


def dataframe_to_sample(
    df: pd.DataFrame,
    *,
    max_rows: int = _MAX_SAMPLE_ROWS,
    max_chars: int = _MAX_SAMPLE_CHARS,
) -> str:
    """Serialize a DataFrame to a compact CSV-like sample for the LLM.

    Truncates by row count first, then by total chars (cut at the closest
    line boundary). Long inputs end with `... [truncated]`; row-trimmed inputs
    end with `... (N more rows truncated)`.
    """
    head = df.head(max_rows)
    text = head.to_csv(index=False, sep=";")
    remaining = max(0, len(df) - max_rows)
    if remaining > 0:
        text += f"\n... ({remaining} more rows truncated)"
    if len(text) > max_chars:
        cut = text.rfind("\n", 0, max_chars)
        cut = cut if cut > 0 else max_chars
        text = text[:cut] + "\n... [truncated]"
    return text

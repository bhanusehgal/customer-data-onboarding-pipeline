"""File parsers: CSV, XLSX and JSON exports."""
from __future__ import annotations

import io
import json
from typing import Any

import pandas as pd

from app.connectors.base import ConnectorError, Record, flatten, json_safe, register_parser


@register_parser(".csv", ".txt")
def parse_csv(content: bytes, options: dict[str, Any]) -> list[Record]:
    encoding = options.get("encoding", "utf-8")
    text = content.decode(encoding, errors="replace").lstrip("\ufeff")
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False,
                     sep=options.get("delimiter") or None, engine="python")
    df.columns = [str(c).strip() for c in df.columns]
    return [{k: json_safe(v) for k, v in row.items()} for row in df.to_dict(orient="records")]


def _detect_header_row(df: pd.DataFrame, scan: int = 15) -> int:
    """Exports often carry banner rows above the real header. Pick the first row whose
    filled-cell count equals the widest row and whose cells are all text."""
    head = df.head(scan)
    counts = head.notna().sum(axis=1)
    widest = counts.max()
    for idx, row in head.iterrows():
        cells = [c for c in row.tolist() if pd.notna(c)]
        if len(cells) == widest and all(isinstance(c, str) for c in cells):
            return int(idx)
    return 0


@register_parser(".xlsx", ".xlsm")
def parse_xlsx(content: bytes, options: dict[str, Any]) -> list[Record]:
    sheet = options.get("sheet", 0)
    raw = pd.read_excel(io.BytesIO(content), sheet_name=sheet, header=None, dtype=object)
    header_row = _detect_header_row(raw) if options.get("header_detection", "auto") == "auto" else 0
    header = [str(c).strip() if pd.notna(c) else f"column_{i}" for i, c in enumerate(raw.iloc[header_row])]
    body = raw.iloc[header_row + 1:].reset_index(drop=True)
    body.columns = header
    body = body.dropna(how="all")
    return [{k: json_safe(v) for k, v in row.items()} for row in body.to_dict(orient="records")]


@register_parser(".json")
def parse_json(content: bytes, options: dict[str, Any]) -> list[Record]:
    data = json.loads(content.decode(options.get("encoding", "utf-8")))
    if isinstance(data, dict):
        key = options.get("records_key")
        if key and key in data:
            data = data[key]
        else:
            lists = [v for v in data.values() if isinstance(v, list)]
            if len(lists) != 1:
                raise ConnectorError("JSON object must contain exactly one list of records (or set records_key)")
            data = lists[0]
    if not isinstance(data, list):
        raise ConnectorError("JSON must be a list of records")
    return [flatten(r) if isinstance(r, dict) else {"value": json_safe(r)} for r in data]


@register_parser(".jsonl", ".ndjson")
def parse_jsonl(content: bytes, options: dict[str, Any]) -> list[Record]:
    """JSON Lines: one JSON object per line (blank lines skipped)."""
    records = []
    for n, line in enumerate(content.decode(options.get("encoding", "utf-8")).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"Line {n} is not valid JSON: {exc.msg}") from exc
        records.append(flatten(obj) if isinstance(obj, dict) else {"value": json_safe(obj)})
    return records

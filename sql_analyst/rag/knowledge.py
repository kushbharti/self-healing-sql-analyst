"""Turn the knowledge folder and the live database schema into retrievable chunks.

Three kinds of chunks are indexed:
  schema   - one per table: DDL generated from the live schema + the curated notes
  glossary - one per business term (exact metric formulas)
  example  - one per golden question/SQL pair
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class Chunk:
    id: str
    kind: str   # "schema" | "glossary" | "example"
    title: str
    text: str


def _split_sections(markdown: str) -> dict[str, str]:
    """Split a markdown file into {heading: body} using '## ' headings."""
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current, lines = line[3:].strip(), []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return sections


def build_ddl(table: str, columns: Mapping[str, str]) -> str:
    body = ",\n".join(f"    {name} {col_type}" for name, col_type in columns.items())
    return f"CREATE TABLE {table} (\n{body}\n);"


def load_knowledge_chunks(knowledge_dir: Path, schema: Mapping[str, Mapping[str, str]]) -> list[Chunk]:
    knowledge_dir = Path(knowledge_dir)
    chunks: list[Chunk] = []

    notes = _split_sections((knowledge_dir / "schema_notes.md").read_text(encoding="utf-8"))
    for table, columns in schema.items():
        text = f"Table: {table}\n{build_ddl(table, columns)}\n{notes.get(table, '')}".strip()
        chunks.append(Chunk(id=f"schema:{table}", kind="schema", title=table, text=text))

    glossary = _split_sections((knowledge_dir / "business_glossary.md").read_text(encoding="utf-8"))
    for term, definition in glossary.items():
        slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
        chunks.append(Chunk(id=f"glossary:{slug}", kind="glossary", title=term,
                            text=f"Business term: {term}\n{definition}"))

    examples = json.loads((knowledge_dir / "golden_queries.json").read_text(encoding="utf-8"))
    for index, example in enumerate(examples, start=1):
        chunks.append(Chunk(id=f"example:{index}", kind="example", title=example["question"],
                            text=f"Example question: {example['question']}\nExample SQL:\n{example['sql']}"))
    return chunks

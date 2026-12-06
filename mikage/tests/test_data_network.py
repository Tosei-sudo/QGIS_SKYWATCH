"""
tools/data_network.html (the network diagram of how the managed records link to each other) carries a
copy of the default attribute names of the tables it reads (tools/arcgis/mikage_schema.py) and of the
link tables' item types. This checks the copy is current and that every role the page reads exists.

To update it after changing the schema:

    python3 -m mikage.tests.test_data_network
"""
import json
import os
import re
import sys

HERE = os.path.dirname(__file__)
HTML = os.path.join(HERE, "..", "..", "tools", "data_network.html")
TOOLS = os.path.join(HERE, "..", "..", "tools", "arcgis")
BLOCK = re.compile(r'(<script type="application/json" id="schema-constants">\n)(.*?)(\n</script>)', re.S)


def _read() -> str:
    with open(HTML, encoding="utf-8") as f:
        return f.read()


def _schema():
    if os.path.abspath(TOOLS) not in sys.path:
        sys.path.insert(0, os.path.abspath(TOOLS))
    import mikage_schema
    return mikage_schema


def _tables_block(text: str) -> str:
    start = text.index("const TABLES = [")
    return text[start:text.index("\n];", start)]


def used_tables(text: str) -> list:
    return re.findall(r'\{ t: "(TBL_[A-Z0-9_]+)"', _tables_block(text))


def roles_of(table) -> dict:
    """Role → default attribute name (the first attribute of a role that two share)."""
    out = {}
    for f in table.fields:
        if f.role and f.role not in out:
            out[f.role] = f.name
    return out


def schema_constants(text: str) -> dict:
    """What the page needs from the schema and the plugin, from their own definitions."""
    from mikage.core import sign_in

    schema = _schema()
    return {
        "tables": {t: roles_of(schema.BY_NAME[t]) for t in used_tables(text)},
        "signInMethods": [[k, v] for k, v in sign_in.METHODS.items()],
    }


def _specs(text: str) -> dict:
    """Each table's part of TABLES."""
    block = _tables_block(text)
    starts = [m.start() for m in re.finditer(r'\{ t: "TBL_', block)] + [len(block)]
    out = {}
    for a, b in zip(starts, starts[1:]):
        part = block[a:b]
        out[re.match(r'\{ t: "(TBL_[A-Z0-9_]+)"', part).group(1)] = part
    return out


def _roles_in(part: str) -> set:
    """The roles a table's part reads."""
    roles = set(re.findall(r'\b(?:role|key|pathRole|time|ends|alive|labelRole|hint|onlyIfEmpty|type|item|order): "(\w+)"', part))
    for name in ("label", "sub", "search", "show"):
        for m in re.finditer(rf"\b{name}: \[([^\]]*)\]", part):
            roles |= set(re.findall(r'"(\w+)"', m.group(1)))
    roles |= set(re.findall(r'\b(?:from|to): \["\w+", "(\w+)"\]', part))
    roles |= {k for k in re.findall(r'\bskip: \{ (\w+):', part)}
    return roles


def test_constants_match_the_schema():
    text = _read()
    m = BLOCK.search(text)
    assert m, "schema-constants の script がない"
    assert json.loads(m.group(2)) == schema_constants(text), (
        "tools/data_network.html の定数が古い: python3 -m mikage.tests.test_data_network で更新")


def test_every_table_and_role_exists():
    schema = _schema()
    text = _read()
    specs = _specs(text)
    assert specs, "TABLES がない"
    for t, part in specs.items():
        assert t in schema.BY_NAME, f"{t} は mikage_schema.py にない"
        roles = roles_of(schema.BY_NAME[t])
        missing = sorted(r for r in _roles_in(part) if r not in roles)
        assert not missing, f"{t} に役割 {missing} がない"


def test_every_kind_is_defined():
    text = _read()
    kinds_block = text[text.index("const KINDS = {"):text.index("const KIND_ORDER")]
    kinds = set(re.findall(r"^\s+(\w+): \{ label:", kinds_block, re.M))
    groups = set(re.findall(r'\{ id: "(\w+)", label:', text[text.index("const GROUPS = ["):text.index("const KINDS = {")]))
    for g in re.findall(r'group: "(\w+)"', kinds_block):
        assert g in groups, f"まとまり {g} がない"
    used = set()
    for part in _specs(text).values():
        used |= set(re.findall(r'\bkind: "(\w+)"', part))
        used |= set(re.findall(r'\b(?:from|to): \["(\w+)",', part))
        for m in re.finditer(r"types: \{([^}]*)\}", part):
            used |= set(re.findall(r':\s*"(\w+)"', m.group(1)))
        used |= set(re.findall(r'detailOf: \{ kind: "(\w+)"', part))
    assert used <= kinds, f"KINDS にない種類: {sorted(used - kinds)}"


def test_link_item_types_match_the_plugin():
    from mikage.core import events, organizations, reference_info

    specs = _specs(_read())

    def types(t):
        m = re.search(r"types: \{([^}]*)\}", specs[t])
        return set(re.findall(r'(\w+):\s*"\w+"', m.group(1)))

    assert types("TBL_ORG_LINK") == set(organizations.ITEM_TYPES)
    assert types("TBL_EVENT_LINK") == set(events.TYPES)
    assert types("TBL_REFERENCE_LINK") == set(reference_info.ITEM_TYPES)


def test_the_page_loads_nothing_from_outside():
    text = _read()
    assert not re.search(r"<script[^>]+src=|<link[^>]+href=|@import|https?://(?!gis\.example)[^\s\"'<>]+\.(js|css)", text)


def test_the_page_only_reads():
    """The page never writes to the tables."""
    text = _read()
    assert "applyEdits" not in text and "addFeatures" not in text and "updateFeatures" not in text and "deleteFeatures" not in text


def write():
    text = _read()
    block = json.dumps(schema_constants(text), ensure_ascii=False, indent=1)
    new = BLOCK.sub(lambda m: m.group(1) + block + m.group(3), text) if BLOCK.search(text) else text
    with open(HTML, "w", encoding="utf-8") as f:
        f.write(new)


if __name__ == "__main__":
    write()
    print("updated", os.path.normpath(HTML))

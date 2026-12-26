"""Compare readings with limits in code.

A language model is good at finding "10.4 mm" and "below t-min" in text and unreliable at deciding whether 12.6 - 10.8
is less than 1.0. So the model only copies: rules become conditions, documents become named readings. This module checks
that every number copied is really in the source, then does all the arithmetic and grading itself.
"""
from __future__ import annotations

import ast
import json
import operator
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

GRADES = ("CRITICAL", "MAJOR", "ACTION")  # most severe first; ACTION = the rule demands something but gives no grade
RULES_PROMPT = """Turn the limits in these rules into conditions. Write one line for each limit:
clause | condition that is TRUE when the rule is BROKEN | grade

- clause: document and clause number, for example SOP-XYZ-001 2.3. If the next clause says how serious it is to break this one, name both: SOP-XYZ-001 2.3, 2.4
- condition: one comparison using < <= > >= with snake_case names for the measured quantities, in the words the rules use. Always use the same name for the same quantity.{terms} + - * / and brackets are allowed. "Below 5" is < 5 and "5 or less" is <= 5. For dates use months_since(name) or years_since(name), with a name that ends in _date. For a yes/no condition write name == yes. Use only numbers printed in the rule.
- grade: CRITICAL or MAJOR if the rule says so, otherwise ACTION.

Include defects that are not allowed at all, such as leak == yes. Skip clauses about paperwork, approvals, or how a repair or test is carried out, and anything a reading cannot decide.
Example. The rule "2.3 Oil pressure less than 0.5 bar above header pressure is a MAJOR finding." becomes
SOP-XYZ-001 2.3 | oil_pressure - header_pressure < 0.5 | MAJOR
Lines only, no other text."""
READINGS_PROMPT = """Find readings in a document. Look only for these:
{names}

Reply with JSON: {{"readings": [{{"tag": "...", "name": "...", "value": "..."}}]}}
- Take only readings printed in a sentence or in a "label | value" line. Ignore tables with several columns.
- tag: the equipment tag it belongs to, or ALL if it applies to the whole document.
- value: exactly as printed, with its unit. For yes or no readings write yes or no.
- Leave out anything the document does not state. Never calculate."""
COLUMNS_PROMPT = """Decide what each column of a table holds. The possible readings are:
{names}

Reply with JSON that has every column heading exactly once as a key. The value is the matching reading name, or "none" if the column holds none of them (for example names, places, or design values). Use the table title, the heading, its unit and the size of the values. """

# What follows a section number. A wrapped line such as "40 C, 500 m3/h" or "12 November 2026" is not a section.
START = r"(?!(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d)(?:[A-Z][a-z]+ |[A-Z][a-z]{2}|[A-Z]{3}|A )"
_CLAUSE = re.compile(rf"^\s*([1-9]\d?\.\d{{1,2}})\s+(?={START}|\d+ [a-z]{{2}})", re.M)
TAG = re.compile(r"\b[A-Z]{1,4}-\d{2,4}[A-Z]?\b")
_NUM = re.compile(r"\d+(?:\.\d+)?")
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CMP = {ast.Lt: (operator.lt, "<"), ast.LtE: (operator.le, "<="), ast.Gt: (operator.gt, ">"), ast.GtE: (operator.ge, ">="),
        ast.Eq: (operator.eq, "==")}
_SINCE = {"months_since": 30.4375, "years_since": 365.25}
_YESNO = {"yes": 1.0, "no": 0.0}
_DATES = ("%d %B %Y", "%d %b %Y", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%y", "%B %Y", "%b %Y")


@dataclass(frozen=True)
class Clause:
    doc: str
    no: str
    page: int
    text: str


@dataclass(frozen=True)
class Rule:
    clauses: tuple[Clause, ...]
    condition: ast.Compare
    grade: str

    @property
    def names(self) -> frozenset[str]:
        return frozenset(n.id for n in ast.walk(self.condition) if isinstance(n, ast.Name)) - set(_SINCE) - set(_YESNO)

    @property
    def kinds(self) -> dict[str, str]:
        """What each quantity looks like in a document, to tell the model what to copy."""
        dates = {n.args[0].id for n in ast.walk(self.condition) if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Name)}
        yes_no = {n.id for n in ast.walk(self.condition) if isinstance(n, ast.Name)} & set(_YESNO)
        return {n: "a date" if n in dates else "yes or no" if yes_no else "a number" for n in self.names}

    @property
    def label(self) -> str:
        return f"{self.clauses[0].doc} {', '.join(c.no for c in self.clauses)}"


@dataclass
class Facts:
    values: dict[str, dict[str, tuple[object, str]]] = field(default_factory=dict)  # item -> name -> (value, as printed)
    locations: dict[str, str] = field(default_factory=dict)
    shared: dict[str, tuple[object, str]] = field(default_factory=dict)


def split_clauses(text: str, file: str, page: int) -> dict[str, Clause]:
    """{"SOP-MNT-014 3.1": Clause} for every numbered clause in a passage."""
    doc = (re.match(r"[A-Z]{2,}(?:-[A-Z]{1,5})*-\d{2,4}", file) or [Path(file).stem])[0]
    marks, out = list(_CLAUSE.finditer(text)), {}
    for m, end in zip(marks, [*(n.start() for n in marks[1:]), len(text)]):
        body = re.split(rf"\n\s*\d{{1,2}}\s+(?={START})", text[m.end():end])[0]  # stop at the next section heading
        body = re.sub(r"(?m)^.*\bPage \d+ of \d+.*$", "", body)
        out[f"{doc} {m[1]}"] = Clause(doc, m[1], page, " ".join(body.split()))
    return out


# -- what the model wrote ---------------------------------------------------

def _cells(line: str) -> list[str]:
    return [p.strip(" `*") for p in line.strip().strip("|").split("|")]


def defined_terms(text: str) -> set[str]:
    """Names of the quantities in equations written in words, such as "Remaining life = (a thickness - t-min) / corrosion rate"."""
    terms: set[str] = set()
    for m in re.finditer(r"\b([A-Z][a-z]+(?: [a-z-]+){0,3}) = ((?:[^.;=]|\.\d)+)", " ".join(text.split())):
        parts = [p.strip() for p in re.split(r"\s[-+*/]\s|[()]", m[2]) if p.strip()]
        if len(parts) > 1 and all(re.fullmatch(r"[a-z][a-z -]{2,}|\d+(?:\.\d+)?", p) for p in parts):
            terms |= {re.sub(r"[\s-]+", "_", p) for p in (m[1].lower(), *parts) if not p[0].isdigit()}
    return terms


def rules_prompt(text: str) -> str:
    terms = ", ".join(sorted(defined_terms(text)))
    return RULES_PROMPT.replace("{terms}", f" The rules define these quantities, so use these names for them and no other: {terms}." if terms else "")


def _printed_formula(name: str, names: set[str], text: str) -> ast.AST | None:
    """The equation the rules print for a quantity ("Remaining life = (a - b) / c"), in terms of the other names."""
    phrase = lambda n: r"\b" + n.replace("_", r"[\s_-]+") + r"\b"  # noqa: E731
    m = re.search(phrase(name) + r"\s*=\s*((?:[^.;=]|\.\d)+)", " ".join(text.split()), re.I)
    if not m:
        return None
    formula = m[1]
    for other in sorted(names - {name}, key=len, reverse=True):
        formula = re.sub(phrase(other), other, formula, flags=re.I)
    try:
        node = ast.parse(formula.strip(), mode="eval").body
    except SyntaxError:
        return None
    return node if isinstance(node, ast.BinOp) and {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} <= names else None


def parse_rules(reply: str, clauses: dict[str, Clause], text: str = "") -> tuple[list[Rule], list[str]]:
    """Rules whose clause exists and whose numbers are printed in that section, and the lines that were refused."""
    rules, refused = [], []
    for line in reply.splitlines():
        parts = _cells(line)
        if len(parts) < 2 or not (numbers := re.findall(r"\b\d+\.\d+\b", parts[0])):
            continue
        found = tuple(c for no in numbers for c in clauses.values() if c.no == no and c.doc in parts[0])
        try:
            node = ast.parse(parts[1].replace("≤", "<=").replace("≥", ">="), mode="eval").body
            if not found:
                raise ValueError("clause not found in the retrieved text")
            if not isinstance(node, ast.Compare) or len(node.ops) != 1 or type(node.ops[0]) not in _CMP:
                raise ValueError("not a single comparison")
            if isinstance(node.ops[0], ast.Eq) and not {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} & set(_YESNO):
                raise ValueError("not a limit")
            section = " ".join(c.text for c in clauses.values()
                               if c.doc == found[0].doc and c.no.split(".")[0] == found[0].no.split(".")[0])
            printed = {float(n) for n in _NUM.findall(section)}
            if bad := [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and n.value and float(n.value) not in printed]:
                raise ValueError(f"{bad[0]} is not in the clause")
        except (SyntaxError, ValueError, TypeError) as e:
            refused.append(f"{line.strip()} ({'not readable' if isinstance(e, (SyntaxError, TypeError)) else e})")
            continue
        # "7.2 An overdue safety valve is CRITICAL" gets its 24 months from 7.1, so 7.1 is cited too.
        for n in ast.walk(node):
            if isinstance(n, ast.Constant) and n.value and not any(float(n.value) in map(float, _NUM.findall(c.text)) for c in found):
                source = next((c for c in clauses.values() if c.doc == found[0].doc and c.no.split(".")[0] == found[0].no.split(".")[0]
                               and float(n.value) in map(float, _NUM.findall(c.text))), None)
                found = (source, *found) if source else found
        # The grade must be printed in the clause, or in the next one if the model says that is where it comes from.
        said = [g for g in GRADES[:2] if any(g in c.text.upper() for c in found)]
        major, minor = found[-1].no.split(".")
        after = clauses.get(f"{found[-1].doc} {major}.{int(minor) + 1}")
        claimed = next((g for g in GRADES[:2] if len(parts) > 2 and g in parts[2].upper()), None)
        if not said and claimed and after and claimed in after.text.upper():
            found, said = (*found, after), [claimed]
        rule = Rule(found, node, said[0] if said else "ACTION")
        if "yes or no" in rule.kinds.values() and not said:
            refused.append(f"{line.strip()} (not a graded defect)")  # "a repair needs a permit" is not a finding
        elif rule.names:
            rules.append(rule)
    names = set().union(defined_terms(text), *(rule.names for rule in rules))
    formulas = {n: f for n in names if (f := _printed_formula(n, names, text))}
    return [Rule(rule.clauses, _Expand(formulas).visit(rule.condition), rule.grade) for rule in rules], refused


class _Expand(ast.NodeTransformer):
    """Replace a defined quantity by its formula, so it is computed from readings."""
    def __init__(self, formulas: dict[str, ast.AST]):
        self.formulas = formulas

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return self.formulas.get(node.id, node)


def _value(text: str) -> object | None:
    text = text.strip().rstrip(".")
    if text.lower() in _YESNO:
        return _YESNO[text.lower()]
    for f in _DATES:
        try:
            return datetime.strptime(text, f).date()
        except ValueError:
            pass
    m = re.match(r"-?\d+(?:\.\d+)?", text)
    return float(m[0]) if m else None


def _printed_for(item: str, value: object, text: str, document: str) -> bool:
    """Is this value really in the document, and not only on another item's line?"""
    if text.lower() in _YESNO:
        return True
    tag = TAG.search(item)
    scope = "\n".join(ln for ln in document.splitlines() if not tag or tag[0] in ln or not TAG.search(ln))
    if isinstance(value, float):
        return abs(value) in {float(n) for n in _NUM.findall(scope)}
    return re.sub(r"\W", "", text) in re.sub(r"\W", "", scope)


@dataclass(frozen=True)
class Table:
    title: str
    headings: list[str]
    rows: list[list[str]]

    def question(self) -> str:
        samples = [f"- {h}: {'; '.join(r[i] for r in self.rows[:3])}" for i, h in enumerate(self.headings)]
        return f"Table: {self.title}\nColumns, with their first values:\n" + "\n".join(samples)


def find_tables(document: str) -> list[Table]:
    """Every run of lines with the same number (3 or more) of ` | ` separated cells. The first line holds the headings."""
    out: list[Table] = []
    width, before = 0, ""
    for ln in document.splitlines():
        cells = [c.strip() for c in ln.split(" | ")]
        if len(cells) < 3:
            width, before = 0, ln.strip() or before
        elif len(cells) == width:
            out[-1].rows.append(cells)
        elif not (width and TAG.match(cells[0])):  # else a row where OCR lost a cell: `unread` reports it, the table goes on
            width = len(cells)
            out.append(Table(before, cells, []))
    return [_newest(t) for t in out if t.rows]


def _newest(table: Table) -> Table:
    """Without the older of several dated columns: limits apply to the latest readings, and nobody can then pick the wrong year.
    ponytail: only headings that are purely a date count, so "Thickness 2022 | Thickness 2026" is left to the model."""
    dates = {i: d for i, h in enumerate(table.headings) if isinstance(d := _value(h), date)}
    keep = [i for i in range(len(table.headings)) if i not in dates or dates[i] == max(dates.values())]
    return Table(table.title, [table.headings[i] for i in keep], [[r[i] for i in keep] for r in table.rows])


def _belongs_to(text: str, document: str) -> str | None:
    """Whose value this is, judging by where it is printed: a tag on the same line, or on the line before in running
    text. On a "label | value" line without a tag it applies to the whole document (ALL)."""
    lines, number = document.splitlines(), _NUM.match(text)
    squeeze = lambda s: re.sub(r"\s", "", s)  # noqa: E731
    at = next((i for i, ln in enumerate(lines) if re.search(r"(?<![\d.])" + re.escape(squeeze(text)), squeeze(ln))), None)
    if at is None and number:  # in a table the unit is in the heading, not beside the number
        at = next((i for i, ln in enumerate(lines) if number[0] in _NUM.findall(ln)), None)
    if at is None:
        return None
    if tag := TAG.search(lines[at]):
        return tag[0]
    if " | " in lines[at]:
        return "ALL"
    before = lines[at - 1] if at and " | " not in lines[at - 1] else ""
    return (TAG.search(before) or [None])[0]


def read_text(reply: str, kinds: dict[str, str], document: str) -> tuple[Facts, list[str]]:
    """Readings outside tables that are really printed in the document, and those that could not be matched to it.
    `kinds` maps each wanted name to "a number", "a date" or "yes or no"."""
    facts, unmatched = Facts(), []
    try:
        readings = [x for x in json.loads(reply)["readings"] if isinstance(x, dict)]
    except (ValueError, KeyError, TypeError):
        readings = []
    for x in readings:
        item, name, text = (str(x.get(k) or "").strip() for k in ("tag", "name", "value"))
        value = _value(text)
        if name not in kinds or value is None or (kinds[name] == "a date") != isinstance(value, date):
            continue
        # Where the value is printed decides whose it is. The model's answer is the fallback.
        item = (text.lower() not in _YESNO and _belongs_to(text, document)) or (TAG.search(item) or [item or "Untagged item"])[0]
        if not _printed_for(item, value, text, document):
            unmatched.append(f"{item}: {name.replace('_', ' ')} {text} could not be matched to the document, so it was not compared.")
        elif item.upper() == "ALL":
            facts.shared[name] = (value, text)
        else:
            facts.values.setdefault(item, {}).setdefault(name, (value, text))
    return facts, unmatched


def read_table(reply: str, kinds: dict[str, str], table: Table, facts: Facts) -> list[str]:
    """Add a table's readings to `facts` and return the cells that could not be read. The model only says what each
    column holds; the cells are read here."""
    try:
        said = {re.sub(r"\W", "", str(h)).lower(): n for h, n in json.loads(reply).items()}
    except (ValueError, AttributeError):
        return []
    columns, unread = {}, []
    dated = {i for i, h in enumerate(table.headings) if isinstance(_value(h), date)}  # the latest survey, see _newest
    for i, h in enumerate(table.headings):
        name = said.get(re.sub(r"\W", "", h).lower())
        if i in dated and name not in kinds:  # another column may have been taken for the survey, so use none of them
            return [f"Table {table.title!r}: it is not clear what column {h} holds, so the table was not compared."]
        if isinstance(name, str) and name in kinds and name not in facts.shared:
            if name in columns and (i in dated) != (columns[name] in dated):  # a survey reading, not the design value beside it
                columns[name] = i if i in dated else columns[name]
                continue
            if name in columns:
                return [f"Table {table.title!r}: columns {table.headings[columns[name]]} and {h} both look like {name.replace('_', ' ')}."]
            columns[name] = i
    for row in table.rows if columns else []:
        for name, i in columns.items():
            if isinstance(value := _value(row[i]), date if kinds[name] == "a date" else float):
                facts.values.setdefault(row[0], {})[name] = (value, row[i])
            else:
                unread.append(f"{row[0]}: {name.replace('_', ' ')} is printed as {row[i]!r}, which could not be read, so it was not compared.")
        if row[1] and _value(row[1]) is None:
            facts.locations.setdefault(row[0], re.sub(r",(?=\S)", ", ", row[1]))
    return unread


def not_compared(rows: list[dict], document: str) -> list[str]:
    """Items with a line of readings in the document, none of which was used in a comparison."""
    used: dict[str, set[str]] = {}
    for r in rows:
        used.setdefault(r["item"], set()).update(_NUM.findall(r["observed"]))
    return [f"{tag[0]} has readings in the document that were not compared with the limits." for ln in document.splitlines()
            if (tag := TAG.match(ln.strip())) and ln.count(" | ") >= 2 and len(cells := _NUM.findall(ln[tag.end():])) >= 3
            and not used.get(tag[0], set()) & set(cells)]


def not_applied(rules: list[Rule], facts: Facts) -> list[str]:
    """Limits for which no item had the readings. Only for procedures that apply here, meaning another of their limits was used."""
    known = [set(facts.shared) | set(own) for own in (*facts.values.values(), {})]
    used = {id(r) for r in rules if any(r.names <= k for k in known)}
    docs = {r.clauses[0].doc for r in rules if id(r) in used}
    return [f"{r.label} was not checked: the document gives no {', '.join(sorted(n.replace('_', ' ') for n in r.names - set().union(*known)) or ['complete set of readings'])}."
            for r in rules if id(r) not in used and r.clauses[0].doc in docs]


# -- the comparison ---------------------------------------------------------

def _eval(node: ast.AST, env: dict[str, object], today: date) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        v = env[node.id]
        if isinstance(v, date):
            raise ValueError("date used as a number")
        return v
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, env, today)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left, env, today), _eval(node.right, env, today))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SINCE and len(node.args) == 1:
        d = env[node.args[0].id] if isinstance(node.args[0], ast.Name) else None
        if not isinstance(d, date):
            raise ValueError("not a date")
        return (today - d).days / _SINCE[node.func.id]
    raise ValueError("unsupported expression")


def _working(rule: Rule, printed: dict[str, str], left: float, right: float, broken: bool) -> str:
    def side(node: ast.AST, value: float) -> str:
        text = re.sub(r"(months|years)_since\((\w+)\)", lambda m: f"{m[1]} since {printed[m[2]]}", ast.unparse(node))
        text = re.sub(r"[A-Za-z_]\w*", lambda m: (_NUM.search(printed[m[0]]) or [printed[m[0]]])[0] if m[0] in printed else m[0], text)
        return text if isinstance(node, (ast.Constant, ast.Name)) else f"{text} = {value:.3g}"
    op = _CMP[type(rule.condition.ops[0])][1]
    return f"{side(rule.condition.left, left)}, {'which is' if broken else 'not'} {op} {side(rule.condition.comparators[0], right)}"


def compare(rules: list[Rule], facts: Facts, today: date | None = None) -> list[dict]:
    """One row per item and set of quantities. Where several clauses judge the same quantities, the most severe broken one wins."""
    today, rows = today or date.today(), []
    for item, own in [*facts.values.items(), ("", {})]:
        known = facts.shared | own
        env = _YESNO | {k: v for k, (v, _) in known.items()}
        printed = {k: t for k, (_, t) in known.items()}
        groups: dict[frozenset[str], list[tuple[bool, Rule, str]]] = {}
        for rule in rules:
            # Rules that need only document-wide values are judged once, on the last pass.
            if not rule.names <= set(known) or bool(rule.names & set(own)) != bool(item):
                continue
            try:
                left, right = _eval(rule.condition.left, env, today), _eval(rule.condition.comparators[0], env, today)
            except (ValueError, KeyError, ZeroDivisionError):
                continue
            broken = _CMP[type(rule.condition.ops[0])][0](round(left, 9), round(right, 9))
            groups.setdefault(rule.names, []).append((broken, rule, _working(rule, printed, left, right, broken)))
        for names, results in groups.items():
            broken = sorted((r for r in results if r[0]), key=lambda r: GRADES.index(r[1].grade))
            shown = broken[:1] or results
            first = shown[0][1]
            rows.append({
                "item": item or "Whole document", "location": facts.locations.get(item, ""),
                "observed": ", ".join(f"{n.replace('_', ' ')} {printed[n]}" for n in sorted(names)),
                "working": "; ".join(dict.fromkeys(r[2] for r in shown)),
                "clause": ", ".join(dict.fromkeys(r[1].label for r in shown)),
                "status": first.grade if broken else "OK",
                "requires": " ".join(c.text for c in first.clauses) if broken else "",
                "page": first.clauses[0].page,
            })
    return sorted(rows, key=lambda r: ("CRITICAL", "MAJOR", "ACTION", "OK").index(r["status"]))


def as_findings(rows: list[dict]) -> list[dict]:
    """Rows outside limits, in the columns of the house approval note."""
    status = {"CRITICAL": "Critical", "MAJOR": "Major", "ACTION": "Action required"}
    def observation(r: dict) -> str:  # "Corrosion rate 0.425, which is > 0.4" when nothing had to be calculated
        text = f"{r['observed']}. {r['working']}." if " = " in r["working"] or ", " in r["observed"] else f"{r['observed']}, {r['working'].split(', ', 1)[-1]}."
        if re.search(r"/.* = -", r["working"]):
            text += " A negative result means the allowance is already used up."
        return re.sub(r"(^|\. )([a-z])", lambda m: m[1] + m[2].upper(), text)
    return [{"Location": ", ".join(filter(None, (r["item"], r["location"]))), "Observation": observation(r),
             "SOP limit": r["requires"], "Status": status[r["status"]], "Reference": f"{r['clause']} (p.{r['page']})"}
            for r in rows if r["status"] != "OK"]


def _action(requires: str) -> str:
    """What the clause asks for, in its own words: "... is a MAJOR finding and shall be re-measured within 3 months." """
    last = re.split(r"(?<=\.)\s+(?=[A-Z])", requires.strip())[-1]
    m = re.search(r"\b(shall be|requires) (.+)", last)
    if not m or re.match(r"The |No ", last):
        return last  # a prohibition must be quoted whole
    return ("To be " if m[1] == "shall be" else "Requires ") + m[2]


def house_facts(rows: list[dict], document: str, clauses: dict[str, Clause]) -> dict:
    """Everything a note or brief must state exactly, for airgap_docs to write. The model never retypes any of it."""
    actions = [{"text": f"{', '.join(filter(None, (r['item'], r['location'])))}: {_action(r['requires'])}", "clause": r["clause"],
                "before_restart": bool(re.search(r"restart|return(?:ed)? to service", r["requires"]))} for r in rows if r["status"] != "OK"]
    source = re.findall(r"^((?:Report|Certificate) (?:no|number)\b\.?|Inspection date|Date of inspection) \| (.+)$", document, re.M | re.I)
    remarks = re.search(r"^.*\bremarks?\b.*handwritten.*\n((?:(?!---|NOTE:|\d+\.\s).+(?:\n|\Z)){1,6})", document, re.M | re.I)
    said = re.sub(r" \.(?=[a-z])", " ", " ".join(remarks[1].replace(" | ", " ").split())) if remarks else ""
    sign = [f"{c.doc} {c.no}: {c.text}" for c in clauses.values() if re.search(r"signed by|approved by the Head", c.text)]
    return {"findings": as_findings(rows), "actions": actions, "source": [f"{k.rstrip('.')} {v}" for k, v in source], "remarks": said, "sign": sign}


def misplaced_citations(text: str, clauses: dict[str, Clause]) -> list[str]:
    """Citations such as "§2.4 12 inch schedule 40 pipe" whose words are not in that clause but are in another."""
    words = lambda s: set(re.findall(r"[a-z0-9]{2,}", s.lower()))  # noqa: E731
    out = []
    for m in re.finditer(r"§\s*(\d{1,2}\.\d{1,2})\s+([A-Za-z0-9][^.;,§\n]{8,80})", text):
        said = words(m[2])
        share = {k: len(said & words(c.text)) / len(said) for k, c in clauses.items()} if said else {}
        own = [v for k, v in share.items() if clauses[k].no == m[1]]
        best = max(share, key=share.__getitem__, default=None)
        if own and max(own) < 0.5 and share[best] >= 0.75:
            out.append(f"{m[0]!r} cites the wrong clause. That text is in {best}.")
    return list(dict.fromkeys(out))


def not_flagged(clause: Clause, text: str) -> str:
    """For a guide that says "velocity below 0.9 m/s ... shall be flagged": the limit, if no formula in the sheet tests it."""
    m = re.search(r"(below|above) (\d+(?:\.\d+)?)\b.*shall be flagged", clause.text)
    return m[2] if m and not re.search(rf"[<>]=?\s*{re.escape(m[2])}(?![\d.])", text) else ""


# -- worked examples in design guides ---------------------------------------

_BAR = (1, 1e5, 100, 0.1, 1000)  # the same pressure in bar, Pa, kPa, MPa, mbar


def check_case_misses(clause: Clause, rows: list[list[float]]) -> list[str]:
    """If the clause gives a worked example ("... within 2 percent: ... gives v = 1.92 m/s, f = 0.0214"), find the
    calculated row that comes closest and say which results it misses. Empty means reproduced, or no example here."""
    m = re.search(r"within (\d+(?:\.\d+)?) ?(?:percent|%)(.*?)\bgives\b(.*)", clause.text, re.I)
    expected = re.findall(r"(\w+) ?= ?(\d+(?:\.\d+)?)(?: (?!and\b)([A-Za-z][A-Za-z/]*))?", m[3]) if m else []
    if not expected:
        return []
    best: list[str] | None = None
    for row in filter(None, rows):
        misses = []
        for name, text, unit in expected:
            want = float(text)
            got = min((v / s for v in row for s in (_BAR if unit == "bar" else (1,))), key=lambda v: abs(v - want))
            if abs(got - want) > want * float(m[1]) / 100:
                misses.append(" ".join(filter(None, (name, "should be", text, unit, "and is", f"{got:.4g}"))))
        if best is None or len(misses) < len(best):
            best = misses
    return ["no calculated row was found"] if best is None else best


def reproduced(quote: str, clauses: list[Clause], rows: list[list[float]]) -> bool:
    """True if the quote is from a worked example that these rows already reproduce, so code has settled it.
    ponytail: a sheet that labels right values with the wrong pressure unit passes too. Read the header's unit if that matters."""
    flat = lambda t: re.sub(r"\s", "", t).lower()  # noqa: E731
    return any(flat(quote) in flat(c.text) and check_case_misses(c, []) and not check_case_misses(c, rows) for c in clauses)

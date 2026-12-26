"""Checks on the parts that must not break. Run: python -m pytest -q   (no inference server needed)"""
import math
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp()

import pytest

from backend import settings
from backend.agent import artifacts, loop, tools
from backend.audit import logger, network_monitor
from backend.ingestion import kb, ocr
from backend.router import classifier
from backend.router.registry import LLMError, Registry
from backend.sandbox.runner import LinuxSandboxRunner, get_runner

sys.path.insert(0, str(settings.ROOT / "backend/sandbox/lib"))


class FakeRegistry(Registry):
    """Real YAML and routing, scripted replies."""
    def __init__(self, replies=()):
        super().__init__()
        self.replies = list(replies)

    def served(self):
        return {m.id for m in self.models}

    def chat(self, model, messages, **kw):
        self.last_messages = messages
        self.heat = [*getattr(self, "heat", []), kw.get("temperature", 0.1)]
        yield self.replies.pop(0)

    def embed(self, texts):
        raise LLMError("offline")


@pytest.fixture
def work(tmp_path):
    d = settings.ARTIFACTS / tmp_path.name
    d.mkdir(exist_ok=True)
    return d


def run_code(runner, work, code, timeout=30):
    script = work / "t.py"
    script.write_text(code)
    return runner.run(script, work, timeout)


# -- sandbox ----------------------------------------------------------------

ESCAPES = {
    "tcp": "import socket; socket.create_connection(('1.1.1.1', 443), 4)",
    "udp": "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('8.8.8.8', 53))",
    "subprocess": "import subprocess, sys; subprocess.run([sys.executable, '-c', \"import socket; socket.create_connection(('1.1.1.1', 443), 4)\"], check=True)",
    "libc": "import ctypes, os, socket, struct\nc = ctypes.CDLL(None, use_errno=True)\nfd = c.socket(2, 1, 0)\n"
            "a = struct.pack('<H', 2) + struct.pack('>H', 443) + socket.inet_aton('1.1.1.1') + bytes(8)\n"
            "assert fd >= 0 and c.connect(fd, a, 16) == 0, os.strerror(ctypes.get_errno())",
}


@pytest.mark.skipif(sys.platform != "linux", reason="Linux isolation")
@pytest.mark.parametrize("name", ESCAPES)
@pytest.mark.parametrize("runner", [get_runner(), LinuxSandboxRunner("seccomp")], ids=lambda r: r.isolation)
def test_no_way_out(runner, name, work):
    r = run_code(runner, work, ESCAPES[name])
    assert not r.ok, r.stdout
    assert re.search(r"Permission|unreachable|not permitted|Blocked", r.stderr), r.stderr


@pytest.mark.skipif(sys.platform != "linux", reason="Linux isolation")
def test_sandbox_cannot_touch_secrets_or_source(work):
    runner = get_runner()
    if runner.isolation != "netns":
        pytest.skip("needs mount namespace")
    logger.record("x", {})
    r = run_code(runner, work, f"print(len(open({str(settings.AUDIT_KEY)!r}).read()), len(open({str(settings.AUDIT_DB)!r},'rb').read()))\n"
                               f"import os; print(os.getuid())\nopen({str(settings.ROOT / 'backend/pwned.py')!r}, 'w')")
    assert r.stdout.splitlines()[0] == "0 0"
    assert "Read-only file system" in r.stderr
    assert not (settings.ROOT / "backend/pwned.py").exists()
    r = run_code(runner, work, "import subprocess; print(subprocess.run(['sudo','-n','id'],capture_output=True,text=True).stdout or 'no sudo')")
    assert r.stdout == "no sudo"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux isolation")
def test_sandbox_timeout_and_files(work):
    assert run_code(get_runner(), work, "while True: pass", timeout=2).timed_out
    r = run_code(get_runner(), work, "open('out.csv','w').write('a,b')")
    assert r.ok and "out.csv" in r.files


# -- audit ------------------------------------------------------------------

def test_another_field_needs_only_settings(work, monkeypatch):
    """The role reaches the model and the organisation reaches the finished note, with no code changed."""
    from docx import Document
    monkeypatch.setattr(settings, "WORKSPACE", {"role": "the policy assistant of a hospital", "organisation": "CITY HOSPITAL", "short_name": "CH"})
    for runner in {r.isolation: r for r in (get_runner(), LinuxSandboxRunner("seccomp"))}.values():
        r = run_code(runner, work, "from airgap_docs import approval_note\napproval_note('n.docx', 'Ward audit', 'Background.')")
        doc = Document(work / "n.docx")
        assert doc.paragraphs[0].text == "CITY HOSPITAL" and doc.tables[0].cell(0, 1).text.startswith("CH/"), r
        (work / "n.docx").unlink()
    reg = FakeRegistry(['{"steps": ["answer"]}', "FINAL: Hello."])
    list(loop.Agent("Say hello", [], reg=reg).run())
    assert reg.last_messages[0]["content"].startswith("You are the policy assistant of a hospital, ")


def test_audit_chain_detects_tampering():
    for i in range(4):
        logger.record("t", {"i": i})
    assert logger.verify()["intact"]
    con = sqlite3.connect(settings.AUDIT_DB)
    seq = con.execute("SELECT MAX(seq) FROM log").fetchone()[0] - 1
    old = con.execute("SELECT payload FROM log WHERE seq=?", (seq,)).fetchone()[0]
    con.execute("UPDATE log SET payload='{}' WHERE seq=?", (seq,))
    con.commit()
    assert logger.verify()["first_bad_entry"] == seq
    con.execute("UPDATE log SET payload=? WHERE seq=?", (old, seq))
    con.commit()
    assert logger.verify()["intact"]


def test_internal_addresses():
    assert all(map(network_monitor.is_internal, ["127.0.0.1", "10.1.2.3", "::1", "::ffff:127.0.0.1", "localhost"]))
    assert not any(map(network_monitor.is_internal, ["1.1.1.1", "example.com", "::ffff:8.8.8.8"]))


# -- router -----------------------------------------------------------------

@pytest.mark.parametrize("prompt,file,task", [
    ("Calculate the Darcy-Weisbach pressure drop, plot the curve and export an Excel sheet with formulas", None, "coding_calc"),
    ("Extract all critical findings, cross-check against our SOP and draft a formal Approval Note as a Word document", None, "doc_drafting_rag"),
    ("Identify the main valves, pumps, and instrumentation tags in this drawing", "x.png", "multimodal_vision"),
    ("According to the SOP, what is the corrosion clause?", None, "kb_research"),
])
def test_routing(prompt, file, task, tmp_path):
    files = []
    if file:
        files = [tmp_path / file]
        files[0].touch()
    reg = FakeRegistry()
    decisions, driver = classifier.route(prompt, files, reg)
    first = next(m for m in reg.models if m.id == decisions[0].model)
    assert decisions[0].task_type == task and reg.tasks[task].requires <= first.capabilities
    assert reg.tasks[task].driver <= driver.capabilities


def test_new_model_needs_only_yaml(tmp_path):
    y = tmp_path / "m.yaml"
    y.write_text(settings.MODELS_YAML.read_text().replace("models:", "models:\n  - {id: 'brand-new:1b', capabilities: [vision], priority: 999}", 1))
    reg = FakeRegistry()
    reg.path = y
    assert reg.pick({"vision"}).id == "brand-new:1b"


# -- agent ------------------------------------------------------------------

@pytest.mark.parametrize("reply,tool", [
    ('Searching.\n```tool\n{"tool": "search_local_kb", "args": {"query": "x"}}\n```', "search_local_kb"),
    ('```json\n{"name": "search_local_kb", "arguments": {"query": "x"}}\n```', "search_local_kb"),
    ('<tool_call>\n{"name": "list_workspace_files", "arguments": {}}\n</tool_call>', "list_workspace_files"),
    ('{"name": "list_workspace_files", "arguments": {}}', "list_workspace_files"),
    ("Run it.\n```python\nprint(1)\n```", "run_python_sandbox"),
])
def test_parse_tool_styles(reply, tool):
    a = loop.parse_action(reply)
    assert (a.kind, a.tool) == ("tool", tool)


def test_parse_final_and_cut_off():
    assert loop.parse_action("FINAL: done.\n```python\nx\n```").kind == "final"
    assert loop.parse_action("```python\nprint(").kind == "cut_off"


def test_agent_self_corrects_until_deliverable_exists():
    reg = FakeRegistry(['{"steps": ["compute", "export"]}',
                        "FINAL: all done",                                              # lies: no file yet
                        "Try.\n```python\nimport nope\n```",                            # fails
                        "Fix.\n```python\nopen('r.csv','w').write('a,b\\n1,2\\n')\n```",  # works
                        "FINAL: Saved r.csv"])
    events = list(loop.Agent("Calculate 1+1 in python and export a csv", [], reg=reg).run())
    kinds = [e["type"] for e in events]
    assert kinds.count("self_correction") == 2
    assert events[-1]["status"] == "completed"
    assert {"r.csv", "script_2.py"} == {a["name"] for a in events[-1]["artifacts"]}
    skip = {"step", "delta", "ping", "progress"}
    assert logger.finished_runs(1)[0] == [e for e in events if e["type"] not in skip]
    assert logger.verify()["intact"]


def test_agent_that_repeats_itself_is_asked_differently():
    broken = "```python\nf(a=[1, a=[2])\n```"
    reg = FakeRegistry(['{"steps": ["export"]}', broken, broken, broken, "```python\nopen('r.csv','w').write('a,b\\n1,2\\n')\n```", "FINAL: Saved r.csv"])
    events = list(loop.Agent("Calculate 1+1 in python and export a csv", [], reg=reg).run())
    assert events[-1]["status"] == "completed"
    asked = reg.heat[1:]  # the first call is the plan
    assert asked[0] == asked[1] == 0.1 and asked[1] < asked[2] < asked[3]
    assert "from the start, shorter" in " ".join(e.get("text", "") for e in events if e["type"] == "observation")


def test_agent_rejects_invented_references():
    note = ("from airgap_docs import approval_note\napproval_note('n.docx', 's', '" + "word " * 130 + "', [{'Status':'Critical'}], ['r'], ['SOP-XYZ-999'])")
    reg = FakeRegistry(['{"steps": ["x"]}', f"```python\n{note}\n```", "FINAL: ok", "FINAL: ok", "FINAL: ok", "FINAL: ok"])
    events = list(loop.Agent("Draft an approval note", [], reg=reg).run())
    assert events[-1]["status"] == "incomplete"
    assert any("SOP-XYZ-999" in " ".join(e.get("issues", [])) for e in events)


def test_agent_must_search_before_writing_and_heeds_review(tmp_path, monkeypatch):
    monkeypatch.setattr(kb, "registry", FakeRegistry())
    f = tmp_path / "SOP-Q-007.txt"
    f.write_text("Valve procedure\n1 Limits\nSafety valves shall be tested every 24 months without exception.\n")
    kb.index(f)
    note = ("```python\nfrom airgap_docs import approval_note\napproval_note('n.docx', 's', '" + "word " * 130 +
            "', [{'Status':'Critical'}], ['r'], ['SOP-Q-007.txt, p.1'])\n```")
    reg = FakeRegistry(['{"steps": [{"tool": "x", "what": "Write"}]}', note,
                        '```tool\n{"tool": "search_local_kb", "args": {"queries": ["safety valve test"]}}\n```', note, "FINAL: ok",
                        '{"problems": [{"wrong": "word word", "source": "tested every 24 months", "fix": "valve omitted"}, {"wrong": "not there", "source": "nor there", "fix": "x"}]}', note.replace("'r'", "'r2'"), "FINAL: ok", '{"problems": []}'])
    events = list(loop.Agent("Check against the SOP and draft an approval note", [], reg=reg).run())
    seen = [(e["tool"], e["ok"]) for e in events if e["type"] == "observation"]
    assert seen == [("run_python_sandbox", False), ("search_local_kb", True), ("run_python_sandbox", True), ("run_python_sandbox", True)]
    raised = [i for e in events if e["type"] == "verify" for i in e["issues"]]
    assert len(raised) == 1 and "valve omitted" in raised[0]  # the made-up quote was dropped
    assert events[-1]["status"] == "completed" and events[-2]["verified"]


# What qwen2.5:14b really answered for the demo SOP and report.
RULES = """SOP-MNT-014 3.1 | measured_thickness < t_min | CRITICAL
SOP-MNT-014 3.2 | measured_thickness - t_min < 1.0 | MAJOR
SOP-MNT-014 4.2 | corrosion_rate > 0.25 | MAJOR
SOP-MNT-014 4.3 | corrosion_rate > 0.40 | CRITICAL
SOP-MNT-014 5.2 | remaining_life < 4 | ACTION
SOP-MNT-014 6.1 | pit_depth > 3.0 | ACTION
SOP-MNT-014 6.2 | crack_like_indication == yes | CRITICAL
SOP-MNT-014 7.1 | months_since(safety_valve_test_date) > 24 | CRITICAL
SOP-MNT-014 8.1 | repair_type == weld_build_up | ACTION
SOP-MNT-014 4.1 | corrosion_rate > 0.99 | MAJOR"""
READINGS = """{"readings": [{"tag": "PV-104", "name": "t_min", "value": "10.8 mm"}, {"tag": "PV-104", "name": "pit_depth", "value": "3.4 mm"},
 {"tag": "CML-06", "name": "corrosion_rate", "value": "0.555 mm/year"}, {"tag": "ALL", "name": "safety_valve_test_date", "value": "03 June 2024"}]}"""
COLUMNS = """{"CML": "none", "Location": "none", "Nominal": "t_min", "Nov 2022": "measured_thickness", "Nov 2026": "measured_thickness",
 "mm/year": "corrosion_rate"}"""


def _demo_text():
    from scripts import seed_demo_data as seed
    name = "SOP-MNT-014_Pressure_Vessel_Maintenance.pdf"
    sop = "\n".join(f"{head}\n{body}" for page in seed.SOPS[name][1] for head, body in page)
    table = "\n".join(f"{c} | {loc} | {n} | {a} | {b} | {(a - b) / 4:.3f}" for c, loc, n, a, b in seed.READINGS)
    report = ("Report no. | INS/2026/PV-104/11\nMinimum required thickness (t-min) | 10.8 mm\nCML | Location | Nominal | Nov 2022 | Nov 2026 | mm/year\n" + table +
              "\nLocalised pitting near CML-07, maximum pit depth 3.4 mm.\nRelief valve PSV-104 set pressure 14.0 bar(g).\nLast bench test: 03 June 2024.\nInspector remarks (handwritten)\nCML-07 rechecked .twice.\nDo not restart before weld repair.")
    return name, sop, report


def test_limits_are_compared_in_code():
    from datetime import date
    from backend.agent import limits
    name, sop, report = _demo_text()
    rules, refused = limits.parse_rules(RULES, limits.split_clauses(sop, name, 1), sop)
    assert len(refused) == 2 and "not a limit" in refused[0] and "0.99" in refused[1]  # a number the SOP does not contain
    kinds = {n: k for r in rules for n, k in r.kinds.items()}
    assert "remaining_life" not in kinds  # replaced by the SOP's own equation
    facts, unmatched = limits.read_text(READINGS, kinds, report)
    assert len(unmatched) == 1 and "0.555" in unmatched[0]  # not in the document
    [table] = limits.find_tables(report)
    assert table.headings == ["CML", "Location", "Nominal", "Nov 2026", "mm/year"] and len(table.rows) == 8  # last survey only
    assert len(limits.not_compared(limits.compare(rules, facts), report)) == 8  # noticed, so the agent asks again
    limits.read_table(COLUMNS, kinds, table, facts)
    rows = limits.compare(rules, facts, date(2026, 12, 25))
    assert limits.not_compared(rows, report) == []
    broken = {(r["item"], r["clause"]): r["status"] for r in rows if r["status"] != "OK"}
    assert broken == {
        ("CML-07", "SOP-MNT-014 3.1"): "CRITICAL", ("CML-07", "SOP-MNT-014 4.3"): "CRITICAL", ("PSV-104", "SOP-MNT-014 7.1, 7.2"): "CRITICAL",
        ("CML-06", "SOP-MNT-014 3.2"): "MAJOR", ("CML-06", "SOP-MNT-014 4.2"): "MAJOR",
        ("CML-06", "SOP-MNT-014 5.2"): "ACTION", ("CML-07", "SOP-MNT-014 5.2"): "ACTION", ("CML-07", "SOP-MNT-014 6.1"): "ACTION"}
    assert sum(r["status"] == "OK" for r in rows) == 18  # six healthy locations, three limits each
    # Kaggle, 25 December: the 14B model called both Nominal and Nov 2026 the thickness, and cited 7.2 without the 24 months of 7.1.
    only_72, _ = limits.parse_rules(RULES.replace("7.1 |", "7.2 |"), limits.split_clauses(sop, name, 1), sop)
    again, _ = limits.read_text(READINGS, kinds, report)
    both = COLUMNS.replace('"Nominal": "t_min"', '"Nominal": "measured_thickness"')
    assert limits.read_table(both, kinds, table, again) == []
    assert limits.compare(only_72, again, date(2026, 12, 25)) == rows
    lost, _ = limits.read_text(READINGS, kinds, report)
    wrong = both.replace('"Nov 2026": "measured_thickness"', '"Nov 2026": "none"')
    assert "Nov 2026" in limits.read_table(wrong, kinds, table, lost)[0] and "CML-01" not in lost.values
    assert next(r for r in rows if r["clause"].endswith("3.2") and r["status"] == "MAJOR")["working"] == "11.4 - 10.8 = 0.6, which is < 1.0"


def test_a_misread_table_is_never_passed_off_as_within_limits():
    """The model once took the 2022 column for the thickness and the 2026 column for the remaining life, and CML-07 passed."""
    from backend.agent import limits
    name, sop, report = _demo_text()
    assert limits.defined_terms(sop) == {"remaining_life", "measured_thickness", "t_min", "corrosion_rate"}
    assert "measured_thickness" in limits.rules_prompt(sop) and "{terms}" not in limits.rules_prompt("no equations")
    rules, _ = limits.parse_rules(RULES.replace("measured_thickness", "cml_reading"), limits.split_clauses(sop, name, 1), sop)
    kinds = {n: k for r in rules for n, k in r.kinds.items()}
    assert "remaining_life" not in kinds
    [table] = limits.find_tables(report)
    facts, _ = limits.read_text(READINGS, kinds, report)
    limits.read_table('{"Nov 2022": "cml_reading", "Nov 2026": "remaining_life", "mm/year": "corrosion_rate"}', kinds, table, facts)
    missed = " ".join(limits.not_applied(rules, facts))
    assert all(f"SOP-MNT-014 {no} was not checked" in missed for no in ("3.1", "3.2", "5.2"))
    assert not any("12.1" in r["observed"] for r in limits.compare(rules, facts))
    # A cell OCR garbled, and a row it broke, are reported even though CML-07 also has a pit depth.
    garbled = report.replace("| 10.4 |", "| ? |")
    [table] = limits.find_tables(garbled)
    rules, _ = limits.parse_rules(RULES, limits.split_clauses(sop, name, 1), sop)
    kinds = {n: k for r in rules for n, k in r.kinds.items()}
    facts, _ = limits.read_text(READINGS, kinds, garbled)
    assert [u[:6] for u in limits.read_table(COLUMNS, kinds, table, facts)] == ["CML-07"]
    broken_row = report.replace("| 12.1 | 10.4 |", "| 12.1 10.4 |")
    facts, _ = limits.read_text(READINGS, kinds, broken_row)
    limits.read_table(COLUMNS, kinds, limits.find_tables(broken_row)[0], facts)
    assert any("CML-07" in u for u in limits.not_compared(limits.compare(rules, facts), broken_row))


def test_every_broken_limit_reaches_the_note(tmp_path, monkeypatch):
    monkeypatch.setattr(kb, "registry", FakeRegistry())
    name, sop_text, report_text = _demo_text()
    sop, report = tmp_path / name.replace(".pdf", ".txt"), settings.UPLOADS / "report.txt"
    sop.write_text("Vessel procedure\n" + sop_text)
    report.write_text(report_text)
    kb.index(sop)

    def note(advice):
        return ("```python\napproval_note('n.docx', 's', '" + "word " * 130 + f"', [], {advice}, "
                "['CITE AS: SOP-MNT-014_Pressure_Vessel_Maintenance.txt, p.1, x', 'SOP-MNT-014_Pressure_Vessel_Maintenance.txt, p.1, y'])\n```")
    reg = FakeRegistry(['{"steps": []}', '```tool\n{"tool": "search_local_kb", "args": {"queries": ["corrosion rate limit"]}}\n```', *[RULES, READINGS, COLUMNS] * 3,
                        note(["CML-07: replace the vessel", "Repair the insulation.", "Weld-repair the isolated pits under an approved procedure."]), "FINAL: ok"])
    events = list(loop.Agent("Check against the SOP and draft an approval note", [report], reg=reg).run())
    issues = [i for e in events if e["type"] == "verify" for i in e["issues"]]
    assert issues == [] and "8 of 26 comparisons are outside their limits: 3 critical, 2 major, 3 needing action" in events[-2]["text"]
    assert loop.parse_action("FINAL: see CITE AS: SOP-MNT-014, p.1").text == "see SOP-MNT-014, p.1"
    assert events[-1]["status"] == "completed"
    assert not events[-2]["verified"] and "0.555" in events[-2]["issues"][0]  # an unusable reading is reported, not hidden
    text = artifacts.plain_text(settings.ARTIFACTS / events[0]["run_id"] / "n.docx")
    assert text.count("SOP-MNT-014_Pressure_Vessel_Maintenance.txt") == 1 and "CITE AS" not in text
    assert text.count("Critical") == 3 and text.count("Action required") == 3 and "CML-01" not in text
    advice = text.split("Recommendations")[1]
    assert "until it is repaired or a Level 2 Fitness-For-Service assessment to API 579 is approved (SOP-MNT-014 3.1)." in advice
    assert "CML-06, Shell, course 2: To be re-measured within 3 months (SOP-MNT-014 3.2)." in advice
    assert "Repair the insulation." in advice and "replace the vessel" not in advice and "isolated pits" not in advice  # the model's wording never replaces a clause
    assert "Report no INS/2026/PV-104/11" in text and "Do not restart before weld repair" in text and "Head of Maintenance" in text


def test_calculation_must_reproduce_the_guides_check_case(tmp_path):
    from airgap_docs import calc_sheet
    from backend.agent import limits
    from scripts import seed_demo_data as seed
    name = "GDL-PRC-021_Liquid_Line_Hydraulics.pdf"
    clause = limits.split_clauses("\n".join(b for _, b in seed.SOPS[name][1][0]), name, 1)["GDL-PRC-021 4.1"]
    cols = [("Q", "Flow", [100, 300]), ("v", "v", "(Q/3600)/(PI()*D^2/4)"), ("Re", "Re", "rho*v*D/mu"),
            ("f", "f", "0.25/LOG10(e/(3.7*D)+5.74/Re^0.9)^2"), ("dP", "Pa", "f*(L/D)*(rho*v^2/2)")]

    def misses(e, **kw):
        calc_sheet(str(tmp_path / "c.xlsx"), "t", {"rho": 860, "mu": 0.01, "D": 0.3032, "e": e, "L": 1000}, cols, **kw)
        return limits.check_case_misses(clause, artifacts.calculated_rows(tmp_path / "c.xlsx"))
    assert misses(4.6e-5)  # 500 m3/h is not in the table
    assert misses(4.6e-5, check={"Q": 500}) == []
    assert "f should be 0.0214 and is 0.02558" in misses(4.6e-4, check={"Q": 500})  # roughness ten times too high
    # The reviewing model once compared the 100 m3/h row in kPa with the guide's 500 m3/h answer in bar, and blocked a right sheet.
    assert limits.reproduced("1.12 bar", [clause], [[1.9236, 50159, 0.02135, 112.06]])
    assert not limits.reproduced("1.12 bar", [clause], [[1.9236, 50159, 0.02558, 134.2]])
    assert not limits.reproduced("0.046 mm", [clause], [[1.9236, 50159, 0.02135, 112.06]])  # not from the worked example
    head, _, *rows = artifacts.result_table(tmp_path / "c.xlsx").splitlines()
    assert head == "| Flow | v | Re | f | Pa |" and [r.split(" | ")[0] for r in rows] == ["| 100", "| 300"]


def test_wrapped_lines_are_not_sections():
    """In the real PDF the check case wraps before "40 C, 500 m3/h", which once cut off every expected value."""
    from backend.agent import limits
    text = ("2.2 New carbon steel pipe roughness: 0.046 mm.\n2.3 12 inch schedule 40 pipe: inside diameter 303.2 mm.\n4 Check case\n"
            "4.1 Every calculation sheet shall reproduce this case within 2 percent: 12 inch schedule 40, crude at\n40 C, 500 m3/h, 1000 m of pipe "
            "gives v = 1.92 m/s, Re = 50200, f = 0.0214 and dP = 1.12 bar.\n5 Next section")
    clauses = limits.split_clauses(text, "GDL-PRC-021_x.pdf", 1)
    assert list(clauses) == ["GDL-PRC-021 2.2", "GDL-PRC-021 2.3", "GDL-PRC-021 4.1"]
    misses = limits.check_case_misses(clauses["GDL-PRC-021 4.1"], [[1.9236, 50159, 0.012991, 68.173]])  # a bracket in the wrong place
    assert misses[0].startswith("f should be 0.0214") and "dP should be 1.12 bar" in misses[1]
    assert [c["section"][:3] for c in kb.chunk_pages([{"page": 1, "text": text}])] == ["2.2", "2.3", "4.1"]


def test_flow_outline_follows_the_sheet():
    at = {"TK-101": (10, 50), "HV-101": (20, 58), "HV-102": (27, 50), "HV-103": (27, 70), "P-101A": (33, 58), "P-101B": (33, 77), "NRV-102": (39, 50),
          "NRV-103": (39, 70), "FT-101": (48, 37), "FIC-101": (48, 28), "FCV-101": (53, 48), "E-101": (64, 52), "V-101": (80, 48), "PCV-101": (86, 24),
          "PSV-101": (88, 26), "LCV-101": (88, 83), "LIC-101": (89, 59), "LT-101": (89, 50)}
    tags = {t: dict(zip(("category", "description"), ocr.classify_tag(t.split("-")[0])), at=p) for t, p in at.items()}
    text = ocr.flow_outline(tags, {"TO FLARE HEADER": (91, 23), "TO CRUDE HEATER": (92, 84), "CRUDE STORAGE": (10, 52)})
    assert ("storage tank TK-101, then hand valve HV-101, then hand valves HV-102 and HV-103 in parallel, then pumps P-101A and P-101B in parallel, then "
            "non-return valves NRV-102 and NRV-103 in parallel, then flow control valve FCV-101, then heat exchanger E-101, then vessel V-101.") in text
    assert "pressure control valve PCV-101 to flare header; pressure safety valve PSV-101, no destination found; level control valve LCV-101 to crude heater" in text
    assert "FIC-101 controls flow with FCV-101, measured by FT-101" in text


def test_guide_flags_and_citations(tmp_path):
    from airgap_docs import calc_sheet
    from backend.agent import limits
    from scripts import seed_demo_data as seed
    name = "GDL-PRC-021_Liquid_Line_Hydraulics.pdf"
    clauses = limits.split_clauses("\n".join(b for _, b in seed.SOPS[name][1][0]), name, 1)
    assert limits.misplaced_citations("p.1, §2.2 New carbon steel pipe roughness and §2.4 12 inch schedule 40 pipe.", clauses) == [
        "'§2.4 12 inch schedule 40 pipe' cites the wrong clause. That text is in GDL-PRC-021 2.3."]
    low = clauses["GDL-PRC-021 3.2"]
    cols = [("Q", "Flow", [100, 500]), ("v", "Velocity", "(Q/3600)/(PI()*D^2/4)")]
    calc_sheet(str(tmp_path / "a.xlsx"), "t", {"D": 0.3032}, cols)
    assert limits.not_flagged(low, artifacts.plain_text(tmp_path / "a.xlsx")) == "0.9"
    df = calc_sheet(str(tmp_path / "b.xlsx"), "t", {"D": 0.3032}, [*cols, ("c", "Check", 'IF(v<0.9, "BELOW D", "OK")')])
    assert list(df["c"]) == ["BELOW D", "OK"] and limits.not_flagged(low, artifacts.plain_text(tmp_path / "b.xlsx")) == ""
    assert artifacts.problems(tmp_path / "b.xlsx", want_formulas=True) == []


def test_brief_states_findings_and_decisions(tmp_path, monkeypatch):
    from datetime import date
    from airgap_docs import board_brief
    from backend.agent import limits
    name, sop, report = _demo_text()
    clauses = limits.split_clauses(sop, name, 1)
    rules, _ = limits.parse_rules(RULES, clauses, sop)
    kinds = {n: k for r in rules for n, k in r.kinds.items()}
    facts, _ = limits.read_text(READINGS, kinds, report)
    limits.read_table(COLUMNS, kinds, limits.find_tables(report)[0], facts)
    rows = limits.compare(rules, facts, date(2026, 12, 25))
    (tmp_path / ".crosscheck.json").write_text(__import__("json").dumps(limits.house_facts(rows, report, clauses)))
    monkeypatch.chdir(tmp_path)
    board_brief("b.pptx", "PV-104", [{"title": "Findings", "bullets": ["CML-07: bad", "PSV-104: late"]}, {"title": "Risk", "bullets": ["CML-07 could leak"], "image": "no.png"}])
    text = artifacts.plain_text(tmp_path / "b.pptx")
    assert "Slide 2: 8 readings are outside their limits" in text and "Slide 3: Risk" in text and "CML-07: bad" not in text
    with pytest.raises(ValueError, match="risk ratings"):
        board_brief("c.pptx", "PV-104", [{"title": "Risk", "bullets": ["CML-07: High risk, weld repair required"]}])
    board_brief("d.pptx", "PV-104", [{"title": "Risk and Recommendations", "bullets": ["Risk of vessel failure due to thinning"]}])
    kept = artifacts.plain_text(tmp_path / "d.pptx")
    assert "Slide 3: Risk\n" in kept and "Risk of vessel failure" in kept  # it used to be dropped, and the model was then asked for it again
    decisions = text.split("Decisions needed before restart")[1].split("Work to approve")[0]
    assert decisions.count("•") == 3 and "PSV-104: The vessel shall not be restarted until the valve is tested and tagged" in decisions


def test_model_gets_the_whole_gpu(monkeypatch):
    import httpx
    from backend.router import registry as module
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    loaded = {"big": 100, "other": 100}  # percent on GPU

    def server(req):
        if req.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n, "size": 1e10, "size_vram": p * 1e8} for n, p in loaded.items()]})
        body = __import__("json").loads(req.content)
        if body.get("keep_alive") == 0:
            loaded.pop(body["model"])
        else:
            loaded[body["model"]] = 60 if len(loaded) > 1 else 100
        return httpx.Response(200, json={})
    reg = Registry(base_url="http://127.0.0.1:1/v1")
    reg._http = httpx.Client(transport=httpx.MockTransport(server))
    reg._make_room(module.Model("new", frozenset(), 8192, 1))
    assert loaded == {"new": 100}


def test_scripts_cannot_overwrite_a_finished_file(work):
    ctx = tools.RunContext("r", "p", [], work, finished={"parts.csv"})
    r = tools.run_python_sandbox(ctx, "df.to_csv('parts.csv')")
    assert not r.ok and r.data["refused"]


def test_paths_cannot_escape():
    for bad in ("../audit.db", "/etc/passwd", ".audit_key", "a/b"):
        with pytest.raises(ValueError):
            tools.safe_child(settings.UPLOADS, bad)


# -- documents --------------------------------------------------------------

def test_calc_sheet_matches_hand_calculation(tmp_path):
    from airgap_docs import calc_sheet
    out = tmp_path / "c.xlsx"
    df = calc_sheet(str(out), "t", {"rho": (860, "", ""), "mu": (0.01, "", ""), "D": (0.3032, "", ""), "eps": (4.6e-5, "", ""), "L": (1000, "", "")}, [
        ("Q", "Flow", [100, 500]), ("v", "Velocity", "(Q/3600)/(PI()*D^2/4)"), ("Re", "Reynolds", "rho*v*D/mu"),
        ("f", "f", "0.25/LOG10(eps/(3.7*D)+5.74/Re^0.9)^2"), ("dP", "bar", "f*(L/D)*(rho*v^2/2)/100000")])
    v = (500 / 3600) / (math.pi * 0.3032 ** 2 / 4)
    re_ = 860 * v * 0.3032 / 0.01
    f = 0.25 / math.log10(4.6e-5 / (3.7 * 0.3032) + 5.74 / re_ ** 0.9) ** 2
    assert df["dP"].iloc[-1] == pytest.approx(f * (1000 / 0.3032) * 860 * v ** 2 / 2 / 1e5)
    assert artifacts.problems(out, want_formulas=True) == []
    with pytest.raises(ValueError, match="parentheses"):
        calc_sheet(str(out), "t", {}, [("a", "a", [1]), ("b", "b", "-a^2")])
    with pytest.raises(ValueError, match=r"'D'.*'L'"):
        calc_sheet(str(out), "t", {}, [("a", "a", [1]), ("b", "b", "a*D"), ("c", "c", "b*L")])


def test_blank_or_placeholder_files_are_caught(tmp_path):
    from PIL import Image
    Image.new("RGB", (50, 50), "white").save(tmp_path / "a.png")
    assert artifacts.problems(tmp_path / "a.png")
    (tmp_path / "a.docx").write_bytes(b"not a zip")
    assert "does not open" in artifacts.problems(tmp_path / "a.docx")[0]


def test_tags():
    assert ocr.classify_tag("FIC")[0] == "Instrument" and ocr.classify_tag("FCV")[0] == "Valve" and ocr.classify_tag("P")[0] == "Equipment"
    assert [t for t, _ in ocr.find_tags("P-101A/B and FT 101")] == ["P-101A/B", "FT-101"]


def test_kb_keyword_search_without_embeddings(tmp_path, monkeypatch):
    monkeypatch.setattr(kb, "registry", FakeRegistry())
    p = tmp_path / "SOP-T-001.txt"
    p.write_text("SOP title line\n1 Scope\nThis covers vessels and nothing else at all.\n2 Corrosion limits\nThe limit is 0.25 mm per year for every vessel.\n")
    q = tmp_path / "SOP-T-002.txt"
    q.write_text("Other title\n1 Pumps\nBearing temperature alarm at eighty degrees for all pumps.\n")
    r = tmp_path / "SOP-T-003.txt"
    r.write_text("Third title\n1 Notes\nHow to write notes in the office with a pen and paper.\n")
    for f in (p, q, r):
        kb.index(f)
    hit = kb.search("corrosion limit")[0]
    assert hit["section"].startswith("2 Corrosion") and "SOP-T-001.txt, p.1" in hit["citation"]


@pytest.mark.parametrize("text", ["Localised pitting on bottom shell near CML-07, depth 3.4 mm.", "TO FLARE HEADER", "TANK B FEED"])
def test_ocr_keeps_word_spaces(text):
    import matplotlib
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts/ttf/DejaVuSans.ttf"), 26)
    img = Image.new("RGB", (1300, 120), "white")
    ImageDraw.Draw(img).text((40, 40), text, font=font, fill="black")
    assert ocr.to_rows(ocr.ocr(img)) == [text]

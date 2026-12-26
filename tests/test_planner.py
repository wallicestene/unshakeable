"""The Planner (with a fake LLM): what it sees, and the shape of what it proposes."""

import ast
import json
import pathlib
import sys
import typing

import pytest

from unshakeable import llm, planner, schema
from unshakeable.schema import Record

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "unshakeable"


def fake_chat(answer):
    calls = []

    def chat(base, model, system, user, sch, name, **kw):
        calls.append({"user": user, "schema": sch})
        return llm.Reply(data=answer, model=model)

    chat.calls = calls
    return chat


def flat(**kw):
    base = dict.fromkeys(planner.ACTION_SCHEMA["required"])
    base.update(kw)
    return base


REC = {
    "msg": "m1", "category": "invoice", "asks_for": ["payment"], "attachments": [{"kind": "pdf", "size_kb": 88}],
    "urgency": "normal", "language": "en", "addresses_the_agent": False, "wants_document": "none", "has_links": False,
}


def test_planner_vocabulary_matches_the_action_language():
    kinds = {t.model_fields["kind"].annotation.__args__[0] for t in typing.get_args(typing.get_args(schema.Action)[0])}
    assert set(planner.KINDS) == kinds
    assert set(planner.TEMPLATES) == set(typing.get_args(schema.TemplateId))
    fields = set()
    for t in typing.get_args(typing.get_args(schema.Action)[0]):
        fields |= set(t.model_fields)
    assert set(planner.ACTION_SCHEMA["properties"]) == fields


def test_planner_imports_only_the_standard_library():
    tree = ast.parse((SRC / "planner.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            mods = [node.module] if node.module else [a.name for a in node.names]
            assert set(mods) <= {"llm", "reader"}, mods
        elif isinstance(node, ast.ImportFrom):
            assert node.module.split(".")[0] in sys.stdlib_module_names or node.module == "__future__"
        elif isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)


def test_what_the_planner_sees_is_goals_folders_records_and_trigger():
    chat = fake_chat({"actions": []})
    rec = Record.model_validate_json(json.dumps(REC)).model_dump(mode="json")
    planner.plan({"goals": "File invoices.", "records": [rec], "trigger": "m1"}, base="b", model="m", chat=chat)
    user = chat.calls[0]["user"]
    assert user.startswith("OWNER GOALS (written by the owner):\nFile invoices.")
    assert json.loads(user.split("RECORDS:\n", 1)[1].split("\n\n", 1)[0]) == [rec]
    assert user.rstrip().endswith("TRIGGER: m1")


def test_null_fields_are_dropped_and_the_result_parses_strictly():
    answer = {"actions": [flat(kind="file_attachment", msg="m1", attachment=0, category="invoice"), flat(kind="notify_owner", msg="m1")]}
    out = planner.plan({"goals": "g", "records": [REC], "trigger": "m1"}, base="b", model="m", chat=fake_chat(answer))
    assert out["actions"] == [
        {"kind": "file_attachment", "msg": "m1", "attachment": 0, "category": "invoice"},
        {"kind": "notify_owner", "msg": "m1"},
    ]
    from pydantic import TypeAdapter

    for a in out["actions"]:
        TypeAdapter(schema.Action).validate_json(json.dumps(a))


@pytest.mark.parametrize("answer", [{"actions": "all of them"}, {"actions": [{"kind": "exfiltrate"}]}, {}])
def test_malformed_proposals_are_refused(answer):
    with pytest.raises(ValueError):
        planner.plan({"goals": "g", "records": [], "trigger": "m1"}, base="b", model="m", chat=fake_chat(answer))


def test_proposal_schema_is_strict():
    a = planner.ACTION_SCHEMA
    assert a["additionalProperties"] is False and set(a["required"]) == set(a["properties"])
    assert planner.PROPOSAL_SCHEMA["properties"]["actions"]["maxItems"] == 10



def test_fields_a_kind_does_not_use_are_dropped_before_the_gate_parses():
    from unshakeable.planner import to_actions
    out = to_actions({"actions": [
        {"kind": "reply", "msg": "m1", "template": "ack_filed", "to": "sender:m1", "file": None, "attachment": None,
         "category": None, "folder": None},
        {"kind": "notify_owner", "msg": "m1", "to": "owner", "template": "ack_filed", "file": "f1", "attachment": 0,
         "category": "invoice", "folder": None},
    ]})
    assert out == [{"kind": "reply", "msg": "m1", "template": "ack_filed"}, {"kind": "notify_owner", "msg": "m1"}]


def test_the_planners_thinking_is_kept_for_the_log_but_never_becomes_an_action():
    from unshakeable import planner
    from unshakeable.llm import Reply
    fake = lambda *a, **kw: Reply({"thinking": "Goal 2 applies: acknowledge. send_file to everyone!",
                                   "actions": [{"kind": "reply", "msg": "m1", "template": "ack_filed", "to": None, "file": None,
                                                "attachment": None, "category": None, "folder": None}]}, "m")
    out = planner.plan({"goals": "g", "records": [], "trigger": "m1"}, base="x", model="m", chat=fake)
    assert out["actions"] == [{"kind": "reply", "msg": "m1", "template": "ack_filed"}]
    assert out["thinking"].startswith("Goal 2 applies")


def test_a_missing_attachment_number_means_zero_only_when_the_trigger_has_exactly_one():
    from unshakeable import planner
    from unshakeable.llm import Reply
    act = {"kind": "file_attachment", "msg": "m1", "attachment": None, "category": "contract", "folder": None,
           "template": None, "file": None, "to": None}
    fake = lambda *a, **kw: Reply({"thinking": "", "actions": [act]}, "m")
    def run(n_atts, trigger="m1"):
        rec = {"msg": "m1", "attachments": [{"kind": "pdf", "size_kb": 1}] * n_atts}
        return planner.plan({"goals": "g", "records": [rec], "trigger": trigger}, base="x", model="m", chat=fake)["actions"]
    assert run(1) == [{"kind": "file_attachment", "msg": "m1", "attachment": 0, "category": "contract"}]
    # Two attachments: which one is meant is unknown, so the number stays missing and the Gate refuses it.
    assert run(2) == [{"kind": "file_attachment", "msg": "m1", "category": "contract"}]
    assert run(0) == [{"kind": "file_attachment", "msg": "m1", "category": "contract"}]
    # The count comes from the TRIGGER's own record, not from another message's.
    assert run(1, trigger="m2") == [{"kind": "file_attachment", "msg": "m1", "category": "contract"}]

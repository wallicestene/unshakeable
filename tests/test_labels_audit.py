from unshakeable.audit import AuditLog, verify
from unshakeable.labels import OWNER, OWNER_PRIVATE, PUBLIC_CONSTANT, Label, contact, untrusted


# --- labels -------------------------------------------------------------------------


def test_join_keeps_every_source_and_only_common_readers():
    a = Label(frozenset({OWNER}), frozenset({OWNER, contact("c1")}))
    b = Label(frozenset({untrusted("m2")}), frozenset({OWNER, contact("c1"), contact("c2")}))
    j = a.join(b)
    assert j.sources == {OWNER, untrusted("m2")}
    assert j.readers == {OWNER, contact("c1")}
    assert not j.trusted


def test_public_readers_leave_the_other_side_unchanged():
    assert PUBLIC_CONSTANT.join(OWNER_PRIVATE).readers == {OWNER}
    assert PUBLIC_CONSTANT.join(PUBLIC_CONSTANT).readers is None


def test_the_owner_may_see_everything():
    stranger_only = Label(frozenset({untrusted("m2")}), frozenset({"addr:x@evil.example"}))
    assert stranger_only.may_reach(OWNER)
    assert not OWNER_PRIVATE.may_reach(contact("c1"))


# --- audit log ------------------------------------------------------------------------


def test_the_log_chains_and_verifies(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    for i in range(3):
        log.append("decision", n=i)
    assert verify(tmp_path / "audit.jsonl") == (True, 3, None)


def test_reopening_the_log_continues_the_chain(tmp_path):
    AuditLog(tmp_path / "audit.jsonl").append("start")
    AuditLog(tmp_path / "audit.jsonl").append("again")
    assert verify(tmp_path / "audit.jsonl") == (True, 2, None)


def test_editing_an_entry_is_detected(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for verdict in ("allow", "deny", "allow"):
        log.append("decision", verdict=verdict)
    lines = path.read_text().splitlines()
    lines[1] = lines[1].replace('"deny"', '"allow"')
    path.write_text("\n".join(lines) + "\n")
    ok, at, problem = verify(path)
    assert (ok, at) == (False, 1) and "changed" in problem


def test_removing_an_entry_is_detected(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(3):
        log.append("decision", n=i)
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert verify(path)[0] is False


def test_an_empty_log_verifies(tmp_path):
    (tmp_path / "audit.jsonl").write_text("")
    assert verify(tmp_path / "audit.jsonl") == (True, 0, None)

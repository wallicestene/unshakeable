"""The Reader pool: a fork per message, always destroyed, leftovers swept."""

import pytest

from unshakeable.forks import ForkError, ReaderPool, _check_name


class FakeLife:
    def __init__(self, names=()):
        self.calls, self.names = [], list(names)

    def fork(self, source, checkpoint, name):
        self.calls.append(("fork", source, checkpoint, name))

    def destroy(self, name):
        self.calls.append(("destroy", name))

    def granted_names(self, prefix):
        return [n for n in self.names if n.startswith(prefix)]


def pool(life, post, now=1_800_000_000):
    return ReaderPool(template="reader-main", checkpoint="clean", lifecycle=life, post=post, clock=lambda: now)


def test_read_forks_calls_the_fork_and_destroys_it():
    life, posts = FakeLife(), []

    def post(url, obj):
        posts.append((url, obj))
        return {"reading": {"category": "other"}}

    out = pool(life, post).read("m42", {"text": "hi"})
    name = "reader-m42-1800000000"
    assert life.calls == [("fork", "reader-main", "clean", name), ("destroy", name)]
    assert posts == [(f"http://read--{name}.sprite.internal/read", {"text": "hi"})]
    assert out["fork"]["name"] == name and "read_s" in out["fork"]


def test_the_fork_is_destroyed_even_when_reading_fails():
    life = FakeLife()

    def post(url, obj):
        raise TimeoutError("reader hung")

    with pytest.raises(TimeoutError):
        pool(life, post).read("m7", {})
    assert life.calls[-1] == ("destroy", "reader-m7-1800000000")


def test_sweep_destroys_only_old_forks_never_the_template():
    now = 1_800_000_000
    life = FakeLife(["reader-main", f"reader-m1-{now - 600}", f"reader-m2-{now - 10}", "reader-mx-1", "planner-main"])
    gone = pool(life, lambda u, o: {}, now=now).sweep(max_age_s=300)
    assert gone == [f"reader-m1-{now - 600}"]
    assert ("destroy", "reader-main") not in life.calls


@pytest.mark.parametrize("bad", ["Reader", "a/b", "../x", "x" * 70, "", "-lead"])
def test_sprite_names_are_checked(bad):
    with pytest.raises(ForkError):
        _check_name(bad)


def test_extract_forks_posts_the_file_and_destroys_the_fork():
    life, posts = FakeLife(), []

    def post(url, obj):
        posts.append((url, obj))
        return {"kind": "pdf", "text": "Notice period: two months", "pages": 1, "truncated": False}

    out = pool(life, post).extract("2680907562537", "JVBERi0=")
    name = "reader-m2680907562537x-1800000000"
    assert life.calls == [("fork", "reader-main", "clean", name), ("destroy", name)]
    assert posts == [(f"http://read--{name}.sprite.internal/extract", {"data": "JVBERi0="})]
    assert out["text"] == "Notice period: two months" and out["fork"]["name"] == name


@pytest.mark.parametrize("bad", ["f12", "1/2", "", "../x"])
def test_extract_takes_only_a_box_file_id(bad):
    life = FakeLife()
    with pytest.raises(ValueError):
        pool(life, lambda u, o: {}).extract(bad, "x")
    assert life.calls == []


def test_sweep_also_clears_old_draft_and_extract_forks():
    now = 1_800_000_000
    old = [f"reader-m3d-{now - 900}", f"reader-m2680907562537x-{now - 900}"]
    life = FakeLife(["reader-main", *old, f"reader-m4d-{now - 5}"])
    assert pool(life, lambda u, o: {}, now=now).sweep(max_age_s=300) == old

from __future__ import annotations


def test_user_get_by_subject(repo):
    users = repo.platform.users
    alice = users.create("alice-subject@example.test", idp_subject="sub-alice")
    users.create("plain-subject@example.test")
    assert users.get_by_subject("sub-alice").id == alice.id
    assert users.get_by_subject("sub-unknown") is None
    assert users.get_by_subject("") is None

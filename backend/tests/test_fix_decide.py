from vegapunk.fixes.decide import AllowAll, Check, Decider, Verdict


def test_allow_all_allows_everything():
    check = Check("ls", True, "/", 1, 2, "agent")
    assert AllowAll().decide(check) == Verdict("allow")
    assert Verdict("allow").reason == ""
    decider: Decider = AllowAll()
    assert decider.decide(Check("rm -rf /", False, None, 1, None, "admin")).decision == "allow"

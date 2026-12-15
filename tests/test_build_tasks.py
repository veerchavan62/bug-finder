from repo_agent.eval.build_tasks import split_patch


def test_split_patch_keeps_hidden_test_changes_separate() -> None:
    patch = (
        "diff --git a/tests/test_bug.py b/tests/test_bug.py\n"
        "--- a/tests/test_bug.py\n+++ b/tests/test_bug.py\n@@ -0,0 +1 @@\n+assert True\n"
        "diff --git a/src/bug.py b/src/bug.py\n"
        "--- a/src/bug.py\n+++ b/src/bug.py\n@@ -1 +1 @@\n-return 0\n+return 1\n"
    )

    test_patch, gold_patch = split_patch(patch)

    assert "tests/test_bug.py" in test_patch
    assert "src/bug.py" not in test_patch
    assert "src/bug.py" in gold_patch
    assert "tests/test_bug.py" not in gold_patch

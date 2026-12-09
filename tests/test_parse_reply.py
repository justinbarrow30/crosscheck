"""How a model reply is read (no model calls). Cases taken from real replies seen
in the 100-document benchmark on 2026-12-08.

    python -m tests.test_parse_reply
"""
from crosscheck import extract

ARRAY = '[\n  {"type": "deletion", "evidence": [{"quote": "delete within 30 days"}]}\n]'
ok = 0


def reads(text, expect):
    global ok
    assert extract.parse_reply(text) == expect, text[:60]
    ok += 1


def refused(text):
    global ok
    try:
        extract.parse_reply(text)
    except ValueError:
        ok += 1
        return
    raise AssertionError(f"should be refused: {text[:60]!r}")


value = [{"type": "deletion", "evidence": [{"quote": "delete within 30 days"}]}]
reads(ARRAY, value)                                                     # plain JSON
reads("```json\n" + ARRAY + "\n```", value)                             # in a code fence
reads('<invoke name="none">\n</invoke>\n```json\n' + ARRAY + "\n```", value)   # stray line before
reads(ARRAY + "\n```", value)                                           # stray fence after
reads(ARRAY + "\n\nNote: the clause names no party, so it is unknown.", value)  # a note after
reads('{"filters": {"type": "deletion"}}', {"filters": {"type": "deletion"}})
refused(ARRAY + "\n\nWait, here is the corrected version:\n\n" + ARRAY.replace("30", "60"))  # two answers
refused("I could not find any obligations in this section.")            # no JSON at all
refused("")
print(f"{ok} checks passed.")

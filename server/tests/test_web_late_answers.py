"""Layout and state rules that live in the web sources (no browser here): late answers and a long button label."""
from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "web" / "src"
WEB = SRC / "features"


def test_the_error_of_a_closed_terminal_window_does_not_reach_the_next_one():
    src = (WEB / "terminal" / "TerminalSetting.tsx").read_text()
    # every opening and every close has a new number, a submit remembers the one it was sent from
    assert re.search(r"const close = \(\) => \{\s*opening\.current\+\+", src)
    assert re.search(r"const mine = opening\.current", src)
    assert re.search(r"if \(v\) \{\s*opening\.current\+\+\s*return setAsking\(true\)", src)
    # only the error and the busy state of the current opening are applied; a late success still closes and refreshes
    assert "if (mine === opening.current) setErr(" in src
    assert "if (mine === opening.current) setBusy(false)" in src
    ok = src.split("await termApi.enable(pw)")[1].split("} catch")[0]
    assert "close()" in ok and "refresh()" in ok and "mine" not in ok


def test_the_import_prompt_box_starts_over_when_its_text_changes():
    src = (WEB / "import" / "ImportWizard.tsx").read_text()
    assert "<PromptBox key={prompt.data.prompt} text={prompt.data.prompt} />" in src


def test_the_compact_connect_button_of_a_vps_wraps_its_label():
    src = (WEB / "infra" / "ServerConnect.tsx").read_text()
    compact = src.split("if (compact)")[1].split("return (\n    <div className=\"grid gap-2\"")[0]
    btn = re.search(r"<Button size=\"sm\" className=\"([^\"]*)\"", compact)
    assert btn
    classes = btn[1].split()
    assert {"whitespace-normal", "h-auto", "max-md:h-auto", "pointer-coarse:h-auto"} <= set(classes)  # the size sets max-md:h-10 and pointer-coarse:h-10


def test_the_answer_of_a_key_saved_from_a_closed_dialog_does_not_close_the_next_one():
    src = (SRC / "pages" / "settings" / "sections" / "Keys.tsx").read_text()
    dialog = src.split("function SecretDialog")[1].split("\n}\n")[0]
    # every opening and close has a new number, a save remembers the one it was sent from
    assert re.search(r"React\.useEffect\(\(\) => \{\s*opening\.current\+\+\s*if \(!open\) return", dialog)
    assert re.search(r"const mine = opening\.current\s*put\.mutate\(", dialog)
    ok = dialog.split("onSuccess: () => {")[1].split("onError:")[0]
    # the toast and the health check are kept for a late success; only the closing belongs to its opening
    assert "toast.success(" in ok and "putCheck.mutate(" in ok and "mine" not in ok.split("putCheck.mutate")[0]
    assert "if (mine === opening.current) onOpenChange(false)" in ok
    err = dialog.split("onError: (err) => {")[1]
    assert err.lstrip().startswith("if (mine !== opening.current) return")


def test_the_error_of_a_cancelled_import_goes_with_its_plan():
    src = (WEB / "import" / "ImportWizard.tsx").read_text()
    cancel = src.split("discard.mutate(plan.id)")[1].split("}}")[0]
    assert "setPlan(null)" in cancel and "setError(null)" in cancel

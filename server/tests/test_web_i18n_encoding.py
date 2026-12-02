"""Dictionaries hold real UTF-8 text: no double-encoded (mojibake) strings such as 'Ã©' for 'é'."""
from __future__ import annotations

import re
from pathlib import Path

I18N = Path(__file__).resolve().parents[2] / "web" / "src" / "i18n"

# UTF-8 bytes read back as Windows-1252: a lead byte (Ã, Â, â) followed by a continuation byte shown as Latin-1/cp1252
MOJIBAKE = re.compile("[ÃÂ][\u0080-¿ŒœŠšŸŽžˆ˜–-›€™]|â€")


def test_dictionaries_have_no_mojibake():
    bad = []
    for f in sorted(I18N.glob("*.ts")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if MOJIBAKE.search(line):
                bad.append(f"{f.name}:{n}: {line.strip()[:80]}")
    assert not bad, "double-encoded text:\n" + "\n".join(bad)

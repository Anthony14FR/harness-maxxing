"""How a password is written next to its label, for everything that looks for one: the backup scanner and what reuses
it (backup.LEAKS: guide, import, Community, roles) and the journal (logs.redact). One rule: a form one of them knows is
known by all. STDLIB ONLY (logsearch runs with logs alone); written as text, backup compiles it to UTF-8 bytes, so a
character outside ASCII stands in a group, never in a [class].

What is meant: a value of 8+ characters mixing letters and digits, not a sentence ("password: in the vault"), a
placeholder (<...>, `...`), a variable ($DB_PASS), a link nor a password manager's name ("Password: 1Password") nor the
name of the key that holds it ("mdp: SHOP_DB_PASS2", upper case words joined by underscores, each ending with at most
two digits, the last one may be a number: how a password is meant to be noted next to an account; "S3CR3T_P4SS_9X" is
not a key name; the name ends the value, with at most one punctuation mark after it: "ADMIN_PASS1:xK9f..." is a
password).
Every repetition is bounded or possessive: a long token such as "password:password:..." would else be read again from
each label (minutes for a few hundred kB).
"""
from __future__ import annotations

_SP = "(?:[ \\t]|\u00a0|\u202f)"           # French typography puts a non-breaking space before the colon
_MARK = r"[*_~`\"']{0,6}"                  # what closes the label: **Password**, `password`, "password"
# An underscore before the label is a separator, like a hyphen: DB_PASSWORD=..., client_secret: ...
_WORDS = (r"(?<![A-Za-z0-9])(?:password|passwort|passwd|passphrase|pw|mots? de passe|mdp|contrase(?:ñ|Ñ|n)a"
          r"|(?:secret|token|api[_-]?key)(?:[_-](?:access[_-])?key)?)"
          r"|(?<![A-Za-z0-9])(?:pgpassword|sshpass)|(?<=[A-Za-z0-9]_)pwd"                       # MYSQL_PWD, not PWD (the cwd)
          r"|(?-i:(?<=[a-z0-9])(?<!\A1)(?<![^A-Za-z0-9_]1)(?:Password|Passwd|Passphrase|Secret|ApiKey|AccessToken))")      # dbPassword, clientSecret, not 1Password
_NOTE = r"(?:" + _SP + r"{0,3}\([^()\n]{1,40}\)[*_~]{0,3})?"                                    # Password (admin): ...
_LABEL = (r"(?:(?:" + _WORDS + r")" + _MARK + _NOTE + _SP + r"*+(?:[:=|]|：)"
          r"|(?<![A-Za-z0-9])pass" + _MARK + _SP + r"*+(?:[:=]|：)"      # no "|": "| login | pass | v2.4.0-beta |"
          r"|(?<![A-Za-z0-9_])bearer[ \t]++|(?<![A-Za-z0-9_-])--(?:password|passwd|passphrase|secret|token|api-key)[ \t]++(?!-))")
HEAD = r"(?i)(?P<head>" + _LABEL + r"[*_~]{0,3}+" + _SP + r"*+[\"']?)"
# printable ASCII (no space, quote, bracket nor backtick): compressed bytes of an image or an archive ("pW:" followed by
# random bytes) and code (password=get("DB1")) are not a password
VALUE = (r"(?!\$)(?![^\s]{0,256}://)"
         r"(?!(?:1password|bitwarden|keepass\w*|lastpass|dashlane|protonpass|keychain)\b)"
         r"(?!(?-i:[A-Z]+[0-9]{0,2}(?:_[A-Z]+[0-9]{0,2})*_(?:[A-Z]+[0-9]{0,2}|[0-9]+))[,.;:)\]|]?(?=[\s`'\"]|" "\u00a0|\u202f" r"|$))"
         r"(?=[!#-&*-;=?-_a-~]{0,128}\d)(?=[!#-&*-;=?-_a-~]{0,128}[A-Za-z])[!#-&*-;=?-_a-~]{8,}")
PASSWORD = HEAD + VALUE

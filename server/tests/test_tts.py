from maxxing import tts


def test_spoken_text_drops_code_links_and_markdown():
    md = ("Done. **Tests**: 12 pass ✅\n\n```bash\nnpm run build\n```\n- File `/srv/acme/web/App.tsx` changed — see "
          "[the PR](https://example.com/pr/1)\n| a | b |\n|---|---|\nShall I push?")
    assert tts.spoken_text(md) == "Done. Tests: 12 pass. File App.tsx changed, see the PR. Shall I push?"


def test_cut_stops_at_a_sentence():
    assert tts._cut("One. Two three four. Five six seven eight nine.", 25) == "One. Two three four."


def test_synth_needs_the_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("MAXXING_STATE", str(tmp_path))
    import pytest
    with pytest.raises(tts.TTSError) as e:
        tts.synth("hello")
    assert e.value.code == "tts_not_ready"


def test_a_voice_only_reads_its_language(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "installed_voices", lambda: ["fr_FR-upmc-pierre", "fr_FR-tom-medium", "en_US-ryan-medium"])
    assert tts.pick_voice("Je regarde ça tout de suite.", "fr_FR-upmc-pierre") == "fr_FR-upmc-pierre"
    assert tts.pick_voice("I am looking at it, give me a second.", "fr_FR-upmc-pierre") == "en_US-ryan-medium"
    assert tts.pick_voice("Je regarde ça.", "fr_FR-upmc-medium") == "fr_FR-upmc-pierre"   # old id
    assert tts.VOICES["fr_FR-upmc-pierre"]["speaker"] == 1


def test_a_hanging_voice_worker_fails_the_sentence_instead_of_blocking(tmp_path, monkeypatch):
    """A Piper worker that never answers: the sentence fails after SYNTH_TIMEOUT_S, the worker is stopped and the
    next sentence is not stuck behind it (the lock is free)."""
    import stat
    import time
    import pytest
    monkeypatch.setattr(tts, "root", lambda: tmp_path / "tts")
    monkeypatch.setattr(tts, "out_dir", lambda: tmp_path)
    py = tts.root() / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexec sleep 30\n")
    py.chmod(py.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(tts, "SYNTH_TIMEOUT_S", 0.5)
    monkeypatch.setattr(tts, "pick_voice", lambda *a, **k: next(iter(tts.VOICES)))
    t0 = time.time()
    with pytest.raises(tts.TTSError) as e:
        tts.synth("bonjour")
    assert e.value.code == "tts_timeout" and time.time() - t0 < 5
    assert tts._lock.acquire(timeout=1)
    tts._lock.release()
    assert tts._worker is None or tts._worker.poll() is not None


def test_an_install_that_fails_at_once_is_never_left_running(mx, monkeypatch):
    import threading
    monkeypatch.setattr(tts, "_install", {"state": "idle"})

    def fail(voices=None):
        tts._install.update(state="failed", error="no uv")

    monkeypatch.setattr(tts, "install", fail)
    for _ in range(50):
        tts.start_install()
        for t in threading.enumerate():
            if t.name == "tts-install":
                t.join()
        assert tts._install["state"] == "failed"


def test_two_installs_at_once_start_one_thread(mx, monkeypatch):
    import threading
    import time
    monkeypatch.setattr(tts, "_install", {"state": "idle"})
    started, release = [], threading.Event()

    def slow(voices=None):
        started.append(1)
        release.wait(5)
        tts._install.update(state="done")

    monkeypatch.setattr(tts, "install", slow)
    go = threading.Barrier(16)
    threads = [threading.Thread(target=lambda: (go.wait(), tts.start_install())) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    time.sleep(0.1)
    release.set()
    for t in threading.enumerate():
        if t.name == "tts-install":
            t.join()
    assert len(started) == 1


def test_every_catalogue_voice_is_pinned_and_licensed():
    for vid, d in tts.VOICES.items():
        assert d["model"] in tts.SHA256 and all(len(h) == 64 for h in tts.SHA256[d["model"]]), vid
        assert d["model"] in tts.LICENSE, vid
    assert set(tts.DEFAULT_VOICE) == {"fr", "en", "de", "es", "zh"}
    assert not any("NC" in tts.LICENSE[tts.VOICES[v]["model"]] for v in tts.DEFAULT_VOICE.values())   # no default forbids commercial use


def test_a_download_with_the_wrong_checksum_is_dropped(tmp_path, monkeypatch):
    import io
    import pytest
    monkeypatch.setattr(tts.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"voice"))
    dest = tmp_path / "v.onnx"
    with pytest.raises(tts.TTSError) as e:
        tts._download("https://x/v.onnx", dest, "0" * 64)
    assert e.value.code == "tts_bad_checksum" and not dest.exists() and not list(tmp_path.glob("*.part"))
    import hashlib
    tts._download("https://x/v.onnx", dest, hashlib.sha256(b"voice").hexdigest())
    assert dest.read_bytes() == b"voice"


def test_detect_language():
    d = tts.detect_language
    assert d("Hello, your answer is ready and the tests are passing.") == "en"
    assert d("Bonjour, votre réponse est prête et les tests passent avec succès.") == "fr"
    assert d("Hallo, die Antwort ist fertig und das ist nicht schlecht.") == "de"
    assert d("Hola, tu respuesta está lista y los tests pasan con éxito.") == "es"
    assert d("你好，我是助手。你的回答已经准备好了。") == "zh"
    assert d("こんにちは、答えの準備ができました。") == "ja"
    assert d("OK") is None and d("main.py 42") is None


def test_a_voice_per_language_and_what_is_missing(monkeypatch):
    import pytest
    monkeypatch.setattr(tts, "installed_voices", lambda: ["fr_FR-tom-medium", "en_US-ryan-medium", "de_DE-thorsten-medium"])
    assert tts.pick_voice("Hallo, die Antwort ist fertig und das ist gut.") == "de_DE-thorsten-medium"
    assert tts.pick_voice("OK", lang="de") == "de_DE-thorsten-medium"             # the hint when the text says nothing
    assert tts.pick_voice("Hello, the answer is ready and you can read it.", lang="fr") == "en_US-ryan-medium"
    with pytest.raises(tts.TTSError) as e:
        tts.pick_voice("Hola, tu respuesta está lista y los tests pasan.", strict=True)
    assert (e.value.code, e.value.extra["voice"]) == ("tts_voice_missing", "es_ES-davefx-medium")
    with pytest.raises(tts.TTSError) as e:
        tts.pick_voice("こんにちは、答えの準備ができました。", strict=True)
    assert e.value.code == "tts_no_voice"
    assert tts.pick_voice("こんにちは、答えの準備ができました。") == "fr_FR-tom-medium"    # a call never fails on it


def _lines(r):
    import json
    return [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]


def test_listen_reads_an_answer_piece_by_piece(client, monkeypatch):
    said = []

    def fake(text, voice_id, speed, lang, strict=True):
        said.append((text, lang))
        return {"file": f"say-{len(said)}.wav", "seconds": 1.5, "voice": "de_DE-thorsten-medium"}

    monkeypatch.setattr(tts, "say_cached", fake)
    md = "# Titel\\n\\nHallo, die Antwort ist fertig und das ist nicht schlecht. " * 1 + "```bash\\nrm -rf x\\n```\\nSiehe [Link](https://x.y)."
    md = md.replace("\\n", "\n")
    r = client.post("/api/voice/speak", json={"text": md, "language": "fr-FR"})
    assert r.status_code == 200
    ls = _lines(r)
    assert ls[0]["language"] == "de" and ls[0]["parts"] == 1 and ls[0]["cut"] is False
    assert ls[1]["url"] == "/api/voice/said/say-1.wav" and "rm -rf" not in ls[1]["say"] and "Link" in ls[1]["say"]
    assert ls[-1] == {"done": True} and said[0][1] == "de"


def test_listen_says_why_it_cannot(client, monkeypatch):
    def missing(*a, **k):
        raise tts.TTSError(409, "tts_voice_missing", "The 'es' voice is not installed", language="es", voice="es_ES-davefx-medium")

    monkeypatch.setattr(tts, "say_cached", missing)
    ls = _lines(client.post("/api/voice/speak", json={"text": "Hola, tu respuesta está lista y los tests pasan."}))
    assert ls == [{"error": "The 'es' voice is not installed", "code": "tts_voice_missing", "language": "es",
                   "voice": "es_ES-davefx-medium"}]
    assert client.post("/api/voice/speak", json={"text": "```x```"}).status_code == 422
    assert client.put("/api/voice/settings", json={"listen": False}).json()["settings"]["listen"] is False
    r = client.post("/api/voice/speak", json={"text": "Hello there, how are you doing today?"})
    assert r.status_code == 403 and r.json()["error"] == "listen_off"


def test_chunks_cut_long_answers_at_sentences():
    parts, cut = tts.chunks("Une phrase assez longue pour le test. " * 300, 1000)
    assert cut and all(len(p) <= tts.CHUNK_CHARS * 1.5 + 10 for p in parts) and sum(map(len, parts)) <= 1000
    assert tts.chunks("```py\nx\n```") == ([], False)
    assert tts.chunks("Un. Deux. Trois.") == (["Un. Deux. Trois."], False)



def test_a_cut_answer_never_ends_on_half_a_word():
    """Only the start of a huge answer is read: when its spoken text (code removed) is short, the cut still ended
    mid-word with a period added ("Le chat dor.")."""
    md = "```\n" + "x" * 11000 + "\n```\n" + "Le chat dort sur le canapé. " * 200
    for limit in (tts.LISTEN_CHARS, 5600, 5603, 5607):
        parts, cut = tts.chunks(md, limit)
        assert cut and parts
        assert parts[-1].endswith(("Le chat dort sur le canapé.", "…")), parts[-1][-40:]


def test_a_long_answer_with_unclosed_emphasis_is_read_fast():
    """An unclosed _ or * rescanned the whole line for each one (O(n²), the GIL held): 100000 characters froze the
    server for about 36 s. Only the start of the answer is read, and an emphasis is bounded."""
    import time
    t0 = time.monotonic()
    parts, cut = tts.chunks("_a " * 33333)
    assert time.monotonic() - t0 < 3
    assert parts and cut
    assert tts.spoken_text("Some **bold** and _italic_ words") == "Some bold and italic words."


def test_two_listens_at_once_share_the_cache_without_error(tmp_path, monkeypatch):
    """say_cached purged its cache while another thread wrote to it: dictionary changed size during iteration."""
    import itertools
    import sys
    import threading
    n = itertools.count()
    monkeypatch.setattr(tts, "pick_voice", lambda *a, **k: "v")
    monkeypatch.setattr(tts, "synth", lambda *a, **k: {"file": f"{next(n)}.wav"})
    monkeypatch.setattr(tts, "_said", {f"old{i}": (0.0, {"file": "x"}) for i in range(2000)})
    errors: list[BaseException] = []

    def many(t: int) -> None:
        try:
            for i in range(800):
                tts.say_cached(f"{t}-{i}", None, 1.0, "en")
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=many, args=(t,)) for t in range(8)]
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)                     # switch threads often: the race shows at once
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(old)
    assert not errors


def test_the_table_pattern_is_linear_on_empty_lines():
    """\\s* in the table pattern crossed line breaks: every start of line rescanned all the empty lines after it."""
    import time
    t0 = time.monotonic()
    assert tts._TABLE.sub("", "\n" * 12000) == "\n" * 12000
    assert time.monotonic() - t0 < 0.05
    assert tts.spoken_text("Before.\n  | a | b |  \n|---|---|\nAfter.") == "Before. After."


def test_a_long_answer_without_spaces_is_still_read():
    """The cut of a huge answer looked for the last space only: Chinese or Japanese text (no space) became "…"."""
    parts, cut = tts.chunks("这是一个很长的回答，没有空格。" * 1000)
    assert cut and len(parts) > 1 and all(p and p != "…" for p in parts)
    parts, cut = tts.chunks("これは長い答えです。" * 700, 1500)
    assert cut and len(parts) > 3


def test_spoken_text_is_linear_on_blank_lines_and_brackets():
    """The dash pattern rescanned every run of blank lines from each of its positions, the link and image patterns
    every run of [: about 2 s of CPU for 20 000 characters."""
    import time
    for md in ("|" + "\n" * 20000 + "x", "[" * 20000, "![" * 10000, " " * 20000 + "—"):
        t0 = time.monotonic()
        tts.spoken_text(md)
        assert time.monotonic() - t0 < 0.05, md[:5]
    assert tts.spoken_text("A — b and [the doc](https://x.y/z) ![img](a.png)") == "A, b and the doc."


def test_a_long_sentence_is_read_after_the_text_before_it():
    md = "D'abord. Puis " + "mot " * 110 + "fin. Ensuite."
    for limit in (1500, 6000):
        parts, cut = tts.chunks(md, limit)
        assert not cut
        assert " ".join(parts).split() == tts.spoken_text(md).split()


def test_a_long_chinese_answer_with_a_title_is_read_past_the_title():
    body = "今天的天气非常好，我们出门吧。" * 520
    for md in (body, "第一节\n\n" + body):
        parts, cut = tts.chunks(md)
        assert cut
        assert sum(len(p) for p in parts) > tts.LISTEN_CHARS * 0.9


def test_a_reused_reading_lives_ten_more_minutes(tmp_path, monkeypatch):
    """The 10 chunks of an answer heard again 530 s after the first time were purged while the queue played."""
    import time as _time
    real, clock = _time.time, [0.0]
    monkeypatch.setattr(tts, "out_dir", lambda: tmp_path)
    monkeypatch.setattr(tts, "pick_voice", lambda *a, **k: "v")
    monkeypatch.setattr(tts, "_said", {})

    def synth(text, *a, **k):
        (tmp_path / "a.wav").write_bytes(b"x")
        return {"file": "a.wav"}

    monkeypatch.setattr(tts, "synth", synth)
    base = real()
    monkeypatch.setattr(tts.time, "time", lambda: base + clock[0])
    tts.say_cached("Hello there.", None, 1.0, "en")
    clock[0] = 530
    assert tts.say_cached("Hello there.", None, 1.0, "en") == {"file": "a.wav"}
    clock[0] = 610                                    # 80 s after the second listen: still there
    mtime = (tmp_path / "a.wav").stat().st_mtime
    assert base + 610 - mtime < tts.KEEP_S
    assert tts.say_cached("Hello there.", None, 1.0, "en") == {"file": "a.wav"}


def test_code_only_answer_has_nothing_to_say_at_any_size():
    for n in (100, 12001, 40000):
        assert tts.chunks("```\n" + "x" * n + "\n```") == ([], False)
    assert tts.chunks("Before.\n```\nx\n```\nAfter.")[0] == ["Before. After."]


def test_a_voice_that_cannot_start_is_an_unavailable_error_and_counted(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(tts, "root", lambda: tmp_path / "tts")
    monkeypatch.setattr(tts, "out_dir", lambda: tmp_path)
    py = tts.root() / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    monkeypatch.setattr(tts, "pick_voice", lambda *a, **k: next(iter(tts.VOICES)))
    monkeypatch.setattr(tts, "_worker", None)
    seen = []
    monkeypatch.setattr(tts, "_count", lambda text, t0, seconds, ok=True: seen.append(ok))

    def boom(*a, **k):
        raise BlockingIOError(11, "Resource temporarily unavailable")
    monkeypatch.setattr(tts.subprocess, "Popen", boom)
    with pytest.raises(tts.TTSError) as e:
        tts.synth("bonjour")
    assert e.value.status == 503 and e.value.code == "tts_unavailable" and seen == [False]
    assert tts._lock.acquire(timeout=1)
    tts._lock.release()


def test_forms_the_page_draws_as_code_or_a_table_are_not_read():
    """Tilde fences, indented blocks and tables without outer pipes, like the backtick and piped forms."""
    for block in ("~~~\nprint(7)\n~~~", "~~~py\nprint(7)\n\nprint(8)\n~~~", "    print(7)\n\n    print(8)", "\tprint(7)",
                  "a | b\n-- | --\n1 | 2\n3 | 4", "```\nprint(7)\n```", "|a|b|\n|-|-|\n|1|2|"):
        assert tts.spoken_text(f"Avant.\n\n{block}\n\nAprès.") == "Avant. Après.", block
    # an indented line is not code in a paragraph, a list item, nor a table-less pipe line
    assert tts.spoken_text("Avant.\n    suite.\nAprès.") == "Avant. suite. Après."
    assert tts.spoken_text("- item\n\n    suite de l'item.\n\nAprès.") == "item. suite de l'item. Après."
    assert tts.spoken_text("Use a | b to pipe.") == "Use a | b to pipe."


def test_a_link_address_with_parentheses_keeps_its_label_and_the_punctuation():
    assert tts.spoken_text("Passez par [le manuel](guide_(fr).html) pour réussir.") == "Passez par le manuel pour réussir."
    assert tts.spoken_text("Le [manuel](https://exemple.net/nom_(film)), puis la suite.") == "Le manuel, puis la suite."
    assert tts.spoken_text("Voir ![schéma](img_(1).png) ici.") == "Voir ici."


def test_the_markdown_cleanup_stays_linear_on_hostile_text():
    import time
    for hostile in ("[a](" * 50000, "[a](" + "(x)" * 70000, "[a](" + "(" * 200000, "|" * 200000, "a|" * 100000 + "\n" + "-|" * 100000,
                    "~" * 200000, "~~~a\n" * 40000, "    x\n" * 40000, "[a]((x)" * 30000):
        t0 = time.time()
        tts.spoken_text(hostile)
        assert time.time() - t0 < 3, hostile[:12]


def test_the_piper_usage_counts_only_the_characters_the_voice_read(tmp_path, monkeypatch):
    import json
    import pytest
    from types import SimpleNamespace
    monkeypatch.setattr(tts, "root", lambda: tmp_path / "tts")
    monkeypatch.setattr(tts, "out_dir", lambda: tmp_path)
    py = tts.root() / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    vid = next(iter(tts.VOICES))
    monkeypatch.setattr(tts, "pick_voice", lambda *a, **k: vid)
    monkeypatch.setattr(tts, "voice_file", lambda v: tmp_path / "m.onnx")
    seen = []
    from maxxing import local_models_usage
    monkeypatch.setattr(local_models_usage, "record", lambda *a, **k: seen.append((k["ok"], k["chars"])))

    class Worker:
        fail = False

        def __init__(self):
            self.stdin = self.stdout = self

        def write(self, request):
            self.request = json.loads(request)

        def flush(self):
            pass

        def readline(self):
            if self.fail:
                return '{"ok": false, "error": "failed"}\n'
            (tmp_path / self.request["out"].rsplit("/", 1)[1]).touch()
            return '{"ok": true, "seconds": 1}\n'
    w = Worker()
    monkeypatch.setattr(tts, "_get_worker", lambda: w)
    monkeypatch.setattr(tts, "select", SimpleNamespace(select=lambda r, x, y, t: (r, x, y)))
    tts.synth("Read me please")
    tts.synth("Read      me      please")
    w.fail = True
    with pytest.raises(tts.TTSError):
        tts.synth("Read me please")
    assert seen == [(True, 14), (True, 14), (False, 0)]


def test_restarts_of_the_worker_keep_a_single_idle_timer(monkeypatch, tmp_path):
    import time
    timers = []

    class Timer:
        def __init__(self, delay, fn, args=()):
            self.fn, self.args, self.alive, self.daemon = fn, args, False, False
            timers.append(self)

        def start(self):
            self.alive = True

        def cancel(self):
            self.alive = False

    class Proc:
        dead = False

        def __init__(self, *a, **k):
            self.stdin = self

        def poll(self):
            return 1 if self.dead else None

        def close(self):
            pass

        def wait(self, timeout=None):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(tts.threading, "Timer", Timer)
    monkeypatch.setattr(tts.subprocess, "Popen", Proc)
    monkeypatch.setattr(tts, "root", lambda: tmp_path)
    monkeypatch.setattr(tts, "_worker", None)
    monkeypatch.setattr(tts, "_reaper", None, raising=False)
    live = lambda: [t for t in timers if t.alive]
    first = tts._get_worker()
    for _ in range(3):                                   # three crashes, each followed by a restart
        tts._worker.dead = True
        tts._get_worker()
    assert len(live()) == 1
    old = timers[0]
    monkeypatch.setattr(tts, "_worker_used", time.time())
    old.fn(*old.args)                                    # the late check of a worker that is gone
    assert len(live()) == 1 and tts._worker is not first and tts._worker is not None
    live()[0].fn(*live()[0].args)                        # the real check: busy recently, it comes back once
    assert len(live()) == 1
    monkeypatch.setattr(tts, "_worker_used", 0.0)
    live()[0].fn(*live()[0].args)                        # idle: the worker stops and no check stays
    assert tts._worker is None and live() == []


def test_the_same_words_said_together_are_synthesized_once(monkeypatch, tmp_path):
    import threading
    gate, calls, asked = threading.Event(), [], []
    lock = threading.Lock()
    fail = [True]

    def pick(text, wanted=None, lang=None, strict=False):
        with lock:
            asked.append(text)
        return "v"

    def synth(text, vid, speed, lang, strict):
        calls.append(text)
        gate.wait(5)
        if fail[0]:
            raise tts.TTSError(500, "tts_failed", "boom")
        (tmp_path / f"say-{len(calls)}.wav").touch()
        return {"file": f"say-{len(calls)}.wav", "seconds": 1, "voice": vid}

    monkeypatch.setattr(tts, "pick_voice", pick)
    monkeypatch.setattr(tts, "synth", synth)
    monkeypatch.setattr(tts, "out_dir", lambda: tmp_path)
    monkeypatch.setattr(tts, "_said", {})
    monkeypatch.setattr(tts, "_flying", {}, raising=False)

    def together(n):
        got = []
        def run():
            try:
                got.append(tts.say_cached("Hello there.", None, 1.0, "en"))
            except tts.TTSError as e:
                got.append(e)
        ts = [threading.Thread(target=run) for _ in range(n)]
        for t in ts:
            t.start()
        while len(asked) < n:                       # every call is in, the first synthesis is still running
            time.sleep(0.01)
        gate.set()
        for t in ts:
            t.join(5)
        return got

    import time
    got = together(6)                               # one synthesis fails: every waiting call gets that error
    assert len(calls) == 1 and len(got) == 6 and all(isinstance(g, tts.TTSError) for g in got)
    fail[0] = False
    asked.clear()
    gate.clear()
    got = together(6)                               # a later call retries; the six share one file
    assert len(calls) == 2 and len({g["file"] for g in got}) == 1 and tts._flying == {}


def test_reading_one_audio_file_does_not_examine_the_others(client, monkeypatch):
    import os
    import pathlib
    import time
    d = tts.out_dir()
    for i in range(300):
        (d / f"say-{i + 1000}.wav").write_bytes(b"RIFF")
    old = d / "say-1.wav"
    old.write_bytes(b"RIFF")
    os.utime(old, (time.time() - tts.KEEP_S - 5,) * 2)
    real_stat, seen = pathlib.Path.stat, []
    monkeypatch.setattr(pathlib.Path, "stat", lambda self, **k: (seen.append(self.name), real_stat(self, **k))[1])
    monkeypatch.setattr(tts, "_purged_at", time.time(), raising=False)               # purged a moment ago
    assert client.get("/api/voice/said/say-1000.wav").status_code == 200
    assert len([n for n in seen if n.startswith("say-")]) <= 3
    assert client.get("/api/voice/said/say-1.wav").status_code == 404   # expired, even before the next purge
    monkeypatch.setattr(tts, "_purged_at", 0.0, raising=False)                         # the regular purge still removes it
    assert client.get("/api/voice/said/say-1000.wav").status_code == 200
    assert not old.exists()

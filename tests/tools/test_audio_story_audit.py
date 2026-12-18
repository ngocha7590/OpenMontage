"""audio_story_audit: word comparison, status rules, and a small end-to-end run without speech-to-text."""

import json
import shutil
import subprocess

import pytest

from schemas.artifacts import validate_artifact
from tools.analysis import audio_story_audit as au
from tools.base_tool import ToolResult
from tools.video.audio_story_compose import AudioStoryCompose


def test_name_read_twice_is_caught():
    c = au.compare_words("đang đứng cạnh nhau. Hà Dĩ Thâm. Hà Dĩ Văn.",
                         "đang đứng cạnh nhau, hà dĩ thâm, hà sĩ phan, hà sĩ phan")
    assert c["repeats"] == ["ha si phan"]


def test_repeat_written_in_the_script_is_fine():
    c = au.compare_words("cô ấy giật mình. Là cô ta. Cô ta đã trở về!", "cô ấy giật nình là cô ta, cô ta đã trở về")
    assert c["repeats"] == [] and not c["count_off"]


def test_phrases_that_only_sound_alike_are_not_a_repeat():
    c = au.compare_words("Một nữ sinh hỏi: “Xin hỏi anh đã kết hôn chưa?”", "Một nữ xin hỏi, xin hỏi anh đã kết hôn chưa?")
    assert c["repeats"] == [] and not c["count_off"]


def test_digits_count_as_the_words_that_were_read():
    assert au.tokens("999") == au.tokens("chín trăm chín mươi chín")
    assert au.tokens("1.000 và 19") == au.tokens("một nghìn và mười chín")
    c = au.compare_words("đếm đến chín trăm chín mươi chín rồi! Lần sau đếm đến một nghìn", "đếm đến 999 rồi, lần sau đếm đến 1.000")
    assert c["script_words"] == c["heard_words"]


def test_dropped_sentence_is_caught_but_one_lost_word_is_not():
    s = "Cô lắc đầu. Anh ta bảo cô mở ra xem. Bên trong có một bức ảnh của cô."
    assert au.compare_words(s, "Cô lắc đầu. Anh ta bảo cô mở ra xem.")["count_off"]
    assert not au.compare_words(s, "Cô lắc đầu. Anh bảo cô mở ra xem. Bên trong có một bức ảnh của cô.")["count_off"]


def test_skipped_check_never_counts_as_pass():
    ok, skip, warn, bad = (au.check("x", s, "") for s in ("pass", "skipped", "warn", "fail"))
    assert au.overall([ok]) == "pass" and au.overall([ok, warn]) == "warn"
    assert au.overall([ok, warn, skip]) == "incomplete" and au.overall([skip, bad]) == "fail"


def test_cut_checks_find_twins_and_heavy_reuse():
    cut = lambda i, s, a, b: {"id": i, "source": s, "in_seconds": a, "out_seconds": b}
    rep = {"total_duration_seconds": 12, "cuts": [cut("1", "a", 0, 4), cut("2", "a", 4, 8), cut("3", "b", 0, 4)]}
    got = {c["id"]: c["status"] for c in au.cut_checks(rep)}
    assert got == {"neighbour_shots": "fail", "reused_footage": "pass"}
    rep["cuts"] = [cut("1", "a", 0, 4), cut("2", "b", 0, 4), cut("3", "a", 0, 4), cut("4", "b", 0, 4)]
    assert {c["id"]: c["status"] for c in au.cut_checks(rep)}["reused_footage"] == "warn"


def test_rights():
    man = {"assets": [{"id": "c1", "type": "video", "license": "L", "original_url": "u"}, {"id": "c2", "type": "video"},
                      {"id": "n", "type": "narration"}]}
    got = {c["id"]: c for c in au.rights_checks(man, {"metadata": {"rights": "unknown"}})}
    assert got["licences"]["status"] == "fail" and "c2" in got["licences"]["detail"]
    assert got["story_rights"]["status"] == "warn"


def test_words_are_split_by_time_and_doubtful_sections_heard_again(monkeypatch, tmp_path):
    w = lambda t, a: {"word": " " + t, "start": a, "end": a + 0.2}
    full = [w("một", 0), w("hai", 0.3), w("ba", 0.6), w("bốn", 2.0), w("năm", 2.3), w("bốn", 2.6), w("năm", 2.9)]
    calls = []

    def fake(path, inputs, out):
        calls.append(str(path))
        return (full if len(calls) == 1 else [w("bốn", 0), w("năm", 0.3)]), ""

    monkeypatch.setattr(au.AudioStoryAudit, "_transcribe", staticmethod(fake))
    secs = [{"id": "s1", "text": "Một hai ba.", "audio": "1.wav"}, {"id": "s2", "text": "Bốn năm.", "audio": "2.wav"}]
    timing = [{"start_seconds": 0}, {"start_seconds": 1.9}]
    heard, _ = au.AudioStoryAudit()._hear(tmp_path / "v.wav", timing, secs, {}, tmp_path)
    assert heard == {"s1": "một hai ba", "s2": "bốn năm"} and calls[1:] == ["2.wav"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_final_audit_end_to_end(tmp_path, monkeypatch):
    ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)
    secs, clips = [], []
    for i in range(2):
        p = tmp_path / f"n{i}.wav"
        ff("-f", "lavfi", "-i", f"sine=frequency={300 + 200 * i}:duration=2:sample_rate=24000", str(p))
        secs.append({"id": f"s{i}", "text": "một câu đủ dài để đo nhịp đọc", "audio": str(p)})
        c = tmp_path / f"c{i}.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=size=180x320:rate=25:duration=4", "-pix_fmt", "yuv420p", str(c))
        clips.append({"path": str(c)})
    video = tmp_path / "v.mp4"
    r = AudioStoryCompose().execute({"narration_parts": [s["audio"] for s in secs], "clips": clips,
                                     "segment_min": 1, "segment_max": 2, "output_path": str(video)})
    assert r.success, r.error

    heard = {s["id"]: s["text"] for s in secs}
    out = tmp_path / "audit.json"
    tool = au.AudioStoryAudit()
    r = tool.execute({"mode": "final", "sections": secs, "video_path": str(video), "transcripts": heard,
                      "asset_manifest": {"assets": []}, "output_path": str(out)})
    assert r.success, r.error
    got = {c["id"]: c["status"] for c in r.data["checks"]}
    assert {got[k] for k in ("format", "length", "colour", "loudness", "true_peak", "black_frames", "words")} == {"pass"}
    assert (tmp_path / "v.mp4.contact.jpg").is_file() and json.loads(out.read_text())["status"] == r.data["status"]
    validate_artifact("final_review", r.data["final_review"])
    assert r.data["final_review"]["status"] == "revise"      # never passes before somebody looked

    from tools.analysis.transcriber import Transcriber
    monkeypatch.setattr(Transcriber, "execute", lambda self, i: ToolResult(success=False, error="not installed"))
    r = tool.execute({"mode": "narration", "sections": secs})
    assert r.data["status"] == "incomplete" and "not installed" in r.data["checks"][0]["detail"]

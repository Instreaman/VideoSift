import base64
import importlib
import json
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
compose = importlib.import_module("reader_revision.compose").compose
packed_size = importlib.import_module("reader_revision.compose").packed_size
make_cards = importlib.import_module("reader_speech.cards").make_cards


def fixture():
    words = [["The", 0, 200], ["copper", 200, 350], ["wire", 350, 600], ["conducts.", 600, 900]]
    unit = dict(
        text="The copper wire conducts.",
        start_ms=0,
        end_ms=900,
        word_first=0,
        word_last=3,
        proof="synthetic_acoustic_agreement",
        origin="asr",
        island=0,
    )
    [(segment, members, indices)], _ = make_cards([unit])
    return dict(
        video_sha256="a" * 64,
        captions_sha256="b" * 64,
        units=[unit],
        configuration_cards=[],
        transcript=dict(task_id="1", video_id="synthetic", language="en", segments=[]),
        observations=dict(observations=dict(words=words, alternate_words=words)),
        cards=[
            dict(
                segment=segment,
                source_unit_indices=indices,
                members=[dict(unit_index=i, text=t) for i, t in members],
            )
        ],
    )


def test_evidence_owner_and_complete_actual_budget():
    speech = fixture()
    region = dict(
        timestamp_us=450000,
        box=[0, 0, 10, 10],
        crop_sha256="a" * 64,
        crop_rgb_sha256="b" * 64,
        model_input_sha256="c" * 64,
        citation_id="synthetic",
    )
    figure = dict(
        pts_ms=500,
        end_ms=540,
        video_sha256=speech["video_sha256"],
        source_rank=1,
        frame_sha256="c" * 64,
    )
    doc = compose(
        speech,
        dict(
            boards=[figure],
            regions=[region],
            region_frame_sha256={"450000": "f" * 64},
            factors=[dict(numerator="a", denominator="b", observations=[region])],
        ),
    )
    assert doc["base_records"] == speech["cards"]
    assert len(doc["sources"]) == 1
    evidence = doc["sources"][0]
    assert evidence["quote"] == "The copper wire conducts."
    assert evidence["parts"] == [dict(kind="unit", index=0)]
    frames = json.loads(zlib.decompress(base64.b85decode(doc["wire"]["frame_table_z85"])))
    drawn, math_region = frames
    assert drawn[:5] == [0, 0, 1, 500, 40]
    assert base64.urlsafe_b64decode(drawn[5] + "=").hex() == figure["frame_sha256"]
    assert math_region[:5] == [1, 0, 0, 450000, [0, 0, 10, 10]]
    assert base64.urlsafe_b64decode(math_region[5] + "=").hex() == region["crop_sha256"]
    assert doc["wire"]["evidence"]["rows"][0][3] == evidence["quote"]
    assert doc["display_bytes"] > len("\n".join(c["body"] for c in doc["cards"]).encode())
    assert packed_size(doc["wire"]) <= 32768
    assert doc["meter_stages"][-1]["wire"] == packed_size(doc["wire"])


def test_modified_speech_cannot_be_registered_or_published():
    speech = fixture()
    speech["cards"][0]["segment"]["text"] = "Different statement."
    with pytest.raises(ValueError, match="differs"):
        compose(speech, dict(boards=[]))


def test_frame_from_another_video_cannot_be_silently_selected():
    speech = fixture()
    board = dict(
        pts_ms=100, end_ms=140, video_sha256="d" * 64, source_rank=1, frame_sha256="0" * 64
    )
    with pytest.raises(ValueError, match="different"):
        compose(speech, dict(boards=[board]))


def test_empty_visual_packet_keeps_the_single_verbatim_source():
    speech = fixture()
    doc = compose(speech, dict(boards=[]))
    assert "frame_table_z85" not in doc["wire"]
    assert "revision_steps" not in doc["wire"]
    assert doc["display_bytes"] == len(b"The copper wire conducts.")
    assert len(doc["cards"]) == len(doc["sources"]) == 1


def test_final_board_offer_keeps_covered_frames_once_without_registering_new_sources():
    from reader_revision.compose import selection, source_header

    speech = fixture()

    def board(rank, pts, digest):
        return dict(
            source_rank=rank,
            pts_ms=pts,
            end_ms=pts + 40,
            video_sha256=speech["video_sha256"],
            frame_sha256=digest * 64,
        )

    boards = [
        board(1, 100, "a"),
        board(2, 200, "b"),
        board(3, 200, "c"),
        board(4, 400, "b"),
        board(5, 895, "d"),
        board(6, 5000, "e"),
    ]

    def run(available):
        return selection(
            speech,
            {"boards": available},
            None,
            speech["cards"],
            boards[:1],
            False,
            source_header(speech["transcript"]),
        )

    before, after = run(boards[:1]), run(boards)
    assert after["sources"] == before["sources"]
    assert after["cards"][: len(before["cards"])] == before["cards"]
    assert [f["pts_ms"] for n in after["cards"] for f in n["figures"]] == [100, 200]
    meter = after["meter_stages"][-1]
    assert meter["wire"] == packed_size(after["wire"])
    assert (
        meter["display"]
        == sum(len(c["body"].encode()) for c in after["cards"]) + len(after["cards"]) - 1
    )
    assert meter["wire"] <= meter["conservative"] <= 32768


def test_copied_revision_text_round_trips_through_original_utf8_and_alias():
    from reader_revision.packet import literal_or_slices

    clause = "The measured change stays proportional to the displacement."
    quote = "图示说明。 " + clause + " End."
    text = "Verified in the recording. “" + clause + "”"
    raw = quote.encode()
    parts = literal_or_slices(
        text,
        [{"text": clause, "evidence_id": "previous"}],
        {"current": 0},
        [{"quote": quote}],
        {"previous": "current"}.__getitem__,
    )
    assert parts[0] == "source_slices"
    assert parts[2] == [0, len("图示说明。 ".encode()), len(clause.encode())]
    output = "".join(
        part if isinstance(part, str) else raw[part[1] : part[1] + part[2]].decode()
        for part in parts[1:]
    )
    assert output == text

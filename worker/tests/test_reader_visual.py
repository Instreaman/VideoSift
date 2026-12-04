import hashlib
import json
import runpy
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "reader_visual"
CACHE = runpy.run_path(str(PACKAGE / "cache.py"))
FACTORS = runpy.run_path(str(PACKAGE / "factors.py"))["factors"]


def encoded(value):
    return json.dumps(value).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def test_model_cache_binds_runtime_and_regenerated_image():
    image = digest(b"synthetic model input")
    manifest = encoded({"cases": [{"id": "x", "sha256": image}]})
    details = encoded({"id": "x", "image_sha256": image, "latex": r"\frac{x}{y}"})
    stamp = dict(
        CACHE["MODELS"]["pix"],
        cases=1,
        details_sha256=digest(details),
        manifest_sha256=digest(manifest),
    )
    receipt = encoded(stamp)
    load = CACHE["load_predictions"]
    assert load("pix", manifest, receipt, details, digest(receipt)) == {image: r"\frac{x}{y}"}
    with pytest.raises(ValueError):
        load("paddle", manifest, receipt, details, digest(receipt))
    with pytest.raises(ValueError):
        load("pix", manifest, receipt, details + b" ", digest(receipt))
    with pytest.raises(ValueError):
        load("pix", manifest + b" ", receipt, details, digest(receipt))
    changed = encoded(dict(stamp, providers=["CUDAExecutionProvider"]))
    with pytest.raises(ValueError):
        load("pix", manifest, changed, details, digest(changed))


def test_fraction_requires_positive_top_level_factor():
    assert FACTORS(r"G\frac{a_{1}a_{2}}{s^{2}}") == {("a_{1}a_{2}", "s^{2}")}
    for expression in [r"-\frac{x}{y}", r"\sqrt{\frac{x}{y}}", r"\frac{x}{y}^2", r"z=\frac{x}{y}"]:
        assert not FACTORS(expression)


def test_cold_and_cached_votes_use_same_independent_source_rule():
    merge = runpy.run_path(str(PACKAGE / "factors.py"))["corroborate"]
    rows = [
        {"timestamp_us": 1, "model_input_sha256": "first", "crop_sha256": "a"},
        {"timestamp_us": 30_000_001, "model_input_sha256": "second", "crop_sha256": "b"},
    ]
    agreed = dict.fromkeys(("first", "second"), r"\frac{a_{1}}{b^{2}}")
    assert merge(rows, agreed, agreed) == [
        {"numerator": "a_{1}", "denominator": "b^{2}", "observations": rows}
    ]
    assert not merge(rows, agreed, dict(agreed, second=r"\frac{a}{b}"))
    assert not merge([rows[0], dict(rows[1], crop_sha256="a")], agreed, agreed)
    assert not merge([rows[0], dict(rows[1], timestamp_us=30_000_000)], agreed, agreed)
    with pytest.raises(ValueError):
        merge(rows, agreed, {})

"""Recover only visual observations supported by original source pixels and model agreement."""

import hashlib
import struct
from io import BytesIO

import cv2
from PIL import Image

from .factors import corroborate
from .rhs import crop


def pixel_key(rgb):
    return hashlib.sha256(struct.pack(">II", *rgb.size) + rgb.tobytes()).hexdigest()


def inspect_regions(regions, read_frame, citations, pix, paddle, image_keys=None, save_input=None):
    """read_frame retrieves BGR pixels at a selected source PTS in microseconds."""
    if len(regions) > 4 or len(citations) > 32:
        raise ValueError("Visual evidence exceeds limit")
    attachments = []
    for region in regions:
        stamp = region.timestamp_us
        citation = next(
            (c for c in citations if c["start_ms"] * 1000 <= stamp < c["end_ms"] * 1000), None
        )
        if citation is None:
            continue
        image = read_frame(stamp)
        x, y, right, bottom = region.box
        if not (0 <= x < right <= image.shape[1] and 0 <= y < bottom <= image.shape[0]):
            raise ValueError("Board region leaves source frame")
        native = image[y:bottom, x:right]
        ok, encoded = cv2.imencode(".png", native)
        if not ok:
            raise ValueError("Invalid board crop")
        observation = {
            "citation_id": citation["evidence_id"],
            "timestamp_us": stamp,
            "box": list(region.box),
            "crop_sha256": hashlib.sha256(encoded).hexdigest(),
            "crop_rgb_sha256": hashlib.sha256(cv2.cvtColor(native, cv2.COLOR_BGR2RGB)).hexdigest(),
        }
        attachments.append(observation)
        right_side, _ = crop(Image.fromarray(cv2.cvtColor(native, cv2.COLOR_BGR2RGB)))
        if right_side is None:
            continue
        with BytesIO() as buf:
            right_side.save(buf, format="PNG")
            digest = hashlib.sha256(buf.getvalue()).hexdigest()
            if save_input is not None:
                save_input(digest, buf.getvalue())
        # PNG compressors may produce different bytes on Windows and Linux. Resolve this
        # case only by exact RGB and size equality with an authenticated original model input.
        if image_keys is not None:
            digest = image_keys.get(pixel_key(right_side), digest)
        observation["model_input_sha256"] = digest
    accepted = [] if save_input is not None else corroborate(attachments, pix, paddle)
    return {"regions": attachments, "factors": accepted}

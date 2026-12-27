"""Compare explicit selected native image header metadata, never pixels/rendering."""

from __future__ import annotations

from typing import Any

from .common import EvidenceError, Report, identity, json_object

FORMATS = {"PNG", "JPEG", "WEBP", "TIFF", "GIF", "BMP"}
MODES = {
    "1",
    "L",
    "LA",
    "P",
    "RGB",
    "RGBA",
    "RGBa",
    "RGBX",
    "CMYK",
    "YCbCr",
    "I",
    "F",
    "I;16",
    "I;16L",
    "I;16B",
    "PA",
    "La",
}


def parse(raw: bytes) -> dict[str, Any]:
    d = json_object(raw)
    if set(d) != {
        "schema",
        "producer",
        "format",
        "size",
        "mode",
        "exif_orientation",
        "alpha_channel_present",
        "transparency_metadata_present",
        "icc_profile_present",
        "frame_count",
    }:
        raise EvidenceError("unsupported image metadata shape")
    if d["schema"] != "pillow-image-header-v1":
        raise EvidenceError("unsupported image schema")
    identity(d["producer"], 128)
    if (
        not isinstance(d["format"], str)
        or d["format"] not in FORMATS
        or not isinstance(d["mode"], str)
        or d["mode"] not in MODES
    ):
        raise EvidenceError("unsupported image format or mode")
    size = d["size"]
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(type(x) is not int or not 1 <= x <= 1_000_000 for x in size)
    ):
        raise EvidenceError("invalid recorded dimensions")
    if size[0] * size[1] > 10**12:
        raise EvidenceError("recorded dimension bound")
    orientation = d["exif_orientation"]
    if orientation is not None and (
        type(orientation) is not int or not 1 <= orientation <= 8
    ):
        raise EvidenceError("unsupported EXIF orientation value")
    for key in (
        "alpha_channel_present",
        "transparency_metadata_present",
        "icc_profile_present",
    ):
        if type(d[key]) is not bool:
            raise EvidenceError("invalid image metadata boolean")
    if type(d["frame_count"]) is not int or not 1 <= d["frame_count"] <= 100_000:
        raise EvidenceError("invalid frame count")
    # Palette/other representations can carry metadata-based transparency. Do
    # not infer actual opaque pixels. These are just recorded channel labels.
    expected_alpha = d["mode"] in ("LA", "RGBA", "RGBa", "PA", "La")
    if d["alpha_channel_present"] != expected_alpha:
        raise EvidenceError("inconsistent recorded mode/alpha band metadata")
    return d


def _oriented_geometry(d: dict[str, Any]) -> list[int] | None:
    o = d["exif_orientation"]
    if o is None:
        return None  # missing metadata is not an attested orientation
    size = d["size"]
    return [size[1], size[0]] if o in (5, 6, 7, 8) else list(size)


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, new = parse(old_raw), parse(new_raw)
    r = Report("image-metadata")
    if old["exif_orientation"] is None or new["exif_orientation"] is None:
        r.add("orientation_adjusted_geometry_not_established", 1, 2, uncertain=True)
    if old["frame_count"] > 1 or new["frame_count"] > 1:
        r.add(
            "multiframe_metadata_beyond_selected_header_unreviewed",
            1,
            2,
            uncertain=True,
        )
    if not same:
        r.add("image_export_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        if old["size"] != new["size"]:
            r.add("recorded_raw_image_dimensions_changed", 1, 2)
        if old["frame_count"] != new["frame_count"]:
            r.add("recorded_frame_count_changed", 1, 2)
        if old["exif_orientation"] != new["exif_orientation"]:
            r.add(
                "recorded_exif_orientation_declaration_changed",
                1,
                2,
            )
        a, b = _oriented_geometry(old), _oriented_geometry(new)
        if a is not None and b is not None and a != b:
            r.add(
                "orientation_adjusted_dimension_order_differs_in_declared_metadata",
                1,
                2,
            )
        if (old["alpha_channel_present"], old["transparency_metadata_present"]) != (
            new["alpha_channel_present"],
            new["transparency_metadata_present"],
        ):
            r.add("recorded_alpha_or_transparency_declaration_changed", 1, 2)
        if old["mode"] != new["mode"] or old["format"] != new["format"]:
            r.add("recorded_image_format_or_color_mode_changed", 1, 2)
        if old["icc_profile_present"] != new["icc_profile_present"]:
            r.add("recorded_icc_profile_presence_changed", 1, 2)
    return r.result(
        raw_dimensions=[old["size"], new["size"]],
        frame_counts=[old["frame_count"], new["frame_count"]],
        scope_attested_by_caller=same,
        pixels_color_rendering_or_actual_transparency_verified=False,
    )

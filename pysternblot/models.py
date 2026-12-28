# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations
from typing import ClassVar, List, Optional, Dict, Literal, Any, Union
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_serializer, model_validator

# On-disk format of project.json (ProjectMeta.format_version). A project
# without the field predates versioning and is format 0. Bump this, and add
# a step to migrations.MIGRATIONS, whenever a change would be misread by an
# older PysternBlot: storage.load_project refuses formats newer than this.
#
# A project is written at the lowest version that describes it
# (migrations.required_format_version): format 2 only when it has a canvas,
# so a project without one stays readable by a PysternBlot that knows 1;
# format 3 only when the lab book has attachments (files outside
# project.json that an older PysternBlot would drop from archives).
PROJECT_FORMAT_VERSION = 3


class _Model(BaseModel):
    """Base of every persisted model. Fields this version does not know
    (written by a newer PysternBlot) are kept on load and written back on
    save, never silently dropped; they are also part of an operation-log
    entry's canonical payload, so a newer app's hashes still verify.

    Fields PysternBlot itself has retired are not unknown: list them in a
    subclass's _retired_fields and they are dropped on load, as before."""
    model_config = ConfigDict(extra="allow")
    _retired_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_fields(cls, data: Any) -> Any:
        if cls._retired_fields and isinstance(data, dict):
            data = {k: v for k, v in data.items() if k not in cls._retired_fields}
        return data



class Group(_Model):
    label: str
    n_lanes: int = Field(ge=1)
    underline: bool = True

class ConditionRow(_Model):
    values: List[str]
    unit_right: Optional[str] = None

class Span(_Model):
    text: str
    start_group: int = Field(ge=0)
    end_group: int = Field(ge=0)

class SpanRow(_Model):
    spans: List[Span]

class HeaderBlock(_Model):
    """Legacy legend grouping structure. Retained for backward compatibility with
    existing project.json files (panel.header_block is a required, serialized field),
    but NO LONGER used for legend rendering — current legends are driven by
    LegendRow.cell_groups (see render.derive_lane_groups). Do not remove without a
    schema migration for existing projects."""
    left_title: str
    groups: List[Group]        # legacy — part of HeaderBlock, not read by renderer
    condition_rows: List[ConditionRow]  # legacy — part of HeaderBlock, not read by renderer
    span_rows: List[SpanRow] = []       # legacy — part of HeaderBlock, not read by renderer

    def total_lanes(self) -> int:
        return sum(g.n_lanes for g in self.groups)

class Crop(_Model):
    x: float
    y: float
    w: float  # kept for backward compat; render/storage use panel.crop_template instead
    h: float  # kept for backward compat; render/storage use panel.crop_template instead
    mode: Literal["absolute", "ladder_relative"] = "absolute"
    ladder_anchor: Optional[dict] = None

class CropTemplate(_Model):
    """Shared crop dimensions for all blots in the panel."""
    w: float = 300.0
    h: float = 200.0

class LegendZone(_Model):
    """Optional per-blot export zone (absolute image pixel coords) used to export
    a region of the original image with the panel legend drawn above it."""
    # "enabled" was stored by pre-fix builds and is ignored (see test_legend_zone).
    _retired_fields: ClassVar[frozenset[str]] = frozenset({"enabled"})
    x: float = 0.0
    y: float = 0.0
    w: float = 300.0
    h: float = 200.0
    show_markers: bool = True
    marker_side: Literal["left", "right"] = "left"

class CalibrationPoint(_Model):
    y_px: float
    kda: float

class LadderFit(_Model):
    a: float
    b: float
    model: Literal["y=a*log10(kDa)+b"] = "y=a*log10(kDa)+b"

class MarkerBand(_Model):
    kda: float = Field(gt=0)
    label: Optional[str] = None
    visible: bool = True
    highlight: bool = False
    channels: List[int] = Field(default_factory=list)


class MarkerSet(_Model):
    id: str
    name: str
    unit: str = "kDa"
    bands: List[MarkerBand] = Field(default_factory=list)


class MarkerSetLibrary(_Model):
    items: List[MarkerSet] = Field(default_factory=list)

class Ladder(_Model):
    lane_index: int = Field(ge=0)
    marker_set_id: str
    calibration_points: List[CalibrationPoint] = Field(min_length=2)
    fit: Optional[LadderFit] = None
    show_ticks: bool = True

class ProteinLabel(_Model):
    text: str
    align: Literal["center"] = "center"
    font_size_pt: float | None = None

class DisplaySettings(_Model):
    invert: bool = False
    gamma: float = 1.0
    auto_contrast: bool = True
    overlay_alpha: float = 1.0
    overlay_visible: bool = True
    rotation_deg: float = 0.0
    flip_horizontal: bool = False
    flip_vertical: bool = False

    levels_black: int = 0      # 0..65535
    levels_white: int = 65535  # 0..65535
    levels_gamma: float = 1.0

    # The membrane overlay's own display (blot.display only; the overlay is
    # drawn multiplied over the image in the Original Image view). None =
    # not yet initialised: set from image_utils.overlay_auto_levels at import,
    # or on the first editable open of an older project (logged).
    overlay_levels_black: Optional[int] = None   # 0..65535
    overlay_levels_white: Optional[int] = None
    overlay_levels_gamma: float = 1.0
    overlay_invert: Optional[bool] = None

class LegendRow(_Model):
    left: str = ""
    cells: List[str] = Field(default_factory=list)
    right: str = ""
    underline: bool = False  # deprecated — kept for backward compat (existing project.json files); renderer uses cell_groups instead
    font_size_pt: float | None = None
    cell_groups: List[int] = Field(default_factory=list)
    # Upper rows that have a labelling row above them (and are not the lane
    # reference): the same non-zero id on adjacent cells groups those cells
    # under the cell carrying that id (in cell_groups) in the row directly
    # above. Lets a top-row cell span several middle-row cells (#202).
    parent_groups: List[int] = Field(default_factory=list)

class LegendSettings(_Model):
    mode: Literal["protein", "dna"] = "protein"
    upper_rows: List[LegendRow] = Field(default_factory=list)
    lower_rows: List[LegendRow] = Field(default_factory=list)

class LadderBandAssignment(_Model):
    y_px: float
    kda: float
    show_in_final: bool = True


class OverlayLadder(_Model):
    marker_set_id: str
    bands: List[LadderBandAssignment] = Field(default_factory=list)
    side: Literal["left", "right"] = "left"
    show_labels: bool = True
    show_only_highlighted: bool = False


class BlotChannel(_Model):
    asset_sha256: str
    channel_index: int                                          # 0-based, from Scan number tag
    wavelength_nm: Optional[int] = None                        # e.g. 685, 785
    filter_name: Optional[str] = None                          # e.g. "IRshort 720BP20"
    # Instrument's conventional channel name (LI-COR: "700"/"800"). NOT a
    # physical wavelength -- wavelength_nm is the Typhoon excitation laser
    # and stays None for LI-COR.
    channel_label: Optional[str] = None
    fluorophore: Optional[str] = None                          # user-editable, e.g. "IRDye 800CW"
    antibody_name: str = ""
    protein_label: ProteinLabel = Field(
        default_factory=lambda: ProteinLabel(text="")
    )
    display: DisplaySettings = Field(default_factory=DisplaySettings)
    crop: Optional[Crop] = None                                 # None = use blot.crop (shared fallback)
    included_in_final: bool = True


class Blot(_Model):
    id: str
    asset_sha256: str
    overlay_asset_sha256: Optional[str] = None
    crop: Crop
    ladder: Ladder
    protein_label: ProteinLabel
    display: DisplaySettings = DisplaySettings()
    overlay_ladder: Optional[OverlayLadder] = None
    legend_zone: Optional[LegendZone] = None
    included_in_final: bool = True
    antibody_name: str = ""
    display_name: Optional[str] = None
    modality: Literal["ecl", "nir_fluorescence"] = "ecl"
    channels: List[BlotChannel] = Field(default_factory=list)

    def is_nir(self) -> bool:
        return self.modality == "nir_fluorescence"

    def get_channel_crop(self, channel_index: int) -> Crop:
        """Return crop for the given NIR channel; falls back to blot.crop if not set.
        For ECL blots, channel_index is ignored and blot.crop is always returned."""
        if not self.is_nir():
            return self.crop
        ch = next((c for c in self.channels if c.channel_index == channel_index), None)
        if ch is None or ch.crop is None:
            return self.crop
        return ch.crop

    def set_channel_crop(self, channel_index: int, crop: Optional[Crop]) -> None:
        """Set the crop for the given NIR channel. For ECL blots, sets blot.crop."""
        if not self.is_nir():
            self.crop = crop
            return
        ch = next((c for c in self.channels if c.channel_index == channel_index), None)
        if ch is not None:
            ch.crop = crop

    def duplicate_channel_indices(self) -> list[int]:
        """channel_index values used by more than one channel (NIR), sorted.
        NIR imports now refuse these; projects written before can contain them."""
        seen: set[int] = set()
        dups: set[int] = set()
        for c in self.channels:
            (dups if c.channel_index in seen else seen).add(c.channel_index)
        return sorted(dups)

    def renumber_channels_in_file_order(self) -> tuple[list[int], list[int]]:
        """Give the channels unique indices 0, 1, ... in list order, which is
        file order (the import sorts by channel_index, stably, so channels
        with the same index keep the order their files were chosen in).
        Returns (old indices, new indices)."""
        old = [c.channel_index for c in self.channels]
        for i, c in enumerate(self.channels):
            c.channel_index = i
        return old, [c.channel_index for c in self.channels]

    def resolve_channel(self, channel_index: int) -> Optional["BlotChannel"]:
        """The NIR channel a selection refers to: the channel with this
        channel_index (its stable identity), or, if there is none, the channel
        with the lowest channel_index. None for ECL blots and NIR blots
        without channels. Channels are matched by channel_index, never by
        list position: a blot imported from one Typhoon file of a 2-channel
        scan (Scan number 2/2) has channel_index 1 only."""
        if not self.is_nir() or not self.channels:
            return None
        ch = next((c for c in self.channels if c.channel_index == channel_index), None)
        if ch is not None:
            return ch
        return min(self.channels, key=lambda c: c.channel_index)

    def get_display_channel(self, channel_index: int = 0) -> tuple[str, DisplaySettings]:
        """Return (asset_sha256, display) for the given channel.

        For ECL blots (modality == 'ecl'), channel_index is ignored and the
        blot's own asset_sha256 and display are returned.
        For NIR blots, returns the matching BlotChannel's fields.
        """
        if not self.is_nir():
            return self.asset_sha256, self.display
        ch = next((c for c in self.channels if c.channel_index == channel_index), None)
        if ch is None:
            raise IndexError(f"No channel {channel_index} in NIR blot {self.id}")
        return ch.asset_sha256, ch.display

class Style(_Model):
    font_family: str = "Arial"
    font_size_pt: float = 9
    top_header_height_px: int = 70
    ladder_col_width_px: int = 60
    protein_col_width_px: int = 90
    gap_between_blots_px: int = 10
    border_enabled: bool = True
    border_width_px: int = 1
    kda_label_font_size_pt: float = 24.0

class Layout(_Model):
    stack_mode: Literal["vertical_stack"] = "vertical_stack"
    order: List[str]

class LaneLayout(_Model):
    mode: Literal["derived_from_groups", "manual_n_lanes"] = "derived_from_groups"
    n_lanes_manual: Optional[int] = None
    header_block: HeaderBlock

class CanvasPreset(_Model):
    """Snapshot of the journal preset a canvas was made from
    (journal_presets.JournalPreset.snapshot): its rules (dpi, maximum
    height, font range, minimum line) stay those of the day it was chosen,
    whatever later corrections of the catalog say."""
    name: str
    publisher: Optional[str] = None
    width_mm: float = Field(gt=0)
    max_height_mm: float = Field(gt=0)
    dpi: int = Field(ge=72)
    font_family: str = "Arial"
    font_size_pt: float = Field(gt=0)
    font_min_pt: Optional[float] = None
    font_max_pt: Optional[float] = None
    min_line_pt: float = Field(gt=0)


CANVAS_MIN_MM = 10.0
CANVAS_MAX_MM = 2000.0


class Canvas(_Model):
    """The panel's place in the final figure (canvas.py, render.build_panel).

    The page (page_width_mm x page_height_mm) is a reference only: a journal
    page (preset's width x maximum height) or a custom size. It is drawn on
    screen and never exported. The panel is the box the blot block takes in
    the final figure, at the page's top-left: it is laid out in pt and is
    what every export contains. panel_height_mm None = fit to content (the
    height follows the layout at panel_width_mm); a number = fixed height.
    preset None = a custom page (no journal rules); otherwise the preset's
    rules apply whatever the panel size."""
    preset: Optional[CanvasPreset] = None
    page_width_mm: float = Field(ge=CANVAS_MIN_MM, le=CANVAS_MAX_MM)
    page_height_mm: float = Field(ge=CANVAS_MIN_MM, le=CANVAS_MAX_MM)
    panel_width_mm: float = Field(ge=CANVAS_MIN_MM, le=CANVAS_MAX_MM)
    panel_height_mm: Optional[float] = Field(default=None, ge=CANVAS_MIN_MM, le=CANVAS_MAX_MM)

    @property
    def height_mode(self) -> str:
        return "fit" if self.panel_height_mm is None else "fixed"


class Panel(_Model):
    style: Style = Style()
    lane_layout: LaneLayout
    blots: List[Blot]
    layout: Layout
    legend: LegendSettings = Field(default_factory=LegendSettings)
    # crop_template.w/h are in *reference* pixels: pixels of size
    # reference_pixel_size_um (the finest scaling pixel size among all blots,
    # see physical_scale.py). None when no blot has a known scaling pixel size;
    # then every blot is drawn 1:1 and the template is in native pixels.
    crop_template: CropTemplate = Field(default_factory=CropTemplate)
    reference_pixel_size_um: Optional[float] = None
    # Opt-in final size (format 2). None: the figure's size follows its
    # images, exactly as before canvases existed.
    canvas: Optional[Canvas] = None
    # Where this panel appears in the publication, free text ("Fig. 2B",
    # "Fig. S3A"). A project is one figure panel, so the reference is the
    # panel's. None: not set. Changed only through a logged
    # figure_reference_changed entry. No format bump: a format 1 reader
    # keeps it as an unknown field (extra="allow").
    figure_reference: str | None = None

class SaturationStats(_Model):
    # Union (not float): uint sources must keep serializing as an int, exactly
    # as before, because saturation.model_dump() feeds hashed log entries; a
    # float source records its real (non-integer) maximum here.
    max_value: Union[int, float]
    # full_scale and the count/fraction fields are None when assessable is
    # False — a float source has no fixed detector ceiling to test against,
    # so there is nothing to count. total_pixels stays populated regardless:
    # it is a property of the image's shape, not of its sample format.
    full_scale: Optional[int] = None             # 255 for 8-bit, 65535 for 16-bit
    saturated_count: Optional[int] = None         # pixels == full_scale
    total_pixels: int
    saturated_fraction: Optional[float] = None
    solid_saturated_count: Optional[int] = None   # pixels surviving 3x3 erosion of the mask
    # False for float sources: there is no known detector ceiling to test
    # against, so saturation is "not assessable", a different claim from
    # AssetEntry.saturation being None ("not assessed", predates this
    # feature). Defaults True so existing serialized records — all of which
    # were genuinely assessable uint sources — round-trip unchanged.
    assessable: bool = True

class AssetEntry(_Model):
    sha256: str
    stored_original_path: str
    original_source_path: Optional[str] = None
    stored_preview_path: Optional[str] = None
    acquisition_metadata: Optional[dict] = None
    # None means "not assessed" (imported by an earlier version) — never "clean".
    saturation: Optional[SaturationStats] = None
    # Provenance for the display-only float->uint16 bridge (see
    # image_utils.bridge_float_to_uint16). None for non-float sources.
    # {method, source_dtype, source_min, source_max, scale_factor,
    #  nonfinite_count, negative_clipped_count}
    float_display_scale: Optional[dict] = None

class ProjectMeta(_Model):
    id: str
    name: str
    created_utc: str
    modified_utc: Optional[str] = None
    app_version: str
    license: Literal["GPL-3.0-only", "GPL-3.0-or-later"] = "GPL-3.0-only"
    is_archived: bool = False
    format_version: int = PROJECT_FORMAT_VERSION

class OperationLogEntry(_Model):
    timestamp_utc: str
    operation: str

    target_type: Optional[str] = None   # "project", "blot", "asset", "export"
    target_id: Optional[str] = None     # blot.id, project.id, etc.
    asset_sha256: Optional[str] = None

    field: Optional[str] = None         # e.g. "display.rotation_deg"
    old_value: Optional[Any] = None
    new_value: Optional[Any] = None

    note: Optional[str] = None

    prev_hash: Optional[str] = None
    entry_hash: Optional[str] = None

# ---------------------------------------------------------------------------
# Lab book (1.6.0): what the figure needs to be reproducible. Kept outside
# `panel`, so live_link.render_key (panel, assets, marker_sets) is not
# changed by it. No format bump: an older PysternBlot keeps it as an unknown
# field (extra="allow"). Types only here: shape rules (lane counts, ranges,
# references) are checked and reported by labbook.py, so a lab book that
# breaks them never stops a project from opening.
# ---------------------------------------------------------------------------

LAB_BOOK_SCHEMA = 1


class LibraryOrigin(_Model):
    """Where a project copy of a library entry came from. Informational:
    the copy is the record."""
    library_entry_id: str
    copied_utc: str
    library_sha256: str


class AntibodyRecord(_Model):
    id: str
    kind: Literal["primary", "secondary"] = "primary"
    name: str = ""
    target: str = ""
    host: str = ""
    clonality: Literal["monoclonal", "polyclonal", "recombinant"] | None = None
    clone: str = ""
    conjugate: str = ""
    supplier: str = ""
    catalog_number: str = ""
    lot: str = ""
    rrid: str | None = None
    origin: LibraryOrigin | None = None


class MethodPreset(_Model):
    id: str
    kind: Literal["blocking", "transfer", "imaging", "gel", "other"] = "other"
    name: str = ""
    text: str = ""
    origin: LibraryOrigin | None = None


class ProbeRecord(_Model):
    """What one ECL blot (channel_index None) or NIR channel was probed and
    imaged with: Methods data."""
    blot_id: str
    channel_index: int | None = None
    primary_antibody_id: str | None = None
    primary_dilution: str = ""
    primary_incubation: str = ""
    secondary_antibody_id: str | None = None
    secondary_dilution: str = ""
    amount_loaded: str = ""          # used only when no gel plan is linked
    blocking_id: str | None = None
    transfer_id: str | None = None
    imaging_id: str | None = None
    imaging_note: str = ""


class GelLane(_Model):
    sample: str = ""
    values: list[str] = Field(default_factory=list)   # aligned with GelPlan.categories
    volume_ul: float | None = None
    protein_ug: float | None = None
    ladder: bool = False
    marker_set_id: str | None = None
    note: str = ""


class GelPlan(_Model):
    """One loading plan per gel; blots and NIR channels point to it."""
    id: str
    name: str = ""
    gel_preset_id: str | None = None
    categories: list[str] = Field(default_factory=list)
    lanes: list[GelLane] = Field(default_factory=list)


class LegendRowRef(_Model):
    """A legend row by position: panel.legend.<zone>_rows[index]."""
    zone: Literal["upper", "lower"]
    index: int


class GelLink(_Model):
    """A blot (channel_index None) or NIR channel comes from gel_id, and its
    figure crop shows gel lanes first_lane..last_lane (1-based, inclusive).

    legend_rows: the legend row a plan category was filled to or from when
    the user picked another row than the default (labbook: label match,
    else the lane-reference row); the check then compares that row. Left
    out of every dump while empty, so links without it serialize exactly as
    before."""
    blot_id: str
    channel_index: int | None = None
    gel_id: str
    first_lane: int
    last_lane: int
    legend_rows: dict[str, LegendRowRef] = Field(default_factory=dict)

    @model_serializer(mode="wrap")
    def _omit_empty_legend_rows(self, handler):
        data = handler(self)
        if isinstance(data, dict) and not data.get("legend_rows"):
            data.pop("legend_rows", None)
        return data


class EntryLink(_Model):
    kind: Literal["blot", "channel", "gel"]
    blot_id: str | None = None
    channel_index: int | None = None
    gel_id: str | None = None


class NotebookEntry(_Model):
    """One version of a note, never changed once written (labbook.add_entry,
    labbook.revise_entry). Its hash (labbook.entry_sha256) covers every
    field, salt included; the salt is stored here only, never logged or
    reported, so a short text cannot be recovered from its published hash."""
    entry_id: str
    version: int
    created_utc: str                 # the computer's clock: not a trusted timestamp
    experiment_date: str | None = None
    text: str = ""
    # Name or initials as typed in Preferences. Plain text, NOT authenticated.
    author: str | None = None
    links: list[EntryLink] = Field(default_factory=list)
    supersedes_sha256: str | None = None
    withdrawn: bool = False
    salt: str                        # 16 random bytes, hex; new per version


JPEG_MEDIA_TYPE = "image/jpeg"


class AttachmentRef(_Model):
    """A lab-book attachment (photo, Ponceau, protocol, …): a file stored
    byte for byte under assets/<sha256>/, referenced only from here, never
    from Project.assets, and never a blot source (check_attachment_isolation).
    lossy_jpeg: what image_utils.detect_lossy_jpeg found ("JPEG file", or a
    TIFF with JPEG compression), None for other files."""
    sha256: str
    name: str
    media_type: str
    kind: Literal["photo", "ponceau", "protocol", "other"] = "other"
    added_utc: str
    links: list[EntryLink] = Field(default_factory=list)
    lossy_jpeg: str | None = None

    @property
    def jpeg_coded(self) -> bool:
        return self.media_type == JPEG_MEDIA_TYPE or bool(self.lossy_jpeg)


class LabBook(_Model):
    # Not "schema": that would shadow BaseModel.schema().
    schema_version: int = LAB_BOOK_SCHEMA
    antibodies: list[AntibodyRecord] = Field(default_factory=list)
    methods: list[MethodPreset] = Field(default_factory=list)
    probes: list[ProbeRecord] = Field(default_factory=list)
    gels: list[GelPlan] = Field(default_factory=list)
    gel_links: list[GelLink] = Field(default_factory=list)
    entries: list[NotebookEntry] = Field(default_factory=list)   # append-only
    attachments: list[AttachmentRef] = Field(default_factory=list)


class LabLibrary(_Model):
    """The application-level library (presets/lab_library.json): entries
    are copied into a project's lab book, never referenced from it."""
    schema_version: int = LAB_BOOK_SCHEMA
    antibodies: list[AntibodyRecord] = Field(default_factory=list)
    methods: list[MethodPreset] = Field(default_factory=list)


class Project(_Model):
    project: ProjectMeta
    assets: Dict[str, AssetEntry] = {}
    marker_sets: List[MarkerSet] = Field(default_factory=list)
    panel: Panel
    operation_log: List[OperationLogEntry] = Field(default_factory=list)
    # None: no lab book (every project before 1.6.0). project_json_text
    # leaves the key out then, so such a project is written as before.
    lab_book: LabBook | None = None
    # Not a field (never saved): a panel.canvas that loading repaired
    # (migrations.CanvasRepair), until it is logged (converted) or replaced
    # (unrecognised, kept on disk as it was).
    _canvas_repair: Any = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _attachments_are_never_blots(self):
        check_attachment_isolation(self)
        return self


class AttachmentAsBlotError(ValueError):
    """A blot, overlay or NIR channel uses a lab-book attachment's file."""


def blot_asset_shas(project: Project) -> list[tuple[str, str]]:
    """(sha256, where) for every image the canvas draws: each blot's
    source and overlay, and each NIR channel's source."""
    out = []
    for blot in project.panel.blots:
        out.append((blot.asset_sha256, f"blot {blot.id}"))
        if blot.overlay_asset_sha256:
            out.append((blot.overlay_asset_sha256, f"blot {blot.id} overlay"))
        for ch in blot.channels:
            out.append((ch.asset_sha256, f"blot {blot.id} channel {ch.channel_index}"))
    return out


def check_attachment_isolation(project: Project) -> None:
    """Raise AttachmentAsBlotError if the canvas would draw an attachment:
    a JPEG-coded attachment (a JPEG, or a TIFF with JPEG compression) is
    never a blot, overlay or NIR source, even if the same bytes are also
    registered in Project.assets; another attachment only when its file is
    not also a registered source. Run on load (the validator), when a blot
    is added and before every save."""
    lab_book = project.lab_book
    if lab_book is None or not lab_book.attachments:
        return
    by_sha = {a.sha256: a for a in lab_book.attachments}
    for sha, where in blot_asset_shas(project):
        ref = by_sha.get(sha)
        if ref is None:
            continue
        if ref.jpeg_coded:
            raise AttachmentAsBlotError(
                f"{where} uses the attachment {ref.name!r}, a JPEG-coded file: JPEG is "
                "never a blot source.")
        if sha not in project.assets:
            raise AttachmentAsBlotError(
                f"{where} uses the attachment {ref.name!r}: an attachment is never a blot "
                "source.")


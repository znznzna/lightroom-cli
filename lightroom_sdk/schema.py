"""Command schema definitions -- Single Source of Truth for validation and introspection."""

from __future__ import annotations

import hashlib
import json as json_module
from dataclasses import dataclass, field
from enum import Enum


class ParamType(str, Enum):
    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    JSON_OBJECT = "json_object"
    JSON_ARRAY = "json_array"
    ENUM = "enum"


@dataclass
class ParamSchema:
    name: str
    type: ParamType
    required: bool = False
    description: str = ""
    default: object = None
    enum_values: list[str] | None = None
    min: float | int | None = None
    max: float | int | None = None


@dataclass
class CommandSchema:
    command: str
    cli_path: str
    description: str
    params: list[ParamSchema] = field(default_factory=list)
    mutating: bool = False
    timeout: float = 30.0
    response_fields: list[str] = field(default_factory=list)
    supports_dry_run: bool = False
    requires_confirm: bool = False
    # False for read-only commands whose effect still stacks when sent twice (e.g. "next photo")
    repeatable: bool = True
    # True when Lightroom has no command by this name: the CLI handles it locally or translates it
    # into another bridge command. Such commands are not exposed as MCP tools.
    cli_only: bool = False

    @property
    def retry_safe(self) -> bool:
        """Whether the command may be resent after the connection dropped mid-request"""
        return not self.mutating and self.repeatable

    @property
    def risk_level(self) -> str:
        if self.requires_confirm:
            return "destructive"
        if self.mutating:
            return "write"
        return "read"


# ---------------------------------------------------------------------------
# スキーマ定義
# ---------------------------------------------------------------------------

COMMAND_SCHEMAS: dict[str, CommandSchema] = {}
_CLI_PATH_INDEX: dict[str, CommandSchema] = {}


def _register(*schemas: CommandSchema) -> None:
    for s in schemas:
        COMMAND_SCHEMAS[s.command] = s
        _CLI_PATH_INDEX[s.cli_path] = s


# --- system ---
_register(
    CommandSchema(
        "system.ping",
        "system.ping",
        "Test connection",
        timeout=5.0,
        response_fields=["status", "timestamp"],
    ),
    CommandSchema(
        "system.status",
        "system.status",
        "Get bridge status",
        timeout=5.0,
        response_fields=["status", "uptime", "version", "connections"],
    ),
    CommandSchema(
        "system.reconnect",
        "system.reconnect",
        "Force reconnection to Lightroom",
        timeout=10.0,
        response_fields=["status"],
        cli_only=True,
    ),
    CommandSchema(
        "system.checkConnection",
        "system.check-connection",
        "Check if Lightroom is available",
        params=[
            ParamSchema(
                "portFile",
                ParamType.STRING,
                description="Path to port file (default: auto-detect)",
            ),
        ],
        timeout=5.0,
        response_fields=["status", "reason"],
        cli_only=True,
    ),
)

# --- develop (主要) ---
_register(
    CommandSchema(
        "develop.getSettings",
        "develop.get-settings",
        "Get all current develop settings",
        params=[
            ParamSchema("photoId", ParamType.STRING, required=True, description="Target photo ID"),
        ],
        response_fields=[
            "Exposure",
            "Contrast",
            "Highlights",
            "Shadows",
            "Whites",
            "Blacks",
            "Temperature",
            "Tint",
        ],
    ),
    CommandSchema(
        "develop.setValue",
        "develop.set",
        "Set develop parameter(s)",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Develop parameter name (e.g., Exposure, Contrast)",
            ),
            ParamSchema("value", ParamType.FLOAT, required=True, description="Parameter value"),
        ],
        mutating=True,
        timeout=10.0,
        supports_dry_run=True,
        response_fields=["parameter", "value", "previousValue"],
    ),
    CommandSchema(
        "develop.getValue",
        "develop.get",
        "Get a single develop parameter value",
        params=[
            ParamSchema("param", ParamType.STRING, required=True, description="Parameter name"),
        ],
        response_fields=["parameter", "value"],
    ),
    CommandSchema(
        "develop.applySettings",
        "develop.apply",
        "Apply develop settings to a specific photo",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=False,
                description="Target photo ID (required by Lightroom — use catalog.getSelected to obtain)",
            ),
            ParamSchema(
                "settings",
                ParamType.JSON_OBJECT,
                required=True,
                description='JSON object of settings to apply (e.g., {"Exposure": 0.5, "Contrast": 20})',
            ),
        ],
        mutating=True,
        supports_dry_run=True,
        response_fields=["applied", "settings"],
    ),
    CommandSchema(
        "develop.batchApplySettings",
        "develop.batch-apply",
        "Batch apply develop settings to multiple photos",
        params=[
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                required=False,
                description="Array of photo IDs to apply settings to (required by Lightroom)",
            ),
            ParamSchema(
                "settings",
                ParamType.JSON_OBJECT,
                required=True,
                description='JSON object of settings to apply (e.g., {"Exposure": 0.5, "Contrast": 20})',
            ),
        ],
        mutating=True,
        supports_dry_run=True,
        response_fields=["applied", "settings"],
    ),
    CommandSchema(
        "develop.batchSetValue",
        "develop.batch-set",
        "Batch set a single develop parameter across multiple photos",
        params=[
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of photo IDs",
            ),
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Develop parameter name (e.g., Exposure, Contrast)",
            ),
            ParamSchema(
                "value",
                ParamType.FLOAT,
                required=True,
                description="Value to set",
            ),
        ],
        mutating=True,
        timeout=120.0,
        supports_dry_run=True,
        response_fields=["results", "successCount", "failCount"],
    ),
    CommandSchema(
        "develop.setAutoTone",
        "develop.auto-tone",
        "Apply auto tone adjustments",
        mutating=True,
        supports_dry_run=True,
        response_fields=["status"],
    ),
    CommandSchema(
        "develop.setAutoWhiteBalance",
        "develop.auto-wb",
        "Apply auto white balance",
        mutating=True,
        supports_dry_run=True,
        response_fields=["status"],
    ),
    CommandSchema(
        "develop.selectTool",
        "develop.tool",
        "Select a develop tool",
        params=[
            ParamSchema(
                "tool",
                ParamType.ENUM,
                required=True,
                description="Tool name",
                enum_values=[
                    "loupe",
                    "crop",
                    "dust",
                    "redeye",
                    "gradient",
                    "circularGradient",
                    "localized",
                    "upright",
                ],
            ),
        ],
        response_fields=["tool", "status"],
    ),
    CommandSchema(
        "develop.resetAllDevelopAdjustments",
        "develop.reset",
        "Reset develop settings to defaults",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.getRange",
        "develop.range",
        "Get min/max range for a develop parameter",
        params=[
            ParamSchema("param", ParamType.STRING, required=True, description="Parameter name"),
        ],
        response_fields=["parameter", "min", "max"],
    ),
    CommandSchema(
        "develop.resetToDefault",
        "develop.reset-param",
        "Reset a develop parameter to its default value",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Develop parameter name to reset",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.getProcessVersion",
        "develop.process-version",
        "Get the current process version",
        response_fields=["version"],
    ),
    CommandSchema(
        "develop.setProcessVersion",
        "develop.set-process-version",
        "Set the process version",
        params=[
            ParamSchema(
                "version",
                ParamType.STRING,
                required=True,
                description="Process version string (e.g., 6.7)",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop.curve ---
_register(
    CommandSchema(
        "develop.getCurvePoints",
        "develop.curve.get",
        "Get tone curve points",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name",
            ),
        ],
        response_fields=["points", "param"],
    ),
    CommandSchema(
        "develop.setCurvePoints",
        "develop.curve.set",
        "Set tone curve points",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name (e.g., ParametricDarks)",
            ),
            ParamSchema(
                "points",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of {x, y} control points, each 0-255",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.setCurveLinear",
        "develop.curve.linear",
        "Reset curve to linear",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name",
            )
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.setCurveSCurve",
        "develop.curve.s-curve",
        "Apply S-curve preset",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name",
            ),
            ParamSchema(
                "strength",
                ParamType.INTEGER,
                description="S-curve strength 0-100 (default: 25)",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.addCurvePoint",
        "develop.curve.add-point",
        "Add a point to the tone curve",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name",
            ),
            ParamSchema(
                "x",
                ParamType.FLOAT,
                required=True,
                description="X coordinate (input value, 0-255)",
            ),
            ParamSchema(
                "y",
                ParamType.FLOAT,
                required=True,
                description="Y coordinate (output value, 0-255)",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.removeCurvePoint",
        "develop.curve.remove-point",
        "Remove a point from the tone curve",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Curve parameter name",
            ),
            ParamSchema(
                "index",
                ParamType.INTEGER,
                required=True,
                description="Zero-based index of the point to remove",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop.mask ---
_register(
    CommandSchema(
        "develop.getAllMasks",
        "develop.mask.list",
        "List all masks",
        response_fields=["masks", "count"],
    ),
    CommandSchema(
        "develop.getSelectedMask",
        "develop.mask.selected",
        "Get selected mask",
        response_fields=["mask"],
    ),
    CommandSchema(
        "develop.goToMasking",
        "develop.mask.go-to",
        "Go to masking view",
        response_fields=["status"],
    ),
    CommandSchema("develop.toggleOverlay", "develop.mask.toggle-overlay", "Toggle mask overlay", repeatable=False),
)

# --- develop.local ---
_register(
    CommandSchema(
        "develop.getLocalValue",
        "develop.local.get",
        "Get a local adjustment parameter value",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Local adjustment parameter name (e.g., local_Exposure)",
            ),
            ParamSchema(
                "maskId",
                ParamType.STRING,
                description="Mask ID to select before reading value",
            ),
        ],
        response_fields=["parameter", "value"],
    ),
    CommandSchema(
        "develop.setLocalValue",
        "develop.local.set",
        "Set a local adjustment parameter value",
        params=[
            ParamSchema(
                "param",
                ParamType.STRING,
                required=True,
                description="Local adjustment parameter name",
            ),
            ParamSchema(
                "value",
                ParamType.FLOAT,
                required=True,
                description="Parameter value",
            ),
            ParamSchema(
                "maskId",
                ParamType.STRING,
                description="Mask ID to select before setting value",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.applyLocalSettings",
        "develop.local.apply",
        "Apply multiple local adjustment settings",
        params=[
            ParamSchema(
                "settings",
                ParamType.JSON_OBJECT,
                required=True,
                description="JSON object of local adjustment settings",
            ),
            ParamSchema(
                "maskId",
                ParamType.STRING,
                description="Mask ID to select before applying settings",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.getAvailableLocalParameters",
        "develop.local.params",
        "List available local adjustment parameters",
        response_fields=["parameters"],
    ),
    CommandSchema(
        "develop.createMaskWithLocalAdjustments",
        "develop.local.create-mask",
        "Create mask with local adjustments",
        params=[
            ParamSchema(
                "maskType",
                ParamType.ENUM,
                description="Mask type to create",
                enum_values=["brush", "gradient", "radial"],
            ),
            ParamSchema(
                "localSettings",
                ParamType.JSON_OBJECT,
                description="Local adjustment settings to apply to the mask",
            ),
            ParamSchema(
                "maskSubtype",
                ParamType.STRING,
                description="Mask subtype passed to mask creation",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop.filter ---
_register(
    CommandSchema(
        "develop.createGraduatedFilter",
        "develop.filter.graduated",
        "Create a graduated filter",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.createRadialFilter",
        "develop.filter.radial",
        "Create a radial filter",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.createAdjustmentBrush",
        "develop.filter.brush",
        "Create an adjustment brush",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.createRangeMask",
        "develop.filter.range",
        "Create a range mask",
        params=[
            ParamSchema(
                "rangeType",
                ParamType.ENUM,
                description="Range mask type",
                enum_values=["luminance", "color", "depth"],
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop reset commands ---
_register(
    CommandSchema(
        "develop.resetGradient",
        "develop.reset-gradient",
        "Reset gradient filter",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetCircularGradient",
        "develop.reset-circular",
        "Reset circular gradient filter",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetBrushing",
        "develop.reset-brush",
        "Reset adjustment brush",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetMasking",
        "develop.reset-masking",
        "Reset masking",
        mutating=True,
        supports_dry_run=True,
        requires_confirm=True,
    ),
    CommandSchema(
        "develop.resetCrop",
        "develop.reset-crop",
        "Reset crop",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetTransforms",
        "develop.reset-transforms",
        "Reset transforms",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetSpotRemoval",
        "develop.reset-spot",
        "Reset spot removal",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetRedeye",
        "develop.reset-redeye",
        "Reset red eye removal",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.resetHealing",
        "develop.reset-healing",
        "Reset healing",
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop other ---
_register(
    CommandSchema(
        "develop.editInPhotoshop",
        "develop.edit-in-photoshop",
        "Open current photo in Photoshop",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.applyDevelopPreset",
        "develop.preset",
        "Apply a develop preset by name",
        params=[
            ParamSchema(
                "presetName",
                ParamType.STRING,
                required=True,
                description="Preset name to apply",
            )
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createDevelopSnapshot",
        "develop.snapshot",
        "Create a develop snapshot",
        params=[ParamSchema("name", ParamType.STRING, required=True, description="Snapshot name")],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.copySettings",
        "develop.copy-settings",
        "Copy develop settings from selected photo",
        response_fields=["status"],
    ),
    CommandSchema(
        "catalog.pasteSettings",
        "develop.paste-settings",
        "Paste develop settings to selected photo",
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop.debug ---
_register(
    CommandSchema(
        "develop.dumpLrDevelopController",
        "develop.debug.dump",
        "Dump LrDevelopController info",
    ),
    CommandSchema(
        "develop.discoverGradientParameters",
        "develop.debug.gradient-params",
        "Discover gradient parameters",
    ),
    CommandSchema(
        "develop.monitorParameterChanges",
        "develop.debug.monitor",
        "Monitor parameter changes",
        params=[
            ParamSchema(
                "duration",
                ParamType.INTEGER,
                default=10,
                description="Monitoring duration in seconds",
            )
        ],
    ),
    CommandSchema(
        "develop.probeAllDevelopParameters",
        "develop.debug.probe",
        "Probe all develop parameters",
    ),
)

# --- develop.color ---
_register(
    CommandSchema(
        "develop.createGreenSwatch",
        "develop.color.green-swatch",
        "Create green color swatch",
        params=[
            ParamSchema("saturationBoost", ParamType.FLOAT, description="Saturation scale value (default: 0)"),
            ParamSchema("luminanceAdjust", ParamType.FLOAT, description="Luminance scale value (default: 0)"),
            ParamSchema("hueShift", ParamType.FLOAT, description="Hue shift amount (default: -0.1)"),
            ParamSchema(
                "rangeWidth", ParamType.STRING, description="Range width: tight, normal, wide (default: normal)"
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.createCyanSwatch",
        "develop.color.cyan-swatch",
        "Create cyan color swatch",
        params=[
            ParamSchema("saturationBoost", ParamType.FLOAT, description="Saturation scale value (default: 0.2)"),
            ParamSchema("luminanceAdjust", ParamType.FLOAT, description="Luminance scale value (default: 0)"),
            ParamSchema("hueShift", ParamType.FLOAT, description="Hue shift amount (default: 0)"),
            ParamSchema(
                "rangeWidth", ParamType.STRING, description="Range width: tight, normal, wide (default: normal)"
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "develop.enhanceColors",
        "develop.color.enhance",
        "Enhance colors",
        params=[
            ParamSchema(
                "preset",
                ParamType.ENUM,
                description="Color enhancement preset",
                enum_values=["natural", "vivid", "muted"],
            ),
            ParamSchema(
                "preserveExisting",
                ParamType.BOOLEAN,
                description="Merge with existing PointColors (default: false)",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
)

# --- develop.ai (individual types) ---
_AI_TYPES = ["subject", "sky", "background", "objects", "people", "landscape"]

for _ai_type in _AI_TYPES:
    _extra_params: list[ParamSchema] = []
    if _ai_type == "people":
        _extra_params = [
            ParamSchema(
                "part",
                ParamType.STRING,
                description="Specific part to mask (e.g. eyes, hair)",
            )
        ]
    elif _ai_type == "landscape":
        _extra_params = [
            ParamSchema(
                "part",
                ParamType.STRING,
                description="Specific part to mask (e.g. mountain, tree)",
            )
        ]

    _register(
        CommandSchema(
            f"develop.ai.{_ai_type}",
            f"develop.ai.{_ai_type}",
            f"Create AI {_ai_type} mask with optional adjustments",
            params=[
                *_extra_params,
                ParamSchema(
                    "adjustments",
                    ParamType.JSON_OBJECT,
                    description="Optional develop adjustments to apply",
                ),
            ],
            mutating=True,
            timeout=60.0,
            supports_dry_run=True,
            cli_only=True,  # sent as develop.createAIMaskWithAdjustments
        ),
    )

# Bridge command alias: ai_mask.py calls execute_command("develop.createAIMaskWithAdjustments", ...)
# Register a shared schema so validation/dry-run still works for the bridge command name.
_register(
    CommandSchema(
        "develop.createAIMaskWithAdjustments",
        "develop.ai._bridge",
        "Create AI mask with adjustments (internal bridge command)",
        params=[
            ParamSchema(
                "selectionType",
                ParamType.ENUM,
                required=True,
                description="AI mask selection type",
                enum_values=[
                    "subject",
                    "sky",
                    "background",
                    "objects",
                    "people",
                    "landscape",
                ],
            ),
            ParamSchema(
                "adjustments",
                ParamType.JSON_OBJECT,
                description="Optional develop adjustments to apply",
            ),
            ParamSchema("part", ParamType.STRING, description="Specific part to mask"),
        ],
        mutating=True,
        timeout=60.0,
        supports_dry_run=True,
    ),
)

_register(
    CommandSchema(
        "develop.ai.presets",
        "develop.ai.presets",
        "List available adjustment presets",
        response_fields=["presets"],
        cli_only=True,  # the presets live in the CLI
    ),
    CommandSchema(
        "develop.ai.reset",
        "develop.ai.reset",
        "Remove all masks from the current photo",
        mutating=True,
        supports_dry_run=True,
        requires_confirm=True,
        cli_only=True,  # sent as develop.resetMasking
    ),
    CommandSchema(
        "develop.ai.list",
        "develop.ai.list",
        "List all masks on the current photo",
        response_fields=["masks", "count"],
        cli_only=True,  # sent as develop.getAllMasks
    ),
    CommandSchema(
        "develop.batchAIMask",
        "develop.ai.batch",
        "Apply AI mask to multiple photos",
        params=[
            ParamSchema(
                "selectionType",
                ParamType.ENUM,
                required=True,
                description="AI mask selection type",
                enum_values=[
                    "subject",
                    "sky",
                    "background",
                    "objects",
                    "people",
                    "landscape",
                ],
            ),
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                description="Array of photo ID strings to process",
            ),
            ParamSchema(
                "allSelected",
                ParamType.BOOLEAN,
                default=False,
                description="Apply to all currently selected photos",
            ),
            ParamSchema(
                "adjustments",
                ParamType.JSON_OBJECT,
                description="Optional develop adjustments to apply",
            ),
            ParamSchema(
                "continueOnError",
                ParamType.BOOLEAN,
                default=False,
                description="Continue processing if a photo fails",
            ),
            ParamSchema(
                "part",
                ParamType.STRING,
                description="Specific part to mask (e.g. eyes, hair, mountain)",
            ),
        ],
        mutating=True,
        timeout=300.0,
        supports_dry_run=True,
    ),
)

# --- catalog ---
_register(
    CommandSchema(
        "catalog.getSelectedPhotos",
        "catalog.get-selected",
        "Get currently selected photos",
        response_fields=["photos", "count"],
    ),
    CommandSchema(
        "catalog.getAllPhotos",
        "catalog.list",
        "List photos in catalog",
        params=[
            ParamSchema(
                "limit",
                ParamType.INTEGER,
                default=50,
                description="Maximum number of results to return",
            ),
            ParamSchema(
                "offset",
                ParamType.INTEGER,
                default=0,
                description="Number of results to skip for pagination",
            ),
        ],
        timeout=60.0,
        response_fields=["photos", "total", "limit", "offset"],
    ),
    CommandSchema(
        "catalog.searchPhotos",
        "catalog.search",
        "Search photos by criteria",
        params=[
            ParamSchema(
                "criteria",
                ParamType.JSON_OBJECT,
                description="Search criteria object",
            ),
            ParamSchema(
                "limit",
                ParamType.INTEGER,
                default=100,
                description="Maximum number of results (1-10000, default: 100)",
            ),
            ParamSchema(
                "offset",
                ParamType.INTEGER,
                default=0,
                description="Result offset (default: 0)",
            ),
        ],
        timeout=60.0,
        response_fields=["photos", "total", "query"],
    ),
    CommandSchema(
        "catalog.getPhotoMetadata",
        "catalog.get-info",
        "Get detailed info for a photo",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            )
        ],
        response_fields=[
            "filename",
            "path",
            "rating",
            "flag",
            "keywords",
            "dimensions",
            "dateCreated",
        ],
    ),
    CommandSchema(
        "catalog.setRating",
        "catalog.set-rating",
        "Set photo star rating",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "rating",
                ParamType.INTEGER,
                required=True,
                description="Star rating (0-5)",
                min=0,
                max=5,
            ),
        ],
        mutating=True,
        supports_dry_run=True,
        response_fields=["photoId", "rating"],
    ),
    CommandSchema(
        "catalog.addKeywords",
        "catalog.add-keywords",
        "Add keywords to a photo",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "keywords",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of keyword strings to add",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
        response_fields=["photoId", "keywords"],
    ),
    CommandSchema(
        "catalog.setFlag",
        "catalog.set-flag",
        "Set photo flag (pick/reject/none)",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "flag",
                ParamType.INTEGER,
                required=True,
                description="Flag value (1=pick, -1=reject, 0=none)",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
        response_fields=["photoId", "flag"],
    ),
    CommandSchema(
        "catalog.getFlag",
        "catalog.get-flag",
        "Get photo flag status",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            )
        ],
        response_fields=["photoId", "flag"],
    ),
    CommandSchema(
        "catalog.findPhotos",
        "catalog.find",
        "Find photos by structured criteria",
        params=[
            ParamSchema(
                "searchDesc",
                ParamType.JSON_OBJECT,
                required=True,
                description="Search criteria as JSON object",
            ),
            ParamSchema(
                "limit",
                ParamType.INTEGER,
                default=50,
                description="Maximum number of results to return",
            ),
            ParamSchema(
                "offset",
                ParamType.INTEGER,
                default=0,
                description="Number of results to skip for pagination",
            ),
        ],
        response_fields=["photos", "total", "criteria"],
    ),
    CommandSchema(
        "catalog.setSelectedPhotos",
        "catalog.select",
        "Select photos by ID",
        params=[
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of photo ID strings to select",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.findPhotoByPath",
        "catalog.find-by-path",
        "Find photo by file path",
        params=[
            ParamSchema(
                "path",
                ParamType.STRING,
                required=True,
                description="Absolute file path of the photo",
            )
        ],
        response_fields=["photo", "found"],
    ),
    CommandSchema(
        "catalog.getCollections",
        "catalog.collections",
        "List collections in catalog",
        response_fields=["collections"],
    ),
    CommandSchema(
        "catalog.getCollectionPhotos",
        "catalog.collection-photos",
        "Get photos from a specific collection",
        params=[
            ParamSchema(
                "collectionId",
                ParamType.INTEGER,
                required=True,
                description="Collection ID (obtain via catalog collections)",
            ),
            ParamSchema(
                "limit",
                ParamType.INTEGER,
                default=500,
                description="Max photos to return",
            ),
            ParamSchema(
                "offset",
                ParamType.INTEGER,
                default=0,
                min=0,
                description="Offset for pagination",
            ),
        ],
        timeout=60.0,
        response_fields=["photos", "total", "returned", "collectionName"],
    ),
    CommandSchema(
        "catalog.getDevelopPresets",
        "catalog.develop-presets",
        "List or search develop presets",
        params=[
            ParamSchema(
                "query",
                ParamType.STRING,
                description="Search query to filter presets by name (case-insensitive)",
            ),
        ],
        response_fields=["presets", "count"],
    ),
    CommandSchema(
        "catalog.getKeywords",
        "catalog.keywords",
        "List keywords in catalog",
        response_fields=["keywords"],
    ),
    CommandSchema(
        "catalog.getFolders",
        "catalog.folders",
        "List folders in catalog",
        params=[
            ParamSchema(
                "includeSubfolders",
                ParamType.BOOLEAN,
                default=False,
                description="Include subfolders in the listing",
            )
        ],
        response_fields=["folders"],
    ),
    CommandSchema(
        "catalog.setTitle",
        "catalog.set-title",
        "Set photo title",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "title",
                ParamType.STRING,
                required=True,
                description="Title text to set",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.setCaption",
        "catalog.set-caption",
        "Set photo caption",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "caption",
                ParamType.STRING,
                required=True,
                description="Caption text to set",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.setColorLabel",
        "catalog.set-color-label",
        "Set photo color label",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "label",
                ParamType.ENUM,
                required=True,
                description="Color label to set",
                enum_values=["red", "yellow", "green", "blue", "purple", "none"],
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.batchGetFormattedMetadata",
        "catalog.batch-metadata",
        "Get formatted metadata for multiple photos",
        params=[
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of photo ID strings",
            ),
            ParamSchema(
                "keys",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of metadata key names to retrieve",
            ),
        ],
        response_fields=["photos", "keys"],
    ),
    CommandSchema(
        "catalog.rotateLeft",
        "catalog.rotate-left",
        "Rotate selected photo left",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.rotateRight",
        "catalog.rotate-right",
        "Rotate selected photo right",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createVirtualCopy",
        "catalog.create-virtual-copy",
        "Create virtual copy of selected photo",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.setMetadata",
        "catalog.set-metadata",
        "Set arbitrary metadata key/value",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema("key", ParamType.STRING, required=True, description="Metadata key name"),
            ParamSchema(
                "value",
                ParamType.STRING,
                required=True,
                description="Metadata value to set",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createCollection",
        "catalog.create-collection",
        "Create a new collection",
        params=[ParamSchema("name", ParamType.STRING, required=True, description="Collection name")],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createSmartCollection",
        "catalog.create-smart-collection",
        "Create a smart collection",
        params=[
            ParamSchema(
                "name",
                ParamType.STRING,
                required=True,
                description="Smart collection name",
            ),
            ParamSchema(
                "searchDesc",
                ParamType.JSON_OBJECT,
                description="Search criteria as JSON object",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createCollectionSet",
        "catalog.create-collection-set",
        "Create a collection set",
        params=[
            ParamSchema(
                "name",
                ParamType.STRING,
                required=True,
                description="Collection set name",
            )
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.createKeyword",
        "catalog.create-keyword",
        "Create a keyword in catalog",
        params=[
            ParamSchema(
                "keyword",
                ParamType.STRING,
                required=True,
                description="Keyword string to create",
            )
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.removeKeyword",
        "catalog.remove-keyword",
        "Remove keyword from a photo",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID (obtain via catalog list or get-selected)",
            ),
            ParamSchema(
                "keyword",
                ParamType.STRING,
                required=True,
                description="Keyword string to remove",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.setViewFilter",
        "catalog.set-view-filter",
        "Set view filter",
        params=[
            ParamSchema(
                "filter",
                ParamType.JSON_OBJECT,
                required=True,
                description="View filter criteria as JSON object",
            )
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "catalog.getCurrentViewFilter",
        "catalog.get-view-filter",
        "Get current view filter",
        response_fields=["filter"],
    ),
    CommandSchema(
        "catalog.removeFromCatalog",
        "catalog.remove-from-catalog",
        "Remove photo from catalog",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID to remove from catalog",
            )
        ],
        mutating=True,
        supports_dry_run=True,
        requires_confirm=True,
    ),
)

# --- selection ---
_register(
    CommandSchema(
        "selection.flagAsPick",
        "selection.flag",
        "Flag selected photo(s) as Pick",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.flagAsReject",
        "selection.reject",
        "Flag selected photo(s) as Reject",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.removeFlag",
        "selection.unflag",
        "Remove flag from selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.nextPhoto",
        "selection.next",
        "Move to next photo",
        response_fields=["status"],
        repeatable=False,
    ),
    CommandSchema(
        "selection.previousPhoto",
        "selection.previous",
        "Move to previous photo",
        response_fields=["status"],
        repeatable=False,
    ),
    CommandSchema(
        "selection.setColorLabel",
        "selection.color-label",
        "Set color label for selected photo(s)",
        params=[
            ParamSchema(
                "label",
                ParamType.ENUM,
                required=True,
                description="Color label to set",
                enum_values=["red", "yellow", "green", "blue", "purple", "none"],
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.selectAll",
        "selection.select-all",
        "Select all photos",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.selectNone",
        "selection.select-none",
        "Deselect all photos",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.selectInverse",
        "selection.select-inverse",
        "Invert the current selection",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.increaseRating",
        "selection.increase-rating",
        "Increase rating by 1",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.decreaseRating",
        "selection.decrease-rating",
        "Decrease rating by 1",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.toggleRedLabel",
        "selection.toggle-red-label",
        "Toggle red label for selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.toggleYellowLabel",
        "selection.toggle-yellow-label",
        "Toggle yellow label for selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.toggleGreenLabel",
        "selection.toggle-green-label",
        "Toggle green label for selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.toggleBlueLabel",
        "selection.toggle-blue-label",
        "Toggle blue label for selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.togglePurpleLabel",
        "selection.toggle-purple-label",
        "Toggle purple label for selected photo(s)",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.extendSelection",
        "selection.extend",
        "Extend selection in a direction",
        params=[
            ParamSchema(
                "direction",
                ParamType.ENUM,
                default="right",
                description="Direction to extend selection",
                enum_values=["left", "right"],
            ),
            ParamSchema(
                "amount",
                ParamType.INTEGER,
                default=1,
                description="Number of photos to extend by",
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.deselectActive",
        "selection.deselect-active",
        "Deselect the active photo",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.deselectOthers",
        "selection.deselect-others",
        "Deselect all except active photo",
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.getFlag",
        "selection.get-flag",
        "Get flag status of selected photo",
        response_fields=["flag"],
    ),
    CommandSchema(
        "selection.getRating",
        "selection.get-rating",
        "Get rating of selected photo",
        response_fields=["rating"],
    ),
    CommandSchema(
        "selection.setRating",
        "selection.set-rating",
        "Set rating for selected photo (0-5)",
        params=[
            ParamSchema(
                "rating",
                ParamType.INTEGER,
                required=True,
                description="Rating 0-5",
                min=0,
                max=5,
            ),
        ],
        mutating=True,
        supports_dry_run=True,
    ),
    CommandSchema(
        "selection.getColorLabel",
        "selection.get-color-label",
        "Get color label of selected photo",
        response_fields=["label"],
    ),
)

# --- preview ---
_register(
    CommandSchema(
        "preview.generatePreview",
        "preview.generate",
        "Generate preview with specified size and format",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Target photo ID",
            ),
            ParamSchema(
                "size",
                ParamType.STRING,
                description="Preview size: small, medium, large, or custom number",
            ),
            ParamSchema(
                "quality",
                ParamType.INTEGER,
                description="JPEG quality (default: 90)",
            ),
            ParamSchema(
                "format",
                ParamType.STRING,
                description="Output format (default: jpeg)",
            ),
            ParamSchema(
                "base64",
                ParamType.BOOLEAN,
                description="Base64 encode output (default: true)",
            ),
            ParamSchema(
                "renderMode",
                ParamType.ENUM,
                description=(
                    "export (default): render current develop settings via a temporary export; "
                    "thumbnail: Lightroom preview cache (may be stale after edits)"
                ),
                enum_values=["export", "thumbnail"],
            ),
        ],
        timeout=120.0,
        response_fields=["path", "size", "format"],
    ),
    CommandSchema(
        "preview.generateBatchPreviews",
        "preview.generate-batch",
        "Generate batch previews",
        params=[
            ParamSchema(
                "photoIds",
                ParamType.JSON_ARRAY,
                required=True,
                description="Array of photo IDs",
            ),
            ParamSchema(
                "size",
                ParamType.STRING,
                description="Preview size: small, medium, large, or custom number",
            ),
            ParamSchema(
                "quality",
                ParamType.INTEGER,
                description="JPEG quality (default: 90)",
            ),
            ParamSchema(
                "base64",
                ParamType.BOOLEAN,
                description="Base64 encode output (default: true)",
            ),
        ],
        timeout=300.0,
        response_fields=["previews", "total"],
    ),
    CommandSchema(
        "preview.getPreviewInfo",
        "preview.info",
        "Get preview info for a photo",
        params=[
            ParamSchema(
                "photoId",
                ParamType.STRING,
                required=True,
                description="Photo ID to get preview info for",
            )
        ],
        response_fields=["photoId", "path", "size", "exists"],
    ),
)


# ---------------------------------------------------------------------------
# Lookup functions
# ---------------------------------------------------------------------------

# --- plugin (local-only, no bridge communication) ---
_register(
    CommandSchema(
        "plugin.install",
        "plugin.install",
        "Install the Lightroom plugin to Modules directory",
        params=[
            ParamSchema(
                "dev",
                ParamType.BOOLEAN,
                default=False,
                description="Use symlink instead of copy (development mode)",
            ),
        ],
        mutating=True,
        cli_only=True,
    ),
    CommandSchema(
        "plugin.uninstall",
        "plugin.uninstall",
        "Uninstall the Lightroom plugin",
        mutating=True,
        cli_only=True,
    ),
    CommandSchema(
        "plugin.status",
        "plugin.status",
        "Show plugin installation status",
        response_fields=["source", "target", "status"],
        cli_only=True,
    ),
)


# ---------------------------------------------------------------------------
# Lookup functions
# ---------------------------------------------------------------------------


def get_schema(key: str) -> CommandSchema | None:
    """コマンド名または cli_path でスキーマを取得（dual lookup）"""
    return COMMAND_SCHEMAS.get(key) or _CLI_PATH_INDEX.get(key)


def get_schemas_by_group(group: str) -> dict[str, CommandSchema]:
    """グループ名でフィルタ（cli_pathベース。bridge commandが異なるグループでも正しく分類）"""
    return {k: v for k, v in COMMAND_SCHEMAS.items() if v.cli_path.startswith(f"{group}.")}


def get_all_schemas() -> dict[str, CommandSchema]:
    return COMMAND_SCHEMAS


def get_schema_hash() -> str:
    """COMMAND_SCHEMAS の安定ハッシュを計算（SHA256の先頭12文字）"""
    keys = sorted(COMMAND_SCHEMAS.keys())
    content = json_module.dumps(
        [
            {
                "command": COMMAND_SCHEMAS[k].command,
                "cli_path": COMMAND_SCHEMAS[k].cli_path,
                "mutating": COMMAND_SCHEMAS[k].mutating,
                "supports_dry_run": COMMAND_SCHEMAS[k].supports_dry_run,
                "requires_confirm": COMMAND_SCHEMAS[k].requires_confirm,
                "timeout": COMMAND_SCHEMAS[k].timeout,
                "params": [
                    (p.name, p.type.value, p.required, p.min, p.max, p.enum_values) for p in COMMAND_SCHEMAS[k].params
                ],
            }
            for k in keys
        ],
        sort_keys=True,
    )
    return hashlib.sha256(content.encode()).hexdigest()[:12]

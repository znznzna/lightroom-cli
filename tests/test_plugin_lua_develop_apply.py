"""Develop commands must not report success for values Lightroom did not apply (#23).

Runs the real ``DevelopModule.lua`` in embedded Lua against a small fake of
``LrDevelopController`` that ignores values silently, like Lightroom does outside the
Develop module and while an AI mask is still being computed.
"""

import os

import pytest

if os.environ.get("CI"):
    import lupa  # noqa: F401  # must fail loudly on CI
else:
    lupa = pytest.importorskip("lupa")

from tests.test_plugin_lua_unit import _make_runtime

FAKE_LIGHTROOM = """
MODULE = "develop"
NOW = 0              -- fake clock, advanced by LrTasks.sleep
MASK_AT = 0          -- when the new mask appears; without a mask Lightroom stores local values
MASK_READY_AT = 0    -- the mask ignores local values before this time
MAX = 100            -- Lightroom clamps to the slider range
VALUES = { Exposure = 0, Saturation = 0, local_Saturation = 0, local_Exposure = 0, local_Temperature = 0 }

local controller = {
    getValue = function(name) return VALUES[name] end,
    getRange = function(name) return -MAX, MAX end,
    setValue = function(name, value)
        if VALUES[name] == nil then error("unknown parameter " .. name) end
        if MODULE ~= "develop" then return end
        if string.match(name, "^local_") and NOW >= MASK_AT and NOW < MASK_READY_AT then return end
        VALUES[name] = math.max(-MAX, math.min(MAX, value))
    end,
    getSelectedTool = function() return "masking" end,
    selectTool = function() end,
    createNewMask = function() return "mask-1" end,
    getSelectedMask = function() if NOW >= MASK_AT then return "mask-1" end end,
    selectMask = function() end,
}
local photo = { localIdentifier = 1 }
local catalog = {
    getPhotoByLocalId = function(self, id) return id == 1 and photo or { localIdentifier = id } end,
    getAllPhotos = function() return { photo } end,
    getTargetPhoto = function() return photo end,
    getTargetPhotos = function() return { photo } end,
    setSelectedPhotos = function() end,
    withWriteAccessDo = function(self, name, func) func(); return "executed" end,
}
local fakes = {
    LrDevelopController = controller,
    LrApplication = { activeCatalog = function() return catalog end },
    LrApplicationView = { getCurrentModuleName = function() return MODULE end },
    LrUndo = {},
    LrTasks = { pcall = pcall, sleep = function(s) NOW = NOW + s end, yield = function() end },
}
local permissive_import = import
function import(name) return fakes[name] or permissive_import(name) end

function CALL(name, params)
    local responses = {}
    require("DevelopModule")[name](params, function(r) responses[#responses + 1] = r end)
    assert(#responses == 1, "expected exactly one response, got " .. #responses)
    return responses[1]
end
"""


@pytest.fixture
def rt():
    runtime = _make_runtime()
    runtime.execute(FAKE_LIGHTROOM)
    return runtime


@pytest.mark.parametrize(
    "call",
    [
        "CALL('setValue', { param = 'Exposure', value = 0.2 })",
        "CALL('applySettings', { photoId = '1', settings = { Exposure = 0.2 } })",
    ],
)
class TestDevelopModuleRequired:
    def test_error_outside_develop_module(self, rt, call):
        rt.execute("MODULE = 'library'")
        assert rt.eval(call + ".error.code") == "DEVELOP_MODULE_NOT_ACTIVE"

    def test_applied_in_develop_module(self, rt, call):
        assert rt.eval(call + ".error") is None
        assert rt.eval("VALUES.Exposure") == 0.2


def test_apply_refuses_a_photo_that_is_not_active(rt):
    response = rt.eval("CALL('applySettings', { photoId = '2', settings = { Exposure = 0.2 } })")
    assert response["error"]["code"] == "PHOTO_NOT_ACTIVE"
    assert rt.eval("VALUES.Exposure") == 0


class TestLocalPrefix:
    def test_apply_local_settings_leaves_global_slider_alone(self, rt):
        result = rt.eval("CALL('applyLocalSettings', { settings = { Saturation = -30 } }).result")
        assert rt.eval("VALUES.Saturation") == 0
        assert rt.eval("VALUES.local_Saturation") == -30
        assert result["appliedSettings"]["local_Saturation"] == -30

    def test_set_and_get_local_value(self, rt):
        rt.execute("RESULT = CALL('setLocalValue', { param = 'Exposure', value = 1 }).result")
        assert rt.eval("RESULT.param") == "local_Exposure"
        assert rt.eval("VALUES.Exposure") == 0
        assert rt.eval("CALL('getLocalValue', { param = 'Exposure' }).result.value") == 1

    def test_preset_name_temp_maps_to_temperature(self, rt):
        rt.execute("CALL('applyLocalSettings', { settings = { Temp = 5 } })")
        assert rt.eval("VALUES.local_Temperature") == 5


class TestCounts:
    def test_apply_local_settings_counts_values(self, rt):
        result = rt.eval(
            "CALL('applyLocalSettings', { settings = { local_Saturation = 1, local_Exposure = 2 } }).result"
        )
        assert result["settingCount"] == 2
        assert result["message"] == "Applied 2 local settings"
        assert result["errors"] is None

    def test_create_mask_counts_values(self, rt):
        result = rt.eval(
            "CALL('createMaskWithLocalAdjustments', { maskType = 'brush', localSettings = { Exposure = 1 } }).result"
        )
        assert result["settingCount"] == 1
        assert rt.eval("VALUES.local_Exposure") == 1


class TestValuesAreReadBack:
    def test_ai_mask_waits_until_the_mask_is_ready(self, rt):
        rt.execute("MASK_AT = 5; MASK_READY_AT = 5.5")
        result = rt.eval(
            "CALL('createAIMaskWithAdjustments', "
            "{ selectionType = 'background', adjustments = { local_Saturation = -100 } }).result"
        )
        assert rt.eval("VALUES.local_Saturation") == -100
        assert result["adjustments"]["applied"]["local_Saturation"] == -100
        assert result["adjustmentErrors"] is None

    def test_ai_mask_never_ready_is_not_reported_as_applied(self, rt):
        rt.execute("MASK_READY_AT = 1000")
        result = rt.eval(
            "CALL('createAIMaskWithAdjustments', { selectionType = 'sky', adjustments = { Saturation = 15 } }).result"
        )
        assert result["adjustments"] is None
        assert "read back 0" in result["adjustmentErrors"]["local_Saturation"]

    def test_ai_mask_that_was_not_created_is_an_error(self, rt):
        """Seen live: no mask appears, but setValue/getValue still accept local values."""
        rt.execute("MASK_AT = 1000")
        response = rt.eval(
            "CALL('createAIMaskWithAdjustments', { selectionType = 'sky', adjustments = { Saturation = 15 } })"
        )
        assert "did not create the mask" in response["error"]["message"]
        assert rt.eval("VALUES.local_Saturation") == 0

    @pytest.mark.parametrize(
        "call",
        [
            "CALL('setLocalValue', { param = 'local_Saturation', value = 15 })",
            "CALL('applyLocalSettings', { settings = { local_Saturation = 15 } })",
        ],
    )
    def test_local_values_need_a_selected_mask(self, rt, call):
        rt.execute("MASK_AT = 1000")
        assert "No mask is selected" in rt.eval(call + ".error.message")
        assert rt.eval("VALUES.local_Saturation") == 0

    def test_ai_mask_without_adjustments_does_not_wait(self, rt):
        rt.execute("CALL('createAIMaskWithAdjustments', { selectionType = 'sky' })")
        assert rt.eval("NOW") == 0

    def test_batch_ai_mask_applies_to_the_mask(self, rt):
        rt.execute("MASK_AT = 5; MASK_READY_AT = 5.5")
        result = rt.eval(
            "CALL('batchAIMask', "
            "{ selectionType = 'sky', photoIds = { '1' }, adjustments = { Saturation = 15 } }).result"
        )
        assert result["succeeded"] == 1
        assert rt.eval("VALUES.local_Saturation") == 15
        assert rt.eval("VALUES.Saturation") == 0

    def test_batch_ai_mask_reports_failed_adjustments(self, rt):
        rt.execute("MASK_READY_AT = 1000")
        result = rt.eval(
            "CALL('batchAIMask', "
            "{ selectionType = 'sky', photoIds = { '1' }, adjustments = { Saturation = 15 } }).result"
        )
        assert result["failed"] == 1
        assert "local_Saturation" in result["results"][1]["error"]

    def test_clamped_value_is_an_error(self, rt):
        message = rt.eval("CALL('setLocalValue', { param = 'local_Temperature', value = 500 }).error.message")
        assert "read back 100" in message

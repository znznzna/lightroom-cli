"""Preview data must be Base64 even if the caller asks for raw bytes (issue #6)."""

import pytest

from tests.test_plugin_lua_unit import _load, _make_runtime

SETUP = """
    local photo = {
        requestJpegThumbnail = function(_, w, h, cb) cb("RAWJPEG") return {} end,
        getRawMetadata = function() return "uuid" end,
    }
    local catalog = {
        getPhotoByLocalId = function() return photo end,
        withReadAccessDo = function(_, fn) fn() end,
    }
    local noop = function() end
    local permissiveImport = import
    function import(name)
        if name == "LrTasks" then
            return { startAsyncTask = function(fn) fn() end, pcall = pcall, sleep = noop, yield = noop }
        end
        if name == "LrApplication" then
            return { activeCatalog = function() return catalog end }
        end
        if name == "LrProgressScope" then
            return function()
                return { setPortionComplete = noop, setCaption = noop, done = noop,
                         isCanceled = function() return false end }
            end
        end
        if name == "LrStringUtils" then
            return { encodeBase64 = function(d) return "B64:" .. d end }
        end
        return permissiveImport(name)
    end
    _G.LightroomPythonBridge = nil
"""


def call(function, params):
    rt = _make_runtime()
    rt.execute(SETUP)
    module = _load(rt, "PreviewModule")
    replies = []
    module[function](rt.table_from(params, recursive=True), replies.append)
    return replies[0]["result"]


@pytest.mark.parametrize("base64_param", [True, False])
def test_single_preview_is_always_base64(base64_param):
    result = call("generatePreview", {"photoId": "1", "base64": base64_param})

    assert result["preview"] == "B64:RAWJPEG"
    assert result["info"]["base64Encoded"] is True


def test_batch_preview_is_always_base64():
    result = call("generateBatchPreviews", {"photoIds": ["1"], "base64": False})

    assert result["results"][1]["preview"] == "B64:RAWJPEG"
    assert result["results"][1]["base64Encoded"] is True

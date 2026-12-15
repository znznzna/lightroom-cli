"""preview.generatePreview runs as real plugin Lua against a fake LrExportSession / thumbnail API."""

import pytest

from tests.test_plugin_lua_unit import _load, _make_runtime


@pytest.fixture
def rt(tmp_path):
    rt = _make_runtime()
    rt.globals().TEMP_DIR = tmp_path.as_posix()
    rt.execute(
        """
        EXPORT_ERROR = nil      -- set to make the export fail
        EXPORT_BLOCKED = false  -- true: the export waits forever, as behind a modal dialog
        THUMB_ANSWERS = true    -- false: the thumbnail callback never fires
        EXPORT_COUNT = 0

        local photo = {
            requestJpegThumbnail = function(self, w, h, callback)
                if THUMB_ANSWERS then callback("cached-thumbnail") end
                return {}
            end,
        }
        local catalog = {
            withReadAccessDo = function(self, func) func() end,
            getPhotoByLocalId = function(self, id) if id == 1 then return photo end end,
        }
        local function exportSession(args)
            EXPORT_COUNT = EXPORT_COUNT + 1
            EXPORT_SETTINGS = args.exportSettings
            local rendition = {
                waitForRender = function()
                    while EXPORT_BLOCKED do coroutine.yield() end
                    if EXPORT_ERROR then return false, EXPORT_ERROR end
                    local path = args.exportSettings.LR_export_destinationPathPrefix .. "/out.jpg"
                    local f = assert(io.open(path, "wb"))
                    f:write("fresh-export")
                    f:close()
                    return true, path
                end,
            }
            return {
                doExportOnCurrentTask = function() end,
                renditions = function() return ipairs({ rendition }) end,
            }
        end
        local modules = {
            LrApplication = { activeCatalog = function() return catalog end },
            LrTasks = {
                pcall = pcall,
                sleep = function() end,
                startAsyncTask = function(func) coroutine.wrap(func)() end,
            },
            LrProgressScope = function()
                return {
                    setCaption = function() end,
                    setPortionComplete = function() end,
                    isCanceled = function() return false end,
                    done = function() end,
                }
            end,
            LrStringUtils = { encodeBase64 = function(data) return "b64:" .. data end },
            LrExportSession = exportSession,
            LrPathUtils = {
                getStandardFilePath = function() return TEMP_DIR end,
                child = function(dir) return dir end,
            },
            LrFileUtils = { createAllDirectories = function() end, delete = os.remove },
        }
        local permissive_import = import
        function import(name) return modules[name] or permissive_import(name) end
        """
    )
    return rt


def _generate(rt, **params):
    module = _load(rt, "PreviewModule")
    responses = []
    module["generatePreview"](rt.table_from({"photoId": "1", **params}), responses.append)
    assert len(responses) == 1
    return responses[0]


def test_default_returns_fresh_export_and_deletes_the_file(rt, tmp_path):
    result = _generate(rt)["result"]
    assert result["preview"] == "b64:fresh-export"
    assert result["info"]["renderMode"] == "export"
    assert result["info"]["size"] == 1600
    assert list(tmp_path.iterdir()) == []


def test_parallel_exports_cannot_overwrite_each_other(rt):
    _generate(rt)
    assert rt.globals().EXPORT_SETTINGS["LR_collisionHandling"] == "rename"


@pytest.mark.parametrize(("quality", "expected"), [(1, 0.01), (90, 0.9), (100, 1.0)])
def test_quality_is_converted_to_export_range(rt, quality, expected):
    _generate(rt, quality=quality)
    assert rt.globals().EXPORT_SETTINGS["LR_jpeg_quality"] == pytest.approx(expected)


def test_failed_export_falls_back_to_thumbnail_and_says_so(rt):
    rt.globals().EXPORT_ERROR = "disk full"
    result = _generate(rt)["result"]
    assert result["preview"] == "b64:cached-thumbnail"
    assert result["info"]["renderMode"] == "thumbnail"


def test_export_blocked_by_a_dialog_returns_an_error_not_a_stale_thumbnail(rt):
    rt.globals().EXPORT_BLOCKED = True
    error = _generate(rt)["error"]
    assert error["code"] == "EXPORT_TIMEOUT"
    assert "dialog" in error["message"]


def test_thumbnail_mode_does_not_export(rt):
    result = _generate(rt, renderMode="thumbnail")["result"]
    assert result["preview"] == "b64:cached-thumbnail"
    assert rt.globals().EXPORT_COUNT == 0


def test_thumbnail_that_never_answers_times_out(rt):
    rt.globals().THUMB_ANSWERS = False
    error = _generate(rt, renderMode="thumbnail")["error"]
    assert error["code"] == "GENERATION_FAILED"
    assert "timed out" in error["message"]


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"size": "huge"}, "INVALID_SIZE"),
        ({"renderMode": "x"}, "INVALID_RENDER_MODE"),
        ({"photoId": "2"}, "PHOTO_NOT_FOUND"),
    ],
)
def test_invalid_requests_return_an_error(rt, params, code):
    assert _generate(rt, **params)["error"]["code"] == code

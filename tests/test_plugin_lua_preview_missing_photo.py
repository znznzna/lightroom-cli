"""Preview commands must answer PHOTO_NOT_FOUND for IDs that are not in the catalog."""

import pytest

from tests.test_plugin_lua_unit import _load, _make_runtime

# getPhotoByLocalId: ID 1 is a real photo, ID 2 an unknown ID that still yields an object
# (reading it fails), ID 3 an unknown ID that yields nil.
SETUP = """
    local real = {
        getRawMetadata = function(_, key)
            if key == "uuid" then return "ABC" end
            if key == "dimensions" then return { width = 10, height = 10 } end
            return "JPG"
        end,
        getFormattedMetadata = function() return "a.jpg" end,
    }
    local ghost = { getRawMetadata = function() error("unknown photo") end }
    local catalog = {
        getPhotoByLocalId = function(_, id) return ({ real, ghost })[id] end,
        withReadAccessDo = function(_, fn) fn() end,
    }
    local permissiveImport = import
    function import(name)
        if name == "LrTasks" then
            return { startAsyncTask = function(fn) fn() end, pcall = pcall, sleep = function() end }
        end
        if name == "LrApplication" then
            return { activeCatalog = function() return catalog end }
        end
        return permissiveImport(name)
    end
"""


def get_info(photo_id):
    rt = _make_runtime()
    rt.execute(SETUP)
    module = _load(rt, "PreviewModule")
    replies = []
    module["getPreviewInfo"](rt.table_from({"photoId": photo_id}), replies.append)
    return replies[0]


def test_existing_photo_is_found():
    assert get_info("1")["result"]["filename"] == "a.jpg"


@pytest.mark.parametrize("photo_id", ["2", "3"])
def test_unknown_id_is_photo_not_found(photo_id):
    assert get_info(photo_id)["error"]["code"] == "PHOTO_NOT_FOUND"

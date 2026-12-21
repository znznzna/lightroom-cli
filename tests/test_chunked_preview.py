"""Large previews arrive as CHUNKED_TRANSFER; the bridge has to fetch and join the pieces."""

import pytest

from lightroom_sdk.exceptions import LightroomSDKError
from lightroom_sdk.resilient_bridge import ResilientSocketBridge

DATA = "QUJDREVGR0hJSktMTU5PUA=="


def make_bridge(chunk_reply, base64_encoded=True):
    bridge = ResilientSocketBridge(port_file="unused")
    calls = []

    async def fake_send(command, params=None, timeout=30.0):
        calls.append((command, params))
        if command == "preview.getPreviewChunk":
            return chunk_reply(params)
        return {
            "id": "1",
            "success": True,
            "result": {
                "preview": "CHUNKED_TRANSFER",
                "previewId": "7_123",
                "chunkSize": 10,
                "info": {"photoId": "7", "base64Encoded": base64_encoded, "transferMode": "chunked"},
            },
        }

    bridge._send_with_retry = fake_send
    return bridge, calls


def slice_reply(params, total=len(DATA)):
    start = params["chunkIndex"] * params["chunkSize"]
    piece = DATA[start : start + params["chunkSize"]]
    last = start + params["chunkSize"] >= len(DATA)
    return {"success": True, "result": {"chunk": piece, "isLastChunk": last, "totalSize": total}}


async def test_chunks_are_fetched_and_joined():
    bridge, calls = make_bridge(slice_reply)

    response = await bridge.send_command("preview.generatePreview", {"photoId": "7"})

    assert response["result"]["preview"] == DATA
    assert response["result"]["info"]["photoId"] == "7"
    assert "previewId" not in response["result"]
    assert [p["chunkIndex"] for c, p in calls if c == "preview.getPreviewChunk"] == [0, 1, 2]


async def test_chunk_error_is_passed_on():
    error = {"success": False, "error": {"code": "PREVIEW_NOT_FOUND", "message": "gone"}}
    bridge, _ = make_bridge(lambda params: error)

    assert await bridge.send_command("preview.generatePreview") == error


async def test_incomplete_transfer_raises():
    bridge, _ = make_bridge(lambda params: slice_reply(params, total=len(DATA) + 1))

    with pytest.raises(LightroomSDKError, match="incomplete"):
        await bridge.send_command("preview.generatePreview")


async def test_empty_chunk_does_not_loop_forever():
    reply = {"success": True, "result": {"chunk": "", "isLastChunk": False, "totalSize": 5}}
    bridge, calls = make_bridge(lambda params: reply)

    with pytest.raises(LightroomSDKError):
        await bridge.send_command("preview.generatePreview")
    assert len(calls) == 2


async def test_raw_bytes_transfer_is_left_alone():
    bridge, calls = make_bridge(slice_reply, base64_encoded=False)

    response = await bridge.send_command("preview.generatePreview")

    assert response["result"]["preview"] == "CHUNKED_TRANSFER"
    assert len(calls) == 1

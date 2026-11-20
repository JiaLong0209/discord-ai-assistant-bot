from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.temp_media_service import TempMediaService
from services.tools.inspect_image_tool import InspectImageTool
from services.tools.youtube_download_tool import YouTubeDownloadTool
from services.tools.midi_analysis_tool import MidiAnalysisTool


# 1. TempMediaService Tests
@pytest.mark.asyncio
async def test_temp_media_service_images(tmp_path):
    service = TempMediaService(base_dir=str(tmp_path), max_images=10)
    guild_id = 12345

    # Mock attachment
    class DummyAttachment:
        def __init__(self, filename: str, data: bytes):
            self.filename = filename
            self.content_type = "image/png"
            self._data = data

        async def read(self):
            return self._data

    # Save 12 images to test FIFO rolling limit of 10
    saved_entries = []
    for i in range(1, 13):
        att = DummyAttachment(f"photo_{i}.png", f"image_bytes_{i}".encode("utf-8"))
        res = await service.save_image(
            guild_id=guild_id,
            attachment=att,
            author=f"User_{i}",
            channel="art-gallery",
            message_text=f"Check out photo #{i}"
        )
        assert res is not None
        saved_entries.append(res)

    # Verify only 10 images are in index
    indexed = service.list_images(guild_id, limit=20)
    assert len(indexed) == 10
    assert indexed[0]["filename"] == "photo_3.png"  # Photos 1 and 2 pruned
    assert indexed[-1]["filename"] == "photo_12.png"

    # Verify pruned files on disk
    img_dir = tmp_path / str(guild_id) / "temp_images"
    disk_images = [f for f in img_dir.iterdir() if f.name != "index.json"]
    assert len(disk_images) == 10

    # Test get_image 'latest'
    latest_path, latest_meta = service.get_image(guild_id, "latest")
    assert latest_meta["filename"] == "photo_12.png"
    assert latest_path.exists()
    assert latest_path.read_bytes() == b"image_bytes_12"

    # Test get_image by ID
    target_id = indexed[4]["id"]
    found_path, found_meta = service.get_image(guild_id, target_id)
    assert found_meta["id"] == target_id
    assert found_path.exists()


@pytest.mark.asyncio
async def test_temp_media_service_default_limit_25(tmp_path):
    service = TempMediaService(base_dir=str(tmp_path))
    assert service.max_images == 25
    guild_id = 23456

    # Save 28 raw bytes images with explicit filename
    for i in range(1, 29):
        res = await service.save_image(
            guild_id=guild_id,
            attachment=f"chart_data_{i}".encode("utf-8"),
            author="AI",
            channel="chart",
            message_text=f"Chart #{i}",
            filename=f"chart_{i}.png",
        )
        assert res is not None

    indexed = service.list_images(guild_id, limit=50)
    assert len(indexed) == 25
    assert indexed[0]["filename"] == "chart_4.png"
    assert indexed[-1]["filename"] == "chart_28.png"

    img_dir = tmp_path / str(guild_id) / "temp_images"
    disk_images = [f for f in img_dir.iterdir() if f.name != "index.json"]
    assert len(disk_images) == 25


def test_temp_media_service_midi(tmp_path):
    service = TempMediaService(base_dir=str(tmp_path))
    guild_id = 99999

    midi_bytes = b"MThd_DUMMY_MIDI_DATA"
    saved_path = service.save_midi(
        guild_id=guild_id,
        filename="chopin_nocturne.mid",
        midi_bytes=midi_bytes,
        source="https://youtube.com/watch?v=123",
        metadata={"bpm": 60.0}
    )

    assert saved_path.exists()
    assert (tmp_path / str(guild_id) / "midi" / "latest.mid").exists()

    latest = service.get_latest_midi(guild_id)
    assert latest is not None
    fname, data, meta = latest
    assert fname == "chopin_nocturne.mid"
    assert data == midi_bytes
    assert meta["source"] == "https://youtube.com/watch?v=123"
    assert meta["metadata"]["bpm"] == 60.0


# 2. InspectImageTool Tests
@pytest.mark.asyncio
async def test_inspect_image_tool(tmp_path):
    service = TempMediaService(base_dir=str(tmp_path), max_images=10)
    guild_id = 55555

    # Cache an image
    class DummyAttachment:
        filename = "cat.png"
        content_type = "image/png"
        async def read(self):
            return b"CAT_IMAGE_BYTES"

    saved = await service.save_image(
        guild_id=guild_id,
        attachment=DummyAttachment(),
        author="Alice",
        channel="general",
        message_text="My cute cat!"
    )

    mock_provider = MagicMock()
    mock_provider.describe_image = AsyncMock(return_value="A fluffy white cat sitting on a rug.")

    tool = InspectImageTool(ai_provider=mock_provider, temp_media_service=service)
    assert tool.name == "inspect_image"

    # Test inspecting 'latest'
    report = await tool.execute(guild_id=guild_id, image_id="latest", question="What animal is this?")
    assert "Image Inspection: `cat.png`" in report
    assert "A fluffy white cat sitting on a rug." in report
    assert "Alice" in report

    mock_provider.describe_image.assert_called_once()
    assert mock_provider.describe_image.call_args[1]["image_bytes"] == b"CAT_IMAGE_BYTES"
    assert mock_provider.describe_image.call_args[1]["text"] == "What animal is this?"

    # Test non-existent image
    err = await tool.execute(guild_id=guild_id, image_id="invalid_id")
    assert "Error: No image found matching 'invalid_id'" in err


# 3. YouTubeDownloadTool Tests
@pytest.mark.asyncio
async def test_youtube_download_tool():
    tool = YouTubeDownloadTool(api_url="http://mock-audiomidi:19198")
    assert tool.name == "youtube_download"

    class MockResponse:
        def __init__(self):
            self.status = 200
            self.headers = {"Content-Disposition": 'attachment; filename="Sample_Track.mp3"'}
        async def read(self):
            return b"MOCK_MP3_PAYLOAD_BYTES"
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass

    class MockSession:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        def get(self, url, **kwargs):
            return MockResponse()

    with patch("aiohttp.ClientSession", side_effect=MockSession):
        res = await tool.execute(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            format="mp3",
            quality="320",
        )
        assert "YouTube 媒體下載完成：`Sample_Track.mp3`" in res
        assert "MP3" in res
        assert len(tool.last_generated_files) == 1
        assert tool.last_generated_files[0][0] == "Sample_Track.mp3"
        assert tool.last_generated_files[0][1] == b"MOCK_MP3_PAYLOAD_BYTES"


# 4. MidiAnalysisTool with Cached MIDI Tests
@pytest.mark.asyncio
async def test_midi_analysis_tool_use_latest(tmp_path):
    service = TempMediaService(base_dir=str(tmp_path))
    guild_id = 77777

    dummy_midi = b"MThd_CACHED_MIDI_DATA"
    service.save_midi(guild_id, "cached_song_quantized.mid", dummy_midi)

    tool = MidiAnalysisTool(
        api_url="http://mock-omnimuse:11451",
        temp_media_service=service,
    )

    class MockResponse:
        def __init__(self):
            self.status = 200
        async def json(self):
            return {
                "report_md": "Roman Numeral Analysis: i - V - i",
                "execution_time_seconds": 1.25,
                "symbolic_summary": {
                    "key_signature": "A Minor",
                    "time_signature": "4/4",
                    "bpm": 120.0,
                    "total_measures": 32,
                }
            }
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass

    class MockSession:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        def post(self, url, **kwargs):
            return MockResponse()

    with patch("aiohttp.ClientSession", side_effect=MockSession):
        # Call without files, relying on use_latest=True
        report = await tool.execute(guild_id=guild_id, use_latest=True)
        assert "cached_song_quantized.mid" in report
        assert "A Minor" in report
        assert "Roman Numeral Analysis: i - V - i" in report
        assert len(tool.last_generated_files) == 1
        assert tool.last_generated_files[0][0] == "cached_song_quantized.mid"


@pytest.mark.asyncio
async def test_find_midi_and_send_media_tool(tmp_path):
    from services.tools.send_media_tool import SendMediaTool

    service = TempMediaService(base_dir=str(tmp_path))
    guild_id = 77777

    # Save two MIDI tracks
    service.save_midi(guild_id, "track_one.mid", b"TRACK_1_BYTES")
    service.save_midi(guild_id, "rain_gothic_quantized.mid", b"RAIN_GOTHIC_BYTES")

    # 1. find_midi by keyword
    found = service.find_midi(guild_id, query="rain_gothic")
    assert found is not None
    fname, fbytes, _ = found
    assert "rain_gothic" in fname
    assert fbytes == b"RAIN_GOTHIC_BYTES"

    # 2. find_midi fallback to latest
    fallback = service.find_midi(guild_id, query="unknown_track")
    assert fallback is not None
    assert fallback[1] == b"RAIN_GOTHIC_BYTES"

    # 3. SendMediaTool execution with filename
    send_tool = SendMediaTool(temp_media_service=service)
    res = await send_tool.execute(guild_id=guild_id, media_type="midi", filename="rain_gothic")
    assert "Successfully retrieved" in res
    assert len(send_tool.last_generated_files) == 1
    assert send_tool.last_generated_files[0][1] == b"RAIN_GOTHIC_BYTES"


@pytest.mark.asyncio
async def test_ai_responder_sandbox_link_interception(tmp_path):
    from services.ai_responder import AIResponder
    from services.chat_history import ChatHistoryManager

    service = TempMediaService(base_dir=str(tmp_path))
    guild_id = 88888
    service.save_midi(guild_id, "rain_gothic_quantized.mid", b"RAIN_GOTHIC_BYTES")

    mock_bot = MagicMock()
    mock_bot.user.name = "kuze_shizuka"

    responder = AIResponder(
        ai_provider=MagicMock(),
        history_manager=ChatHistoryManager(),
        bot=mock_bot,
        temp_media_service=service,
    )

    hallucinated_answer = (
        "よしたか、これがそのMIDIファイルだよ。\n\n"
        "[雨宿のゴシック_quantized.mid](sandbox:/mnt/data/雨宿のゴシック_quantized.mid)\n\n"
        "ダウンロードして使ってね！"
    )

    cleaned = responder._process_answer(hallucinated_answer, guild_id=guild_id)

    # Broken sandbox link should be sanitized
    assert "sandbox:" not in cleaned
    assert "📎 **雨宿のゴシック_quantized.mid** (已隨附於訊息附件)" in cleaned

    # Underlying bytes should be automatically recovered into last_generated_files
    assert len(responder.last_generated_files) == 1
    assert responder.last_generated_files[0][1] == b"RAIN_GOTHIC_BYTES"


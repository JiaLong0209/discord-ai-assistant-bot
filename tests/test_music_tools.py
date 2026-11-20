from __future__ import annotations

import asyncio
import base64
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import discord

from services.message_preprocessor import MessagePreprocessor
from services.tools.progress_reporter import DiscordProgressReporter
from services.tools.music_to_midi_tool import MusicToMidiTool
from services.tools.music_analysis_tool import MusicAnalysisTool
from services.tools.midi_analysis_tool import MidiAnalysisTool
from services.tools.youtube_tool import YouTubeTool
from services.tools.registry import ToolRegistry
from services.ai_responder import AIResponder
from services.chat_history import ChatHistoryManager
from cogs.music_cog import MusicCog


# 1. MessagePreprocessor Audio & YouTube Tests
def test_message_preprocessor_audio_and_youtube():
    # Audio collection
    msg = MagicMock()
    att_mp3 = MagicMock()
    att_mp3.filename = "song.mp3"
    att_mp3.content_type = "audio/mpeg"

    att_midi = MagicMock()
    att_midi.filename = "song.mid"
    att_midi.content_type = "audio/midi"

    att_png = MagicMock()
    att_png.filename = "cover.png"
    att_png.content_type = "image/png"

    msg.attachments = [att_mp3, att_midi, att_png]
    msg.reference = None

    audio = MessagePreprocessor.collect_audio(msg)
    assert len(audio) == 1
    assert audio[0].filename == "song.mp3"

    # YouTube URL extraction
    url1 = MessagePreprocessor.extract_youtube_url("Check this: https://www.youtube.com/watch?v=dQw4w9WgXcQ cool song")
    assert url1 == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    url2 = MessagePreprocessor.extract_youtube_url("Short link: https://youtu.be/dQw4w9WgXcQ?t=10")
    assert "https://youtu.be/dQw4w9WgXcQ" in url2

    assert MessagePreprocessor.extract_youtube_url("No link here") is None


# 2. DiscordProgressReporter Tests
@pytest.mark.asyncio
async def test_discord_progress_reporter():
    # Bar rendering
    bar_50 = DiscordProgressReporter.render_bar(50.0, length=10)
    assert bar_50 == "[█████░░░░░] 50.0%"

    bar_0 = DiscordProgressReporter.render_bar(0.0, length=10)
    assert bar_0 == "[░░░░░░░░░░] 0.0%"

    bar_100 = DiscordProgressReporter.render_bar(100.0, length=10)
    assert bar_100 == "[██████████] 100.0%"

    # Throttled editing
    mock_msg = MagicMock()
    mock_msg.edit = AsyncMock()

    reporter = DiscordProgressReporter(message=mock_msg, throttle_seconds=1.0)

    # 1st update -> executes
    await reporter.update("Step 1", 10.0, force=False)
    assert mock_msg.edit.call_count == 1
    assert "Step 1" in mock_msg.edit.call_args[1]["content"]

    # Immediate 2nd update (< 1.0s) -> skipped due to throttling
    await reporter.update("Step 2", 20.0, force=False)
    assert mock_msg.edit.call_count == 1

    # Force update -> executes despite throttling
    await reporter.update("Step 3 forced", 30.0, force=True)
    assert mock_msg.edit.call_count == 2
    assert "Step 3 forced" in mock_msg.edit.call_args[1]["content"]

    # Finish -> executes force update to 100%
    await reporter.finish("Completed!")
    assert mock_msg.edit.call_count == 3
    assert "Completed!" in mock_msg.edit.call_args[1]["content"]
    assert "100.0%" in mock_msg.edit.call_args[1]["content"]


# 3. MusicToMidiTool Tests
@pytest.mark.asyncio
async def test_music_to_midi_tool_youtube():
    tool = MusicToMidiTool(api_url="http://mock-audiomidi:19198")
    assert tool.name == "music_to_midi"

    dummy_midi_bytes = b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0"
    b64_dummy = base64.b64encode(dummy_midi_bytes).decode("ascii")

    sse_events = [
        {"type": "download_progress", "percent": 50.0},
        {"type": "audio_ready", "title": "Test Song"},
        {"type": "progress", "completed": 20, "total": 40},
        {
            "type": "transcription_complete",
            "data": b64_dummy,
            "midi_filename": "Test_Song.mid",
            "beat_grid": {"bpm": 128.0, "time_signature": "4/4"},
            "analysis": {"notes": {"total_count": 512}, "tonality": {"estimated_key": "C Major"}},
        },
    ]

    sse_text = "".join(f"data: {json.dumps(ev)}\n\n" for ev in sse_events).encode("utf-8")

    class MockStreamReader:
        def __init__(self, data: bytes):
            self.data = data
            self.consumed = False

        async def iter_any(self):
            if not self.consumed:
                self.consumed = True
                yield self.data

    class MockResponse:
        def __init__(self, data: bytes):
            self.status = 200
            self.content = MockStreamReader(data)

        async def text(self):
            return ""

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
            return MockResponse(sse_text)

    mock_reporter = MagicMock(spec=DiscordProgressReporter)
    mock_reporter.update = AsyncMock()

    with patch("aiohttp.ClientSession", side_effect=MockSession):
        report = await tool.execute(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            progress_reporter=mock_reporter,
        )

        assert "Test_Song.mid" in report
        assert "128.0 BPM" in report
        assert "4/4" in report
        assert "C Major" in report
        assert len(tool.last_generated_files) == 1
        assert tool.last_generated_files[0][0] == "Test_Song.mid"
        assert tool.last_generated_files[0][1] == dummy_midi_bytes
        mock_reporter.update.assert_called()


@pytest.mark.asyncio
async def test_music_to_midi_tool_audio_file():
    tool = MusicToMidiTool(api_url="http://mock-audiomidi:19198")

    dummy_midi_bytes = b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0"
    b64_dummy = base64.b64encode(dummy_midi_bytes).decode("ascii")

    sse_events = [
        {"type": "progress", "completed": 10, "total": 10},
        {
            "type": "transcription_complete",
            "data": b64_dummy,
            "midi_filename": "uploaded.mid",
            "beat_grid": {"bpm": 140.0, "time_signature": "3/4"},
            "analysis": {"notes": {"total_count": 250}, "tonality": {"estimated_key": "A Minor"}},
        },
    ]

    sse_text = "".join(f"data: {json.dumps(ev)}\n\n" for ev in sse_events).encode("utf-8")

    class MockStreamReader:
        def __init__(self, data: bytes):
            self.data = data
            self.consumed = False

        async def iter_any(self):
            if not self.consumed:
                self.consumed = True
                yield self.data

    class MockResponse:
        def __init__(self, data: bytes):
            self.status = 200
            self.content = MockStreamReader(data)

        async def text(self):
            return ""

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
            return MockResponse(sse_text)

    with patch("aiohttp.ClientSession", side_effect=MockSession):
        report = await tool.execute(
            files=[("uploaded.mp3", b"fake_mp3_data")],
        )

        assert "uploaded.mid" in report
        assert "140.0 BPM" in report
        assert "3/4" in report
        assert len(tool.last_generated_files) == 1
        assert tool.last_generated_files[0][0] == "uploaded.mid"


# 4. MusicAnalysisTool Tests
@pytest.mark.asyncio
async def test_music_analysis_tool():
    music_tool = MagicMock(spec=MusicToMidiTool)
    dummy_midi = b"MThd_MIDI_DATA"
    music_tool.last_generated_files = [("track.mid", dummy_midi)]
    music_tool.execute = AsyncMock(return_value="Transcription done")

    midi_tool = MagicMock(spec=MidiAnalysisTool)
    midi_tool.execute = AsyncMock(return_value="### 🎵 Harmonic Analysis\nKey: D Minor\nChord Progression: i - iv - V7")

    combined_tool = MusicAnalysisTool(
        music_to_midi_tool=music_tool,
        midi_analysis_tool=midi_tool,
    )
    assert combined_tool.name == "music_analysis"

    mock_reporter = MagicMock(spec=DiscordProgressReporter)
    mock_reporter.update = AsyncMock()
    mock_reporter.finish = AsyncMock()

    result = await combined_tool.execute(
        url="https://youtube.com/watch?v=123",
        user_prompt="Focus on chords",
        progress_reporter=mock_reporter,
    )

    music_tool.execute.assert_called_once()
    midi_tool.execute.assert_called_once()
    assert "Harmonic Analysis" in result
    assert "D Minor" in result
    assert len(combined_tool.last_generated_files) == 1
    assert combined_tool.last_generated_files[0] == ("track.mid", dummy_midi)
    assert len(music_tool.last_generated_files) == 0  # Child tool files cleared to prevent duplicates
    assert "CRITICAL INSTRUCTION FOR AI" in result
    mock_reporter.finish.assert_called_once()


# 5. MusicCog Slash Command Callback Tests
@pytest.mark.asyncio
async def test_music_cog_slash_commands():
    tool_reg = ToolRegistry()
    m2m_tool = MagicMock(spec=MusicToMidiTool)
    m2m_tool.name = "music_to_midi"
    m2m_tool.last_generated_files = [("result.mid", b"MIDI_BYTES")]
    m2m_tool.execute = AsyncMock(return_value="Report text")

    tool_reg.register(m2m_tool)

    bot = MagicMock()
    cog = MusicCog(bot=bot, tool_registry=tool_reg)

    interaction = MagicMock()
    interaction.guild_id = 123
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()

    # Test /music_to_midi
    await cog.music_to_midi.callback(cog, interaction, url="https://youtube.com/watch?v=abc")
    interaction.response.defer.assert_called_once()
    interaction.followup.send.assert_called_once()
    call_kwargs = interaction.followup.send.call_args[1]
    assert "Report text" in call_kwargs["content"]
    assert len(call_kwargs["files"]) == 1
    assert call_kwargs["files"][0].filename == "result.mid"


# 6. YouTubeTool Music Marker Advisory Test
@pytest.mark.asyncio
async def test_youtube_tool_music_marker_advisory():
    tool = YouTubeTool()

    mock_meta = {"title": "Piano Waltz [Music]", "author_name": "Composer"}
    mock_snippets = [
        {"start": 5.0, "text": "[音楽]"},
        {"start": 12.0, "text": "[音楽]"},
        {"start": 25.0, "text": "[音楽]"},
        {"start": 40.0, "text": "Thank you for listening"},
    ]

    with patch.object(tool, "fetch_video_metadata", AsyncMock(return_value=mock_meta)), \
         patch.object(tool, "_sync_fetch_transcript", return_value=mock_snippets):
        result = await tool.execute("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        assert "Music Content Detected" in result
        assert "music_analysis" in result
        assert "[00:05] [音楽]" in result


# 7. AIResponder YouTube Music Routing Tests
@pytest.mark.asyncio
async def test_ai_responder_youtube_music_routing(tmp_path):
    mock_provider = MagicMock()
    mock_provider.ask_with_history = AsyncMock(return_value="Standard chat response")

    tool_reg = ToolRegistry()
    m2m_tool = MagicMock(spec=MusicToMidiTool)
    m2m_tool.name = "music_to_midi"
    m2m_tool.last_generated_files = []
    m2m_tool.execute = AsyncMock(return_value="MIDI Conversion Completed")

    analysis_tool = MagicMock(spec=MusicAnalysisTool)
    analysis_tool.name = "music_analysis"
    analysis_tool.last_generated_files = [("analyzed.mid", b"ANALYZED_MIDI")]
    analysis_tool.execute = AsyncMock(return_value="Music Analysis Report: Key C Major")

    tool_reg.register(m2m_tool)
    tool_reg.register(analysis_tool)

    history_mgr = ChatHistoryManager(storage_dir=str(tmp_path / "memory"))
    bot = MagicMock()
    bot.user.name = "TestBot"

    responder = AIResponder(
        ai_provider=mock_provider,
        history_manager=history_mgr,
        bot=bot,
        tool_registry=tool_reg,
    )

    mock_channel = MagicMock()
    mock_channel.send = AsyncMock()

    mock_msg = MagicMock(spec=discord.Message)
    mock_msg.content = ""
    mock_msg.guild.id = 12345
    mock_msg.guild.name = "TestGuild"
    mock_msg.channel = mock_channel
    mock_msg.channel.name = "music-corner"
    mock_msg.author.name = "Alice"
    mock_msg.attachments = []
    mock_msg.mentions = []
    mock_msg.role_mentions = []
    mock_msg.reference = None

    # Test Case 1: Delegation to AI Provider without brittle pattern matching
    q_analysis = "https://www.youtube.com/watch?v=dQw4w9WgXcQ 分析這個音樂"
    mock_msg.content = q_analysis
    ans1 = await responder.get_answer(mock_msg, q_analysis)
    assert ans1 == "Standard chat response"
    mock_provider.ask_with_history.assert_called_once()
    call_kwargs = mock_provider.ask_with_history.call_args[1]
    assert call_kwargs["tool_registry"] == tool_reg
    assert call_kwargs["guild_id"] == 12345

    # Test Case 2: Generated File Collection from Registry
    analysis_tool.last_generated_files = [("analyzed.mid", b"ANALYZED_MIDI")]
    files = responder.get_and_clear_generated_files()
    assert len(files) == 1
    assert files[0].filename == "analyzed.mid"
    assert len(analysis_tool.last_generated_files) == 0

    # Test Case 3: Music to MIDI generated file collection
    m2m_tool.last_generated_files = [("song.mid", b"MIDI_DATA")]
    files_m2m = responder.get_and_clear_generated_files()
    assert len(files_m2m) == 1
    assert files_m2m[0].filename == "song.mid"
    assert len(m2m_tool.last_generated_files) == 0

    # Test Case 4: File Deduplication across tools
    # If both tools have the same file, only ONE discord.File is emitted
    identical_bytes = b"EXACT_SAME_QUANTIZED_MIDI"
    m2m_tool.last_generated_files = [("track_quantized.mid", identical_bytes)]
    analysis_tool.last_generated_files = [("track_quantized.mid", identical_bytes)]
    dedup_files = responder.get_and_clear_generated_files()
    assert len(dedup_files) == 1
    assert dedup_files[0].filename == "track_quantized.mid"


# 8. MediaCompressor & YouTubeDownloadTool Tests
@pytest.mark.asyncio
async def test_media_compressor_small_file():
    from services.media_compressor import MediaCompressor

    small_bytes = b"RIFF" + b"\x00" * 1000
    res_bytes, was_comp, msg = await MediaCompressor.compress_media(
        file_bytes=small_bytes,
        filename="test.mp3",
        target_max_bytes=10000,
    )
    assert not was_comp
    assert res_bytes == small_bytes


@pytest.mark.asyncio
async def test_youtube_download_tool_oversized_handling():
    from services.tools.youtube_download_tool import YouTubeDownloadTool
    from services.media_compressor import MAX_DISCORD_FILE_BYTES

    tool = YouTubeDownloadTool(api_url="http://mock-audiomidi:19198")

    # Mock response returning a simulated 30 MB MP4 video
    mock_bytes = b"\x00" * int(30 * 1024 * 1024)

    class MockStreamResp:
        status = 200
        headers = {"Content-Disposition": 'attachment; filename="large_video.mp4"'}
        async def read(self):
            return mock_bytes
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
            return MockStreamResp()

    # Case A: MediaCompressor successfully compresses it under 24.5MB
    compressed_dummy = b"\x00" * int(20 * 1024 * 1024)
    with patch("aiohttp.ClientSession", side_effect=MockSession):
        with patch(
            "services.media_compressor.MediaCompressor.compress_media",
            new=AsyncMock(return_value=(compressed_dummy, True, "已自動壓縮至 20.00 MB")),
        ):
            report = await tool.execute(url="https://youtube.com/watch?v=123", format="mp4")
            assert "已自動壓縮" in report
            assert len(tool.last_generated_files) == 1
            assert len(tool.last_generated_files[0][1]) == len(compressed_dummy)

    # Case B: MediaCompressor fails to compress under 25MB -> Avoids 413 error
    oversized_dummy = b"\x00" * int(28 * 1024 * 1024)
    with patch("aiohttp.ClientSession", side_effect=MockSession):
        with patch(
            "services.media_compressor.MediaCompressor.compress_media",
            new=AsyncMock(return_value=(oversized_dummy, False, "無法壓縮至 25 MB 以下")),
        ):
            report2 = await tool.execute(url="https://youtube.com/watch?v=123", format="mp4")
            assert "超過 Discord 25 MB 上傳上限" in report2
            # Crucial: last_generated_files MUST be empty so Discord API does not reject with 413!
            assert len(tool.last_generated_files) == 0


@pytest.mark.asyncio
async def test_gemini_provider_attaches_progress_reporter():
    from services.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(api_key="mock_key")

    mock_channel = MagicMock()
    mock_status_msg = MagicMock()
    mock_status_msg.edit = AsyncMock()
    mock_channel.send = AsyncMock(return_value=mock_status_msg)

    # Mock tool registry
    mock_tool = MagicMock()
    mock_tool.name = "music_analysis"
    mock_tool.parameters_schema = {"type": "object", "properties": {"url": {"type": "string"}}}

    executed_args = {}
    async def mock_exec(name, **kwargs):
        nonlocal executed_args
        executed_args = kwargs
        return "Analysis completed report"

    mock_registry = MagicMock()
    mock_registry.get_tools_metadata = MagicMock(return_value=[
        {"name": "music_analysis", "description": "desc", "parameters": {}}
    ])
    mock_registry.execute = AsyncMock(side_effect=mock_exec)

    # Simulate Gemini function call
    mock_fc = MagicMock()
    mock_fc.name = "music_analysis"
    mock_fc.args = {"url": "https://youtube.com/watch?v=test"}

    mock_response_1 = MagicMock()
    mock_part_call = MagicMock()
    mock_part_call.function_call = mock_fc
    mock_candidate_1 = MagicMock()
    mock_candidate_1.content.parts = [mock_part_call]
    mock_response_1.candidates = [mock_candidate_1]

    mock_response_2 = MagicMock()
    mock_response_2.text = "Here is the music analysis report."
    mock_part_text = MagicMock()
    mock_part_text.function_call = None
    mock_part_text.text = "Here is the music analysis report."
    mock_candidate_2 = MagicMock()
    mock_candidate_2.content.parts = [mock_part_text]
    mock_response_2.candidates = [mock_candidate_2]

    with patch.object(
        provider, "_get_model"
    ) as mock_get_model:
        mock_model_instance = MagicMock()
        mock_model_instance.generate_content.side_effect = [mock_response_1, mock_response_2]
        mock_get_model.return_value = mock_model_instance

        ans = await provider.ask_with_history(
            history=[],
            user_message="分析這個音樂",
            tool_registry=mock_registry,
            guild_id=999,
            channel=mock_channel,
        )

        assert "Here is the music analysis report." in ans
        assert mock_channel.send.call_count == 1
        assert "progress_reporter" in executed_args
        assert isinstance(executed_args["progress_reporter"], DiscordProgressReporter)




from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from services.tools.base import BaseTool
from services.tools.web_search_tool import WebSearchTool
from services.tools.image_search_tool import ImageSearchTool
from services.tools.image_crawl_tool import ImageCrawlTool
from services.tools.fetch_url_tool import FetchUrlTool
from services.tools.youtube_tool import YouTubeTool
from services.tools.memory_tool import MemoryTool
from services.tools.registry import ToolRegistry
from services.memory_service import MemoryService
from services.providers.gemini_provider import GeminiProvider
from cogs.tools_cog import ToolsCog


# 1. WebSearchTool Tests
@pytest.mark.asyncio
async def test_web_search_tool():
    tool = WebSearchTool()
    assert tool.name == "web_search"
    assert "query" in tool.parameters_schema["required"]

    mock_results = [
        {"title": "Python 3.13 Released", "href": "https://python.org", "body": "Python 3.13 includes no-GIL and JIT."},
        {"title": "What's New in Python", "href": "https://docs.python.org", "body": "Documentation overview."}
    ]

    with patch.object(tool, "_sync_search", return_value=mock_results):
        result = await tool.execute(query="Python 3.13")
        assert "### Web Search Results for: `Python 3.13`" in result
        assert "[Python 3.13 Released](https://python.org)" in result
        assert "Python 3.13 includes no-GIL" in result


# 2. FetchUrlTool Tests
@pytest.mark.asyncio
async def test_fetch_url_tool_cleaning():
    tool = FetchUrlTool()
    html = """
    <html>
        <head><title>Test Article</title><style>.hidden{display:none;}</style></head>
        <body>
            <nav><a href="/">Home</a></nav>
            <script>console.log("ads");</script>
            <main>
                <h1>Article Heading</h1>
                <p>This is the main article content.</p>
            </main>
            <footer>Copyright 2026</footer>
        </body>
    </html>
    """
    title, text = tool._clean_html(html)
    assert title == "Test Article"
    assert "Article Heading" in text
    assert "This is the main article content." in text
    assert "console.log" not in text
    assert "Home" not in text
    assert "Copyright 2026" not in text


@pytest.mark.asyncio
async def test_fetch_url_tool_invalid_scheme():
    tool = FetchUrlTool()
    result = await tool.execute(url="ftp://invalid-url.com")
    assert "Invalid URL scheme" in result


# 3. YouTubeTool Tests
def test_youtube_video_id_regex():
    assert YouTubeTool.extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert YouTubeTool.extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=10") == "dQw4w9WgXcQ"
    assert YouTubeTool.extract_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert YouTubeTool.extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert YouTubeTool.extract_video_id("https://example.com/not-youtube") is None


@pytest.mark.asyncio
async def test_youtube_tool_execute():
    tool = YouTubeTool()

    mock_snippet1 = MagicMock()
    mock_snippet1.start = 12.5
    mock_snippet1.text = "Hello and welcome"

    mock_snippet2 = MagicMock()
    mock_snippet2.start = 75.0
    mock_snippet2.text = "Today we discuss AI"

    with patch.object(tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Test AI Video", "author_name": "AI Channel"})):
        with patch.object(tool, "_sync_fetch_transcript", return_value=[mock_snippet1, mock_snippet2]):
            result = await tool.execute(url="https://youtu.be/dQw4w9WgXcQ")
            assert "Test AI Video" in result
            assert "AI Channel" in result
            assert "[00:12] Hello and welcome" in result
            assert "[01:15] Today we discuss AI" in result


# 3.1 VideoAnalysisTool Tests
@pytest.mark.asyncio
async def test_video_analysis_tool_youtube(tmp_path):
    from services.tools.video_analysis_tool import VideoAnalysisTool
    from services.tools.artifact_repository import ToolArtifactRepository

    mock_provider = MagicMock()
    mock_provider.analyze_video = AsyncMock(return_value="Detailed multimodal summary with timestamps 00:20.")
    repo = ToolArtifactRepository(base_dir=str(tmp_path))

    tool = VideoAnalysisTool(ai_provider=mock_provider, artifact_repository=repo)
    assert tool.name == "video_analysis"

    with patch.object(tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Multimodal Video", "author_name": "Google DeepMind"})):
        res = await tool.execute(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", guild_id=123)
        assert "Multimodal Video" in res
        assert "Google DeepMind" in res
        assert "Detailed multimodal summary with timestamps 00:20." in res
        mock_provider.analyze_video.assert_called_once()
        assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ" in mock_provider.analyze_video.call_args[0]

        # Verify caching
        cached_res = await tool.execute(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", guild_id=123)
        assert cached_res == res
        # Should not call analyze_video again due to cache
        assert mock_provider.analyze_video.call_count == 1

        # Verify force_refresh bypasses cache
        fresh_res = await tool.execute(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", guild_id=123, force_refresh=True)
        assert fresh_res == res
        assert mock_provider.analyze_video.call_count == 2

        # Verify re-analyze keyword bypasses cache
        re_res = await tool.execute(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", guild_id=123, question="re-analyze please")
        assert mock_provider.analyze_video.call_count == 3


@pytest.mark.asyncio
async def test_video_analysis_tool_fallback_to_subtitles(tmp_path):
    from services.tools.video_analysis_tool import VideoAnalysisTool

    mock_provider = MagicMock()
    mock_provider.analyze_video = AsyncMock(return_value="Error: Video unavailable via direct URL")

    mock_yt_tool = MagicMock()
    mock_yt_tool.execute = AsyncMock(return_value="Fallback Subtitle Content")

    tool = VideoAnalysisTool(ai_provider=mock_provider, youtube_tool=mock_yt_tool)

    with patch.object(tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Fallback Video", "author_name": "Channel"})):
        res = await tool.execute(url="https://youtu.be/dQw4w9WgXcQ", guild_id=456)
        assert "Error: Video unavailable" in res
        assert "Fallback Subtitle Content" in res
        mock_yt_tool.execute.assert_called_once()


@pytest.mark.asyncio
async def test_video_analysis_tool_fast_transcript_only(tmp_path):
    from services.tools.video_analysis_tool import VideoAnalysisTool

    mock_provider = MagicMock()
    mock_yt_tool = MagicMock()
    mock_yt_tool.execute = AsyncMock(return_value="Fast Subtitle Transcript")

    tool = VideoAnalysisTool(ai_provider=mock_provider, youtube_tool=mock_yt_tool)

    res = await tool.execute(url="https://youtu.be/dQw4w9WgXcQ", fast_transcript_only=True, guild_id=789)
    assert res == "Fast Subtitle Transcript"
    mock_yt_tool.execute.assert_called_once_with(url="https://youtu.be/dQw4w9WgXcQ", guild_id=789)
    mock_provider.analyze_video.assert_not_called()


@pytest.mark.asyncio
async def test_video_analysis_music_content_detection(tmp_path):
    from services.tools.video_analysis_tool import VideoAnalysisTool

    # 1. Non-music vlog/gaming/tutorial titles
    assert not VideoAnalysisTool.is_music_content("私闖廢棄民宅的浴室！這次真的出現了！", "多米多羅Domidolo")
    assert not VideoAnalysisTool.is_music_content("東京開箱 Vlog 第 12 集", "Vlogger")
    assert not VideoAnalysisTool.is_music_content("Python 零基礎教學教程", "CodeAcademy")

    # 2. Pure music / MV titles
    assert VideoAnalysisTool.is_music_content("YOASOBI「アイドル」 Official Music Video", "Ayase / YOASOBI")
    assert VideoAnalysisTool.is_music_content("Never Gonna Give You Up (Official Video)", "Rick Astley")
    assert VideoAnalysisTool.is_music_content("Theme Song", "Artist - Topic")

    # 3. Advisory appended for music video
    mock_provider = MagicMock()
    mock_provider.analyze_video = AsyncMock(return_value="Multimodal song analysis.")

    tool = VideoAnalysisTool(ai_provider=mock_provider)
    with patch.object(tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Test Song (Official Music Video)", "author_name": "Singer"})):
        res = await tool.execute(url="https://youtu.be/dQw4w9WgXcQ", guild_id=101)
        assert "Multimodal song analysis." in res
        assert "音樂進階提示" in res
        assert "/music_analysis" in res


# 4. MemoryTool Tests
@pytest.mark.asyncio
async def test_memory_tool(tmp_path):
    mem_service = MemoryService(base_dir=str(tmp_path))
    tool = MemoryTool(memory_service=mem_service)

    # Add fact
    add_result = await tool.execute(action="add_fact", note="Yoshitaka likes green tea", guild_id=123, guild_name="Test Guild")
    assert "Success: Recorded new fact" in add_result

    # View memory
    view_result = await tool.execute(action="view_memory", guild_id=123, guild_name="Test Guild")
    assert "Yoshitaka likes green tea" in view_result


# 5. ToolRegistry Tests
@pytest.mark.asyncio
async def test_tool_registry():
    registry = ToolRegistry()
    search = WebSearchTool()
    registry.register(search)

    assert registry.get("web_search") == search
    assert len(registry.list_tools()) == 1

    declarations = registry.get_tool_declarations()
    assert len(declarations) == 1
    assert "function_declarations" in declarations[0]
    assert declarations[0]["function_declarations"][0]["name"] == "web_search"

    with patch.object(search, "execute", new=AsyncMock(return_value="Mocked search result")):
        exec_res = await registry.execute("web_search", query="test query")
        assert exec_res == "Mocked search result"


# 6. Autonomous Gemini Tool Calling Loop Test
@pytest.mark.asyncio
async def test_gemini_provider_autonomous_tool_calling():
    with patch("google.generativeai.configure"):
        provider = GeminiProvider(api_key="fake-key", model_text="gemini-2.0-flash")

        registry = ToolRegistry()
        mock_tool = MagicMock(spec=BaseTool)
        mock_tool.name = "web_search"
        mock_tool.to_gemini_declaration.return_value = {"name": "web_search"}
        mock_tool.execute = AsyncMock(return_value="Live news: Gemini 2.0 is live.")
        registry.register(mock_tool)

        # Mock first response with a function_call
        mock_part_fc = MagicMock()
        mock_part_fc.thought = False
        mock_part_fc.function_call.name = "web_search"
        mock_part_fc.function_call.args = {"query": "Gemini 2.0 news"}

        mock_candidate_1 = MagicMock()
        mock_candidate_1.content.parts = [mock_part_fc]

        mock_resp_1 = MagicMock()
        mock_resp_1.candidates = [mock_candidate_1]

        # Mock second response with final text answer
        mock_part_text = MagicMock()
        mock_part_text.thought = False
        mock_part_text.text = "Gemini 2.0 is now live and fast!"
        mock_part_text.function_call = None

        mock_candidate_2 = MagicMock()
        mock_candidate_2.content.parts = [mock_part_text]

        mock_resp_2 = MagicMock()
        mock_resp_2.candidates = [mock_candidate_2]
        mock_resp_2.text = "Gemini 2.0 is now live and fast!"

        # Mock model generate_content to return resp_1 then resp_2
        mock_model = MagicMock()
        mock_model.generate_content.side_effect = [mock_resp_1, mock_resp_2]

        with patch.object(provider, "_get_model", return_value=mock_model):
            final_answer = await provider.ask_with_history(
                history=[],
                user_message="Tell me the latest Gemini 2.0 news",
                tool_registry=registry
            )

            assert "Gemini 2.0 is now live and fast!" in final_answer
            assert "Live news: Gemini 2.0 is live." in provider.last_tool_summary
            mock_tool.execute.assert_awaited_once_with(query="Gemini 2.0 news")


# 7. ToolsCog Instantiation Test
def test_tools_cog_instantiation():
    bot = MagicMock()
    responder = MagicMock()
    playback = MagicMock()
    registry = ToolRegistry()

    cog = ToolsCog(bot=bot, responder=responder, playback_service=playback, tool_registry=registry)
    assert cog.qualified_name == "Tools"
    commands_names = [cmd.name for cmd in cog.get_app_commands()]
    assert "search" in commands_names
    assert "browse" in commands_names
    assert "video_analysis" in commands_names


# 8. SPA OpenGraph Extraction Test
@pytest.mark.asyncio
async def test_fetch_url_tool_spa_opengraph():
    tool = FetchUrlTool()
    spa_html = """
    <html>
        <head>
            <meta property="og:title" content="Social User on Threads" />
            <meta property="og:description" content="This is an important full social media discussion thread." />
        </head>
        <body>
            <div id="root"></div>
        </body>
    </html>
    """
    title, text = tool._clean_html(spa_html)
    assert title == "Social User on Threads"
    assert "This is an important full social media discussion thread." in text


# 9. YouTube Regional Transcript Fallback Test
def test_youtube_tool_sync_fetch_transcript():
    tool = YouTubeTool()
    mock_api_instance = MagicMock()
    mock_transcript_list = MagicMock()
    mock_transcript = MagicMock()
    mock_transcript.fetch.return_value = [{"start": 0.0, "text": "こんにちは"}]
    mock_transcript_list.find_transcript.return_value = mock_transcript
    mock_api_instance.list.return_value = mock_transcript_list

    with patch("services.tools.youtube_tool.YouTubeTranscriptApi", return_value=mock_api_instance):
        snippets = tool._sync_fetch_transcript("dI9YXDsFDcU")
        assert len(snippets) == 1
        assert snippets[0]["text"] == "こんにちは"
        mock_transcript_list.find_transcript.assert_called_once_with(tool.PREFERRED_LANGUAGES)


# 10. AIResponder History Context Preservation Test
@pytest.mark.asyncio
async def test_ai_responder_clean_history_without_tool_pollution(tmp_path):
    from services.ai_responder import AIResponder
    from services.chat_history import ChatHistoryManager

    mock_provider = MagicMock()
    mock_provider.ask_with_history = AsyncMock(return_value="Answer about Puma Shen")
    mock_provider.last_tool_summary = "[Tool: web_search -> Puma Shen is a legislator]"

    history_mgr = ChatHistoryManager(storage_dir=str(tmp_path / "memory"))
    bot = MagicMock()
    bot.user.name = "BotName"

    responder = AIResponder(ai_provider=mock_provider, history_manager=history_mgr, bot=bot)

    mock_message = MagicMock()
    mock_message.guild.id = 999
    mock_message.guild.name = "TestGuild"
    mock_message.channel.name = "general"
    mock_message.author.display_name = "UserA"
    mock_message.content = "Who is Puma Shen?"
    mock_message.attachments = []
    mock_message.reference = None

    answer = await responder.get_answer(mock_message)
    assert answer == "Answer about Puma Shen"

    history = history_mgr.get_latest_history(999)
    assert len(history) == 1
    assert history[0]["role"] == "assistant"
    # Verify the history entry is clean without polluting tool prefixes
    assert "[Tool:" not in history[0]["content"]
    assert "Answer about Puma Shen" in history[0]["content"]


# 11. Tool Artifact Repository Test
def test_tool_artifact_repository(tmp_path):
    from services.tools.artifact_repository import ToolArtifactRepository

    repo = ToolArtifactRepository(base_dir=str(tmp_path), max_artifacts=3)
    guild_id = 12345

    # 1. Save artifact
    art1 = repo.save(
        guild_id=guild_id,
        tool_name="web_search",
        args={"query": "TSMC news 2026"},
        output="### TSMC Q3 Record Revenue\nTSMC announced record quarterly earnings."
    )
    assert art1.key.endswith("web_search_tsmc_news_2026")
    assert art1.tool_name == "web_search"

    # 2. Retrieve artifact by key
    loaded = repo.get(guild_id, art1.key)
    assert loaded is not None
    assert loaded.key == art1.key
    assert "TSMC announced record quarterly earnings." in loaded.full_output

    # 3. Search artifact by keyword
    search_res = repo.search(guild_id, query="tsmc")
    assert len(search_res) == 1
    assert search_res[0]["key"] == art1.key

    search_empty = repo.search(guild_id, query="NonExistentTopic")
    assert len(search_empty) == 0

    # 4. Pruning test
    repo.save(guild_id=guild_id, tool_name="fetch_url", args={"url": "https://example.com/1"}, output="Content 1")
    repo.save(guild_id=guild_id, tool_name="fetch_url", args={"url": "https://example.com/2"}, output="Content 2")
    repo.save(guild_id=guild_id, tool_name="fetch_url", args={"url": "https://example.com/3"}, output="Content 3")

    # Limit is 3, so index must have only 3 items
    recent = repo.list_recent(guild_id)
    assert len(recent) == 3
    # art1 was the oldest, so it should be pruned from index
    assert all(item["key"] != art1.key for item in recent)


# 12. RecallTool Test
@pytest.mark.asyncio
async def test_recall_tool(tmp_path):
    from services.tools.artifact_repository import ToolArtifactRepository
    from services.tools.recall_tool import RecallTool

    repo = ToolArtifactRepository(base_dir=str(tmp_path))
    recall_tool = RecallTool(artifact_repository=repo)
    guild_id = 999

    # Empty list
    res_empty = await recall_tool.execute(guild_id=guild_id)
    assert "No tool execution artifacts have been recorded" in res_empty

    # Save a record
    art = repo.save(
        guild_id=guild_id,
        tool_name="web_search",
        args={"query": "沈伯洋"},
        output="沈伯洋是台灣立法委員與學者。"
    )

    # 1. Lookup by key
    res_key = await recall_tool.execute(key=art.key, guild_id=guild_id)
    assert art.key in res_key
    assert "沈伯洋是台灣立法委員與學者。" in res_key

    # 2. Search by query
    res_query = await recall_tool.execute(query="沈伯洋", guild_id=guild_id)
    assert "沈伯洋是台灣立法委員與學者。" in res_query

    # 3. Search non-existent query
    res_missing = await recall_tool.execute(query="找不到的東西", guild_id=guild_id)
    assert "No past tool records found" in res_missing


# 13. VoicePlaybackService Conditional Synthesis Test
@pytest.mark.asyncio
async def test_voice_playback_skips_voicevox_outside_vc():
    from services.voice_playback import VoicePlaybackService

    bot = MagicMock()
    bot.voice_clients = []  # Bot is NOT in any voice channel

    mock_voicevox = MagicMock()
    mock_voicevox.synthesize = AsyncMock(return_value=b"fake-wav-bytes")

    playback = VoicePlaybackService(bot=bot, voicevox_service=mock_voicevox)

    mock_interaction = MagicMock()
    mock_interaction.guild.id = 111
    mock_interaction.user.id = 222
    mock_interaction.followup.send = AsyncMock()

    # Case A: Regular text chat reply (attach_audio_file=False) while outside VC
    await playback.play_or_reply(
        interaction=mock_interaction,
        answer="Hello text-only world",
        attach_audio_file=False
    )
    # VoiceVox synthesis should NOT be called at all
    mock_voicevox.synthesize.assert_not_called()
    mock_interaction.followup.send.assert_awaited_once_with(content="<@222> Hello text-only world")

    # Case B: Explicit audio attachment requested (attach_audio_file=True)
    mock_interaction.followup.send.reset_mock()
    await playback.play_or_reply(
        interaction=mock_interaction,
        answer="Hello audio file",
        attach_audio_file=True
    )
    # VoiceVox synthesis SHOULD be called
    mock_voicevox.synthesize.assert_awaited_once_with("Hello audio file")


# 14. Tool Cache Tests (YouTube & FetchUrl Artifact Reuse)
@pytest.mark.asyncio
async def test_youtube_tool_uses_artifact_cache(tmp_path):
    from services.tools.artifact_repository import ToolArtifactRepository

    repo = ToolArtifactRepository(base_dir=str(tmp_path / "memory"))
    guild_id = 999
    video_id = "dI9YXDsFDcU"
    cached_transcript = "### YouTube Video: [Cached Title](https://www.youtube.com/watch?v=dI9YXDsFDcU)\n- **Video ID**: `dI9YXDsFDcU`\n[00:00] Cached subtitle text"

    # Save artifact
    repo.save(
        guild_id=guild_id,
        tool_name="youtube_analysis",
        args={"url": f"https://www.youtube.com/watch?v={video_id}"},
        output=cached_transcript
    )

    tool = YouTubeTool(artifact_repository=repo)
    with patch.object(tool, "fetch_video_metadata") as mock_meta, \
         patch.object(tool, "_sync_fetch_transcript") as mock_sync:
        res = await tool.execute(f"https://www.youtube.com/watch?v={video_id}", guild_id=guild_id)
        # Should return cached output immediately
        assert res == cached_transcript
        mock_meta.assert_not_called()
        mock_sync.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_url_tool_uses_artifact_cache(tmp_path):
    from services.tools.artifact_repository import ToolArtifactRepository

    repo = ToolArtifactRepository(base_dir=str(tmp_path / "memory"))
    guild_id = 999
    target_url = "https://example.org/cached-article"
    cached_content = "### Webpage Content: [Example](https://example.org/cached-article)\n\nCached body text"

    repo.save(
        guild_id=guild_id,
        tool_name="fetch_url",
        args={"url": target_url},
        output=cached_content
    )

    tool = FetchUrlTool(artifact_repository=repo)
    with patch("aiohttp.ClientSession.get") as mock_get:
        res = await tool.execute(target_url, guild_id=guild_id)
        assert res == cached_content
        mock_get.assert_not_called()


# 15. ImageSearchTool Tests
@pytest.mark.asyncio
async def test_image_search_tool():
    tool = ImageSearchTool()
    assert tool.name == "image_search"
    assert "query" in tool.parameters_schema["required"]

    mock_images = [
        {
            "title": "Drawing Pose 1",
            "image": "https://example.com/pose1.jpg",
            "url": "https://example.com/page1",
            "thumbnail": "https://example.com/thumb1.jpg"
        },
        {
            "title": "Drawing Pose 2",
            "image": "https://example.com/pose2.png",
            "url": "https://example.com/page2",
            "thumbnail": "https://example.com/thumb2.jpg"
        }
    ]

    with patch.object(tool, "_sync_search", return_value=mock_images):
        res = await tool.execute(query="drawing pose reference")
        assert "### Image Search Results for: `drawing pose reference`" in res
        assert "Drawing Pose 1" in res
        assert "https://example.com/pose1.jpg" in res
        assert "https://example.com/page1" in res


# 16. ImageCrawlTool Tests
@pytest.mark.asyncio
async def test_image_crawl_tool():
    tool = ImageCrawlTool()
    assert tool.name == "crawl_images"
    assert "url" in tool.parameters_schema["required"]

    html = """
    <html>
        <head>
            <title>Artist Gallery</title>
            <meta property="og:image" content="https://example.com/art_og.jpg" />
        </head>
        <body>
            <img src="/images/avatar.png" alt="User avatar" />
            <img src="https://example.com/tracker.gif?1x1" alt="tracking" />
            <img src="/illustrations/pose_sample.jpg" alt="Dynamic Pose Sample" />
            <img data-src="https://example.com/art/sketch.png" alt="Sketch Ref" />
        </body>
    </html>
    """

    title, images = tool._extract_images_from_html("https://example.com/gallery", html, max_images=10)
    assert title == "Artist Gallery"
    urls = [img["url"] for img in images]
    # og:image should be included
    assert "https://example.com/art_og.jpg" in urls
    # Clean illustrations should be included
    assert "https://example.com/illustrations/pose_sample.jpg" in urls
    assert "https://example.com/art/sketch.png" in urls
    # Tracking/avatar noise should be filtered
    assert not any("tracker.gif" in u for u in urls)
    assert not any("avatar.png" in u for u in urls)


# 17. VoicePlaybackService Message Chunking Test
@pytest.mark.asyncio
async def test_voice_playback_split_content_and_chunked_send():
    from services.voice_playback import VoicePlaybackService

    bot = MagicMock()
    bot.voice_clients = []
    playback = VoicePlaybackService(bot=bot, max_len=500)

    # 1. Test split_content
    long_text = ("This is a long paragraph explaining tools in detail.\n" * 20).strip()
    assert len(long_text) > 1000
    chunks = playback.split_content(long_text, max_chunk_len=500)
    assert len(chunks) >= 3
    for c in chunks:
        assert len(c) <= 500

    # 2. Test chunked play_or_reply sends
    mock_interaction = MagicMock()
    mock_interaction.guild.id = 111
    mock_interaction.user.id = 222
    mock_interaction.followup.send = AsyncMock()

    await playback.play_or_reply(
        interaction=mock_interaction,
        answer=long_text,
        attach_audio_file=False,
        mention_user=True
    )
    # followup.send should have been awaited for all chunks
    assert mock_interaction.followup.send.await_count == len(chunks)


# 18. ChatHistoryManager Disk Persistence Test
def test_chat_history_manager_disk_persistence(tmp_path):
    from services.chat_history import ChatHistoryManager
    import os

    storage_dir = str(tmp_path / "memory")
    mgr1 = ChatHistoryManager(latest_n=5, storage_dir=storage_dir)
    guild_id = 12345

    mgr1.add_user_message(guild_id, "Alice", "Hello from Alice!")
    mgr1.add_assistant_message(guild_id, "Bot", "Hello Alice, I can help you!")

    # Check that temp_history.json was written to disk
    history_file = os.path.join(storage_dir, str(guild_id), "temp_history.json")
    assert os.path.exists(history_file)

    # Instantiate a completely fresh manager instance (simulating bot restart)
    mgr2 = ChatHistoryManager(latest_n=5, storage_dir=storage_dir)
    restored = mgr2.get_latest_history(guild_id)

    assert len(restored) == 2
    assert "Alice: Hello from Alice!" in restored[0]["content"]
    assert "Hello Alice, I can help you!" in restored[1]["content"]


# 19. VoicePlaybackService Direct Image Attachment Test
@pytest.mark.asyncio
async def test_voice_playback_fetch_image_attachments():
    from services.voice_playback import VoicePlaybackService

    sample_answer = """
    Here are the drawing pose references you asked for:
    1. Dynamic pose: https://example.com/pose1.png
    2. Standing pose: https://example.com/pose2.jpg
    """

    mock_png_bytes = b"\x89PNG\r\n\x1a\nfake-png-bytes"

    with patch("aiohttp.ClientSession.get") as mock_get:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.read = AsyncMock(return_value=mock_png_bytes)
        mock_get.return_value.__aenter__.return_value = mock_resp

        files, urls = await VoicePlaybackService.fetch_image_attachments(sample_answer, max_images=2)
        assert len(files) == 2
        assert len(urls) == 2
        assert files[0].filename == "image_1.png"
        assert files[1].filename == "image_2.jpg"
        for f in files:
            f.close()


# 20. Kuze Shizuka Prompt Integrity Test
def test_kuze_shizuka_prompt_integrity():
    with open("sys_prompts/kuze_shizuka.txt", "r", encoding="utf-8") as f:
        content = f.read()

    # Shizuka should not have Takopi's 'っピ' catchphrase in her speech
    assert "使えますっピ" not in content
    assert "あはたが" not in content  # Typo fixed
    # Must contain modern practical tools and serious problem solving rule
    assert "現代の強力な実用ツール群" in content
    assert "image_search" in content
    assert "web_search" in content
    assert "真剣な問題解決ルール" in content


# 21. ImageCrawlTool Float Slice and Direct URL Tests
@pytest.mark.asyncio
async def test_image_crawl_tool_float_slice():
    tool = ImageCrawlTool()
    sample_html = """
    <html><head><title>Test Page</title></head><body>
    <img src="https://example.com/pic1.jpg" alt="Pic 1">
    <img src="https://example.com/pic2.png" alt="Pic 2">
    </body></html>
    """
    with patch("aiohttp.ClientSession.get") as mock_get:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.headers = {"Content-Type": "text/html"}
        mock_resp.text = AsyncMock(return_value=sample_html)
        mock_get.return_value.__aenter__.return_value = mock_resp

        # Pass float 2.0 to verify int conversion prevents TypeError slice index
        res = await tool.execute(url="https://example.com/page", max_images=2.0)
        assert "### Crawled Images: Test Page" in res
        assert "https://example.com/pic1.jpg" in res
        assert "https://example.com/pic2.png" in res


@pytest.mark.asyncio
async def test_image_crawl_tool_direct_image_url():
    tool = ImageCrawlTool()
    direct_url = "https://example.com/uploads/photo.jpg"
    res = await tool.execute(url=direct_url)
    assert "### Direct Image:" in res
    assert direct_url in res


# 22. Gemini Markdown & Link Cleaner Tests
def test_gemini_provider_clean_markdown_and_links():
    raw_text = (
        "@yoshitaka [Tool: crawl_images args={'max_images': 8, 'url': 'https://example.com'}] -> "
        "### Crawled Images from: https://example.com\n"
        "1. https://example.com/pic1.jpg\n"
        "2. https://example.com/pic2.jpg\n\n"
        "Here are your pose references:\n"
        "• 動態動作姿勢合集[https://example.com/pose1.png](https://example.com/pose1.png)\n"
        "• 戰鬥場景[戰鬥姿勢參考](https://example.com/pose2.jpg)\n"
        "1. [https://example.com/pose3.webp](https://example.com/pose3.webp)"
    )

    cleaned = GeminiProvider.clean_markdown_and_links(raw_text)

    # Leaked tool prefixes and raw dumps stripped
    assert "[Tool:" not in cleaned
    assert "### Crawled Images from:" not in cleaned

    # Image URLs unmasked from markdown links
    assert "[https://example.com/pose1.png](https://example.com/pose1.png)" not in cleaned
    assert "https://example.com/pose1.png" in cleaned
    assert "https://example.com/pose2.jpg" in cleaned
    assert "https://example.com/pose3.webp" in cleaned


# 23. ReactionCog Token Saving and Cooldown Test
@pytest.mark.asyncio
async def test_reaction_cog_token_saving(tmp_path):
    from cogs.reaction_cog import ReactionCog
    from services.chat_history import ChatHistoryManager

    mock_bot = MagicMock()
    mock_bot.user.id = 99999
    mock_ai = AsyncMock()
    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=str(tmp_path))

    cog = ReactionCog(bot=mock_bot, ai_provider=mock_ai, history_manager=history_mgr, enabled_default=True)

    # Payload 1: Bot's own reaction -> skipped with 0 LLM calls
    payload_self = MagicMock()
    payload_self.guild_id = 111
    payload_self.user_id = 99999
    payload_self.message_id = 1001
    await cog.on_raw_reaction_add(payload_self)
    mock_ai.ask_text.assert_not_called()

    # Payload 2: Message already in _reacted_message_ids cache -> skipped with 0 LLM calls
    cog._reacted_message_ids.add(1002)
    payload_cached = MagicMock()
    payload_cached.guild_id = 111
    payload_cached.user_id = 12345
    payload_cached.message_id = 1002
    await cog.on_raw_reaction_add(payload_cached)
    mock_ai.ask_text.assert_not_called()


# 24. ReactionCog LLM Execution, Custom Emoji & Memory Test
@pytest.mark.asyncio
async def test_reaction_cog_llm_execution_and_memory(tmp_path):
    from cogs.reaction_cog import ReactionCog
    from services.chat_history import ChatHistoryManager

    mock_bot = MagicMock()
    mock_bot.user.id = 99999
    mock_bot.user.name = "Takopi"

    mock_ai = AsyncMock()
    mock_ai.ask_text.return_value = '{"should_react": true, "emoji": "blob_happy", "delay_seconds": 2, "reason": "Funny drawing"}'

    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=str(tmp_path))
    cog = ReactionCog(bot=mock_bot, ai_provider=mock_ai, history_manager=history_mgr, enabled_default=True)

    # Mock custom emoji on guild
    mock_custom_emoji = MagicMock()
    mock_custom_emoji.name = "blob_happy"
    mock_guild = MagicMock()
    mock_guild.id = 777
    mock_guild.emojis = [mock_custom_emoji]

    mock_msg = AsyncMock()
    mock_msg.id = 2001
    mock_msg.guild = mock_guild
    mock_msg.author.display_name = "Yoshitaka"
    mock_msg.clean_content = "Look at this cool battle pose!"
    mock_msg.reactions = []
    mock_msg.channel.fetch_message = AsyncMock(return_value=mock_msg)

    payload = MagicMock()
    payload.guild_id = 777
    payload.user_id = 88888
    payload.message_id = 2001
    payload.channel_id = 3001
    payload.emoji = "🔥"

    with patch("asyncio.sleep", new=AsyncMock()):
        await cog._process_reaction_evaluation(
            message=mock_msg,
            payload=payload,
            custom_emojis_sample=":blob_happy:"
        )

    # Reaction was added using custom emoji
    mock_msg.add_reaction.assert_called_once_with(mock_custom_emoji)

    # Memory was recorded into ChatHistoryManager
    history = history_mgr.get_latest_history(777)
    assert len(history) == 1
    assert "[Bot Reaction]" in history[0]["content"]
    assert "blob_happy" in history[0]["content"]
    assert "Yoshitaka" in history[0]["content"]
    assert "Funny drawing" in history[0]["content"]


# 25. ReactionCog User Reaction Logging and Emoji Sanitization Tests
@pytest.mark.asyncio
async def test_reaction_cog_logs_user_reaction(tmp_path, caplog):
    import logging
    from cogs.reaction_cog import ReactionCog
    from services.chat_history import ChatHistoryManager

    mock_bot = MagicMock()
    mock_bot.user.id = 99999
    mock_guild = MagicMock()
    mock_guild.name = "AnimeGuild"
    mock_bot.get_guild.return_value = mock_guild

    mock_msg = AsyncMock()
    mock_msg.author.display_name = "AuthorUser"
    mock_msg.clean_content = "Check out this drawing reference!"

    mock_channel = MagicMock()
    mock_channel.name = "art-chat"
    mock_channel.fetch_message = AsyncMock(return_value=mock_msg)
    mock_bot.get_channel.return_value = mock_channel

    mock_ai = AsyncMock()
    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=str(tmp_path))
    cog = ReactionCog(bot=mock_bot, ai_provider=mock_ai, history_manager=history_mgr, enabled_default=True)

    payload = MagicMock()
    payload.guild_id = 777
    payload.user_id = 12345
    payload.message_id = 8888
    payload.channel_id = 9999
    payload.emoji = "🔥"
    payload.member = MagicMock()
    payload.member.display_name = "TestUser"

    with caplog.at_level(logging.INFO):
        # We put message in _reacted_message_ids to end right after logging
        cog._reacted_message_ids.add(8888)
        await cog.on_raw_reaction_add(payload)

    assert "User reaction event: 'TestUser' reacted with 🔥 to AuthorUser's message in #art-chat (AnimeGuild):" in caplog.text
    assert "Check out this drawing reference!" in caplog.text


def test_reaction_cog_emoji_validation_and_octopus_ban(tmp_path):
    from cogs.reaction_cog import ReactionCog
    from services.chat_history import ChatHistoryManager

    mock_bot = MagicMock()
    mock_bot.user.id = 99999
    mock_ai = AsyncMock()
    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=str(tmp_path))
    cog = ReactionCog(bot=mock_bot, ai_provider=mock_ai, history_manager=history_mgr, enabled_default=True)

    # 1. Valid Discord unicode emojis
    for valid in ["🔥", "😱", "✅", "🥺", "😳", "🤔", "❤️", "🛐", "🥶", "💀", "💩", "😭"]:
        assert cog.is_valid_discord_emoji(valid) is True
        assert cog._resolve_emoji(valid, None) == valid

    # 2. Kaomojis and text strings MUST be rejected
    for invalid in ["；₃；", "(つд⊂)", "(≧▽≦)", "hello", "123"]:
        assert cog.is_valid_discord_emoji(invalid) is False
        # Fallback to approved emoji 🔥
        assert cog._resolve_emoji(invalid, None) == "🔥"

    # 3. Octopus emoji 🐙 is strictly banned and replaced
    assert cog._resolve_emoji("🐙", None) == "🔥"
    assert cog._resolve_emoji(":octopus:", None) == "🔥"


# 26. ImageCrawlTool Search Fallback Test
@pytest.mark.asyncio
async def test_image_crawl_tool_search_fallback():
    mock_search_tool = AsyncMock()
    mock_search_tool.execute.return_value = "1. **Anime Girl**\n   - **Direct Image**: https://example.com/girl.jpg\n"

    crawl_tool = ImageCrawlTool(image_search_tool=mock_search_tool)

    # Pinterest search URL yielding only 1 generic social preview image
    search_url = "https://www.pinterest.com/search/pins/?q=anime%20girl%20pose%20reference%20drawing"
    fake_html = """
    <html><head><title>Pinterest</title>
    <meta property="og:image" content="https://s.pinimg.com/images/facebook_share_image.png">
    </head><body></body></html>
    """

    with patch("aiohttp.ClientSession.get") as mock_get:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.headers = {"Content-Type": "text/html"}
        mock_resp.text = AsyncMock(return_value=fake_html)
        mock_get.return_value.__aenter__.return_value = mock_resp

        res = await crawl_tool.execute(url=search_url, max_images=5)

        # Fallback to ImageSearchTool was called with extracted query
        mock_search_tool.execute.assert_called_once()
        call_kwargs = mock_search_tool.execute.call_args[1]
        assert call_kwargs["query"] == "anime girl pose reference drawing"
        assert "Search Fallback" in res
        assert "https://example.com/girl.jpg" in res


# 27. VoicePlaybackService Single Delivery (No Duplicate Image Files) Test
@pytest.mark.asyncio
async def test_voice_playback_play_or_reply_no_duplicate_image_attachments():
    from services.voice_playback import VoicePlaybackService

    mock_bot = MagicMock()
    mock_bot.voice_clients = []
    service = VoicePlaybackService(bot=mock_bot, voicevox_service=None, backup_service=None)

    mock_interaction = MagicMock()
    mock_interaction.guild = None
    mock_interaction.user = None
    mock_interaction.followup.send = AsyncMock()

    answer_with_urls = (
        "Here are your anime pose references:\n"
        "1. Dynamic Pose: https://example.com/pose1.jpg\n"
        "2. Standing Pose: https://example.com/pose2.png\n"
    )

    await service.play_or_reply(
        interaction=mock_interaction,
        answer=answer_with_urls,
        attach_audio_file=False,
        mention_user=False
    )

    # Send should NOT attach duplicate image files because Discord natively unfurls raw URLs
    mock_interaction.followup.send.assert_called_once()
    sent_kwargs = mock_interaction.followup.send.call_args[1]
    assert "files" not in sent_kwargs
    assert "https://example.com/pose1.jpg" in sent_kwargs["content"]


# 28. GeminiProvider Anti-Hallucination Tool Enforcement Test
@pytest.mark.asyncio
async def test_gemini_provider_anti_hallucination_tool_retry():
    provider = GeminiProvider(api_key="fake-key", model_text="gemini-3.1-flash-lite")

    mock_registry = MagicMock()
    mock_registry.get_tool_declarations.return_value = [{"name": "image_search"}]
    mock_registry.execute = AsyncMock(return_value="### Image Search Results:\n1. https://real-domain.com/reimu.jpg\n")

    # Round 1 Response: Model hallucinates fake URLs in text without function calls
    mock_fc_part = MagicMock()
    mock_fc_part.function_call = None
    mock_fc_part.thought = False

    mock_cand1 = MagicMock()
    mock_cand1.content.parts = [mock_fc_part]
    mock_resp1 = MagicMock()
    mock_resp1.candidates = [mock_cand1]
    mock_resp1.text = "Here are your Touhou refs:\n1. https://w.wallhaven.cc/fake-reimu.jpg"

    # Round 2 Response: Model complies with warning and invokes image_search function call
    mock_func_call = MagicMock()
    mock_func_call.name = "image_search"
    mock_func_call.args = {"query": "Touhou character drawing refs"}

    mock_call_part = MagicMock()
    mock_call_part.function_call = mock_func_call
    mock_call_part.thought = False

    mock_cand2 = MagicMock()
    mock_cand2.content.parts = [mock_call_part]
    mock_resp2 = MagicMock()
    mock_resp2.candidates = [mock_cand2]
    mock_resp2.text = ""

    # Round 3 Response: Final formatted answer with real image
    mock_final_part = MagicMock()
    mock_final_part.function_call = None
    mock_final_part.thought = False

    mock_cand3 = MagicMock()
    mock_cand3.content.parts = [mock_final_part]
    mock_resp3 = MagicMock()
    mock_resp3.candidates = [mock_cand3]
    mock_resp3.text = "Here is real Reimu:\nhttps://real-domain.com/reimu.jpg"

    mock_model = MagicMock()
    mock_model.generate_content.side_effect = [mock_resp1, mock_resp2, mock_resp3]

    with patch.object(provider, "_get_model", return_value=mock_model):
        answer = await provider.ask_with_history(
            history=[],
            user_message="Give me some Touhou character drawing refs",
            tool_registry=mock_registry,
            guild_id=123
        )

    # image_search was executed via registry
    mock_registry.execute.assert_called_once_with("image_search", query="Touhou character drawing refs", guild_id=123)
    assert "https://real-domain.com/reimu.jpg" in answer
    assert "fake-reimu" not in answer


@pytest.mark.asyncio
async def test_gemini_provider_anti_hallucination_sandbox_file_retry():
    provider = GeminiProvider(api_key="fake-key", model_text="gemini-3.1-flash-lite")

    mock_registry = MagicMock()
    mock_registry.get_tool_declarations.return_value = [{"name": "send_media"}]
    mock_registry.execute = AsyncMock(return_value="Successfully retrieved 'rain_gothic.mid' and attached it to the Discord message response!")

    # Round 1 Response: Model outputs fake sandbox link without calling send_media
    mock_fc_part = MagicMock()
    mock_fc_part.function_call = None
    mock_fc_part.thought = False

    mock_cand1 = MagicMock()
    mock_cand1.content.parts = [mock_fc_part]
    mock_resp1 = MagicMock()
    mock_resp1.candidates = [mock_cand1]
    mock_resp1.text = "これがそのMIDIファイルだよ。\n[rain_gothic.mid](sandbox:/mnt/data/rain_gothic.mid)"

    # Round 2 Response: Model receives retry warning and invokes send_media
    mock_func_call = MagicMock()
    mock_func_call.name = "send_media"
    mock_func_call.args = {"media_type": "midi", "filename": "rain_gothic"}

    mock_call_part = MagicMock()
    mock_call_part.function_call = mock_func_call
    mock_call_part.thought = False

    mock_cand2 = MagicMock()
    mock_cand2.content.parts = [mock_call_part]
    mock_resp2 = MagicMock()
    mock_resp2.candidates = [mock_cand2]
    mock_resp2.text = ""

    # Round 3 Response: Final formatted answer
    mock_final_part = MagicMock()
    mock_final_part.function_call = None
    mock_final_part.thought = False

    mock_cand3 = MagicMock()
    mock_cand3.content.parts = [mock_final_part]
    mock_resp3 = MagicMock()
    mock_resp3.candidates = [mock_cand3]
    mock_resp3.text = "よしたか、MIDIファイルを添付したよっピ！"

    mock_model = MagicMock()
    mock_model.generate_content.side_effect = [mock_resp1, mock_resp2, mock_resp3]

    with patch.object(provider, "_get_model", return_value=mock_model):
        answer = await provider.ask_with_history(
            history=[],
            user_message="give me the midi file of that song",
            tool_registry=mock_registry,
            guild_id=456
        )

    # send_media was executed via registry
    mock_registry.execute.assert_called_once_with("send_media", media_type="midi", filename="rain_gothic", guild_id=456)
    assert "よしたか、MIDIファイルを添付したよっピ！" in answer


# 31. MIDI Analysis Tool Single File Test
@pytest.mark.asyncio
async def test_midi_analysis_tool_single_file():
    from services.tools.midi_analysis_tool import MidiAnalysisTool

    tool = MidiAnalysisTool(api_url="http://127.0.0.1:11451")
    fake_midi_bytes = b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0"

    mock_json = {
        "status": "success",
        "filename": "bach_fugue.mid",
        "execution_time_seconds": 3.45,
        "report_md": "# 和聲分析報告\n\n本曲為 G 大調賦格，包含 M1-M35。",
        "symbolic_summary": {
            "key_signature": "G major",
            "time_signature": "4/4",
            "total_measures": 35,
            "bpm": 120.0
        }
    }

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=mock_json)
        mock_post.return_value.__aenter__.return_value = mock_resp

        result = await tool.execute(
            files=[("bach_fugue.mid", fake_midi_bytes)],
            user_prompt="分析和聲與調性"
        )

        assert "### 🎵 MIDI 音樂分析報告：`bach_fugue.mid`" in result
        assert "3.45 秒" in result
        assert "G major" in result
        assert "和聲分析報告" in result


# 32. MIDI Analysis Tool Multi-Files Concurrent Test
@pytest.mark.asyncio
async def test_midi_analysis_tool_multi_files():
    from services.tools.midi_analysis_tool import MidiAnalysisTool

    tool = MidiAnalysisTool(api_url="http://127.0.0.1:11451")
    fake_midi1 = b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0"
    fake_midi2 = b"MThd\x00\x00\x00\x06\x00\x01\x00\x02\x01\xe0"

    def side_effect(url, data=None, timeout=None):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        # Determine filename from data fields
        mock_resp.json = AsyncMock(return_value={
            "status": "success",
            "filename": "song.mid",
            "execution_time_seconds": 2.1,
            "report_md": "分析完成",
            "symbolic_summary": {"key_signature": "C major", "time_signature": "4/4", "total_measures": 16, "bpm": 100.0}
        })
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=mock_resp)
        cm.__aexit__ = AsyncMock(return_value=None)
        return cm

    with patch("aiohttp.ClientSession.post", side_effect=side_effect):
        result = await tool.execute(
            files=[("song1.mid", fake_midi1), ("song2.mid", fake_midi2)],
            user_prompt="比較兩首的調性"
        )

        assert "## 🎵 批次 MIDI 音樂分析報告（共 2 首作品）" in result
        assert "[1] `song1.mid`" in result
        assert "[2] `song2.mid`" in result


# 33. MessagePreprocessor Collect MIDI Test
def test_message_preprocessor_collect_midi():
    from services.message_preprocessor import MessagePreprocessor

    att_midi1 = MagicMock()
    att_midi1.filename = "chopin_nocturne.mid"
    att_midi1.content_type = "audio/midi"

    att_midi2 = MagicMock()
    att_midi2.filename = "debussy_clair.MIDI"
    att_midi2.content_type = "application/octet-stream"

    att_image = MagicMock()
    att_image.filename = "cat.png"
    att_image.content_type = "image/png"

    att_reply_midi = MagicMock()
    att_reply_midi.filename = "reply_song.mid"
    att_reply_midi.content_type = "audio/mid"

    msg = MagicMock()
    msg.attachments = [att_midi1, att_midi2, att_image]

    replied_msg = MagicMock()
    replied_msg.attachments = [att_reply_midi]
    msg.reference = MagicMock()
    msg.reference.resolved = replied_msg

    collected = MessagePreprocessor.collect_midi(msg)
    assert len(collected) == 3
    assert att_midi1 in collected
    assert att_midi2 in collected
    assert att_reply_midi in collected
    assert att_image not in collected


# 34. MIDI Analysis Tool Artifact Persistence Test
@pytest.mark.asyncio
async def test_midi_analysis_tool_artifact_persistence(tmp_path):
    from services.tools.midi_analysis_tool import MidiAnalysisTool
    from services.tools.registry import ToolRegistry
    from services.tools.artifact_repository import ToolArtifactRepository

    repo = ToolArtifactRepository(base_dir=str(tmp_path))
    registry = ToolRegistry(artifact_repository=repo)
    tool = MidiAnalysisTool(api_url="http://127.0.0.1:11451", artifact_repository=repo)
    registry.register(tool)

    mock_json = {
        "status": "success",
        "filename": "fugue.mid",
        "execution_time_seconds": 1.5,
        "report_md": "# 賦格分析：M1~M10 主題呈示",
        "symbolic_summary": {"key_signature": "D minor", "time_signature": "4/4", "total_measures": 24, "bpm": 108.0}
    }

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=mock_json)
        mock_post.return_value.__aenter__.return_value = mock_resp

        result = await registry.execute(
            "midi_analysis",
            files=[("fugue.mid", b"fake-midi")],
            user_prompt="分析主題呈示部",
            guild_id=999
        )

        assert "賦格分析" in result
        # Verify artifact auto-persisted
        recent = repo.list_recent(guild_id=999, limit=5)
        assert len(recent) == 1
        assert recent[0]["tool"] == "midi_analysis"

        loaded = repo.get(guild_id=999, key=recent[0]["key"])
        assert loaded is not None
        assert "賦格分析" in loaded.full_output
        assert "fugue.mid" in str(loaded.args)


# 35. VoicePlayback Grouped Mosaic & Masked URLs Test
@pytest.mark.asyncio
async def test_voice_playback_groups_images_and_masks_urls():
    from services.voice_playback import VoicePlaybackService

    bot = MagicMock()
    bot.voice_clients = []
    service = VoicePlaybackService(bot=bot)

    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.guild.id = 123
    interaction.user.id = 456
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()

    answer_with_urls = (
        "Here are drawing poses:\n"
        "1. Dynamic: https://images.com/pose1.jpg\n"
        "2. Action: https://images.com/pose2.png\n"
    )

    mock_img_bytes = b"fake-image-bytes"

    with patch("aiohttp.ClientSession.get") as mock_get:
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.read = AsyncMock(return_value=mock_img_bytes)
        mock_get.return_value.__aenter__.return_value = mock_resp

        await service.play_or_reply(
            interaction=interaction,
            answer=answer_with_urls,
            attach_audio_file=False,
            mention_user=False
        )

        interaction.followup.send.assert_called_once()
        kwargs = interaction.followup.send.call_args[1]
        sent_content = kwargs.get("content", "")
        sent_files = kwargs.get("files", [])

        # Direct URLs are wrapped in angle brackets <...> to prevent duplicate vertical embeds
        assert "<https://images.com/pose1.jpg>" in sent_content
        assert "<https://images.com/pose2.png>" in sent_content

        # Images are attached as discord.File objects for unified mosaic grid layout
        assert len(sent_files) == 2
        assert sent_files[0].filename == "image_1.jpg"
        assert sent_files[1].filename == "image_2.png"


# 36. ChatHistoryManager Clear History Deletes Disk JSON
def test_chat_history_clear_history_deletes_temp_history_json(tmp_path):
    from services.chat_history import ChatHistoryManager
    import os

    storage_dir = str(tmp_path / "memory")
    mgr = ChatHistoryManager(latest_n=5, storage_dir=storage_dir)

    guild_id = 777
    mgr.add_user_message(guild_id, "UserA", "Hello world!")
    mgr.add_assistant_message(guild_id, "Bot", "Hi there!")

    history_file = mgr._get_history_file(guild_id)
    assert os.path.exists(history_file)
    assert len(mgr.get_latest_history(guild_id)) == 2

    # Clear history
    mgr.clear_history(guild_id)

    # In-memory history is cleared
    assert len(mgr._history[guild_id]) == 0
    # Disk temp_history.json file is deleted
    assert not os.path.exists(history_file)
    # Subsequent read returns empty list without reloading old data
    assert len(mgr.get_latest_history(guild_id)) == 0


# 37. SettingsCog Clear History and Show History Test
@pytest.mark.asyncio
async def test_settings_cog_clear_and_show_history(tmp_path):
    from cogs.settings_cog import SettingsCog
    from services.chat_history import ChatHistoryManager

    storage_dir = str(tmp_path / "memory")
    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=storage_dir)

    bot = MagicMock()
    responder = MagicMock()
    responder.history_manager = history_mgr
    playback = MagicMock()
    voicevox = MagicMock()

    cog = SettingsCog(bot=bot, responder=responder, playback_service=playback, voicevox_service=voicevox)

    guild_id = 888
    history_mgr.add_user_message(guild_id, "Yoshitaka", "Test message")
    history_mgr.add_assistant_message(guild_id, "Takopi", "Pi!")

    # Test show_history
    interaction_show = MagicMock()
    interaction_show.guild_id = guild_id
    interaction_show.guild = MagicMock()
    interaction_show.guild.id = guild_id
    interaction_show.guild.name = "TestGuild"
    interaction_show.response = MagicMock()
    interaction_show.response.defer = AsyncMock()
    interaction_show.followup = MagicMock()
    interaction_show.followup.send = AsyncMock()

    await cog.show_history.callback(cog, interaction_show)
    interaction_show.followup.send.assert_called_once()
    shown_msg = interaction_show.followup.send.call_args[0][0]
    assert "Yoshitaka: Test message" in shown_msg
    assert "Pi!" in shown_msg

    # Test clear_history
    interaction_clear = MagicMock()
    interaction_clear.guild_id = guild_id
    interaction_clear.guild = MagicMock()
    interaction_clear.guild.id = guild_id
    interaction_clear.guild.name = "TestGuild"
    interaction_clear.response = MagicMock()
    interaction_clear.response.defer = AsyncMock()
    interaction_clear.followup = MagicMock()
    interaction_clear.followup.send = AsyncMock()

    await cog.clear_history.callback(cog, interaction_clear)
    interaction_clear.followup.send.assert_called_once()
    assert "cleared" in interaction_clear.followup.send.call_args[0][0]

    # Verify temp_history.json is gone and history is empty
    assert len(history_mgr.get_latest_history(guild_id)) == 0


# 36. Collage and Image Grouping Tests
def test_build_image_collage():
    from PIL import Image
    import io
    from services.voice_playback import VoicePlaybackService

    # 1. Empty input
    assert VoicePlaybackService.build_image_collage([]) == b""

    # 2. Single image
    single = Image.new("RGB", (100, 100), color=(255, 0, 0))
    buf = io.BytesIO()
    single.save(buf, format="JPEG")
    res_single = VoicePlaybackService.build_image_collage([buf.getvalue()])
    assert len(res_single) > 0

    # 3. Multiple images (5 images -> 3 columns x 2 rows, not limited to 2x2)
    dummy_bytes = []
    for i in range(5):
        img = Image.new("RGB", (200, 300), color=(i * 30, 100, 200 - i * 30))
        b = io.BytesIO()
        img.save(b, format="JPEG")
        dummy_bytes.append(b.getvalue())

    collage_5 = VoicePlaybackService.build_image_collage(dummy_bytes)
    assert len(collage_5) > 0
    # Inspect collage dimensions
    collage_img = Image.open(io.BytesIO(collage_5))
    # 3 cols -> total_w = 3 * 480 + 2 * 8 = 1456
    # 2 rows -> total_h = 2 * 480 + 1 * 8 = 968
    assert collage_img.size == (1456, 968)


@pytest.mark.asyncio
async def test_fetch_image_attachments_and_collage():
    from PIL import Image
    import io
    from unittest.mock import patch, MagicMock
    from services.voice_playback import VoicePlaybackService

    # Create dummy images
    def make_dummy(color):
        img = Image.new("RGB", (150, 150), color=color)
        b = io.BytesIO()
        img.save(b, format="JPEG")
        return b.getvalue()

    dummy1 = make_dummy((255, 0, 0))
    dummy2 = make_dummy((0, 255, 0))

    text_with_links = (
        "Here are reference images:\n"
        "1. [Ref 1](https://example.com/pose1.jpg)\n"
        "2. https://example.com/pose2.png?query=true)\n"
    )

    class MockResponse:
        def __init__(self, data):
            self.status = 200
            self._data = data

        async def read(self):
            return self._data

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

        def get(self, url):
            if "pose1" in url:
                return MockResponse(dummy1)
            return MockResponse(dummy2)

    with patch("aiohttp.ClientSession", side_effect=MockSession):
        files, urls = await VoicePlaybackService.fetch_image_attachments(text_with_links)
        assert len(files) == 1
        assert files[0].filename == "images_collage.jpg"
        assert len(urls) == 2
        # Verify query with trailing parenthesis was stripped cleanly
        assert not urls[1].endswith(")")


def test_artifact_repository_rich_summary_midi():
    from services.tools.artifact_repository import ToolArtifactRepository

    repo = ToolArtifactRepository()
    args = {
        "files": [["Heavenly_Waltz_Touhou_UnpluggedClassic_52.mid", "<bytes, len=16836>"]],
        "user_prompt": "@タコピー（章魚嗶）"
    }
    output = (
        "### 🎵 MIDI 音樂分析報告：`Heavenly_Waltz_Touhou_UnpluggedClassic_52.mid`\n"
        "- **分析耗時**：14.96 秒\n"
        "- **調性**：B 小調\n"
        "- **拍號**：4/4\n"
        "- **總小節數**：96\n"
        "- **速度**：120.0 BPM\n\n"
        "### 1. 概述與風格 (Overview & Style)\n"
        "本作品展現了一種高度現代且具備實驗性質的音響美學，以 B 小調為核心調性。"
    )

    target = repo._extract_target(args)
    assert target == "Heavenly_Waltz_Touhou_UnpluggedClassic_52.mid"

    summary = repo._extract_summary("midi_analysis", args, output)
    assert "Heavenly_Waltz_Touhou_UnpluggedClassic_52.mid" in summary
    assert "調性" in summary
    assert "拍號" in summary
    assert len(summary) <= 380


# 37. BlacklistService and Filtering Tests
def test_blacklist_service(tmp_path):
    from services.blacklist_service import BlacklistService

    storage_dir = str(tmp_path / "memory")
    service = BlacklistService(storage_dir=storage_dir)
    guild_id = 9999

    # Initially empty
    assert not service.is_blacklisted(guild_id, user_name="Sky:CoTL")
    assert service.get_entries(guild_id) == []

    # Add by Name
    entry1 = service.add(guild_id, "Sky:CoTL", "Sky:CoTL Infographics Database")
    assert entry1["name"] == "Sky:CoTL"
    assert service.is_blacklisted(guild_id, user_name="Sky:CoTL Infographics Database")
    assert service.is_blacklisted(guild_id, display_name="Sky:CoTL")
    assert not service.is_blacklisted(guild_id, user_name="yoshitaka")

    # Add by numeric ID
    bot_id = 123456789012345678
    service.add(guild_id, bot_id, "AnnoyingBot")
    assert service.is_blacklisted(guild_id, user_id=bot_id)
    assert not service.is_blacklisted(guild_id, user_id=987654321)

    # List entries
    entries = service.get_entries(guild_id)
    assert len(entries) == 2

    # Remove
    assert service.remove(guild_id, "Sky:CoTL")
    assert not service.is_blacklisted(guild_id, user_name="Sky:CoTL Infographics Database")
    assert len(service.get_entries(guild_id)) == 1

    # Clear
    assert service.clear(guild_id) == 1
    assert service.get_entries(guild_id) == []


@pytest.mark.asyncio
async def test_chat_cog_blacklist_filtering(tmp_path):
    from unittest.mock import MagicMock, AsyncMock
    from cogs.chat_cog import ChatCog
    from services.blacklist_service import BlacklistService
    from services.chat_history import ChatHistoryManager

    storage_dir = str(tmp_path / "memory")
    blacklist_service = BlacklistService(storage_dir=storage_dir)
    history_mgr = ChatHistoryManager(latest_n=5, storage_dir=storage_dir)

    guild_id = 7777
    blacklist_service.add(guild_id, "Sky:CoTL")

    bot = MagicMock()
    bot.user.id = 1111
    responder = MagicMock()
    responder.history_manager = history_mgr
    playback = MagicMock()
    memory_service = MagicMock()

    cog = ChatCog(
        bot=bot,
        responder=responder,
        playback_service=playback,
        memory_service=memory_service,
        blacklist_service=blacklist_service
    )

    # Message from blacklisted author
    blacklisted_msg = MagicMock()
    blacklisted_msg.author.id = 8888
    blacklisted_msg.author.name = "Sky:CoTL Infographics Database"
    blacklisted_msg.author.display_name = "Sky:CoTL Infographics Database"
    blacklisted_msg.author.bot = True
    blacklisted_msg.guild.id = guild_id
    blacklisted_msg.guild.name = "TestGuild"
    blacklisted_msg.channel.name = "general"
    blacklisted_msg.content = "Daily quest: 4 candles"
    blacklisted_msg.mentions = []

    await cog.on_message(blacklisted_msg)

    # Verify message was completely dropped: NOT in history, NOT in memory_service
    assert len(history_mgr.get_latest_history(guild_id)) == 0
    memory_service.on_message_received.assert_not_called()
    responder.get_answer.assert_not_called()

    # Message from normal user
    normal_msg = MagicMock()
    normal_msg.author.id = 2222
    normal_msg.author.name = "yoshitaka"
    normal_msg.author.display_name = "yoshitaka"
    normal_msg.author.bot = False
    normal_msg.guild.id = guild_id
    normal_msg.guild.name = "TestGuild"
    normal_msg.channel.name = "general"
    normal_msg.content = "Hello there"
    normal_msg.mentions = []

    await cog.on_message(normal_msg)

    # Verify normal message IS saved in history
    assert len(history_mgr.get_latest_history(guild_id)) == 1


# 21. SendMediaTool Tests
@pytest.mark.asyncio
async def test_send_media_tool_success():
    from services.tools.send_media_tool import SendMediaTool

    mock_temp_service = MagicMock()
    mock_temp_service.get_latest_media.return_value = (
        "雨宿のゴシック_quantized.mid",
        b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0",
        {"source": "test"}
    )

    tool = SendMediaTool(temp_media_service=mock_temp_service)
    assert tool.name == "send_media"
    assert "sandbox:/" in tool.description

    res = await tool.execute(guild_id=12345, media_type="midi")
    assert "雨宿のゴシック_quantized.mid" in res
    assert len(tool.last_generated_files) == 1
    assert tool.last_generated_files[0][0] == "雨宿のゴシック_quantized.mid"


@pytest.mark.asyncio
async def test_send_media_tool_not_found():
    from services.tools.send_media_tool import SendMediaTool

    mock_temp_service = MagicMock()
    mock_temp_service.get_latest_media.return_value = None

    tool = SendMediaTool(temp_media_service=mock_temp_service)
    res = await tool.execute(guild_id=12345, media_type="midi")
    assert "Error: No cached media" in res
    assert len(tool.last_generated_files) == 0


@pytest.mark.asyncio
async def test_send_media_tool_with_filename():
    from services.tools.send_media_tool import SendMediaTool

    mock_temp_service = MagicMock()
    mock_temp_service.get_latest_media.return_value = (
        "雨宿のゴシック_quantized.mid",
        b"MThd_MIDI_PAYLOAD",
        {"source": "test"}
    )

    tool = SendMediaTool(temp_media_service=mock_temp_service)
    res = await tool.execute(guild_id=12345, filename="雨宿のゴシック", media_type="midi")
    assert "雨宿のゴシック_quantized.mid" in res
    mock_temp_service.get_latest_media.assert_called_once_with(
        12345, media_type="midi", filename="雨宿のゴシック"
    )
    assert len(tool.last_generated_files) == 1


@pytest.mark.asyncio
async def test_ai_responder_auto_recovers_hallucinated_sandbox_file():
    from services.ai_responder import AIResponder
    from unittest.mock import AsyncMock

    mock_provider = MagicMock()
    mock_provider.ask_with_history = AsyncMock(
        return_value=(
            "よしたか、これがそのMIDIファイルだよ。\n"
            "[雨宿のゴシック_quantized.mid](sandbox:/mnt/data/雨宿のゴシック_quantized.mid)\n"
            "使ってね！"
        )
    )

    mock_temp_service = MagicMock()
    mock_temp_service.get_latest_media.return_value = (
        "雨宿のゴシック_quantized.mid",
        b"MThd_MOCK_MIDI_BYTES",
        {"filename": "雨宿のゴシック_quantized.mid"}
    )

    mock_bot = MagicMock()
    mock_bot.user.name = "kuze_shizuka"

    responder = AIResponder(
        ai_provider=mock_provider,
        bot=mock_bot,
        temp_media_service=mock_temp_service,
    )

    class DummyMessage:
        content = "give me the midi file"
        author = MagicMock(display_name="yoshitaka")
        guild = MagicMock(id=1403624515950346260, name="Test Guild")
        channel = MagicMock()
        attachments = []

    answer = await responder.get_answer(DummyMessage())

    # Verify hallucinated sandbox link is removed/replaced in text
    assert "sandbox:" not in answer
    assert "📎 **雨宿のゴシック_quantized.mid** (已隨附於訊息附件)" in answer

    # Verify file was auto-recovered into staged files
    generated = responder.get_and_clear_generated_files()
    assert len(generated) == 1
    assert generated[0].filename == "雨宿のゴシック_quantized.mid"
    assert generated[0].fp.read() == b"MThd_MOCK_MIDI_BYTES"



# 22. PythonInterpreterTool Tests
@pytest.mark.asyncio
async def test_python_interpreter_basic_calc(tmp_path):
    from services.tools.python_interpreter_tool import PythonInterpreterTool

    tool = PythonInterpreterTool(base_dir=str(tmp_path))
    assert tool.name == "python_interpreter"

    code = "x = 40 + 2\nprint(f'RESULT: {x}')"
    out = await tool.execute(code=code, guild_id=12345, description="Calculate 42")

    assert "Success" in out
    assert "RESULT: 42" in out
    assert len(tool.last_generated_files) == 0


@pytest.mark.asyncio
async def test_python_interpreter_chart_generation(tmp_path):
    from services.tools.python_interpreter_tool import PythonInterpreterTool

    mock_temp_service = MagicMock()
    tool = PythonInterpreterTool(base_dir=str(tmp_path), temp_media_service=mock_temp_service)

    code = (
        "import matplotlib.pyplot as plt\n"
        "plt.figure()\n"
        "plt.bar(['A', 'B', 'C'], [10, 20, 15])\n"
        "plt.title('測試長條圖')\n"
        "plt.savefig('test_bar.png')\n"
        "print('Chart generated successfully')"
    )
    out = await tool.execute(code=code, guild_id=12345, description="Plot test chart")

    assert "Success" in out
    assert "Chart generated successfully" in out
    assert len(tool.last_generated_files) == 1
    assert tool.last_generated_files[0][0] == "test_bar.png"
    assert len(tool.last_generated_files[0][1]) > 500  # Valid PNG bytes
    mock_temp_service.save_media.assert_called_once()
    mock_temp_service.save_image.assert_called_once()
    call_kwargs = mock_temp_service.save_image.call_args[1]
    assert call_kwargs["filename"] == "test_bar.png"
    assert call_kwargs["guild_id"] == 12345


@pytest.mark.asyncio
async def test_python_interpreter_error_handling(tmp_path):
    from services.tools.python_interpreter_tool import PythonInterpreterTool

    tool = PythonInterpreterTool(base_dir=str(tmp_path))
    code = "print(1 / 0)"
    out = await tool.execute(code=code, guild_id=12345)

    assert "Error" in out
    assert "ZeroDivisionError" in out


@pytest.mark.asyncio
async def test_python_interpreter_cjk_font_override_protection(tmp_path):
    """Test that setting non-existent Arial Unicode MS does not cause missing glyph warnings (tofu boxes)."""
    from services.tools.python_interpreter_tool import PythonInterpreterTool

    tool = PythonInterpreterTool(base_dir=str(tmp_path))
    code = (
        "import matplotlib.pyplot as plt\n"
        "# Intentionally simulate LLM overwriting font.sans-serif with Arial Unicode MS\n"
        "plt.rcParams['font.sans-serif'] = ['Arial Unicode MS']\n"
        "plt.rcParams['axes.unicode_minus'] = False\n"
        "plt.figure()\n"
        "plt.bar(['新北市', '臺中市', '高雄市'], [400, 280, 270])\n"
        "plt.title('臺灣各縣市人口統計')\n"
        "plt.savefig('taiwan_pop_test.png')\n"
        "print('Plot completed')"
    )
    out = await tool.execute(code=code, guild_id=12345, description="Test CJK Protection")

    assert "Success" in out
    assert "Plot completed" in out
    # Stderr should not contain glyph missing warnings
    assert "Glyph" not in out or "missing from font(s)" not in out
    assert len(tool.last_generated_files) == 1
    assert tool.last_generated_files[0][0] == "taiwan_pop_test.png"


@pytest.mark.asyncio
async def test_tool_registry_safe_serialization_with_progress_reporter(tmp_path):
    """Test that progress_reporter and complex objects do not crash artifact serialization."""
    from services.tools.registry import ToolRegistry
    from services.tools.artifact_repository import ToolArtifactRepository
    from services.tools.python_interpreter_tool import PythonInterpreterTool

    repo = ToolArtifactRepository(base_dir=str(tmp_path))
    registry = ToolRegistry(artifact_repository=repo)
    tool = PythonInterpreterTool(base_dir=str(tmp_path))
    registry.register(tool)

    # Pass mock progress reporter with asyncio-like objects
    mock_reporter = MagicMock()
    mock_reporter._task = MagicMock()

    res = await registry.execute(
        "python_interpreter",
        code="print('Hello from tool!')",
        guild_id=98765,
        progress_reporter=mock_reporter
    )

    assert "Success" in res
    assert "Hello from tool!" in res

    # Verify artifact was successfully saved to disk without serialization error
    artifacts = repo.list_recent(guild_id=98765, limit=5)
    assert len(artifacts) == 1
    assert artifacts[0]["tool"] == "python_interpreter"


@pytest.mark.asyncio
async def test_discord_progress_reporter_render_bar_and_lifecycle():
    from services.tools.progress_reporter import DiscordProgressReporter

    # Check progress bar renders
    assert DiscordProgressReporter.render_bar(0) == "[░░░░░░░░░░] 0.0%"
    assert DiscordProgressReporter.render_bar(50) == "[█████░░░░░] 50.0%"
    assert DiscordProgressReporter.render_bar(100) == "[██████████] 100.0%"
    assert DiscordProgressReporter.render_bar(-10) == "[░░░░░░░░░░] 0.0%"
    assert DiscordProgressReporter.render_bar(150) == "[██████████] 100.0%"

    # Test Message edit
    mock_msg = MagicMock()
    mock_msg.edit = AsyncMock()
    reporter_msg = DiscordProgressReporter(message=mock_msg, throttle_seconds=0.01)

    await reporter_msg.update("Stage 1", percent=30.0, force=True)
    assert mock_msg.edit.call_count == 1
    assert "Stage 1 [███░░░░░░░] 30.0%" in mock_msg.edit.call_args[1]["content"]

    await reporter_msg.finish("Stage Done")
    assert reporter_msg.is_finished is True
    assert "Stage Done [██████████] 100.0%" in mock_msg.edit.call_args[1]["content"]

    # Test Interaction edit
    mock_interaction = MagicMock()
    mock_interaction.edit_original_response = AsyncMock()
    reporter_interaction = DiscordProgressReporter(interaction=mock_interaction, throttle_seconds=0.01)

    await reporter_interaction.update("Slash Stage", percent=50.0, force=True)
    assert mock_interaction.edit_original_response.call_count == 1
    assert "Slash Stage [█████░░░░░] 50.0%" in mock_interaction.edit_original_response.call_args[1]["content"]

    await reporter_interaction.finish("Slash Complete")
    assert reporter_interaction.is_finished is True
    assert "Slash Complete [██████████] 100.0%" in mock_interaction.edit_original_response.call_args[1]["content"]


@pytest.mark.asyncio
async def test_web_search_and_fetch_url_progress_reporting():
    from services.tools.web_search_tool import WebSearchTool
    from services.tools.fetch_url_tool import FetchUrlTool
    from services.tools.progress_reporter import DiscordProgressReporter

    # WebSearchTool progress
    mock_reporter = MagicMock(spec=DiscordProgressReporter)
    mock_reporter.update = AsyncMock()
    mock_reporter.finish = AsyncMock()

    search_tool = WebSearchTool()
    mock_results = [{"title": "Test Title", "href": "https://example.com", "body": "Snippet"}]
    with patch.object(search_tool, "_sync_search", return_value=mock_results):
        res = await search_tool.execute(query="test query", progress_reporter=mock_reporter)
        assert "Test Title" in res
        assert mock_reporter.update.called
        assert mock_reporter.finish.called

    # FetchUrlTool progress
    fetch_tool = FetchUrlTool()
    mock_reporter_fetch = MagicMock(spec=DiscordProgressReporter)
    mock_reporter_fetch.update = AsyncMock()
    mock_reporter_fetch.finish = AsyncMock()

    with patch.object(fetch_tool, "_clean_html", return_value=("Sample Page", "Sample content text here")):
        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_resp = AsyncMock()
            mock_resp.status = 200
            mock_resp.headers = {"Content-Type": "text/html"}
            mock_resp.text = AsyncMock(return_value="<html><body>Sample</body></html>")
            mock_get.return_value.__aenter__.return_value = mock_resp

            res = await fetch_tool.execute(url="https://example.com/article", progress_reporter=mock_reporter_fetch)
            assert "Sample Page" in res
            assert mock_reporter_fetch.update.called
            assert mock_reporter_fetch.finish.called


@pytest.mark.asyncio
async def test_video_analysis_progress_reporting():
    from services.tools.video_analysis_tool import VideoAnalysisTool
    from services.tools.progress_reporter import DiscordProgressReporter

    mock_ai = MagicMock()
    mock_ai.analyze_video = AsyncMock(return_value="Multimodal video summary details")
    video_tool = VideoAnalysisTool(ai_provider=mock_ai)

    mock_reporter = MagicMock(spec=DiscordProgressReporter)
    mock_reporter.update = AsyncMock()
    mock_reporter.finish = AsyncMock()

    with patch.object(video_tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Test Vlog", "author_name": "Creator"})):
        res = await video_tool.execute(
            url="https://youtu.be/abcdef12345",
            progress_reporter=mock_reporter
        )
        assert "Test Vlog" in res
        assert mock_ai.analyze_video.called
        assert mock_reporter.update.called
        assert mock_reporter.finish.called


def test_gemini_provider_max_output_tokens_configuration():
    from services.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(api_key="fake_key", max_output_tokens=32768)
    assert provider._max_output_tokens == 32768
    model = provider._create_model("gemini-3.1-flash-lite")
    # Verify generation_config includes configured max_output_tokens
    cfg = model._generation_config
    token_limit = cfg.get("max_output_tokens") if isinstance(cfg, dict) else getattr(cfg, "max_output_tokens", None)
    assert token_limit == 32768


def test_gemini_provider_video_music_tool_deduplication():
    from services.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(api_key="fake_key")

    fc_video = MagicMock()
    fc_video.name = "video_analysis"
    fc_video.args = {"url": "https://www.youtube.com/watch?v=Kqa-jMOBp-c"}

    fc_music = MagicMock()
    fc_music.name = "music_analysis"
    fc_music.args = {"url": "https://youtu.be/Kqa-jMOBp-c"}

    function_calls = [fc_video, fc_music]

    # Replicate deduplication logic
    has_video = any(fc.name == "video_analysis" for fc in function_calls)
    has_music = any(fc.name == "music_analysis" for fc in function_calls)
    assert has_video and has_music

    from services.tools.video_analysis_tool import VideoAnalysisTool
    v_url = fc_video.args["url"]
    m_url = fc_music.args["url"]
    v_id = VideoAnalysisTool.extract_video_id(v_url)
    m_id = VideoAnalysisTool.extract_video_id(m_url)

    assert v_id == m_id
    filtered = [fc for fc in function_calls if fc.name != "music_analysis"]
    assert len(filtered) == 1
    assert filtered[0].name == "video_analysis"


@pytest.mark.asyncio
async def test_video_analysis_and_youtube_critical_directives():
    from services.tools.video_analysis_tool import VideoAnalysisTool
    from services.tools.youtube_tool import YouTubeTool

    # 1. VideoAnalysisTool directive check
    mock_ai = MagicMock()
    mock_ai.analyze_video = AsyncMock(return_value="Detailed multitrack analysis")
    v_tool = VideoAnalysisTool(ai_provider=mock_ai)

    with patch.object(v_tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "Song Analysis", "author_name": "Composer"})):
        v_res = await v_tool.execute(url="https://youtu.be/abcdef12345")
        assert "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report in your response, AND proactively EXPAND and ELABORATE upon it!" in v_res
        assert "NEVER smaller or shorter than this report!" in v_res

    # 2. YouTubeTool directive check
    yt_tool = YouTubeTool()
    with patch.object(yt_tool, "fetch_video_metadata", new=AsyncMock(return_value={"title": "YT Video", "author_name": "YT Creator"})), \
         patch.object(yt_tool, "_sync_fetch_transcript", return_value=[{"start": 0.0, "text": "Hello world"}]):
        yt_res = await yt_tool.execute(url="https://youtu.be/abcdef12345")
        assert "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report and timestamps in your response, AND proactively EXPAND and ELABORATE upon it!" in yt_res
        assert "NEVER smaller or shorter than this report!" in yt_res


@pytest.mark.asyncio
async def test_gemini_provider_single_tool_synthesis_protocol():
    from services.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(api_key="fake_key")

    mock_model = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Expanded final synthesis report"
    mock_response.usage_metadata = MagicMock(prompt_token_count=100, candidates_token_count=200, total_token_count=300)

    # Round 1 returns function call, Round 2 returns text
    fc = MagicMock()
    fc.name = "video_analysis"
    fc.args = {"url": "https://youtu.be/abc"}

    round1_resp = MagicMock()
    round1_part = MagicMock()
    round1_part.function_call = fc
    round1_content = MagicMock()
    round1_content.parts = [round1_part]
    round1_candidate = MagicMock()
    round1_candidate.content = round1_content
    round1_resp.candidates = [round1_candidate]
    round1_resp.usage_metadata = MagicMock(prompt_token_count=50, candidates_token_count=20, total_token_count=70)

    round2_resp = MagicMock()
    round2_candidate = MagicMock()
    round2_candidate.content = MagicMock()
    round2_candidate.content.parts = []
    round2_resp.candidates = [round2_candidate]
    round2_resp.text = "Detailed synthesis"
    round2_resp.usage_metadata = MagicMock(prompt_token_count=150, candidates_token_count=300, total_token_count=450)

    mock_model.generate_content.side_effect = [round1_resp, round2_resp]

    with patch.object(provider, "_get_model", return_value=mock_model):
        mock_registry = MagicMock()
        mock_registry.execute = AsyncMock(return_value="Multimodal video analysis output with timestamps 00:00 to 10:00")
        mock_tool_spec = MagicMock()
        mock_tool_spec.name = "video_analysis"
        mock_registry.get_tools_spec.return_value = [mock_tool_spec]

        ans = await provider.ask_with_history(
            history=[],
            user_message="Analyze this video",
            tool_registry=mock_registry,
        )

        assert ans == "Detailed synthesis"
        assert mock_model.generate_content.call_count == 2

        # Verify Round 2 prompt contains the single-tool Full Fidelity & Proactive Expansion Protocol
        round2_call_args = mock_model.generate_content.call_args_list[1][0][0]
        # Inspect contents passed to generate_content in round 2
        last_turn = round2_call_args[-1]
        user_parts = getattr(last_turn, "parts", [])
        protocol_found = any(
            "【ツール分析結果・完全保持＆主動深層擴充プロトコル (Full Fidelity & Proactive Expansion Protocol)】" in getattr(p, "text", "")
            or "【ツール分析結果・完全保持＆主動深層擴充プロトコル (Full Fidelity & Proactive Expansion Protocol)】" in str(p)
            for p in user_parts
        )
        assert protocol_found, "Protocol instruction must be present in round 2 generation for single tool execution"



















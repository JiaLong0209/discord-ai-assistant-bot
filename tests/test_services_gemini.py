import pytest
from unittest.mock import MagicMock
from services.gemini import GeminiService

def test_extract_clean_text_removes_thought_tags():
    mock_resp = MagicMock()
    mock_resp.candidates = []
    mock_resp.text = "<thought>Thinking about what to say...</thought>こんにちはっピ！"
    assert GeminiService.extract_clean_text(mock_resp) == "こんにちはっピ！"

def test_extract_clean_text_removes_drafting_prefix():
    mock_resp = MagicMock()
    mock_resp.candidates = []
    mock_resp.text = """Character analysis here...
Drafting final response:
「こんにちはっピ！」
翻譯：「你好嗶！」"""
    expected = """「こんにちはっピ！」
翻譯：「你好嗶！」"""
    assert GeminiService.extract_clean_text(mock_resp) == expected

def test_extract_clean_text_removes_meta_scratchpad():
    mock_resp = MagicMock()
    mock_resp.candidates = []
    mock_resp.text = """* Character: Takopy
• Constraint Checklist:
  1. Ends with pi: Yes
• Internal Monologue: Serious thinking
「やあ、yoshitakaくん！こんにちはっピ！」
翻譯： 「呀，yoshitaka君！你好嗶！」"""
    expected = """「やあ、yoshitakaくん！こんにちはっピ！」
翻譯： 「呀，yoshitaka君！你好嗶！」"""
    assert GeminiService.extract_clean_text(mock_resp) == expected

def test_convert_history_to_gemini_format_merges_consecutive_roles():
    service = GeminiService(api_key="fake-key", model_text="gemini-3.1-flash-lite")
    history = [
        {"role": "user", "content": "Hello 1"},
        {"role": "user", "content": "Hello 2"},
        {"role": "assistant", "content": "Hi there!"},
        {"role": "user", "content": "How are you?"},
    ]
    formatted = service.convert_history_to_gemini_format(history)
    assert len(formatted) == 3
    assert formatted[0]["role"] == "user"
    assert formatted[0]["parts"][0]["text"] == "Hello 1\nHello 2"
    assert formatted[1]["role"] == "model"
    assert formatted[2]["role"] == "user"

def test_clean_duplicate_translation_strips_chinese_duplication():
    # User's exact case: Model outputted Chinese in part 1, and repeated under 翻譯： in part 2
    raw_text = """這部影片的分析重點整理時間軸如下っピ！

*   **00:00 - 00:14**：影片開場與介紹分析對象，松崎國生的《給愛麗絲及其他》。
*   **00:14 - 00:25**：說明這是一首基於貝多芬《給愛麗絲》的惡搞（Parody）與改編作品。

翻譯：這部影片的分析重點整理時間軸如下嗶！

*   **00:00 - 00:14**：影片開場與介紹分析對象，松崎國生的《給愛麗絲及其他》。
*   **00:14 - 00:25**：說明這是一首基於貝多芬《給愛麗絲》的惡搞（Parody）與改編作品。"""

    cleaned = GeminiService.clean_duplicate_translation(raw_text)
    assert "翻譯：" not in cleaned
    assert "這部影片的分析重點整理時間軸如下嗶！" in cleaned
    assert cleaned.count("00:00 - 00:14") == 1

def test_clean_duplicate_translation_preserves_bilingual_japanese_and_chinese():
    # Normal case: Japanese first, then Chinese translation
    raw_text = """うーん…タコピー、お風呂はちょっと苦手っピ。(´・ω・｀) でも、しずかちゃんが一緒なら、頑張れるかも…っピ！(๑˃̵ᴗ˂̵)

翻譯：嗯…章魚嗶，洗澡有點苦手呢嗶。(´・ω・｀) 但是，如果靜醬一起的話，也許可以努力一下…嗶！(๑˃̵ᴗ˂̵)"""

    cleaned = GeminiService.clean_duplicate_translation(raw_text)
    assert "うーん…タコピー" in cleaned
    assert "翻譯：" in cleaned
    assert "嗯…章魚嗶" in cleaned

def test_extract_clean_text_strips_tool_prefix():
    mock_resp = MagicMock()
    mock_resp.candidates = []
    mock_resp.text = "@jialong0209 [Tool: youtube_analysis args={'url': 'https://www.youtube.com/watch?v=WJWeIcvzxfc'}] -> \n### 影片分析：YOASOBI「アイドル」\n\n這部影片很精彩！"
    cleaned = GeminiService.extract_clean_text(mock_resp)
    assert "[Tool:" not in cleaned
    assert "@jialong0209" not in cleaned
    assert cleaned.startswith("### 影片分析：YOASOBI「アイドル」")


def test_gemini_provider_temperature_initialization_and_clamp():
    from services.providers.gemini_provider import GeminiProvider

    # 1. Default temperature is 0.0
    provider = GeminiProvider(api_key="fake-key", model_text="gemini-3.1-flash-lite")
    assert provider.temperature == 0.0

    # 2. Specific temperature like 0.01
    provider2 = GeminiProvider(api_key="fake-key", model_text="gemini-3.1-flash-lite", temperature=0.01)
    assert provider2.temperature == 0.01

    # 3. Setter clamps negative values to 0.0 and excess values to 2.0
    provider.temperature = -0.5
    assert provider.temperature == 0.0

    provider.temperature = 3.5
    assert provider.temperature == 2.0

    provider.temperature = 0.0
    assert provider.temperature == 0.0


def test_clean_markdown_strips_leaked_prompt_directives():
    from services.providers.gemini_provider import GeminiProvider

    leaked = (
        "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% -->\n\n"
        "分析本体は一切削らず、元の分析以上の圧倒的な充実度で回答すること！\n---\n"
        "よしたか、動画の分析結果をまとめたっピ！"
    )
    cleaned = GeminiProvider.clean_markdown_and_links(leaked)
    assert "CRITICAL INSTRUCTION" not in cleaned
    assert "分析本体は一切削らず" not in cleaned
    assert cleaned.startswith("よしたか、動画の分析結果をまとめたっピ！")


def test_acquire_instance_lock_prevents_duplicate():
    import bot as bot_module

    token_a = "unit-test-token-alpha-12345"
    token_b = "unit-test-token-beta-67890"
    lock_a = bot_module.acquire_instance_lock(token_a)
    try:
        # Different token should succeed
        lock_b = bot_module.acquire_instance_lock(token_b)
        assert lock_b is not None
        lock_b.close()

        # Same token while held should exit with SystemExit(1)
        with pytest.raises(SystemExit) as exc_info:
            bot_module.acquire_instance_lock(token_a)
        assert exc_info.value.code == 1
    finally:
        if lock_a is not None:
            lock_a.close()


def test_clean_latex_preserves_html_critical_directive_comments():
    from utils.text import clean_latex_to_plain_text
    from services.voice_playback import VoicePlaybackService

    report = (
        "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of this report. DO NOT use $...$. -->\n\n"
        "### 🎵 Report\nKey: $g\\sharp$ minor"
    )
    cleaned_latex = clean_latex_to_plain_text(report)
    # Must NOT mangle '<!--' into '<!–' or truncate at '%'
    assert cleaned_latex.startswith("<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100%")
    assert "-->" in cleaned_latex
    # And VoicePlaybackService must cleanly strip it for Discord display
    final_discord = VoicePlaybackService.strip_internal_directives(cleaned_latex)
    assert "CRITICAL INSTRUCTION" not in final_discord
    assert final_discord.startswith("### 🎵 Report")


def test_convert_history_strips_tool_prefixes_from_model_turns():
    service = GeminiService(api_key="fake-key", model_text="gemini-3.5-flash-lite")
    history = [
        {"role": "user", "content": "analyze this"},
        {
            "role": "assistant",
            "content": "[time: 2026/12/17 04:47:34] [Tool: music_analysis -> url=https://youtu.be/abc]\n\n### Report",
        },
    ]
    formatted = service.convert_history_to_gemini_format(history)
    assert len(formatted) == 2
    model_text = formatted[1]["parts"][0]["text"]
    assert "[Tool:" not in model_text
    assert "### Report" in model_text


@pytest.mark.asyncio
async def test_gemini_provider_rejects_fake_tool_text_and_forces_real_call():
    from unittest.mock import AsyncMock, patch
    from services.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(api_key="fake-key")
    mock_model = MagicMock()

    # Round 1: Model fakes a [Tool: music_analysis -> ...] text reply with NO function_call
    fake_part = MagicMock()
    fake_part.thought = False
    fake_part.function_call = None
    fake_part.text = "[Tool: music_analysis -> url=https://youtu.be/abc]\n\n### 🎵 音樂綜合分析報告：Fake C minor"
    round1_resp = MagicMock()
    round1_cand = MagicMock()
    round1_cand.content = MagicMock(parts=[fake_part])
    round1_resp.candidates = [round1_cand]
    round1_resp.text = fake_part.text
    round1_resp.usage_metadata = MagicMock(prompt_token_count=10, candidates_token_count=20, total_token_count=30)

    # Round 2 (forced retry): Model actually invokes music_analysis via function calling
    real_fc = MagicMock()
    real_fc.name = "music_analysis"
    real_fc.args = {"url": "https://youtu.be/abc"}
    real_fc_part = MagicMock()
    real_fc_part.thought = False
    real_fc_part.function_call = real_fc
    real_fc_part.text = ""
    round2_resp = MagicMock()
    round2_cand = MagicMock()
    round2_cand.content = MagicMock(parts=[real_fc_part])
    round2_resp.candidates = [round2_cand]
    round2_resp.usage_metadata = MagicMock(prompt_token_count=20, candidates_token_count=15, total_token_count=35)

    # Round 3: Final synthesis from real tool output
    final_part = MagicMock()
    final_part.thought = False
    final_part.function_call = None
    final_part.text = "Real G# minor harmonic analysis"
    round3_resp = MagicMock()
    round3_cand = MagicMock()
    round3_cand.content = MagicMock(parts=[final_part])
    round3_resp.candidates = [round3_cand]
    round3_resp.text = final_part.text
    round3_resp.usage_metadata = MagicMock(prompt_token_count=30, candidates_token_count=40, total_token_count=70)

    mock_model.generate_content.side_effect = [round1_resp, round2_resp, round3_resp]

    mock_registry = MagicMock()
    mock_registry.execute = AsyncMock(return_value="Real G# minor Music21 report")
    mock_spec = MagicMock()
    mock_spec.name = "music_analysis"
    mock_registry.get_tools_spec.return_value = [mock_spec]

    with patch.object(provider, "_get_model", return_value=mock_model):
        ans = await provider.ask_with_history(
            history=[],
            user_message="yoshitaka: 我是說用 music analysis !",
            tool_registry=mock_registry,
        )

    assert ans == "Real G# minor harmonic analysis"
    mock_registry.execute.assert_awaited_once()
    assert mock_model.generate_content.call_count == 3







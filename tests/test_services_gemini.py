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






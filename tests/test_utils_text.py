import pytest
from utils.text import extract_japanese_text, remove_parentheses, clean_latex_to_plain_text, format_markdown_for_discord

def test_remove_parentheses():
    text = "これはテスト(注釈)です。"
    assert remove_parentheses(text) == "これはテストです。"

@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("これは日本語。這是中文句子。次の日本語！", "これは日本語。次の日本語！"),
        (
            "ええと…変なこと言ってるっピ？(・・;) 薯大大のことばっかり話してると、頭がポヨポヨになっちゃうかもっピよ！(><) 翻譯：欸欸…在說什麼奇怪的話嗶？(・・;) 一直說薯大大，頭可能會變得糊糊的嗶喔！(><)",
            "ええと…変なこと言ってるっピ？薯大大のことばっかり話してると、頭がポヨポヨになっちゃうかもっピよ！"
        ),
    ]
)

def test_extract_japanese_text(input_text, expected):
    assert extract_japanese_text(input_text).strip() == expected.strip()


def test_clean_latex_to_plain_text():
    sample_text = (
        "作品雖然標記為 $\\text{g}\\sharp$ 小調，但作曲家頻繁使用 $\\text{iv}$ (C$\\sharp$m) 與 $\\text{VI}$ (E Major) 的交替。\n"
        "| M1-M8 | $\\text{i} - \\text{iv} - \\text{bVI} - \\text{i}$ |\n"
        "| M9-M16 | $\\text{iv} - \\text{vii}^\\circ - \\text{i} - \\text{V}^7$ |\n"
        "| M41-M48 | $\\text{i} (\\text{pedal}) - \\text{iv} - \\text{i} - \\text{iv}^7$ |\n"
        "| M49-M56 | $\\text{iv}^{42} (\\text{Ger}) - \\text{i} - \\text{iv} - \\text{V}^7$ |\n"
        "| M113-M116 | $\\text{iv}^7 (\\text{變體}) - \\text{i}$ |"
    )

    cleaned = clean_latex_to_plain_text(sample_text)

    assert "g#" in cleaned
    assert "iv" in cleaned
    assert "C#m" in cleaned
    assert "VI" in cleaned
    assert "vii°" in cleaned
    assert "iv4/2 (Ger)" in cleaned
    assert "i (pedal)" in cleaned
    assert "i - iv - bVI - i" in cleaned
    assert "iv7 (變體) - i" in cleaned
    assert "$" not in cleaned


def test_clean_latex_inversion_and_figured_bass():
    test_inversion = "$\\text{VI}^{6}_{5} \\rightarrow \\text{iv}^{7} \\rightarrow \\text{bvii}^{6543} \\rightarrow \\text{vii}^{4}_{2}$"
    res = clean_latex_to_plain_text(test_inversion)
    assert res == "VI6/5 → iv7 → bvii6543 → vii4/2"
    assert "$" not in res


def test_format_markdown_for_discord():
    raw_md = (
        "#### 1. 楽曲構造とリズム\n"
        "拍子: 2/4拍子\n"
        "テンポ: 82.0 BPM\n\n"
        "##### 1.1 詳細\n"
        "| 小節 (Measure) | 和聲進行 (Chord Progression) |\n"
        "| :--- | :--- |\n"
        "| M1-M8 | i - iv - bVI - i |\n"
        "| M9-M16 | iv - vii° - i - V7 |\n"
        "| M17-M24 | i - bVI - iv - i |\n\n"
        "```python\n"
        "#### This is code comment\n"
        "| not | a | table |\n"
        "```\n"
    )

    formatted = format_markdown_for_discord(raw_md)

    # Check headings capped at ###
    assert "### 1. 楽曲構造とリズム" in formatted
    assert "#### 1." not in formatted
    assert "### 1.1 詳細" in formatted
    assert "##### 1.1" not in formatted

    # Check table converted to Discord bullet lists
    assert "* **M1-M8**: i - iv - bVI - i" in formatted
    assert "* **M9-M16**: iv - vii° - i - V7" in formatted
    assert "* **M17-M24**: i - bVI - iv - i" in formatted
    assert "| :--- | :--- |" not in formatted

    # Code block preserved untouched
    assert "#### This is code comment" in formatted
    assert "| not | a | table |" in formatted


def test_format_markdown_for_discord_cleans_sandbox_links():
    raw_md = (
        "これがそのMIDIファイルだよ。\n"
        "[雨宿のゴシック_quantized.mid](sandbox:/mnt/data/雨宿のゴシック_quantized.mid)\n"
        "ダウンロードして使ってね！"
    )
    formatted = format_markdown_for_discord(raw_md)
    assert "sandbox:" not in formatted
    assert "📎 **雨宿のゴシック_quantized.mid** (已隨附於訊息附件)" in formatted



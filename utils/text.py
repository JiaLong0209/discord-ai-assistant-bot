import re
import logging

try:
    from pylatexenc.latex2text import LatexNodes2Text
    _latex_nodes2text: LatexNodes2Text | None = LatexNodes2Text(math_mode="text")
except Exception:
    _latex_nodes2text = None

# Configure logging (usually at the top of your main module)
logging.basicConfig(
    level=logging.INFO,  # Set to DEBUG to see debug messages
    # level=logging.DEBUG,  # Set to DEBUG to see debug messages
    format="%(asctime)s [%(levelname)s] %(message)s"
)

logger = logging.getLogger(__name__)


TIME_TAG_PATTERN = re.compile(r'\[time: .*?\]\s*')
PARENS_PATTERN = re.compile(r"\([^)]*\)")
MENTION_PATTERN = re.compile(r"<@!?\d+>")  # matches <@123> or <@!123>


CHINESE_PATTERN = re.compile(r'[\u4E00-\u9FFF\u3400-\u4DBF\uF900-\uFAFF]')
LETTER_PATTERN = re.compile(r'[\u4E00-\u9FFF\u3400-\u4DBF\uF900-\uFAFF\u3040-\u309F\u30A0-\u30FF]')


def remove_time_tag(text: str) -> str:
    """Remove `[time: ...]` tags from a string."""
    return TIME_TAG_PATTERN.sub('', text)

def remove_discord_mentions(text: str) -> str:
    """Remove Discord user mentions like <@123456789>."""
    return MENTION_PATTERN.sub("", text).strip()

def remove_parentheses(text: str) -> str:
    """Remove anything inside parentheses (including the parentheses)."""
    return PARENS_PATTERN.sub("", text).strip()

def remove_chinese_sentences(text: str, chinese_ratio_threshold: float = 0.95) -> str:
    sentences = re.split(r'(?<=[。！？…])', text)
    result = []

    logger.debug("Sentences after split: %s", sentences)

    for s in sentences:
        logger.debug("Processing sentence: %s", s)
        letters = LETTER_PATTERN.findall(s)
        chinese_chars = CHINESE_PATTERN.findall(s)

        logger.debug("Letters (%d): %s", len(letters), letters)
        logger.debug("Chinese chars (%d): %s", len(chinese_chars), chinese_chars)

        if not letters:
            logger.debug("No letters, appending sentence: %s", s.strip())
            result.append(s.strip())
            continue

        if len(chinese_chars) / len(letters) > chinese_ratio_threshold:
            logger.debug("Sentence skipped due to high Chinese ratio: %s", s.strip())
            continue

        logger.debug("Appending sentence: %s", s.strip())
        result.append(s.strip())

    result_text = "".join(result)
    logger.debug("Final result: %s", result_text)
    return result_text

def extract_japanese_text(text: str, chinese_ratio_threshold: float = 0.95) -> str:
    return  remove_chinese_sentences(remove_parentheses(remove_discord_mentions(remove_time_tag(text))))


def clean_latex_to_plain_text(text: str) -> str:
    """Convert LaTeX math syntax commonly found in academic reports to clean Discord plain-text / Unicode.

    Uses a robust hybrid pipeline:
    1. Pre-processes domain-specific music notation (figured bass inversions, degree symbols).
    2. Runs AST-based LaTeX node parsing via `pylatexenc.latex2text.LatexNodes2Text` (with regex fallback).
    3. Normalizes musical symbols (♯ -> #, ♭ -> b, ∘ -> °) and preserves Markdown table layouts.
    """
    if not text or ("$" not in text and "\\" not in text):
        return text

    lines = text.split("\n")
    processed_lines = []

    for line in lines:
        # Preserve internal HTML directive comments verbatim (pylatexenc turns '--' into '–' and strips '%' as LaTeX comments)
        if line.lstrip().startswith("<!--"):
            processed_lines.append(line)
            continue

        # Preserve Markdown table formatting rows (e.g., | :--- | :--- |) without mangling hyphens
        if re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", line):
            processed_lines.append(line)
            continue

        if "$" not in line and "\\" not in line:
            processed_lines.append(line)
            continue

        l = line

        # 1. Pre-process figured bass and music symbols
        l = re.sub(r"\\sharp\b", "#", l)
        l = re.sub(r"\\flat\b", "b", l)
        l = re.sub(r"\\natural\b", "♮", l)
        l = re.sub(r"\^?\\circ\b", "°", l)
        l = re.sub(r"\^\{?4\}?_\{?2\}?|\^\{42\}", "4/2", l)
        l = re.sub(r"\^\{?6\}?_\{?5\}?|\^\{65\}", "6/5", l)
        l = re.sub(r"\^\{?4\}?_\{?3\}?|\^\{43\}", "4/3", l)
        l = re.sub(r"\^\{?6\}?_\{?4\}?|\^\{64\}", "6/4", l)
        l = re.sub(r"\\rightarrow\b|\\to\b", "→", l)
        l = re.sub(r"\\leftarrow\b", "←", l)

        # 2. AST parsing via pylatexenc if available
        if _latex_nodes2text is not None:
            try:
                l = _latex_nodes2text.latex_to_text(l)
            except Exception as exc:
                logger.debug("pylatexenc parsing failed, falling back to regex: %s", exc)

        # 3. Post-process & sanitize remaining artifacts
        l = l.replace("♯", "#").replace("♭", "b").replace("∘", "°")

        # Unnest any remaining \text{...} or \mathrm{...}
        for _ in range(3):
            l = re.sub(r"\\(?:text|mathrm|mathbf|mathit|bm|textbf)\{([^{}]*)\}", r"\1", l)

        # Strip exponents or delimiters
        l = re.sub(r"\^\{([^}]+)\}", r"\1", l)
        l = re.sub(r"_\{([^}]+)\}", r"\1", l)
        l = re.sub(r"\^([0-9a-zA-Z°]+)", r"\1", l)
        l = re.sub(r"\$\$?(.*?)\$\$?", r"\1", l)
        l = l.replace(r"\{", "{").replace(r"\}", "}")
        l = re.sub(r"\\([a-zA-Z]+)", r"\1", l)
        l = l.replace("$", "")
        l = re.sub(r" {2,}", " ", l)

        processed_lines.append(l)

    return "\n".join(processed_lines)


def _format_table_block(table_lines: list[str]) -> list[str]:
    """Convert a raw Markdown table block into Discord-supported bullet list."""
    if not table_lines:
        return []

    parsed_rows: list[list[str]] = []
    has_separator = False
    sep_idx = -1

    for i, line in enumerate(table_lines):
        clean_line = line.strip()
        if re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", clean_line):
            has_separator = True
            sep_idx = i
            continue

        raw_cells = clean_line.split("|")
        if clean_line.startswith("|") and len(raw_cells) > 1:
            raw_cells = raw_cells[1:]
        if clean_line.endswith("|") and len(raw_cells) > 0:
            raw_cells = raw_cells[:-1]

        cells = [c.strip() for c in raw_cells]
        if any(cells):
            parsed_rows.append(cells)

    if not parsed_rows:
        return []

    headers: list[str] = []
    data_rows: list[list[str]] = []
    if has_separator and sep_idx == 1 and len(parsed_rows) >= 1:
        headers = parsed_rows[0]
        data_rows = parsed_rows[1:]
    else:
        data_rows = parsed_rows

    result_lines = []
    for row in data_rows:
        if not row:
            continue
        if len(row) == 1:
            result_lines.append(f"* {row[0]}")
        elif len(row) == 2:
            result_lines.append(f"* **{row[0]}**: {row[1]}")
        elif len(row) == 3:
            result_lines.append(f"* **{row[0]}** ({row[1]}): {row[2]}")
        else:
            if headers and len(headers) == len(row):
                details = " | ".join(f"{h}: {c}" for h, c in zip(headers[1:], row[1:]) if c)
                result_lines.append(f"* **{row[0]}**: {details}")
            else:
                details = " | ".join(c for c in row[1:] if c)
                result_lines.append(f"* **{row[0]}**: {details}")

    return result_lines


def format_markdown_for_discord(text: str) -> str:
    """Format Markdown specifically for Discord rendering compatibility.

    1. Caps headings at ### (Discord does not support ####, #####, ######).
    2. Reorganizes unsupported Markdown tables (|...|) into clean Discord bullet lists.
    3. Preserves code blocks (``` ... ```) intact.
    4. Cleans any hallucinated sandbox URLs (sandbox:/mnt/data/...).
    """
    if not text:
        return text

    # Sanitize hallucinated sandbox links (e.g. [file.mid](sandbox:/mnt/data/file.mid))
    text = re.sub(r"\[([^\]]+)\]\(sandbox:[^\)]+\)", r"📎 **\1** (已隨附於訊息附件)", text)
    text = re.sub(r"sandbox:[^\s\)\]]+", "", text)

    lines = text.split("\n")
    output_lines: list[str] = []
    in_code_block = False
    current_table_lines: list[str] = []

    def flush_table() -> None:
        if current_table_lines:
            converted = _format_table_block(current_table_lines)
            output_lines.extend(converted)
            current_table_lines.clear()

    for line in lines:
        stripped = line.strip()

        # Handle code blocks
        if stripped.startswith("```"):
            flush_table()
            in_code_block = not in_code_block
            output_lines.append(line)
            continue

        if in_code_block:
            output_lines.append(line)
            continue

        # Check for Markdown table row (| ... |)
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 1:
            current_table_lines.append(line)
            continue
        elif current_table_lines:
            flush_table()

        # Cap headings: ####+ -> ###
        capped_line = re.sub(r"^(#{4,})\s+", "### ", line)
        output_lines.append(capped_line)

    flush_table()
    return "\n".join(output_lines)


from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Iterable, List, Optional, Tuple

import google.generativeai as genai

from .base import BaseAIProvider
from services.tools.progress_reporter import DiscordProgressReporter

logger = logging.getLogger(__name__)


class GeminiProvider(BaseAIProvider):
    """Google Gemini / Gemma provider implementation."""

    def __init__(
        self,
        api_key: str,
        model_text: str = "gemini-3.1-flash-lite",
        system_prompt: str | None = None,
        max_len: int = 1900,
        temperature: float = 0.0,
        video_model_text: Optional[str] = None,
        max_output_tokens: Optional[int] = None,
    ) -> None:
        genai.configure(api_key=api_key)
        self._model_text = model_text
        self._video_model_text = video_model_text or os.getenv("VIDEO_ANALYSIS_MODEL", "gemini-3.5-flash-lite")
        self._system_prompt = (system_prompt or "").strip()
        self._max_len = max_len
        self._temperature = max(0.0, min(float(temperature if temperature is not None else 0.0), 2.0))
        self._max_output_tokens = int(max_output_tokens or os.getenv("AI_MAX_OUTPUT_TOKENS", "16384"))
        self._model = self._create_model(model_text)
        logger.info(
            f"GeminiProvider initialized with model={model_text}, video_model={self._video_model_text}, "
            f"temperature={self._temperature}, max_output_tokens={self._max_output_tokens}"
        )

    @property
    def temperature(self) -> float:
        return self._temperature

    @temperature.setter
    def temperature(self, value: float) -> None:
        self._temperature = max(0.0, min(float(value), 2.0))
        self._model = self._create_model(self._model_text)
        logger.info("GeminiProvider temperature updated to %.2f", self._temperature)

    @property
    def max_len(self) -> int:
        return self._max_len

    @max_len.setter
    def max_len(self, value: int) -> None:
        self._max_len = value

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model_text

    @model_name.setter
    def model_name(self, value: str) -> None:
        self._model_text = value
        self._model = self._create_model(value)
        logger.info(f"GeminiProvider model switched to {value}")

    # Backward compatibility with existing model_text property
    @property
    def model_text(self) -> str:
        return self.model_name

    @model_text.setter
    def model_text(self, value: str) -> None:
        self.model_name = value

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    @system_prompt.setter
    def system_prompt(self, value: str) -> None:
        self._system_prompt = (value or "").strip()
        self._model = self._create_model(self._model_text)
        logger.info("GeminiProvider system_prompt updated")

    def _create_model(self, model_name: str) -> genai.GenerativeModel:
        """Create a GenerativeModel instance with system_instruction and temperature configured."""
        return genai.GenerativeModel(
            model_name=model_name,
            system_instruction=self._system_prompt if self._system_prompt else None,
            generation_config=genai.GenerationConfig(
                temperature=self._temperature,
                max_output_tokens=self._max_output_tokens,
            )
        )

    def _get_model(
        self,
        server_memory: Optional[str] = None,
        tools: Optional[Any] = None,
        model_override: Optional[str] = None,
        temperature_override: Optional[float] = None,
        system_prompt_override: Optional[str] = None,
    ) -> genai.GenerativeModel:
        """Get GenerativeModel with optional server memory, tools, and per-guild overrides."""
        has_overrides = any(x is not None for x in (model_override, temperature_override, system_prompt_override))
        if not (server_memory and server_memory.strip()) and not tools and not has_overrides:
            return self._model

        memory_block = ""
        if server_memory and server_memory.strip():
            memory_block = (
                "\n\n【サーバーの記憶・コンテキスト（Server Memory）】\n"
                "以下はこのサーバーの永続的な記憶（メンバーの情報、過去の出来事、サーバーの知識）です。"
                "会話の中で自然に活用してください：\n"
                f"{server_memory.strip()}"
            )

        tool_instruction_block = ""
        if tools:
            tool_instruction_block = (
                "\n\n【自律ツール利用・事実確認プロトコル（Autonomous Tool Calling Protocol）】\n"
                "利用可能なツール（web_search, image_search, crawl_images, fetch_url, video_analysis, recall_tool_result, memory_tool, send_media, python_interpreter）に関する厳格な行動規範：\n"
                "1. 口約束テキストの絶対禁止（No Verbal-Only Promises）：\n"
                "   ユーザーから「調べて」「検索して」「誰？」「何？」「最新情報」「確認して」と要求された場合、または「調べます」と返答したい場合、"
                "実際の関数呼び出しを行わずに言葉だけで「今から調べます」「確認してくるね」と約束して回答を終えてはなりません。"
                "調べる必要がある場合は、テキストでの約束をせず、直ちにツール関数（web_search / fetch_url 等）を呼び出してください。\n"
                "2. 人物・時事・事実の積極的検索（Proactive Fact-Checking）：\n"
                "   実在の人物、政治、時事ニュース、技術情報、ユーザーが真偽を疑っている事柄について質問された場合、自分の内部記憶だけで適当に答えず、"
                "必ず web_search を呼び出して客観的事実を確認してください。\n"
                "3. 外部URL・新規動画の直接取得：\n"
                "   新規の未知の URL がメッセージに含まれる場合は fetch_url を、新規の YouTube リンクや動画ファイルが含まれる場合は video_analysis を直ちに呼び出してください。推測や想像で捏造してはいけません。\n"
                "   ※重要：ユーザーから明示的に「コード進行」「和声」「和音」「楽理」「MIDI変換」「耳コピ」を要求されない限り、日常動画やVlogに対して music_analysis を呼び出してはなりません。動画全体の鑑賞・内容把握には必ず video_analysis を使用してください。\n"
                "   ※video_analysis の分析結果を回答する際は、ユーザーが既にその動画URLを知っているため、回答末尾に元のYouTube動画リンクや「詳細情報は動画を参照：https://...」などの重複リンクを出力しないでください。\n"
                "4. 過去の記録・キャッシュの再利用と再分析（Re-analysis Protocol）：\n"
                "   ユーザーが「もう一度」「再分析」「ツールを使って」「重新分析」「re-analyze」「again」「didn't use the tool」と明示的に再実行を要求した場合、またはユーザーが動画URLを再度送信してきた場合は、絶対にテキストだけで「今から呼び出します」と言い訳して終わらせず、直ちに `video_analysis` ツール（force_refresh=True）を実際に呼び出してください。\n"
                "   ユーザーからの明示的な再実行要求がない場合のみ、過去の記録や `recall_tool_result` を利用してください。\n"
                "5. 画像・ポーズ資料の直接検索（Proactive Image Search）：\n"
                "   ユーザーが画像、写真、イラスト、ポーズの参考資料（pose refs）、作品例などを求めた場合、単にサイト名やトップページのURLを紹介して終わるのではなく、直ちに `image_search`（または特定URLからの `crawl_images`）を呼び出して直接の画像URLを取得・提示してください。[url](url) 形式ではなく直接の画像URLを独立した行に出力してください。\n"
                "   ※絶対禁止：画像URLの捏造・ハルシネーション（Fake Image URLs）：\n"
                "   絶対に想像や推測で存在しない偽の画像URL（例: i.pinimg.com/... やランダムなハッシュ文字列）を自分で捏造して出力してはなりません！必ずツール（image_search / crawl_images）の実行結果から得られた実際の画像URLのみを提示してください。ツールで画像が見つからない場合は、正直に状況を説明するか、より適切なキーワードで再度 image_search を実行してください。\n"
                "6. 参考ソース・SNSリンクの必須付与（Always Include Source Links）：\n"
                "   web_search 等で取得した情報について回答する際は、必ず情報の出所（Instagram, X, 公式サイト, ニュース記事等のURL）を回答文の末尾または該当箇所に必ず明記してください。ユーザーに「リンクをちょうだい」と再要求させてはいけません。\n"
                "7. ツール分析結果の完全保持・ゼロ圧縮・主動深層拡張（Full Fidelity, Zero-Compression & Proactive Expansion）：\n"
                "   ツール（video_analysis, youtube_analysis, music_analysis, midi_analysis, fetch_url 等）を実行して得られた分析レポートやタイムラインは、"
                "絶対に要約・圧縮・省略・短縮してはなりません！最終回答の情報量・詳細度・記述の長さは、ツールの元出力と同等以上（元の分析より絶対に小さく/短くしないこと）でなければなりません。"
                "タイムラインの全項目（すべての MM:SS）、各章の論点・解説、すべての具体例を100%完全にすべて出力し、さらに各項目の背後にある理論、音響的・楽理的メカニズム、DAW（Cubase/Logic/FL Studio等）での具体的な再現・実践手法、クリエイターへの応用アドバイスを【積極的に深掘り・拡張・補足（Proactively Expand & Elaborate）】して詳しく解説してください。文字数制限は完全に無視してください。\n"
                "8. ツール結果の反映と言語ルール：\n"
                "   ツールから得られた客観的事実をしっかりと踏まえ、指定されたキャラクター設定を守り、純粋なマークダウンで直接回答してください。[Tool: ...] などの内部ログや前綴は回答テキストに一切出力しないでください。\n"
                "9. ファイル送信・添付・ダウンロードプロトコル（File Attachment Protocol via send_media）：\n"
                "   ユーザーがMIDIファイル、楽曲音声、動画、画像などのファイル送信・再送・ダウンロード（例：「give me the midi file」「傳給我」「檔案給我」「下載」等）を要求した場合、"
                "絶対に [filename.mid](sandbox:/mnt/data/...) や架空のURL・パスをテキストに出力してはなりません！Discordにはsandbox環境は存在しません。"
                "必ず直ちに `send_media` ツールを呼び出してください。ツールを呼び出すことで Discord メッセージに実際のファイルが添付されます。\n"
                "10. Python 実行とデータ分析（Python Interpreter & Data Analysis）：\n"
                "   データの統計、グラフ描画、計算を行う場合は、`python_interpreter` を呼び出して実行し、stdout の正確な出力データに基づいて回答を作成してください。"
            )

        effective_prompt = system_prompt_override if system_prompt_override is not None else self._system_prompt
        effective_model = model_override or self._model_text
        effective_temp = float(temperature_override) if temperature_override is not None else self._temperature
        combined = f"{effective_prompt}{memory_block}{tool_instruction_block}" if effective_prompt else f"{memory_block}{tool_instruction_block}"
        return genai.GenerativeModel(
            model_name=effective_model,
            system_instruction=combined or None,
            tools=tools or None,
            generation_config=genai.GenerationConfig(
                temperature=effective_temp,
                max_output_tokens=self._max_output_tokens,
            )
        )

    @staticmethod
    def extract_clean_text(response) -> str:
        """Extract clean response text, filtering out thinking / reasoning scratchpads."""
        if not response:
            return ""

        parts = []
        if hasattr(response, "candidates") and response.candidates:
            candidate = response.candidates[0]
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", []) if content else []

        non_thought_parts = [p for p in parts if not getattr(p, "thought", False)]
        if non_thought_parts and len(non_thought_parts) < len(parts):
            text = "".join(getattr(p, "text", "") for p in non_thought_parts).strip()
        elif len(parts) > 1:
            text = getattr(parts[-1], "text", "").strip()
        else:
            text = (getattr(response, "text", "") or "").strip()

        # Remove explicit <thought> tags
        text = re.sub(r"<thought>.*?</thought>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()

        # Extract drafted final response if present
        draft_match = re.search(
            r"(?:Drafting final response|Final Response|Final Answer|Response):\s*\n*(.*)",
            text,
            flags=re.DOTALL | re.IGNORECASE
        )
        if draft_match and draft_match.group(1).strip():
            text = draft_match.group(1).strip()

        # Extract quotes if checklist scratchpad leaked
        if re.search(r"(?:•|\*|-)\s*(?:Character|Constraint Checklist|Confidence Score|Internal Monologue|Scenario):", text, flags=re.IGNORECASE):
            quotes = re.findall(r"(「[\s\S]*?」(?:\s*\n*\s*(?:翻譯|翻訳)?\s*[：:]?\s*「[\s\S]*?」)?)", text)
            if quotes:
                text = quotes[-1].strip()

        # Remove any leaked tool invocation prefix or raw tool output dump
        text = GeminiProvider.clean_markdown_and_links(text)

        # Clean duplicate translation if the first section is already Chinese
        text = GeminiProvider.clean_duplicate_translation(text)

        return text

    @staticmethod
    def clean_markdown_and_links(text: str) -> str:
        """Strip leaked tool invocation headers, raw tool dumps, and unmask image links for Discord unfurling."""
        if not text:
            return ""

        # 1. Strip leaked time tags and fake/internal tool prefixes e.g. [time: ...] @user [Tool: music_analysis -> ...]
        text = re.sub(r"^(?:\[time:[^\]]*\]\s*)+", "", text).strip()
        text = re.sub(r"^(?:@\S+\s*)?(?:---\s*)?\[Tool:[\s\S]*?\](?:\s*->\s*)?", "", text, flags=re.IGNORECASE).strip()

        # 1b. Strip any leaked HTML critical directives (including pylatexenc-mangled <!– variants) or echoed system-prompt rules
        text = re.sub(r"<!--\s*\[CRITICAL[^\]]*INSTRUCTION FOR AI\][\s\S]*?-->\s*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^<!–\s*\[CRITICAL[^\n]*\n*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(
            r"^(?:分析本体は一切削らず[^\n]*?(?:回答すること|出力すること)[！!]?\s*(?:---\s*)?)+",
            "",
            text,
        ).strip()

        # 2. Strip raw tool dump headers e.g. ### Crawled Images from: ...\n1. https://...
        text = re.sub(
            r"^### (?:Crawled Images|Tool Result|YouTube Analysis|Web Search Results)[^\n]*\n(?:\s*(?:-|\d+\.)\s+[^\n]*\n)*\s*",
            "",
            text
        ).strip()

        # 3. Convert redundant markdown link [url](url) to bare url
        text = re.sub(r"\[(https?://[^\s\]]+)\]\(\s*\1\s*\)", r"\1", text)

        # 4. Unmask direct image URLs [label](https://...img.jpg) -> label\nhttps://...img.jpg
        # Discord suppresses image embeds when wrapped in [label](url). Unmasking allows Discord to unfurl previews.
        img_pattern = r"(https?://[^\s)]+?\.(?:jpg|jpeg|png|webp|gif)(?:\?[^\s)]*)?)"
        text = re.sub(rf"\[([^\]]+)\]\({img_pattern}\)", r"\1\n\2", text)

        # 5. Ensure image URLs have a newline preceding them if glued to text
        text = re.sub(rf"([^\s\n]){img_pattern}", r"\1\n\2", text)

        return text.strip()

    @staticmethod
    def clean_duplicate_translation(text: str) -> str:
        """Strip duplicate translation block if the first section is already predominantly Chinese."""
        if not text:
            return ""

        match = re.search(r"\n+(?:翻譯|翻訳)\s*[：:]\s*", text)
        if not match:
            return text

        part1 = text[:match.start()].strip()
        part2 = text[match.end():].strip()

        # Count Han characters and Japanese Kana in the first part
        han1 = len(re.findall(r"[\u4e00-\u9fff]", part1))
        kana1 = len(re.findall(r"[\u3040-\u309f\u30a0-\u30ff]", part1))

        # If part 1 has substantial Chinese characters (>10) and minimal Kana (<15% of Han count),
        # then part 1 was already answered in Chinese. Repeating it under 翻譯： is a redundant duplicate.
        if han1 > 10 and (kana1 / han1 < 0.15):
            cleaned_p2 = re.sub(r"^「([\s\S]*)」$", r"\1", part2).strip()
            # If part 2 contains substantive content, prefer it (usually clean Chinese ending in 嗶), else part 1
            if len(cleaned_p2) >= len(part1) * 0.5:
                return cleaned_p2
            return re.sub(r"^「([\s\S]*)」$", r"\1", part1).strip()

        return text

    async def ask_text(
        self,
        prompt: str,
        context_messages: Optional[Iterable[str]] = None
    ) -> str:
        """Generate a response for a user prompt with optional context."""
        pieces = []
        if context_messages:
            pieces.extend(context_messages)
        pieces.append(prompt)
        full_prompt = "\n\n".join(pieces)

        logger.debug("ask_text() full_prompt=%r", full_prompt)
        response = await asyncio.to_thread(self._model.generate_content, full_prompt)
        self.log_response_info(response)
        return self.extract_clean_text(response) or "No response."

    def convert_history_to_gemini_format(self, history: List[dict]) -> list:
        """Convert chat history format to Gemini's expected format with strict alternating roles."""
        gemini_history = []
        for msg in history:
            role = "user" if msg["role"] == "user" else ("model" if msg["role"] in ("assistant", "model") else None)
            if not role:
                continue

            content = (msg.get("content") or "").strip()
            if not content:
                continue

            # Never expose synthetic "[Tool: ...]" prefixes in model history,
            # otherwise Gemini learns to imitate "[Tool: ...]" as plain text instead of calling functions.
            if role == "model":
                content = re.sub(
                    r"^(\[time:[^\]]*\]\s*)?\[Tool:[^\]]*\](?:\s*->\s*)?\s*",
                    r"\1",
                    content,
                    flags=re.IGNORECASE,
                ).strip()
                if not content:
                    continue

            if gemini_history and gemini_history[-1]["role"] == role:
                gemini_history[-1]["parts"][0]["text"] += f"\n{content}"
            else:
                gemini_history.append({
                    "role": role,
                    "parts": [{"text": content}]
                })

        logger.debug("Converted history to gemini format: %s", gemini_history)
        return gemini_history

    async def ask_with_history(
        self,
        history: List[dict],
        user_message: str,
        server_memory: Optional[str] = None,
        tool_registry: Optional[Any] = None,
        guild_id: int = 0,
        channel: Optional[Any] = None,
        model_override: Optional[str] = None,
        temperature_override: Optional[float] = None,
        system_prompt_override: Optional[str] = None,
    ) -> str:
        """Chat-style generation with rolling history, optional server memory, and autonomous tool calling."""
        clean_user = re.sub(r"^\[time:.*?\]\s*", "", user_message or "").strip()

        prompt_history = list(history) if history else []

        if clean_user:
            already_present = False
            if prompt_history and prompt_history[-1].get("role") == "user":
                last_clean = re.sub(r"^\[time:.*?\]\s*", "", prompt_history[-1].get("content", "")).strip()
                if last_clean == clean_user:
                    already_present = True

            if not already_present:
                prompt_history.append({"role": "user", "content": clean_user})

        gemini_history = self.convert_history_to_gemini_format(prompt_history)
        if server_memory:
            logger.info("Server Memory injected into System Instruction (%d chars)", len(server_memory))

        tool_declarations = tool_registry.get_tool_declarations() if tool_registry else None
        if any(x is not None for x in (model_override, temperature_override, system_prompt_override)):
            model = self._get_model(
                server_memory,
                tools=tool_declarations,
                model_override=model_override,
                temperature_override=temperature_override,
                system_prompt_override=system_prompt_override,
            )
        else:
            model = self._get_model(server_memory, tools=tool_declarations)

        response = await asyncio.to_thread(model.generate_content, gemini_history)
        self.log_response_info(response)

        # Autonomous tool calling loop (max 3 rounds)
        max_tool_rounds = 3
        rounds = 0
        from google.generativeai.types import content_types

        self.last_tool_summary = ""
        executed_tool_summaries: List[str] = []

        while tool_registry and rounds < max_tool_rounds:
            rounds += 1
            if not (hasattr(response, "candidates") and response.candidates):
                break

            candidate = response.candidates[0]
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", []) if content else []

            function_calls = [
                p.function_call for p in parts
                if getattr(p, "function_call", None) and p.function_call.name
            ]

            if not function_calls:
                # Anti-hallucination guard: if model faked tool text, unverified image URLs, sandbox file links, or tool promises without executing tools
                if rounds == 1 and not executed_tool_summaries:
                    part_texts = [
                        t for p in parts
                        if not getattr(p, "thought", False) and isinstance((t := getattr(p, "text", None)), str)
                    ]
                    resp_text = getattr(response, "text", None)
                    raw_uncleaned = "".join(part_texts).strip() or (resp_text.strip() if isinstance(resp_text, str) else "")
                    raw_text = self.extract_clean_text(response)
                    user_lower = (user_message or "").lower()

                    has_fake_tool_syntax = bool(re.search(r"\[Tool:\s*[a-z_]+", raw_uncleaned, re.IGNORECASE))
                    has_fake_music_report = any(
                        term in raw_uncleaned
                        for term in (
                            "OmniLLM-Muse",
                            "MuScriptor",
                            "音樂綜合分析報告",
                            "MIDI 深度樂理分析報告",
                            "MIDI 音樂分析報告",
                        )
                    )
                    user_explicitly_demands_music = any(
                        t in user_lower
                        for t in ("music analysis", "music_analysis", "midi analysis", "midi_analysis")
                    )
                    user_explicitly_demands_video = any(
                        t in user_lower
                        for t in ("video analysis", "video_analysis")
                    )

                    if has_fake_tool_syntax or has_fake_music_report or user_explicitly_demands_music or user_explicitly_demands_video:
                        logger.warning(
                            "Model faked tool call text or skipped explicit tool demand without calling functions (fake_syntax=%s, fake_music=%s, req_music=%s, req_video=%s)! Forcing real tool call retry (round %d).",
                            has_fake_tool_syntax,
                            has_fake_music_report,
                            user_explicitly_demands_music,
                            user_explicitly_demands_video,
                            rounds,
                        )
                        if user_explicitly_demands_music or has_fake_music_report or "music_analysis" in raw_uncleaned or "midi_analysis" in raw_uncleaned:
                            target_hint = "`music_analysis`（若有 YouTube 連結）或 `midi_analysis(use_latest=True)`（若要直接分析剛轉好的最新 MIDI 檔）"
                        elif user_explicitly_demands_video or "video_analysis" in raw_uncleaned:
                            target_hint = "`video_analysis(force_refresh=True)`"
                        else:
                            target_hint = "對應的真實ツール関数（如 `music_analysis` / `midi_analysis` / `video_analysis` / `web_search`）"

                        enforce_msg = (
                            "【システム警告：偽ツール呼び出しテキスト捏造エラー（Fake Tool Call Hallucination）】\n"
                            "あなたは実際の Function Calling API を実行せず、テキストとして `[Tool: ...]` や架空の分析レポート（OmniLLM-Muse 等）を偽造・過去の会話からコピペして回答しました！\n"
                            "テキストで `[Tool: ...]` と書くだけではツールは一切実行されません！過去の履歴の誤った分析を使い回すことも厳禁です。\n"
                            f"テキストの言い訳や前置きは一切不要です。今すぐ直ちに実際の関数 {target_hint} を Function Calling で呼び出してください！"
                        )
                        gemini_history.append(content)
                        gemini_history.append(content_types.to_content({
                            "role": "user",
                            "parts": [{"text": enforce_msg}]
                        }))
                        response = await asyncio.to_thread(model.generate_content, gemini_history)
                        self.log_response_info(response)
                        continue

                    has_fake_images = bool(re.search(r"https?://[^\s<>\"]+?\.(?:jpg|jpeg|png|webp|gif)", raw_text, re.IGNORECASE))
                    has_fake_search = any(term in raw_text for term in ("image_search", "crawl_images", "web_search", "我現在馬上搜尋", "為你搜尋", "正在搜尋", "搜尋並提取"))
                    has_fake_sandbox = bool(re.search(r"sandbox:/|/mnt/data/|file:///mnt", raw_text, re.IGNORECASE))
                    has_fake_file_promise = any(term in raw_text for term in ("添付します", "已附上檔案", "附於下方附件", "已將檔案提供下載", "これがそのMIDIファイルだよ", "これがそのmidiファイルだよ"))

                    if has_fake_sandbox or has_fake_file_promise:
                        logger.warning(
                            "Model hallucinated sandbox file link or promised attachment without executing send_media! Forcing tool call retry (round %d).",
                            rounds
                        )
                        enforce_msg = (
                            "【システム警告：自律ツール未実行エラー（サンドボックス・ファイル捏造）】\n"
                            "あなたは `send_media` ツールを呼び出さずに、テキスト内で架空の `sandbox:/mnt/data/...` リンクを捏造したか、ファイル添付の口約束だけで回答しようとしました。\n"
                            "Discord には sandbox 環境は存在せず、ユーザーはダウンロードできません！テキストでのリンク捏造は禁止です。"
                            "今すぐ直ちに `send_media(media_type='midi')` 関数を呼び出して実際のファイルを添付してください。"
                        )
                        gemini_history.append(content)
                        gemini_history.append(content_types.to_content({
                            "role": "user",
                            "parts": [{"text": enforce_msg}]
                        }))
                        response = await asyncio.to_thread(model.generate_content, gemini_history)
                        self.log_response_info(response)
                        continue

                    if has_fake_images or has_fake_search:
                        logger.warning(
                            "Model hallucinated image links or search promises without executing tools! Forcing tool call retry (round %d).",
                            rounds
                        )
                        enforce_msg = (
                            "【システム警告：自律ツール未実行エラー】\n"
                            "あなたはツール関数（image_search または web_search）を呼び出さずに、テキスト内で架空の画像URLを捏造したか、口約束だけで回答しようとしました。\n"
                            "架空のURLの捏造や口約束は重大な規約違反です！テキストでの言い訳や捏造URLは不要です。今すぐ直ちに `image_search` 関数を呼び出して実際の画像データを取得してください。"
                        )
                        gemini_history.append(content)
                        gemini_history.append(content_types.to_content({
                            "role": "user",
                            "parts": [{"text": enforce_msg}]
                        }))
                        response = await asyncio.to_thread(model.generate_content, gemini_history)
                        self.log_response_info(response)
                        continue
                break

            # De-duplicate concurrent video_analysis and music_analysis if targeting the same video
            has_video = any(fc.name == "video_analysis" for fc in function_calls)
            has_music = any(fc.name == "music_analysis" for fc in function_calls)
            if has_video and has_music:
                v_fc = next(fc for fc in function_calls if fc.name == "video_analysis")
                m_fc = next(fc for fc in function_calls if fc.name == "music_analysis")
                v_args = dict(v_fc.args) if hasattr(v_fc, "args") else {}
                m_args = dict(m_fc.args) if hasattr(m_fc, "args") else {}
                v_url = (v_args.get("url") or "").strip()
                m_url = (m_args.get("url") or "").strip()
                from services.tools.video_analysis_tool import VideoAnalysisTool
                v_id = VideoAnalysisTool.extract_video_id(v_url) if v_url else None
                m_id = VideoAnalysisTool.extract_video_id(m_url) if m_url else None
                if (v_url and m_url and v_url == m_url) or (v_id and m_id and v_id == m_id):
                    logger.info("De-duplicating concurrent video_analysis and music_analysis on video %s: prioritizing video_analysis.", v_url)
                    function_calls = [fc for fc in function_calls if fc.name != "music_analysis"]

            reanalyze_triggers = ("re-analyze", "reanalyze", "again", "重新", "再分析", "重跑", "didn't use", "没用工具", "沒用工具", "fuck you", "force", "fresh", "重調用")
            user_wants_reanalysis = any(t in user_message.lower() for t in reanalyze_triggers)

            logger.info("Gemini invoked %d tool call(s) in round %d", len(function_calls), rounds)
            response_parts = []
            for fc in function_calls:
                fc_name = fc.name
                fc_args = dict(fc.args) if hasattr(fc, "args") else {}
                if guild_id and "guild_id" not in fc_args:
                    fc_args["guild_id"] = guild_id
                if user_wants_reanalysis and fc_name in ("video_analysis", "youtube_analysis"):
                    fc_args["force_refresh"] = True

                # Attach dynamic Discord progress reporter for long-running tools
                long_running_tools = {
                    "video_analysis",
                    "web_search",
                    "fetch_url",
                    "image_search",
                    "crawl_images",
                    "inspect_image",
                    "python_interpreter",
                    "music_to_midi",
                    "music_analysis",
                    "midi_analysis",
                    "youtube_download",
                }
                if (
                    channel
                    and hasattr(channel, "send")
                    and "progress_reporter" not in fc_args
                    and fc_name in long_running_tools
                ):
                    try:
                        if fc_name == "video_analysis":
                            target = fc_args.get("url") or fc_args.get("filename") or ""
                            status_text = f"🎬 **[Video Analysis]** 正在啟動影片多模態分析{f'：{target}' if target else ''}..."
                        elif fc_name == "web_search":
                            query = fc_args.get("query") or ""
                            status_text = f"🔍 **[Web Search]** 正在搜尋即時網路資訊：`{query}`..."
                        elif fc_name == "fetch_url":
                            url = fc_args.get("url") or ""
                            status_text = f"🌐 **[Web Browse]** 正在抓取並解析網頁：{url}..."
                        elif fc_name == "image_search":
                            query = fc_args.get("query") or ""
                            status_text = f"🖼️ **[Image Search]** 正在搜尋圖片素材：`{query}`..."
                        elif fc_name == "crawl_images":
                            url = fc_args.get("url") or ""
                            status_text = f"🕷️ **[Image Crawl]** 正在爬取網頁圖片：{url}..."
                        elif fc_name == "inspect_image":
                            status_text = "🔍 **[Image Inspect]** 正在深入解析圖片畫面細節..."
                        elif fc_name == "python_interpreter":
                            desc = fc_args.get("description") or "Python Script"
                            status_text = f"💻 **[Python]** 正在執行資料分析與繪圖程式碼 ({desc})..."
                        elif fc_name == "music_to_midi":
                            status_text = "⏳ **[Audio-to-MIDI]** 正在連線 AudioMIDI Studio 啟動轉譜服務..."
                        elif fc_name == "music_analysis":
                            status_text = "⏳ **[Music Analysis]** 正在啟動音樂轉譜與和聲理論分析管線..."
                        elif fc_name == "midi_analysis":
                            status_text = "⏳ **[MIDI Analysis]** 正在進行樂理與和聲理論分析..."
                        elif fc_name == "youtube_download":
                            status_text = "⏳ **[YouTube Download]** 正在連線 AudioMIDI Studio 下載媒體..."
                        else:
                            status_text = f"⏳ 正在啟動 `{fc_name}` 處理..."

                        status_msg = await channel.send(status_text)
                        fc_args["progress_reporter"] = DiscordProgressReporter(message=status_msg)
                    except Exception as exc:
                        logger.warning("Could not send tool progress status message: %s", exc)

                tool_output = await tool_registry.execute(fc_name, **fc_args)

                # Finalize progress reporter if not explicitly marked finished
                reporter = fc_args.get("progress_reporter")
                if reporter and isinstance(reporter, DiscordProgressReporter) and not getattr(reporter, "is_finished", False):
                    default_finish_map = {
                        "video_analysis": "✅ **[Video Analysis]** 影片多模態視覺音訊分析完成！",
                        "web_search": "✅ **[Web Search]** 搜尋完成！",
                        "fetch_url": "✅ **[Web Browse]** 網頁內容解析完成！",
                        "image_search": "✅ **[Image Search]** 圖片檢索完成！",
                        "crawl_images": "✅ **[Image Crawl]** 圖片爬取完成！",
                        "inspect_image": "✅ **[Image Inspect]** 圖片解析完成！",
                        "python_interpreter": "✅ **[Python]** 程式碼執行完成！",
                        "music_to_midi": "✅ **[Audio-to-MIDI]** 轉譜完成！",
                        "music_analysis": "✅ **[Music Analysis]** 音樂轉譜與和聲理論分析完成！",
                        "midi_analysis": "✅ **[MIDI Analysis]** 樂理分析完成！",
                        "youtube_download": "✅ **[YouTube Download]** 下載完成！",
                    }
                    try:
                        await reporter.finish(default_finish_map.get(fc_name, f"✅ `{fc_name}` 處理完成！"))
                    except Exception as fin_exc:
                        logger.debug("Failed to finalize tool progress reporter: %s", fin_exc)
                logger.info(
                    "\n==================== [TOOL EXECUTION RESULT: %s] ====================\n"
                    "Args: %s\n"
                    "Output:\n%s\n"
                    "=====================================================================",
                    fc_name, fc_args, tool_output
                )
                response_parts.append({
                    "function_response": {
                        "name": fc_name,
                        "response": {"result": tool_output}
                    }
                })

                # Record compact preview for history preservation
                preview = tool_output.strip()
                if len(preview) > 600:
                    preview = preview[:600] + "... (truncated)"
                executed_tool_summaries.append(f"[Tool: {fc_name} args={fc_args} -> {preview}]")

            gemini_history.append(content)
            parts_to_send = list(response_parts)
            if function_calls:
                tool_names_str = ", ".join(fc.name for fc in function_calls)
                parts_to_send.append({
                    "text": (
                        f"【ツール分析結果・完全保持＆主動深層擴充プロトコル (Full Fidelity & Proactive Expansion Protocol)】\n"
                        f"今回実行されたツール（{tool_names_str}）から得られた分析レポート・タイムライン・詳細解説は、\n"
                        f"【絶対に要約・圧縮・省略・短縮してはなりません！】\n"
                        f"あなたの最終回答の情報量・詳細度・記述の長さは、ツールの元出力と同等、あるいはそれを大幅に上回る充実したもの（元の分析より絶対に小さく/短くしないこと）にしてください。\n"
                        f"1. タイムライン（すべての MM:SS）、各章の論点、具体的な技術名・パラメータ・楽譜分析・引用・解説を 100% 完全にすべて出力に含めてください。\n"
                        f"2. その上で、各項目に対して背景理論、音響的・楽理的メカニズム、DAW（Cubase/Logic/FL Studio等）での具体的な再現・実践手法、クリエイターへの応用アドバイスを【積極的に深掘り・拡張・補足（Proactively Expand & Elaborate）】してください。\n"
                        f"編集してよいのは「冒頭のキャラクター挨拶・呼びかけ」「キャラクターの口調」「末尾の締めくくりや感想」の付加のみです。"
                    )
                })

            gemini_history.append(content_types.to_content({
                "role": "user",
                "parts": parts_to_send
            }))

            response = await asyncio.to_thread(model.generate_content, gemini_history)
            self.log_response_info(response)

        if executed_tool_summaries:
            self.last_tool_summary = "\n".join(executed_tool_summaries)

        return self.extract_clean_text(response) or "No response."

    async def describe_image(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        text: str = ""
    ) -> str:
        """Analyze an image and return a description."""
        text = text or "Describe this image in detail."
        parts = [
            {"mime_type": mime_type, "data": image_bytes},
            {"text": text},
        ]
        logger.debug("describe_image() mime_type=%s text=%r", mime_type, text)
        response = await asyncio.to_thread(self._model.generate_content, parts)
        self.log_response_info(response)
        return self.extract_clean_text(response) or "No description."

    async def fix_grammar(self, text: str) -> str:
        """Return a grammar-corrected version of the input text."""
        prompt = (
            "You are a helpful editor. Rewrite the user's text with correct grammar, spelling, "
            "and natural phrasing. Preserve original meaning and tone, "
            "and tell me where there are grammar mistakes "
            "(Language can be Japanese, Chinese, and English).\n\n"
            f"Text: {text}"
        )
        logger.debug("fix_grammar() text=%r", text)
        model = genai.GenerativeModel(
            self._model_text,
            generation_config=genai.GenerationConfig(temperature=self._temperature)
        )
        response = await asyncio.to_thread(model.generate_content, prompt)
        self.log_response_info(response)
        return self.extract_clean_text(response) or text

    async def compact_memory_text(
        self,
        current_memory: str,
        recent_history_text: str,
        guild_name: str = "",
        max_words: int = 10000
    ) -> str:
        """Compact existing memory.md with recent chat history into a concise Markdown summary."""
        prompt = (
            "You are a memory consolidation assistant for an AI Discord bot.\n"
            "Your job is to update and compact the server's persistent Markdown memory file (memory.md).\n\n"
            f"=== CURRENT SERVER MEMORY ({guild_name}) ===\n"
            f"{current_memory.strip()}\n\n"
            f"=== RECENT CONVERSATIONS ===\n"
            f"{recent_history_text.strip()}\n\n"
            "=== INSTRUCTIONS ===\n"
            "1. Merge new information from recent conversations into the memory document.\n"
            "2. Keep it structured in clean Markdown with sections:\n"
            f"   # Server Memory: {guild_name or '<Guild Name>'}\n\n"
            f"   - **Guild Name**: {guild_name or '<Guild Name>'}\n"
            "   - **Guild ID**: <Guild ID>\n"
            "   - **Last Updated**: <YYYY-MM-DD HH:MM:SS>\n\n"
            "   ## Known Members (bullet points of user names, titles, topics, personality)\n"
            "   ## Server Facts & Lore (bullet points of server rules, inside jokes, facts)\n"
            "   ## Recent Highlights (short bullet summary of recent notable conversations or events)\n"
            "3. COMPACT & SUMMARIZE aggressively to save tokens: discard trivial chatter, keep facts concise.\n"
            f"4. NEVER exceed {max_words:,} words. Retain essential context while keeping it structured.\n"
            "5. Retain previously known valid member facts—do not wipe out past lore.\n"
            "6. Output ONLY the raw Markdown content. Do NOT include markdown code block wrappers (```markdown ... ```) or conversational commentary.\n"
        )
        model = genai.GenerativeModel(
            self._model_text,
            generation_config=genai.GenerationConfig(temperature=self._temperature)
        )
        response = await asyncio.to_thread(model.generate_content, prompt)
        self.log_response_info(response)
        return self.extract_clean_text(response) or current_memory

    async def analyze_video(
        self,
        video_source: Union[str, Path, bytes],
        prompt: str = "",
        mime_type: str = "video/mp4",
        filename: Optional[str] = None,
    ) -> str:
        """Analyze a video via direct URL (e.g. YouTube) or local file upload using multimodal models."""
        prompt = prompt or (
            "請詳細分析這部影片的內容：\n"
            "1. 核心主題與情境摘要\n"
            "2. 詳細時間軸 (MM:SS) 記錄關鍵動作、轉折與亮點\n"
            "3. 畫面關鍵細節與文字 (包含畫面中出現的字卡/程式碼/畫面動作/音效)\n"
            "4. 結論與心得摘要\n"
            "請以結構化繁體中文 Markdown 格式回答。"
        )

        uploaded_file = None
        try:
            # Check if video_source is a URL (e.g. YouTube)
            if isinstance(video_source, str) and (
                video_source.startswith("http://") or video_source.startswith("https://")
            ):
                parts = [
                    {"file_data": {"mime_type": mime_type, "file_uri": video_source}},
                    {"text": prompt},
                ]
            else:
                # Local file path or raw bytes
                temp_path: Optional[Path] = None
                if isinstance(video_source, (str, Path)):
                    path_obj = Path(video_source)
                    if not path_obj.exists():
                        return f"Error: Local video file not found at {video_source}"
                    temp_path = path_obj
                elif isinstance(video_source, (bytes, bytearray)):
                    clean_fname = filename or "temp_video.mp4"
                    import tempfile
                    suffix = Path(clean_fname).suffix or ".mp4"
                    tfile = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
                    tfile.write(bytes(video_source))
                    tfile.flush()
                    tfile.close()
                    temp_path = Path(tfile.name)
                else:
                    return "Error: Invalid video source provided."

                # Upload to Gemini File API
                logger.info("Uploading video to Gemini File API: %s", temp_path)
                uploaded_file = await asyncio.to_thread(
                    genai.upload_file, path=str(temp_path), mime_type=mime_type
                )
                logger.info("Uploaded video to File API: %s (%s)", uploaded_file.name, uploaded_file.uri)

                # Wait until file is ACTIVE
                for _ in range(45):
                    file_info = await asyncio.to_thread(genai.get_file, uploaded_file.name)
                    state_name = getattr(file_info.state, "name", str(file_info.state))
                    if state_name == "ACTIVE":
                        break
                    elif state_name == "FAILED":
                        return "Error: Video processing failed in Gemini File API."
                    await asyncio.sleep(2)

                parts = [
                    uploaded_file,
                    {"text": prompt},
                ]

            target_model = self._video_model_text or "gemini-3.5-flash-lite"
            logger.info("Calling Gemini multimodal video analysis using model %s with prompt: %s", target_model, prompt[:80])
            model = genai.GenerativeModel(
                target_model,
                generation_config=genai.GenerationConfig(
                    temperature=self._temperature,
                    max_output_tokens=self._max_output_tokens,
                )
            )
            response = None
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                try:
                    response = await asyncio.to_thread(
                        model.generate_content,
                        parts,
                        request_options={"timeout": 360.0}
                    )
                    break
                except Exception as gen_exc:
                    last_exc = gen_exc
                    err_str = str(gen_exc)
                    if attempt == 0 and ("504" in err_str or "Deadline" in err_str or "timeout" in err_str.lower()):
                        logger.warning("Video analysis attempt 1 timed out (%s); retrying once...", gen_exc)
                        await asyncio.sleep(2.0)
                        continue
                    raise
            if response is None and last_exc is not None:
                raise last_exc
            self.log_response_info(response)
            return self.extract_clean_text(response) or "No response generated from video analysis."

        except Exception as exc:
            logger.exception("Video analysis failed: %s", exc)
            return f"Error analyzing video: {exc}"
        finally:
            if uploaded_file is not None:
                try:
                    await asyncio.to_thread(genai.delete_file, uploaded_file.name)
                    logger.info("Cleaned up Gemini File API video: %s", uploaded_file.name)
                except Exception as del_exc:
                    logger.warning("Failed to delete File API file %s: %s", uploaded_file.name, del_exc)

    def log_response_info(self, response) -> None:
        """Log token usage and safety feedback."""
        if hasattr(response, "usage_metadata"):
            logger.info(
                "Tokens used — prompt: %s, completion: %s, total: %s",
                response.usage_metadata.prompt_token_count,
                response.usage_metadata.candidates_token_count,
                response.usage_metadata.total_token_count
            )

        if hasattr(response, "prompt_feedback"):
            logger.debug("Safety rating: %s", response.prompt_feedback)

    @staticmethod
    def list_available_models(only_gemini: bool = False, exclude_pro: bool = True) -> List[Tuple[str, str]]:
        """Fetch available models from the Gemini API, optionally excluding 'pro' models."""
        models = []
        try:
            for model in genai.list_models():
                if "generateContent" not in model.supported_generation_methods:
                    continue

                model_id = model.name.split("/")[-1]

                if only_gemini and not (model_id.startswith("gemini") or model_id.startswith("gemma")):
                    continue

                if exclude_pro and "pro" in model_id.lower():
                    continue

                label = (
                    model_id.replace("-", " ")
                    .title()
                    .replace("Gemini", "Gemini")
                    .replace("Gemma", "Gemma")
                )
                models.append((label, model_id))

            models = models[::-1]
            logger.info("Available non-pro models: %s", models)
            return models[:25]
        except Exception as exc:
            logger.warning("Failed to list models from Gemini API: %s. Using default fallback list.", exc)
            return [
                ("Gemini 2.5 Flash", "gemini-2.5-flash"),
                ("Gemini 2.0 Flash", "gemini-2.0-flash"),
                ("Gemini 1.5 Flash", "gemini-1.5-flash"),
            ]


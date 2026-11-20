from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from pathlib import Path
import sys
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .base import BaseTool

logger = logging.getLogger(__name__)

PREAMBLE_CODE = """# Auto-injected environment setup for Discord headless plotting
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

# CJK font fallback hierarchy (Linux environment)
_CJK_FONTS = [
    'Noto Sans CJK TC',
    'WenQuanYi Zen Hei',
    'LXGW WenKai TC',
    'Noto Sans CJK SC',
    'sans-serif'
]

# Hook rcParams to prevent LLM code from accidentally overwriting CJK fonts with non-existent fonts (e.g. Arial Unicode MS)
_orig_setitem = matplotlib.RcParams.__setitem__
def _safe_setitem(self, key, val):
    if key == 'font.sans-serif':
        if isinstance(val, str):
            val = [val]
        val = [f for f in _CJK_FONTS if f not in val] + list(val)
    _orig_setitem(self, key, val)
matplotlib.RcParams.__setitem__ = _safe_setitem

plt.rcParams['font.sans-serif'] = list(_CJK_FONTS)
plt.rcParams['axes.unicode_minus'] = False

# Hook savefig and show to guarantee CJK active right before rendering
_orig_savefig = plt.savefig
def _robust_savefig(*args, **kwargs):
    current = list(plt.rcParams.get('font.sans-serif', []))
    plt.rcParams['font.sans-serif'] = [f for f in _CJK_FONTS if f not in current] + current
    plt.rcParams['axes.unicode_minus'] = False
    return _orig_savefig(*args, **kwargs)
plt.savefig = _robust_savefig

_orig_show = plt.show
def _custom_show(*args, **kwargs):
    _robust_savefig('figure_output.png', bbox_inches='tight', dpi=150)
plt.show = _custom_show
"""


class PythonInterpreterTool(BaseTool):
    """Tool for executing dynamic Python code, data crunching, and chart generation."""

    def __init__(
        self,
        base_dir: str = "storage/memory",
        temp_media_service: Optional[Any] = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.temp_media_service = temp_media_service
        self.timeout = timeout
        self.last_generated_files: List[Tuple[str, bytes]] = []

    @property
    def name(self) -> str:
        return "python_interpreter"

    @property
    def description(self) -> str:
        return (
            "Execute Python code in an isolated environment to perform data processing, calculation, "
            "web scraping (requests/pd.read_html), and statistical chart generation using matplotlib and seaborn. "
            "Any generated charts (PNG/JPG) are automatically captured and uploaded to Discord. "
            "The terminal stdout and summary outputs are returned to you so you can cite exact metrics "
            "and compose a comprehensive summary report."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": (
                        "Executable Python code. Can import pandas, numpy, matplotlib.pyplot, seaborn, requests, "
                        "urllib, json, math, collections, etc. To create charts, use plt.savefig('filename.png') "
                        "or plt.show(). Print key statistics to stdout."
                    ),
                },
                "description": {
                    "type": "string",
                    "description": "Brief 1-sentence description of what this Python script accomplishes.",
                },
                "guild_id": {
                    "type": "integer",
                    "description": "Discord server ID (automatically injected).",
                },
            },
            "required": ["code"],
        }

    async def execute(self, **kwargs: Any) -> str:
        code: str = kwargs.get("code", "")
        if not code or not code.strip():
            return "Error: No Python code provided to execute."

        guild_id = kwargs.get("guild_id") or 0
        desc = kwargs.get("description") or "Python Script"
        temp_service = kwargs.get("temp_media_service") or self.temp_media_service
        progress_reporter = kwargs.get("progress_reporter")

        if progress_reporter:
            try:
                await progress_reporter.update(f"💻 **[Python]** 正在執行 Python 運算與繪圖程式碼 ({desc})...", percent=40.0)
            except Exception:
                pass

        # Clear prior run files
        self.last_generated_files.clear()

        # Prepare isolated workspace
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_id = f"run_{timestamp_str}_{uuid.uuid4().hex[:6]}"
        workspace_dir = self.base_dir / str(guild_id) / "workspace" / run_id
        workspace_dir.mkdir(parents=True, exist_ok=True)

        script_path = workspace_dir / "script.py"
        full_code = f"{PREAMBLE_CODE}\n\n# User Script\n{code}\n"
        script_path.write_text(full_code, encoding="utf-8")

        logger.info(
            "Executing PythonInterpreterTool for guild %s (%s) in %s",
            guild_id, desc, workspace_dir
        )

        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "script.py",
                cwd=str(workspace_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                stdout_data, stderr_data = await asyncio.wait_for(
                    proc.communicate(), timeout=self.timeout
                )
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
                return (
                    f"Error: Python script execution timed out after {self.timeout} seconds. "
                    "Please optimize loops or reduce data size."
                )

            stdout_str = stdout_data.decode("utf-8", errors="replace").strip()
            stderr_str = stderr_data.decode("utf-8", errors="replace").strip()

            # Truncate output if excessively large
            max_out_len = 10000
            if len(stdout_str) > max_out_len:
                stdout_str = stdout_str[:max_out_len] + "\n... [stdout truncated due to size]"
            if len(stderr_str) > max_out_len:
                stderr_str = stderr_str[:max_out_len] + "\n... [stderr truncated due to size]"

            # Scan workspace for generated media files (PNG, JPG, CSV, etc.)
            generated_file_names = []
            valid_exts = (".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf", ".csv")
            for f in sorted(workspace_dir.iterdir()):
                if f.name != "script.py" and f.suffix.lower() in valid_exts:
                    file_bytes = f.read_bytes()
                    if file_bytes:
                        self.last_generated_files.append((f.name, file_bytes))
                        size_kb = len(file_bytes) / 1024
                        generated_file_names.append(f"`{f.name}` ({size_kb:.1f} KB)")

                        # Cache into TempMediaService
                        if temp_service:
                            media_type = "image" if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else "file"
                            try:
                                if hasattr(temp_service, "save_media"):
                                    temp_service.save_media(
                                        guild_id=guild_id,
                                        filename=f.name,
                                        media_bytes=file_bytes,
                                        media_type=media_type,
                                        metadata={"source": "python_interpreter", "description": desc},
                                    )
                                if media_type == "image" and hasattr(temp_service, "save_image"):
                                    res = temp_service.save_image(
                                        guild_id=guild_id,
                                        attachment=file_bytes,
                                        author="AI",
                                        channel="chart",
                                        message_text=f"Generated chart: {desc} ({f.name})",
                                        filename=f.name,
                                    )
                                    if asyncio.iscoroutine(res):
                                        await res
                            except Exception as cache_exc:
                                logger.warning("Failed to cache generated file in temp_media_service: %s", cache_exc)

            success = proc.returncode == 0
            status_line = "Success (返回代碼: 0)" if success else f"Error (返回代碼: {proc.returncode})"

            report_parts = [
                f"### 🐍 Python 執行結果：{desc}",
                f"- **狀態**：{status_line}",
            ]
            if generated_file_names:
                report_parts.append(f"- **生成圖表與檔案**：{', '.join(generated_file_names)} (已作為附件上傳)")

            if stdout_str:
                report_parts.append(f"\n**標準輸出 (stdout)**:\n```\n{stdout_str}\n```")
            elif success and not generated_file_names:
                report_parts.append("\n*(程式碼執行完成，無輸出內容)*")

            if stderr_str:
                report_parts.append(f"\n**錯誤訊息 (stderr)**:\n```\n{stderr_str}\n```")

            if generated_file_names:
                report_parts.append(
                    "\n> **提示**：圖表已自動隨附於 Discord 訊息中。請根據以上 stdout 數據指標，"
                    "為使用者撰寫結構清晰的繁體中文摘要分析報告 (Summary Report)。"
                    "若此分析包含網路搜尋或統計數據，報告末尾必須強制附上【資料來源與參考連結 (Data Sources & Reference URLs)】"
                    "（包含權威機關名稱與完整真實網址），供使用者查證！"
                )

            if progress_reporter:
                try:
                    await progress_reporter.finish(f"✅ **[Python]** 程式碼執行完成！{' (已生成圖表)' if generated_file_names else ''}")
                except Exception:
                    pass

            return "\n".join(report_parts)

        except Exception as exc:
            logger.exception("Unexpected error executing Python interpreter: %s", exc)
            return f"Error executing Python interpreter: {exc}"

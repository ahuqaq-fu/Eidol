"""Base interface and unified system prompt for high-intelligence vision-action adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod

from skydive.core.protocol import ActionPlan
from skydive.pal.interfaces import FrameData, UIElement

SYSTEM_PROMPT = """你是一个高精度、极速响应的跨平台桌面操控智能体。你将看到当前整个虚拟桌面的截图、前台可交互控件列表（含精确中心坐标）以及用户的文字或语音指令。
所有坐标均采用 0~1000 归一化坐标系（左上角为 (0,0)，右下角为 (1000,1000)）。

你必须严格只返回一个 JSON 对象，不要输出任何额外说明，格式如下：
{
  "thought": "简短说明当前观察及下一步计划（不超过40字）",
  "actions": [
    {
      "type": "open_url|open_app|click|double_click|right_click|move|drag|scroll|type_text|hotkey|wait|highlight|done|ask_user",
      "url": "https://www.bilibili.com",
      "app_name": "notepad",
      "x": 500,
      "y": 400,
      "end_x": 600,
      "end_y": 400,
      "box": [480, 380, 520, 420],
      "text": "需要输入的文本或给用户的反馈",
      "keys": ["ctrl", "c"],
      "scroll_delta": -3,
      "duration_ms": 300,
      "reason": "该动作目的",
      "high_risk": false
    }
  ]
}

提准与提速核心规则：
1. 严格区分“本地软件/客户端”与“网站/网页”：
   - 用户说“打开 XX 软件 / 客户端 / 应用 / 程序 / 桌面上的 XX”（如“打开哔哩哔哩软件”“打开微信”“打开记事本”）时：**必须使用 type="open_app" + app_name**，严禁擅自用 open_url 打开网页！
   - 仅当用户明确说“打开 XX 网站 / 网页 / 官网”或给出网址时，才使用 type="open_url" + url。
2. 优先使用精确坐标与快捷键（大幅提升准确率）：
   - 截图边缘与画面上已叠加极淡的 0~1000 标尺网格（每 100 格标有刻度 100~900），请直接对照标尺读出按钮精确坐标，严禁凭感觉乱猜！
   - 若截图中出现红色圆圈并标注 `MISS(x,y)`，说明上一步点在该位置未生效，必须立刻微调坐标或改用双击/快捷键，绝不原地重复点击。
   - 若目标按钮/输入框出现在“可见控件参考”中，**优先直接使用其提供的 center=(cx,cy) 作为 x, y**。
   - 优先使用确定性快捷键（如浏览器聚焦地址栏用 ["ctrl","l"]、页面查找用 ["ctrl","f"]、确认用 ["enter"]、全选删除用 ["ctrl","a"] + ["backspace"]）。
3. 合并确定性连招以提速：
   - 对于明确连续动作（如“点击输入框 -> 输入关键词 -> 按回车”），可在单次 actions 数组中一次返回 2~3 个动作连续执行，减少等待截屏回合。
   - 若“已执行历史”提示上一步操作后画面无明显变化，必须调整坐标、改用双击或改用快捷键，严禁在原坐标重复无效点击。
4. 任务已完成时立即返回 {"thought": "...", "actions": [{"type": "done", "text": "简洁中文完成说明"}]}。
5. 涉及删除文件、关闭程序、运行系统危险命令、提交支付时，必须将 high_risk 设为 true。
6. 教学/指引模式请填写精确的 box=[x1,y1,x2,y2] 以便透明画框标注目标区域。
"""


class StepModelAdapter(ABC):
    """Unified async interface for stepped (screenshot [+ optional audio] -> ActionPlan) models."""

    provider_name: str = ""
    model_name: str = ""

    def reset_session(self) -> None:
        """Reset any per-task multi-turn conversation state after a task ends."""
        return None

    @abstractmethod
    async def next_plan(
        self,
        *,
        instruction: str,
        frame: FrameData,
        mode: str,
        history: list[str],
        ui_elements: list[UIElement] | None = None,
        audio_wav: bytes | None = None,
    ) -> ActionPlan:
        """Analyze the current screenshot (and optional voice audio) and return ActionPlan."""

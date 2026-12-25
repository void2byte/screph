# 代码代理指令: PyAutoGUI
## 已选 runtime：PyAutoGUI

此明确选择的配置使用 `python_environment_contract` 所描述的项目环境中的 PyAutoGUI；
没有该契约的项目使用所选的 `script.runtime`。PyAutoGUI 与 Screph 输入库相互独立；
硬件不可用不意味着可以改用 PyAutoGUI。缺少导入时需要准备环境，不要在程序中安装软件包。

通过 `load_project_elements` 按绝对路径加载项目文件。生成的根目录 `main.py` 中的
`PROJECT_PATH` 指向同目录的描述文件，无需修改。程序启动时打开一次
`open_project_window_binding`，并在整个运行期间保持打开。窗口项目由用户选择窗口，
其他项目得到 `None`。

使用 `GuiElement.area`，而非 JSON 中的原始 `bounding_box`；不要重复叠加窗口偏移。
此示例仅适用于任务明确要求的坐标操作。图像/OCR 任务必须先使用所选 CV 配方定位目标，
再对新的识别结果执行操作。

```python
import pyautogui
from automation_runtime import load_project_elements, open_project_window_binding

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.3

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        elements = {element.id: element for element in load_project_elements(
            project_path, window_binding=window_binding)}
        x, y, width, height = elements[element_id].area
        pyautogui.click(x + width // 2, y + height // 2)
```

保持 `pyautogui.FAILSAFE` 启用并限制等待时间。`pyautogui.hotkey("ctrl", "s")`
用于组合键；`pyautogui.write` 不是通用 Unicode 输入方法，应明确实现任务的文本输入要求。
找不到匹配时应超时，不得悄悄点击保存的坐标。先验证无输入的识别逻辑，
再在任务允许的范围内执行 live 操作。

# 代码代理指令: Screph Automate
## 已选 runtime：Screph Automate

使用已安装的 `automation_runtime` facade。应用程序执行识别、决策和输入；
代码代理负责编写程序。用户在输入设置中选择 backend 和设备。不要构造 InputConfig、
切换 backend 或添加隐藏的 DLL/WinAPI fallback。缺少设备阻止 live 输入，不阻止代码准备。

每次调用 `load_project` 都会返回带有独立控制器的 `(bot, elements)`。
用 `with bot:` 关闭控制器。`load_project_elements` 只返回元素。
两者都接受项目文件的绝对路径。生成的根目录 `main.py` 中的 `PROJECT_PATH`
指向同目录的描述文件，无需修改。程序启动时打开一次
`open_project_window_binding`，并在整个运行期间保持打开。窗口项目由用户选择窗口，
其他项目得到 `None`。

`GuiElement.area` 是全局物理屏幕坐标 `(x, y, width, height)`；不要将 JSON 中的原始
`bounding_box` 直接用于输入，也不要再次叠加窗口偏移。图像/OCR 任务应使用新的匹配结果，
而非样例坐标。

```python
from automation_runtime import (
    get_am_parameters, load_project, open_project_window_binding,
    wait_for_image_on_screen,
)

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        bot, _ = load_project(project_path, window_binding=window_binding)
        with bot:
            threshold, timeout, interval = get_am_parameters()
            match = wait_for_image_on_screen(
                bot, element_id, threshold=threshold, timeout=timeout, interval=interval)
            if match is None:
                raise TimeoutError(element_id)
            bot.click_bbox(match)
```

模板名称为 `GuiElement.id`。图像和文本搜索返回 `(left, top, right, bottom)`：
请用 `bot.click_bbox` 点击匹配结果，不要用 `click_in_area`。
单色模板不会匹配任何位置。未指定 `region` 时搜索所有显示器。

`automation_runtime` 中的 `click_in_area(area)`、`type_text(text)`、`press_key(key)`、
`press_hotkey("ctrl", "s")`、`drag_from_to(from_area, to_area)` 和
`scroll(amount, direction="down")` 使用已选输入库；`amount` 不能为负数。
为图像/OCR 等待设置超时。任务指定的阈值优先于 Automation Manager 的值。
输入设置管理键盘布局及精确/拟人输入；`type_text` 不切换目标应用的键盘布局，布局不一致或 Caps Lock 开启时报错。

保留中止路径。`run_verified_action(bot, action, postcondition)` 只执行一次输入，
随后重复观察；只有 `result.confirmed` 才证明视觉后置条件。
不要重试结果不确定的输入。`AM_ACTUATION_MODE=record` 不执行真实输入，也不能证明 live 输入成功。关闭/停止输入会结束会话。

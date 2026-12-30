# 代码代理指令: Screph Automate

## 任务与文件

根据用户任务、标注及图像证据编写应用程序。首先阅读已提供的指令和数据 JSON
（或所选 `agent_document_projection`），其余文件按需读取。
结果根目录中的 JSON 是描述文件，其 `source_project_ref` 是 canonical 项目文件
相对于描述文件所在目录的路径。`automation_runtime` 函数接受这两个文件，始终读取 canonical 文件。
使用已交付的路径，不要猜测文件名或依赖 Screph 源码目录。

## 理解项目

- `description_human` 表示用户意图。实现视觉识别时，查看实际源图及相关区域/掩码。
  标注框是 ROI 或样例，不代表检测已成功。保留来源、帧标识和坐标映射；
  截图、ROI 与屏幕坐标不能混用。
- 数据集区域是训练样例。数据集关系指向未来模型的数据来源；
  单一样例或尚未训练的数据集不是模型。
- 已配置的处理操作可能尚未运行。预览、已应用的处理流程和保存的输出是不同状态。
  重现某次计算时，通过结果 manifest 解析 `cv_run_id`。

| 按需读取的契约 | 集成规则 |
| --- | --- |
| `cv_delivery.mode`、`cv_code_delivery_index` | `code` 模式导入已交付的入口和依赖，不要根据参数重写。读取任务所用 subjects 的公开 API。完整 helpers 用于执行，仅在诊断或修改时阅读其内部实现。`parameters` 模式实现所声明的配方。 |
| 图像/掩码引用 | `.image.json`（`screph.image-view.v1`）可表示源图 + ROI + alpha。使用交付的 reader 或 `automation_runtime` 中的加载器，不要将描述文件传给 `cv2.imread`。保留通道顺序、掩码和坐标映射。 |
| `ml_model_deployment_index` | 使用已激活的 promoted 部署及其 preprocessing、output mapping、uncertainty policy 和哈希。缺少权重/runtime 会阻止该集成；不得用样例、其他模型或虚构结果代替。 |
| `python_environment_contract` / `ENVIRONMENT.md` | 使用声明的解释器及依赖管理方式。不要导入 Screph GUI，也不要让程序自行安装软件包。 |

## 修改与验证

遵守任务的 `write_policy`，保留用户修改、不可变 handoff、canonical 输入及 CV 档案。
随任务传递的选区是对已保存数据的补充。执行适用的 `verification`，报告修改文件、
实际结果及剩余阻碍。识别测试应包含目标移动和目标缺失，不能只验证标注样例。
保存或生成代码本身不会执行程序。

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

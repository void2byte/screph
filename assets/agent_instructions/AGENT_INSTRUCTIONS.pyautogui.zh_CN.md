# 代码代理指令: PyAutoGUI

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

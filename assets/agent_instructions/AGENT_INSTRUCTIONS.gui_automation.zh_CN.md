# 代码代理指令: GUI 任务：未选择输入库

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

## 配置

此配置未选择输入库。实现识别和任务逻辑；添加输入操作前必须明确选择 runtime。不要自动选用 PyAutoGUI 或 Screph Automate。

"""Finite, filesystem-only language resources for personal authoring workspaces."""
from __future__ import annotations

LOCALES = {"ru-RU": "ru-RU", "ru_RU": "ru-RU", "en-US": "en-US",
           "en_US": "en-US", "zh-CN": "zh-CN", "zh_CN": "zh-CN"}


def normalize_locale(value):
    if not isinstance(value, str) or value not in LOCALES:
        raise ValueError("plugin_authoring_locale_invalid")
    return LOCALES[value]


def documents(locale, *, title, plugin_id, objective, host):
    """Non-Russian scaffolds; the original Russian templates remain with their owner."""
    if locale == "en-US":
        return {
            "README.md": f"# {title}\n\nPersonal Screph plugin. Read `CDK_GUIDE.md`, `cdk/START_HERE.md` and `cdk/contract.json`.\n\n"
            "Open `UI_TASK.md` in Screph Code. The Agent prepares changes for your request; "
            "the task is not submitted automatically. After review, connect this folder through "
            "Extensions and restart Screph. Connecting allows local Python to execute with "
            "the application's permissions. Connection requires neither pip nor network access.\n",
            "AGENTS.md": "# Personal plugin rules\n\n"
            "Read `UI_TASK.md`, `CDK_GUIDE.md` and the supplied `cdk/contract.json`. Use only available "
            "public/host contracts; owner_spi is not an external API. Do not seek or require Screph "
            "source code. Work only in this personal folder. Do not change the environment, install "
            "packages, use the network, or automatically connect or run the plugin. Do not change "
            "Python sys.path. Use relative imports within the package. Qt UI belongs to the GUI "
            "thread; cancel and finish background jobs through PluginHandle before removing UI. "
            "Check available slots/services with host.describe(). Write implementation comments "
            "and the completion report in English.\n",
            "UI_TASK.md": f"# Task: {title}\n\nType: Code work\nPlugin: `{plugin_id}`\nHost: `{host}`\n\n{objective.strip()}\n\n"
            "Work only in this personal folder. Read AGENTS.md, then CDK_GUIDE.md and the CDK. "
            "The template already implements a minimal QWidget contribution; extend it for the task. "
            "State separately which capabilities were verified and which contracts are unavailable. "
            "Do not run real actions without a separate user instruction. Write the completion "
            "report and user-facing plugin text in English.\n",
        }
    if locale == "zh-CN":
        return {
            "README.md": f"# {title}\n\nScreph 个人插件。请阅读 `CDK_GUIDE.md`、`cdk/START_HERE.md` 和 `cdk/contract.json`。\n\n"
            "在 Screph Code 中打开 `UI_TASK.md`。智能体根据您的请求准备修改；任务不会自动发送。"
            "检查完成后，通过“扩展”连接此文件夹并重启 Screph。连接后，本地 Python 代码将以应用程序的权限执行。"
            "连接过程无需 pip 或网络访问。\n",
            "AGENTS.md": "# 个人插件规则\n\n"
            "阅读 `UI_TASK.md`、`CDK_GUIDE.md` 和随附的 `cdk/contract.json`。仅使用可用的 public/host 契约；"
            "owner_spi 不是外部 API。不要查找或要求提供 Screph 源代码。仅在此个人文件夹内工作。"
            "不要修改环境、安装软件包、使用网络，也不要自动连接或运行插件。不要修改 Python sys.path。"
            "包内使用相对导入。Qt 界面属于 GUI 线程；移除界面之前，通过 PluginHandle 取消并结束后台任务。"
            "使用 host.describe() 检查可用的 slots/services。实现注释和完成报告使用简体中文。\n",
            "UI_TASK.md": f"# 任务：{title}\n\n类型：代码工作\n插件：`{plugin_id}`\nHost：`{host}`\n\n{objective.strip()}\n\n"
            "仅在此个人文件夹内工作。先阅读 AGENTS.md，再阅读 CDK_GUIDE.md 和 CDK。"
            "模板已实现最小的 QWidget 界面贡献；请根据任务扩展它。分别说明已验证的能力和缺失的契约。"
            "未经用户另行指示，不要执行实际操作。完成报告和插件的用户可见文本使用简体中文。\n",
        }
    raise ValueError("plugin_authoring_locale_invalid")


def draft_text(locale, task=None):
    fallback, prefix = {
        "ru-RU": ("Изучите личный плагин в этой папке и доступный CDK. Подготовьте изменения по задаче пользователя.",
                  "Прочитайте AGENTS.md и UI_TASK.md.\n\n"),
        "en-US": ("Review the personal plugin in this folder and the available CDK. Prepare changes for the user's task.",
                  "Read AGENTS.md and UI_TASK.md.\n\n"),
        "zh-CN": ("查看此文件夹中的个人插件和可用的 CDK，根据用户任务准备修改。",
                  "阅读 AGENTS.md 和 UI_TASK.md。\n\n"),
    }[locale]
    return fallback if task is None else prefix + task


def cdk_guide(locale):
    if locale == "en-US":
        return """# Installed Screph CDK guide

This personal folder contains the verified CDK exported by the installed application. It is sufficient for source-free plugin authoring. The files under `cdk/` and the supplied archive are contract evidence; keep them unchanged. This guide explains the supplied [entry guide](cdk/START_HERE.md) in English; [contract.json](cdk/contract.json) remains the exact machine-readable authority.

## Find the contract for each effect

List the requested effects: creating UI, reading frames or project snapshots, changing markup, saving, running a process, input, or network access. Match each to an operation in [contract.json](cdk/contract.json), [DATA_ACCESS_MAP.json](cdk/DATA_ACCESS_MAP.json) and the relevant `cdk/modules/*.json` file. [api-index.json](cdk/api-index.json) provides public imports, signatures, DTO fields and methods without implementation bodies. [manifest.json](cdk/manifest.json) records file hashes; `cdk/schemas/` contains versioned JSON Schemas. A declaration alone grants no authority over the running application.

## Availability and guards

`public_python` identifies a library API; live owner access may need injection or a session. `host_port` is scoped to the active host. `leased_transport` requires the application's current authorized session. `owner_spi` is an internal composition seam, and `proposed` describes an unimplemented extension: neither is an external callable API. Check the actual host with `host.describe()` before using its slots or services. An absent service is unavailable; do not obtain private Qt owners or guess internal methods. Preserve the operation's current identity, revision, busy state and scope guards. Use detached snapshots as observations, not mutable owner state.

## UI and lifecycle

Use only published slots and surfaces. The plugin creates its own QWidget/QAction and registers cleanup before partially installing resources. Qt UI stays on the GUI thread. Finish or cancel background work through PluginHandle before deleting widgets; shutdown is idempotent. Keep plugin preferences, project documents, window geometry and secrets with their respective owners. The main settings/account window `settings.main` is closed to plugin UI. Connecting a folder permits local Python with Screph's permissions; plugins are not an OS sandbox. Creating or opening this draft does not connect or execute it.

## Implementation and review

Read [AGENTS.md](AGENTS.md), [UI_TASK.md](UI_TASK.md), the supplied [workflow contracts](cdk/WORKFLOWS.md), [availability/version rules](cdk/COMPATIBILITY.md), and [extension contracts](cdk/modules/extensions.md). Implement only through supplied public contracts. Existing tool calls require their current scoped session and exact schemas; the CDK opens no persistent MCP endpoint and supplies no bearer token. Record missing contracts using [extension-requirements.schema.json](cdk/extension-requirements.schema.json). Report verified behavior and unavailable capabilities separately. After review, the user connects the personal folder through Extensions and restarts Screph. Do not install packages, change sys.path, use the network, or launch real actions without the user's separate instruction.
"""
    if locale == "zh-CN":
        return """# 已安装 Screph CDK 指南

此个人文件夹包含由已安装应用程序导出的、经过完整性验证的 CDK，可用于无需源代码的插件开发。`cdk/` 下的文件及随附归档是契约依据，请保持原样。本指南以简体中文解释随附的[入门指南](cdk/START_HERE.md)；[contract.json](cdk/contract.json) 仍是准确的机器可读契约。

## 为每个效果查找契约

先列出所需效果：创建界面、读取帧或项目快照、修改标注、保存、启动进程、输入或网络访问。将每个效果对应到 [contract.json](cdk/contract.json)、[DATA_ACCESS_MAP.json](cdk/DATA_ACCESS_MAP.json) 和相关的 `cdk/modules/*.json` 文件中的操作。[api-index.json](cdk/api-index.json) 提供公开导入路径、签名、DTO 字段和方法，不包含实现体。[manifest.json](cdk/manifest.json) 记录文件哈希；`cdk/schemas/` 包含版本化的 JSON Schema。接口声明本身不授予操作运行中应用程序的权限。

## 可用性与保护条件

`public_python` 表示库 API；访问实时数据所有者可能还需要注入或会话。`host_port` 受当前宿主的作用域限制。`leased_transport` 需要应用程序当前授权的会话。`owner_spi` 是内部组合接缝，`proposed` 描述尚未实现的扩展；两者都不是可供外部调用的 API。使用 slots 或 services 前，调用 `host.describe()` 检查实际宿主。缺失服务表示不可用，不得访问私有 Qt 所有者或猜测内部方法。遵守操作要求的当前身份、修订版本、忙碌状态和作用域保护（identity/revision/busy/scope）。分离的快照仅用于观察，不能当作可修改的所有者状态。

## 界面与生命周期

仅使用已发布的 slots 和 surfaces。插件自行创建 QWidget/QAction，并在可能发生部分安装之前注册清理操作。Qt 界面留在 GUI 线程。删除控件之前，通过 PluginHandle 完成或取消后台任务；shutdown 必须可重复调用。插件偏好、项目文档、窗口几何信息和秘密分别由各自的所有者管理。主设置及账户窗口 `settings.main` 不对插件界面开放。连接文件夹后，本地 Python 以 Screph 的权限运行；插件不是操作系统沙箱。创建或打开此草稿不会连接或执行插件。

## 实现与审查

阅读 [AGENTS.md](AGENTS.md)、[UI_TASK.md](UI_TASK.md)、随附的[工作流契约](cdk/WORKFLOWS.md)、[可用性和版本规则](cdk/COMPATIBILITY.md)以及[扩展契约](cdk/modules/extensions.md)。仅通过随附的公开契约实现功能。现有工具调用需要当前限定作用域的会话和准确的 Schema；CDK 不会开启持久 MCP 端口，也不提供 bearer token。按照 [extension-requirements.schema.json](cdk/extension-requirements.schema.json) 记录缺失的契约。分别报告已验证行为和不可用能力。审查后，由用户通过“扩展”连接个人文件夹并重启 Screph。未经用户另行指示，不要安装软件包、修改 sys.path、使用网络或启动实际操作。
"""
    return """# Поставленный Screph CDK

Эта папка содержит проверенный CDK установленной программы. Читайте [начало работы](cdk/START_HERE.md), [контракт](cdk/contract.json), [карту данных](cdk/DATA_ACCESS_MAP.json) и [индекс API](cdk/api-index.json). Сохраняйте поставленные файлы и архив без изменений; их хеши записаны в [manifest.json](cdk/manifest.json).

Сопоставьте каждый эффект с operation ID. `public_python` описывает библиотечный API, `host_port` — порт текущего host, `leased_transport` требует разрешённой сессии. `owner_spi` и `proposed` не являются внешним API. Проверяйте `host.describe()`, scope, identity, revision и busy guards; отсутствие сервиса не разрешает доступ к private owner. Snapshot является наблюдением, а не изменяемым состоянием владельца.

Используйте опубликованные slots, создавайте собственные QWidget/QAction на GUI thread и регистрируйте cleanup до частичной установки. PluginHandle завершает фоновые задачи до удаления UI; shutdown идемпотентен. Главное окно настроек/аккаунта `settings.main` закрыто для plugin UI. Подключение разрешает исполнение локального Python с правами Screph; это не OS sandbox. Подготовка и открытие черновика не подключают и не исполняют плагин.

Читайте [процессы](cdk/WORKFLOWS.md), [доступность](cdk/COMPATIBILITY.md) и [расширения](cdk/modules/extensions.md). Недостающие контракты описывайте по [схеме требований](cdk/extension-requirements.schema.json). CDK не создаёт MCP endpoint или bearer; tool calls требуют текущей ограниченной сессии. Отдельно укажите проверенное поведение и недоступные возможности. Подключение и перезапуск выполняет пользователь после проверки. Не меняйте среду, sys.path и поставленный CDK, не используйте сеть и не запускайте реальные действия без отдельного указания.
"""

# Screph

<details name="readme-language">
<summary><strong>Русский</strong></summary>
<a id="lang-ru"></a><br>

[English](#user-content-lang-en) · [简体中文](#user-content-lang-zh)

Screph — настольная программа для захвата, разметки и анализа изображений.
Разметку, настроенную обработку и описание задачи можно передать кодовому
агенту: он напишет прикладную программу, которая распознаёт изображение
и управляет мышью и клавиатурой.

Сайт: [screph.com](https://screph.com/ru/)

## Видеообзор Screph

[**▶ Смотреть обзор целиком на YouTube · 14:43**](https://youtu.be/9Dq_WlVLXkQ)

**1. Какие задачи решает Screph** · 1:31

https://github.com/user-attachments/assets/d0b1dce5-cb0f-4f48-9ec3-c4cb93c66ae4

<details>
<summary><strong>▶ Смотреть главы 2–11 на GitHub</strong></summary>

**2. От изображения до программы** · 0:44

https://github.com/user-attachments/assets/f5f9c625-f7f7-4bf1-a84c-0c66273cba87

**3. Захват и таймлайн** · 1:16

https://github.com/user-attachments/assets/907c632d-98f8-42c0-bddc-ce293f4f6bbf

**4. Разметка объектов на холсте** · 1:40

https://github.com/user-attachments/assets/29a6f883-55a2-49f3-9bad-e787938600fa

**5. Компьютерное зрение** · 2:08

https://github.com/user-attachments/assets/c9cf6402-2cf7-4ada-9754-ce820e9cddb2

**6. Обучение своей модели** · 0:48

https://github.com/user-attachments/assets/4ca971e5-693d-49ed-85aa-f2c371021364

**7. Работа с ИИ-агентом** · 1:34

https://github.com/user-attachments/assets/cd97f587-0053-400e-b462-59d070aae979

**8. Код и автоматизация** · 1:50

https://github.com/user-attachments/assets/92ebe3b8-0360-40f7-8fe1-748fd31bc152

**9. Станки, роботы и расширения** · 1:23

https://github.com/user-attachments/assets/1e4a5a0e-b04c-4b9e-b1cb-bca154318bc7

**10. Файлы проекта и конфиденциальность** · 1:17

https://github.com/user-attachments/assets/31714720-6ae5-48d4-ba65-e6443de59435

**11. Первый проект** · 0:32

https://github.com/user-attachments/assets/933df7ea-939b-48bb-a376-4bced1ba8967

</details>

**Главы на YouTube**

- [▶ 3:31 · Разметка объектов на холсте](https://youtu.be/9Dq_WlVLXkQ?t=211)
- [▶ 5:11 · Компьютерное зрение](https://youtu.be/9Dq_WlVLXkQ?t=311)
- [▶ 9:40 · Код и автоматизация](https://youtu.be/9Dq_WlVLXkQ?t=580)

### Видеопримеры на YouTube

| [▶ Сортировка деталей по размеру · 5:18](https://youtu.be/unCr4i2GInw) | [▶ Привязка траекторий ЧПУ по камере · 6:25](https://youtu.be/8aX697MCnFw) |
| --- | --- |
| [![Создание расширения для сортировки с ИИ-агентом](https://i.ytimg.com/vi/unCr4i2GInw/mqdefault.jpg)](https://youtu.be/unCr4i2GInw) | [![Определение положения заготовки по изображению с камеры](https://i.ytimg.com/vi/8aX697MCnFw/mqdefault.jpg)](https://youtu.be/8aX697MCnFw) |

## Что делает Screph

- Захватывает экран, окна, камеры, сетевые потоки и файлы, записывает их на таймлайн.
- Позволяет размечать изображения на холсте: элементы, признаки, области и связи.
- Обрабатывает изображения отдельными операциями, цепочками и графами: обнаружение,
  сегментация, распознавание текста, последовательности кадров.
- Готовит датасеты и обучает модели на размеченных изображениях.
- Принимает голосовые описания через локальное и облачное распознавание речи.
- Передаёт проект, настроенную обработку и задачу ИИ-агенту или встроенному
  редактору Screph Code.
- Даёт прикладным программам библиотеки захвата, распознавания и ввода мышью
  и клавиатурой.

## Что нужно для работы

- Основная платформа — Windows 11. Linux поддержан частично. В Linux и macOS команда
  `python3.12 scripts/portable_source.py setup` готовит ограниченное исходное окружение:
  файлы, разметка и базовое компьютерное зрение. Mac с процессором Intel не поддержан.
- Git и `winget`. Скрипт установки ставит один пакет Python из Git-репозитория,
  а недостающие системные инструменты получает через `winget`.
- Python `3.12`; скрипт установки сам поставит версию 3.12.10, если её нет.
- Несколько гигабайт на диске для Qt, OpenCV, PyTorch и других зависимостей.
- По желанию: Node.js для редактора Screph Code, Tesseract, микрофон, ключи нужных ИИ-
  и речевых сервисов. Модели могут скачиваться при первом использовании.

## Установка в Windows

Клонируйте репозиторий в короткую папку: некоторые пути внутри него длиннее
200 символов, а Windows по умолчанию ограничивает полный путь 260 символами.

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

Если вы получили ZIP-архив, распакуйте его в короткую папку, например `C:\screph`,
программой с поддержкой длинных путей, например 7-Zip: Проводник может с ними
не справиться. Затем выполните `.\setup.cmd` в папке, где лежит этот файл. Для установки
и здесь нужен Git, а обновить такую копию через `git pull` нельзя.

Скрипт можно запускать повторно. Через `winget` он ставит недостающие системные
инструменты: Git, Python 3.12.10, PowerShell 7 и 7-Zip. Затем создаёт окружения `.python`
и `.venv`, устанавливает пакеты Python и проверяет результат. Версии и контрольные суммы
пакетов записаны в `requirements/locks`: пакет, которого нет в списке или у которого другая
сумма, pip не установит. Один пакет берётся из Git, для него в списке указана точная ревизия.
Если установлен Node.js, скрипт собирает редактор Screph Code, а если установлен VS Code, добавляет в него
расширения PowerShell, Python и Pylance.

Для включения длинных путей Windows скрипт может запросить права администратора. Если
отказаться, установка выдаст предупреждение и продолжится; тогда держите Screph
в короткой папке.

| Параметр | Действие |
| --- | --- |
| `-RuntimeOnly` | Установить только пакеты, нужные самой программе: без инструментов тестирования, пакетов и редактора Screph Code |
| `-Run` | Запустить Screph после успешной проверки |
| `-InstallOCR` | Дополнительно установить Tesseract OCR |
| `-SkipVSCodeExtensions` | Не добавлять расширения в VS Code |
| `-DryRun` | Показать план команд, ничего не меняя |

## Запуск

```powershell
.\.venv\Scripts\python.exe main.py
```

Остальные параметры выводит `main.py --help`.

Чужой проект, шаблон или файл модели (`.pt`) может содержать код, который выполнится
с вашими правами. Открывайте только те, которым доверяете.

Вход в аккаунт, чат с разработчиком и отчёты о сбоях работают через
`https://screph.com`. Для чата и отчётов аккаунт не нужен. Отчёт о сбое отправляется
только с вашего согласия.

## Изменения от разработчика

В чате с разработчиком внутри программы можно попросить изменение. Если разработчик его
подготовит, вы увидите, что оно делает и какие файлы меняет, и сами решите, включать ли его.
Оно начинает работать после перезапуска, действует только в этой копии и не правит ваши
файлы. Программа принимает только изменение, подписанное ключом разработчика и сделанное
по вашему запросу.

Если что-то пошло не так, запустите исходную программу:

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` показывает полученные изменения, а
`python -m runtime.program_changes off 214` выключает изменение по запросу № 214. Здесь
тоже нужен Python из `.venv`.

## Проверка своей копии

Правки в клонированной копии показывают `git status` и `git diff`. Игнорируемых файлов и
пакетов в `.venv` они не показывают.

## Документация

- Вкладка **«Документация»** в программе открывает полную справку с сайта Screph
  на русском, английском и упрощённом китайском. Без сети она показывает сохранённую
  справку: оглавление и пять основных руководств на тех же языках.
- Дополнительные руководства из репозитория (на английском) перечислены
  в [docs/README.md](docs/README.md).

## Что нужно добавить самостоятельно

Скриптов сборки и установщика в репозитории нет: он предназначен для запуска
программы из исходного кода.

Редактор кода Screph Code не хранится здесь в собранном виде. Ему нужен Node.js: 20.19
или новее в ветке 20.x либо 22.12 или новее. Установите Node.js и снова выполните
`.\setup.cmd` или соберите редактор сами:

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

Без редактора не откроются Screph Code и редактор Python в узле компьютерного зрения;
остальная программа работает.

Сторонние бинарные файлы в репозитории не хранятся. Они нужны только аппаратным
режимам ввода и режимам с драйвером. `avrdude` и драйвер FakerInput возьмите у их
издателей. Готовые прошивки Arduino и их исходники лежат в `screph_input/arduino`.

Набор для разработки плагинов (CDK) — это архив, который собирается из этого же
репозитория. Без него Screph не сможет создать новый плагин. После установки
соберите его один раз:

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

Чтобы пересобрать архив после правок в `docs/cdk`, сначала удалите старый.

## Лицензия

Copyright (C) 2025-2026 void2byte

Screph распространяется под GNU Affero General Public License только версии 3
(`AGPL-3.0-only`), см. [LICENSE](LICENSE). Сторонние компоненты сохраняют свои лицензии
и уведомления; они лежат рядом с компонентами и в
[third_party_notices/](third_party_notices).

</details>

<details name="readme-language">
<summary><strong>简体中文</strong></summary>
<a id="lang-zh"></a><br>

[English](#user-content-lang-en) · [Русский](#user-content-lang-ru)

Screph 是一款用于捕获、标注和分析图像的桌面程序。您可以把标注、已配置的处理流程和任务说明交给代码智能体，由它编写能够识别图像并控制鼠标和键盘的应用程序。

网站：[screph.com](https://screph.com/zh-hans/)

## Screph 中文视频

| [▶ Screph 介绍：从图像到可运行程序 · 10:38](https://youtu.be/hyHWZfZxO-8) | [▶ 使用 AI 智能体创建扩展：按尺寸排序零件 · 6:04](https://youtu.be/1lJxqSJef3c) |
| --- | --- |
| [![Screph 中文介绍：从图像到可运行程序](https://i.ytimg.com/vi/hyHWZfZxO-8/mqdefault.jpg)](https://youtu.be/hyHWZfZxO-8) | [![使用 AI 智能体创建按尺寸排序零件的扩展](https://i.ytimg.com/vi/1lJxqSJef3c/mqdefault.jpg)](https://youtu.be/1lJxqSJef3c) |

## Screph 的功能

- 捕获屏幕、窗口、摄像头、网络流和文件，并将其录制到时间轴。
- 在画布上标注图像：元素、特征、区域和关系。
- 提供计算机视觉处理：用于检测、分割、文本识别（OCR）和帧序列的单个操作、处理链和处理图。
- 准备数据集，并使用已标注的图像训练模型。
- 通过本地和云端语音识别接收语音描述。
- 将项目、已配置的处理流程和任务交给 AI 智能体或内置编辑器 Screph Code。
- 为应用程序提供捕获、识别以及鼠标和键盘输入的库。

## 系统要求

- 主要平台是 Windows 11。Linux 仅部分支持。在 Linux 和 macOS 上，`python3.12 scripts/portable_source.py setup` 会准备功能有限的源码运行环境：文件、标注和基本的计算机视觉。不支持使用 Intel 处理器的 Mac。
- Git 和 `winget`。安装脚本会从 Git 仓库安装一个 Python 包，并通过 `winget` 获取缺少的系统工具。
- Python `3.12`。如果没有安装，安装脚本会安装 3.12.10 版本。
- 数 GB 磁盘空间，用于 Qt、OpenCV、PyTorch 和其他依赖项。
- 可选：用于 Screph Code 编辑器的 Node.js、Tesseract、麦克风，以及您要使用的 AI 和语音服务的 API 密钥。部分模型可能会在首次使用时下载。

## 在 Windows 上安装

请将仓库克隆到路径较短的文件夹：仓库内部分路径超过 200 个字符，而 Windows 默认将完整路径限制为 260 个字符。

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

如果您拿到的是 ZIP 压缩包，请使用支持长路径的程序（例如 7-Zip）将其解压到路径较短的文件夹，例如 `C:\screph`；文件资源管理器可能无法处理这些路径。然后在本文件所在的文件夹中运行 `.\setup.cmd`。这种方式同样需要 Git，而且这样的副本无法用 `git pull` 更新。

脚本可以随时重复运行。它通过 `winget` 安装缺少的系统工具：Git、Python 3.12.10、PowerShell 7 和 7-Zip，然后创建 `.python` 和 `.venv` 环境，安装 Python 包并检查结果。各个包的版本和哈希值记录在 `requirements/locks` 中；如果某个包不在列表中或哈希值不符，pip 会拒绝安装。有一个包来自 Git，列表中写明了它的确切提交。如果已安装 Node.js，脚本还会构建 Screph Code 编辑器；如果已安装 VS Code，则会为其添加 PowerShell、Python 和 Pylance 扩展。

脚本可能会请求管理员权限，以便在 Windows 中启用长路径。如果您拒绝，安装程序会显示警告并继续；这种情况下，请将 Screph 放在路径较短的文件夹中。

| 参数 | 作用 |
| --- | --- |
| `-RuntimeOnly` | 仅安装程序本身需要的包：不含测试工具，也不含 Screph Code 的包和编辑器 |
| `-Run` | 检查成功后启动 Screph |
| `-InstallOCR` | 同时安装 Tesseract OCR |
| `-SkipVSCodeExtensions` | 不向 VS Code 添加扩展 |
| `-DryRun` | 只显示计划执行的命令，不做任何更改 |

## 运行

```powershell
.\.venv\Scripts\python.exe main.py
```

其他选项可通过 `main.py --help` 查看。

来自他人的项目、模板或模型文件（`.pt`）可能包含会以您的权限运行的代码。请只打开您信任的文件。

账户登录、与开发者聊天以及崩溃报告都通过 `https://screph.com` 进行。聊天和崩溃报告无需账户。只有在您同意后，才会发送崩溃报告。

## 来自开发者的更改

您可以在程序内与开发者聊天，提出更改请求。如果开发者准备了相应的更改，您会看到它的作用以及它会更改哪些文件，并自行决定是否启用。更改在重新启动后生效，仅作用于当前副本，不会修改您的文件。程序只接受使用开发者密钥签名、并且针对您的请求制作的更改。

如果出现问题，请启动原始程序：

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` 会列出收到的更改，`python -m runtime.program_changes off 214` 会关闭针对第 214 号请求的更改。这里同样需要使用 `.venv` 中的 Python。

## 检查您的副本

`git status` 和 `git diff` 会显示克隆副本中的修改，但不会显示被忽略的文件和 `.venv` 中的包。

## 文档

- 程序中的**文档**选项卡会打开 Screph 网站上的完整帮助，提供英语、俄语和简体中文版本。没有网络时，它会显示已保存的帮助：目录和五篇主要指南，语言相同。
- [docs/README.md](docs/README.md) 列出了本仓库中的其他指南（英语）。

## 需要自行添加的内容

本仓库不包含构建脚本和安装程序：它用于从源代码运行程序。

仓库中不包含已构建的 Screph Code 代码编辑器。它需要 Node.js：20.x 系列的 20.19 或更高版本，或者 22.12 及更高版本。请安装 Node.js 并再次运行 `.\setup.cmd`，或者自行构建编辑器：

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

如果没有编辑器，Screph Code 和计算机视觉节点中的 Python 编辑器将无法打开；程序的其余部分可以正常使用。

本仓库不包含第三方二进制文件。只有硬件输入模式和驱动程序输入模式才需要它们。请从各自的发布者处获取 `avrdude` 和 FakerInput 驱动程序。已编译的 Arduino 固件及其源代码位于 `screph_input/arduino`。

插件开发套件（CDK）是由本仓库构建的压缩包。没有它，Screph 就无法创建新插件。请在安装后构建一次：

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

如果更改了 `docs/cdk` 并需要重新构建，请先删除旧的压缩包。

## 许可证

Copyright (C) 2025-2026 void2byte

Screph 仅依据 GNU Affero 通用公共许可证第 3 版（`AGPL-3.0-only`）授权，参见 [LICENSE](LICENSE)。第三方组件保留各自的许可证和声明，这些文件位于组件旁边以及 [third_party_notices/](third_party_notices) 中。

</details>

<details name="readme-language" open>
<summary><strong>English</strong></summary>
<a id="lang-en"></a><br>

Screph is a desktop program for capturing, annotating and analyzing images.
You can hand the annotation, the configured processing and the task description
to a coding agent: it writes an application program that recognizes images and
controls the mouse and keyboard.

Website: [screph.com](https://screph.com/en/)

## Screph video overview

[**▶ Watch the full overview on YouTube · 16:53**](https://youtu.be/COyBEuIvtJ8)

**1. What Screph is for** · 1:41

https://github.com/user-attachments/assets/e1a668bd-7f7f-4655-8524-9c18908f33fd

<details>
<summary><strong>▶ Watch chapters 2–11 on GitHub</strong></summary>

**2. From an image to a program** · 0:48

https://github.com/user-attachments/assets/d75846bc-9a67-4fcd-bfde-b9e89dfa85be

**3. Capture and timeline** · 1:31

https://github.com/user-attachments/assets/a25f4eb3-3621-4f83-b11a-0937505bab15

**4. Annotating objects on the canvas** · 1:56

https://github.com/user-attachments/assets/080a3311-35c2-4b8c-821f-0373e8c8a916

**5. Computer vision** · 2:28

https://github.com/user-attachments/assets/45909b46-e308-43b5-a6e0-d82a912169f4

**6. Training your own model** · 0:51

https://github.com/user-attachments/assets/fa41d841-bbda-4b2c-8ad4-3b92c261df59

**7. Working with an AI agent** · 1:54

https://github.com/user-attachments/assets/2006aba6-38c0-4a13-9774-64a8096f5a4b

**8. Code and automation** · 2:12

https://github.com/user-attachments/assets/c9300ace-d541-4f5e-b227-15e885b4584a

**9. Machines, robots and extensions** · 1:35

https://github.com/user-attachments/assets/c916cddd-dd7a-43fb-97a7-bc2359e96d0d

**10. Project files and privacy** · 1:23

https://github.com/user-attachments/assets/48aa3733-254c-4908-80de-4c90c4c98f00

**11. Your first project** · 0:33

https://github.com/user-attachments/assets/572fe2e9-171b-44ee-a05a-edb35ec35f67

</details>

**YouTube chapters**

- [▶ 3:59 · Annotating objects on the canvas](https://youtu.be/COyBEuIvtJ8?t=239)
- [▶ 5:55 · Computer vision](https://youtu.be/COyBEuIvtJ8?t=355)
- [▶ 11:09 · Code and automation](https://youtu.be/COyBEuIvtJ8?t=669)

### Video examples on YouTube

| [▶ Sort parts by size · 5:15](https://youtu.be/_uaJHmuJcmw) | [▶ Align CNC toolpaths with a camera · 5:43](https://youtu.be/RX5qv1N1Fqw) |
| --- | --- |
| [![Build a sorting extension with an AI agent](https://i.ytimg.com/vi/_uaJHmuJcmw/mqdefault.jpg)](https://youtu.be/_uaJHmuJcmw) | [![Use a camera to locate the workpiece](https://i.ytimg.com/vi/RX5qv1N1Fqw/mqdefault.jpg)](https://youtu.be/RX5qv1N1Fqw) |

## What Screph Does

- Captures screens, windows, cameras, network streams and files; records them on a timeline.
- Lets users annotate images on a canvas: elements, features, areas and relations.
- Provides computer vision: single operations, chains and graphs for detection,
  segmentation, OCR and sequences.
- Prepares datasets and trains models on annotated images.
- Accepts voice annotations through local and cloud speech recognition.
- Passes the project, the configured processing and the task to an AI agent or to
  the built-in Screph Code editor.
- Supplies application programs with libraries for capture, recognition and
  mouse/keyboard input.

## Requirements

- Windows 11 is the primary platform. Linux support is partial. On Linux and macOS,
  `python3.12 scripts/portable_source.py setup` prepares a limited source environment:
  files, annotation and basic computer vision. Macs with an Intel processor are not supported.
- Git and `winget`. The setup script installs one Python package from a Git repository
  and gets missing system tools through `winget`.
- Python `3.12`. The setup script installs version 3.12.10 when it is missing.
- Several gigabytes for Qt, OpenCV, PyTorch and other dependencies.
- Optional: Node.js for the Screph Code editor, a Tesseract installation, a microphone,
  API keys of the AI and speech services you want to use. Models may be downloaded
  on first use.

## Installation On Windows

Clone the repository into a short folder: some paths inside it are longer than 200
characters, and Windows limits a full path to 260 by default.

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

If you received a ZIP archive instead, unpack it into a short folder such as `C:\screph`
with a program that supports long paths, for example 7-Zip: File Explorer may fail on
them. Then run `.\setup.cmd` in the folder that contains this file. The setup needs Git
here too, and such a copy cannot be updated with `git pull`.

The script can be run again at any time. Through `winget` it installs the missing
system tools: Git, Python 3.12.10, PowerShell 7 and 7-Zip. Then it creates the `.python`
and `.venv` environments, installs the Python packages and checks the result. The versions
and hashes of the packages are listed in `requirements/locks`; pip refuses a package that
is missing from the list or has another hash. One package comes from Git, and the list
names its exact commit. The script also
builds the Screph Code editor if Node.js is installed, and adds the PowerShell, Python
and Pylance extensions if VS Code is installed.

It may ask for administrator rights to enable long paths in Windows. If you decline,
the setup shows a warning and continues; keep Screph in a short folder in that case.

| Option | Effect |
| --- | --- |
| `-RuntimeOnly` | Install only the packages that the program needs: no test tools, no Screph Code packages or editor |
| `-Run` | Start Screph after a successful check |
| `-InstallOCR` | Also install Tesseract OCR |
| `-SkipVSCodeExtensions` | Do not add extensions to VS Code |
| `-DryRun` | Show the planned commands without changing anything |

## Running

```powershell
.\.venv\Scripts\python.exe main.py
```

`main.py --help` lists the other options.

A project, a template or a model file (`.pt`) from someone else can contain code that
runs with your rights. Open only those you trust.

Account sign-in, the chat with the developer and crash reports use `https://screph.com`.
The chat and crash reports work without an account. A crash report is sent only after
you agree to it.

## Changes From The Developer

You can ask for a change in the chat with the developer, inside the program. If the
developer prepares one, you see what it does and which files it changes, and you decide
whether to turn it on. It works after a restart, only in this copy, and does not edit your files.
The program accepts only a change signed with the developer's key and made for your request.

If something goes wrong, start the original program:

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` shows the received changes, and
`python -m runtime.program_changes off 214` turns off the change for request 214. Use the
Python from `.venv` here too.

## Checking Your Copy

`git status` and `git diff` show the edits in a cloned copy. They do not show ignored files
and packages in `.venv`.

## Documentation

- The **Documentation** tab of the program opens the full help from the Screph
  website in English, Russian and Simplified Chinese. Without a network it shows
  the saved help: a table of contents and the five main guides in the same languages.
- [docs/README.md](docs/README.md) lists the additional guides in this repository.

## What You Need To Add

The build scripts and the installer are not part of this repository: it is meant for
running the program from source.

The code editor of Screph Code is not stored here in built form. It needs Node.js: 20.19
or later in the 20.x line, or 22.12 or later. Install Node.js and run `.\setup.cmd` again,
or build the editor yourself:

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

Without the editor, Screph Code and the Python editor of the computer vision node do not
open; the rest of the program works.

Third-party binaries are not stored in this repository. They matter only for the
hardware and driver input modes. Get `avrdude` and the FakerInput driver from their
publishers. The compiled Arduino firmware and its sources are in `screph_input/arduino`.

The plugin development kit (CDK) is an archive built from this repository. Screph
cannot create a new plugin without it. Build it once after installation:

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

To rebuild it after a change in `docs/cdk`, delete the old archive first.

## License

Copyright (C) 2025-2026 void2byte

Screph is licensed under the GNU Affero General Public License, version 3 only
(`AGPL-3.0-only`), see [LICENSE](LICENSE). Third-party components keep their own licenses
and notices, which are stored next to them and in
[third_party_notices/](third_party_notices).

</details>

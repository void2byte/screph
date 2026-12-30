# Screph

<details name="readme-language">
<summary><strong>Русский</strong></summary>
<a id="lang-ru"></a><br>

[English](#user-content-lang-en) · [简体中文](#user-content-lang-zh)

В настольной программе Screph захватывают изображения и видео, размечают на них объекты,
настраивают и проверяют компьютерное зрение, готовят датасеты и обучают модели.

Разметку и настройку обработки можно поручить агенту, в реальном времени видеть результат
его работы и редактировать его. А можно разметить и настроить всё самостоятельно.

Разметку, настроенную обработку и описание задачи можно передать кодовому агенту,
и он же может написать прикладную программу с компьютерным зрением.

Специализации программы:

- **Автоматизация графических интерфейсов.** Разметка окон и их элементов, запись
  действий пользователя, эмуляция ввода. Самое проработанное направление.
- **Промышленное компьютерное зрение.** Проверка и измерение деталей, привязка
  траекторий станка с ЧПУ к заготовкам по камере, поиск сварных стыков.
  Экспериментальное направление, основная часть уже реализована.
- **Воздушные беспилотники.** Анализ кадров, поиск изменений и движения.
  Экспериментальное направление.
- **Наземные беспилотники.** Анализ сцен с камер наземных роботов.
  Экспериментальное направление, в списке режимов пока недоступно.

Для других задач есть общий режим.

Сайт: [screph.com](https://screph.com/ru/)

## Видеообзор Screph

[**▶ Смотреть обзор целиком на YouTube · 14:43**](https://youtu.be/9Dq_WlVLXkQ)

**1. Какие задачи решает Screph** · 1:31

https://github.com/user-attachments/assets/d0b1dce5-cb0f-4f48-9ec3-c4cb93c66ae4

<details>
<summary><strong>▶ Смотреть главы со 2 по 11 на GitHub</strong></summary>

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

## Возможности

- **Захват.** Источником может быть экран, окно, камера, сетевой поток, видеофайл или папка
  с изображениями. Кадры попадают на таймлайн, и там выбирают нужные.
- **Разметка.** На холсте выделяют элементы, признаки и области, задают связи между ними.
  Описания набирают с клавиатуры или диктуют. Речь распознаётся на компьютере
  или в облачном сервисе.
- **Компьютерное зрение.** Программа ищет объекты по образцу, цвету и контурам, читает текст,
  находит и сегментирует объекты нейросетями. Операции можно объединять в цепочки и графы
  и смотреть результат каждого шага.
- **Обучение моделей.** Из размеченных изображений собирают датасет и обучают на нём
  свою модель.
- **Агенты.** В программе есть встроенный агент. Claude Code, Codex и другие агенты
  подключаются по MCP. Правки агента видны на холсте.
- **Screph Code.** Встроенный редактор с кодовым агентом, терминалом и запуском программ.
- **Библиотеки.** Написанная программа может использовать библиотеки Screph для захвата,
  распознавания и эмуляции ввода.

## Что нужно для работы

- Windows 11. Linux поддерживается частично. В Linux и macOS команда
  `python3.12 scripts/portable_source.py setup` подготовит программу с ограниченным набором
  функций: работа с файлами, разметка и базовое компьютерное зрение. Компьютеры Mac
  с процессором Intel не поддерживаются.
- Git и `winget`. Из Git устанавливается один из пакетов Python, а через `winget`
  скрипт установки получает недостающие системные инструменты.
- Python `3.12`. Если его нет, скрипт установит версию 3.12.10.
- Несколько гигабайт на диске для Qt, OpenCV, PyTorch и других зависимостей.
- По желанию: Node.js для редактора Screph Code, Tesseract, микрофон, ключи сервисов ИИ
  и распознавания речи. Некоторые модели скачиваются при первом использовании.

## Установка в Windows

Клонируйте репозиторий в папку с коротким путём. Некоторые пути внутри репозитория длиннее
200 символов, а Windows по умолчанию допускает не больше 260 символов на весь путь.

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

Если вы скачали ZIP-архив, распакуйте его в папку с коротким путём, например `C:\screph`.
Возьмите 7-Zip или другой архиватор, который поддерживает длинные пути: Проводник может
с ними не справиться. Затем выполните `.\setup.cmd` в папке, где лежит этот файл. Git нужен
и в этом случае. Обновить распакованную копию через `git pull` нельзя.

Скрипт установки:

- ставит через `winget` недостающие системные инструменты: Git, Python 3.12.10,
  PowerShell 7 и 7-Zip;
- создаёт окружения `.python` и `.venv`, устанавливает пакеты Python и проверяет результат;
- собирает редактор Screph Code, если установлен Node.js;
- добавляет в VS Code расширения PowerShell, Python и Pylance, если VS Code установлен.

Скрипт можно запускать повторно. Версии и контрольные суммы пакетов записаны
в `requirements/locks`. Если пакета нет в этом списке или его контрольная сумма не совпадает,
pip его не установит. Для пакета из Git указан точный коммит.

Скрипт может запросить права администратора, чтобы включить в Windows длинные пути. Если
отказаться, он покажет предупреждение и продолжит установку. В этом случае держите Screph
в папке с коротким путём.

| Параметр | Что делает |
| --- | --- |
| `-RuntimeOnly` | Устанавливает только пакеты, нужные самой программе. Инструменты тестирования, пакеты и редактор Screph Code пропускает |
| `-Run` | Запускает Screph после успешной проверки |
| `-InstallOCR` | Дополнительно устанавливает Tesseract OCR |
| `-SkipVSCodeExtensions` | Не добавляет расширения в VS Code |
| `-DryRun` | Показывает команды, но ничего не меняет |

## Запуск

```powershell
.\.venv\Scripts\python.exe main.py
```

Другие параметры показывает `main.py --help`.

В чужом проекте, шаблоне или файле модели (`.pt`) может быть код, который выполнится
с вашими правами. Открывайте только файлы, которым доверяете.

Вход в аккаунт, чат с разработчиком и отчёты о сбоях работают через `https://screph.com`.
Для чата и отчётов аккаунт не нужен. Отчёт о сбое отправляется только с вашего согласия.

## Изменения от разработчика

В программе есть чат с разработчиком, где можно попросить что-нибудь изменить. Когда
разработчик подготовит изменение, программа покажет, что оно делает и какие файлы меняет.
Включать его или нет, решаете вы. Изменение начинает работать после перезапуска и только
в этой копии программы, ваши файлы оно не правит. Программа принимает только изменения,
подписанные ключом разработчика и сделанные по вашему запросу.

Если что-то пошло не так, запустите программу без изменений:

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

Команда `python -m runtime.program_changes list` показывает полученные изменения,
а `python -m runtime.program_changes off 214` выключает изменение по запросу № 214.
Для обеих команд нужен Python из `.venv`.

## Проверка своей копии

Команды `git status` и `git diff` показывают, что изменилось в клонированной копии.
Игнорируемые файлы и пакеты в `.venv` они не показывают.

## Документация

- Полная справка открывается в программе на вкладке **«Документация»**. Она загружается
  с сайта Screph и доступна на русском, английском и упрощённом китайском. Без сети
  вкладка показывает сохранённую справку на тех же языках: оглавление и пять основных
  руководств.
- Дополнительные руководства на английском перечислены в [docs/README.md](docs/README.md).

## Что нужно добавить самостоятельно

Репозиторий предназначен для запуска программы из исходного кода. Скриптов сборки
и установщика в нём нет.

**Редактор Screph Code.** Его нужно собрать. Для этого подойдёт Node.js 20.19 или новее
из ветки 20.x, а также 22.12 или новее. Установите Node.js и снова выполните `.\setup.cmd`
или соберите редактор вручную:

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

Без редактора не откроются Screph Code и редактор Python в узле компьютерного зрения.
Остальная программа работает.

**Файлы для эмуляции ввода.** Сторонних исполняемых файлов в репозитории нет. Они нужны
только для ввода через устройство или драйвер. Скачайте `avrdude` и драйвер FakerInput
у их издателей. Готовые прошивки Arduino и их исходники лежат в `screph_input/arduino`.

**Набор для разработки плагинов (CDK).** Без него Screph не сможет создать новый плагин.
Архив с набором собирается из этого же репозитория. Сделайте это один раз после установки:

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

Если вы изменили `docs/cdk` и хотите собрать архив заново, сначала удалите старый.

## Лицензия

Copyright (C) 2025-2026 void2byte

Screph распространяется по лицензии GNU Affero General Public License только версии 3
(`AGPL-3.0-only`). Её текст находится в файле [LICENSE](LICENSE). У сторонних компонентов
свои лицензии и уведомления. Они лежат рядом с компонентами и в папке
[third_party_notices/](third_party_notices).

</details>

<details name="readme-language">
<summary><strong>简体中文</strong></summary>
<a id="lang-zh"></a><br>

[English](#user-content-lang-en) · [Русский](#user-content-lang-ru)

Screph 是一款桌面程序，可用于捕获图像和视频、标注其中的对象、配置并检查计算机视觉处理、准备数据集以及训练模型。

您可以把标注和处理流程的配置交给智能体，实时查看它的工作结果并进行编辑，也可以自己完成标注和配置。

您可以把标注、已配置的处理流程和任务说明交给代码智能体，它还可以编写带有计算机视觉功能的应用程序。

程序的专业方向：

- **GUI 自动化。** 标注窗口及其控件、录制用户操作、输入模拟。这是目前最完善的方向。
- **工业视觉。** 检查和测量零件、通过摄像头将数控机床的刀具路径与工件对齐、查找焊接接头。实验性，主要部分已经实现。
- **空中无人机。** 分析画面，查找变化和运动。实验性。
- **地面无人车。** 分析地面机器人摄像头拍摄的场景。实验性，目前还不能在模式列表中选择。

其他任务可以使用常规模式。

网站：[screph.com](https://screph.com/zh-hans/)

## Screph 中文视频

| [▶ Screph 介绍：从图像到可运行程序 · 10:38](https://youtu.be/hyHWZfZxO-8) | [▶ 使用 AI 智能体创建扩展：按尺寸排序零件 · 6:04](https://youtu.be/1lJxqSJef3c) |
| --- | --- |
| [![Screph 中文介绍：从图像到可运行程序](https://i.ytimg.com/vi/hyHWZfZxO-8/mqdefault.jpg)](https://youtu.be/hyHWZfZxO-8) | [![使用 AI 智能体创建按尺寸排序零件的扩展](https://i.ytimg.com/vi/1lJxqSJef3c/mqdefault.jpg)](https://youtu.be/1lJxqSJef3c) |

## 功能

- **捕获。** 来源可以是屏幕、窗口、摄像头、网络流、视频文件或图像文件夹。捕获的帧会显示在时间轴上，您可以从中选择需要的帧。
- **标注。** 在画布上标出元素、特征和区域，并设置它们之间的关系。说明可以键入，也可以口述。语音可以在本机识别，也可以由云服务识别。
- **计算机视觉。** 程序可以按模板、颜色和轮廓查找对象，读取文本，并用神经网络检测和分割对象。各项操作可以组合成处理链和处理图，每一步的结果都可以查看。
- **模型训练。** 用已标注的图像建立数据集，并训练自己的模型。
- **智能体。** 程序带有内置智能体。Claude Code、Codex 和其他智能体可通过 MCP 连接。智能体所做的修改会显示在画布上。
- **Screph Code。** 内置编辑器，带有代码智能体和终端，并且可以运行程序。
- **库。** 编写的程序可以使用 Screph 的捕获、识别和输入模拟库。

## 系统要求

- Windows 11。Linux 仅部分支持。在 Linux 和 macOS 上，`python3.12 scripts/portable_source.py setup` 会准备功能有限的程序：处理文件、标注和基本的计算机视觉。不支持使用 Intel 处理器的 Mac。
- Git 和 `winget`。有一个 Python 包从 Git 安装，安装脚本通过 `winget` 获取缺少的系统工具。
- Python `3.12`。如果没有安装，脚本会安装 3.12.10 版本。
- 数 GB 磁盘空间，用于 Qt、OpenCV、PyTorch 和其他依赖项。
- 可选：用于 Screph Code 编辑器的 Node.js、Tesseract、麦克风，以及 AI 服务和语音识别服务的 API 密钥。部分模型会在首次使用时下载。

## 在 Windows 上安装

请将仓库克隆到路径较短的文件夹。仓库内有些路径超过 200 个字符，而 Windows 默认只允许完整路径不超过 260 个字符。

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

如果您下载的是 ZIP 压缩包，请将其解压到路径较短的文件夹，例如 `C:\screph`。请使用 7-Zip 或其他支持长路径的程序，因为文件资源管理器可能无法处理这些路径。然后在本文件所在的文件夹中运行 `.\setup.cmd`。这种情况下同样需要 Git。从压缩包解压的副本无法用 `git pull` 更新。

安装脚本会执行以下操作：

- 通过 `winget` 安装缺少的系统工具：Git、Python 3.12.10、PowerShell 7 和 7-Zip；
- 创建 `.python` 和 `.venv` 环境，安装 Python 包并检查结果；
- 如果已安装 Node.js，则构建 Screph Code 编辑器；
- 如果已安装 VS Code，则为其添加 PowerShell、Python 和 Pylance 扩展。

脚本可以重复运行。各个包的版本和哈希值记录在 `requirements/locks` 中。如果某个包不在列表中或哈希值不符，pip 不会安装它。来自 Git 的包固定在确切的提交上。

脚本可能会请求管理员权限，以便在 Windows 中启用长路径。如果您拒绝，脚本会显示警告并继续安装。这种情况下，请将 Screph 放在路径较短的文件夹中。

| 参数 | 作用 |
| --- | --- |
| `-RuntimeOnly` | 只安装程序本身需要的包，不安装测试工具，也不安装 Screph Code 的包和编辑器 |
| `-Run` | 检查成功后启动 Screph |
| `-InstallOCR` | 同时安装 Tesseract OCR |
| `-SkipVSCodeExtensions` | 不向 VS Code 添加扩展 |
| `-DryRun` | 只显示命令，不做任何更改 |

## 运行

```powershell
.\.venv\Scripts\python.exe main.py
```

其他参数可通过 `main.py --help` 查看。

他人提供的项目、模板或模型文件（`.pt`）中可能含有代码，这些代码会以您的权限运行。请只打开您信任的文件。

账户登录、与开发者聊天以及崩溃报告都通过 `https://screph.com` 进行。聊天和崩溃报告无需账户。只有在您同意后，才会发送崩溃报告。

## 来自开发者的更改

程序内可以与开发者聊天，并请求更改程序。开发者准备好更改后，程序会显示它的作用以及它涉及哪些文件，是否启用由您决定。更改在重新启动后生效，只作用于当前这份程序，不会修改您的文件。程序只接受用开发者密钥签名、并且针对您的请求制作的更改。

如果出现问题，请在不加载更改的情况下启动程序：

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` 会列出收到的更改，`python -m runtime.program_changes off 214` 会关闭针对第 214 号请求的更改。这两条命令都需要使用 `.venv` 中的 Python。

## 检查您的副本

`git status` 和 `git diff` 会显示克隆副本中的改动，但不会显示被忽略的文件和 `.venv` 中的包。

## 文档

- 完整的帮助在程序的**文档**选项卡中打开。帮助从 Screph 网站加载，提供简体中文、英语和俄语版本。没有网络时，该选项卡会以同样的语言显示已保存的帮助：目录和五篇主要指南。
- 其他英文指南列在 [docs/README.md](docs/README.md) 中。

## 需要自行添加的内容

本仓库用于从源代码运行程序，不包含构建脚本和安装程序。

**Screph Code 编辑器。** 编辑器需要构建。构建需要 Node.js：20.x 系列的 20.19 或更高版本，或者 22.12 及更高版本。请安装 Node.js 并再次运行 `.\setup.cmd`，或者自行构建编辑器：

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

如果没有编辑器，Screph Code 和计算机视觉节点中的 Python 编辑器将无法打开。程序的其余部分可以正常使用。

**用于输入模拟的文件。** 本仓库不包含第三方可执行文件。只有通过设备或驱动程序输入时才需要它们。请从各自的发布者处获取 `avrdude` 和 FakerInput 驱动程序。已编译的 Arduino 固件及其源代码位于 `screph_input/arduino`。

**插件开发套件（CDK）。** 没有它，Screph 就无法创建新插件。套件的压缩包由本仓库构建。请在安装后构建一次：

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

如果更改了 `docs/cdk` 并需要重新构建压缩包，请先删除旧的压缩包。

## 许可证

Copyright (C) 2025-2026 void2byte

Screph 仅依据 GNU Affero 通用公共许可证第 3 版（`AGPL-3.0-only`）授权，许可证文本见 [LICENSE](LICENSE)。第三方组件有各自的许可证和声明，这些文件位于组件旁边以及 [third_party_notices/](third_party_notices) 中。

</details>

<details name="readme-language" open>
<summary><strong>English</strong></summary>
<a id="lang-en"></a><br>

Screph is a desktop program for capturing images and video, annotating objects in them,
setting up and checking computer vision, preparing datasets and training models.

You can give the annotation and the processing setup to an agent, see the result of its work
in real time and edit it. You can also annotate and set everything up yourself.

You can pass the annotation, the configured processing and the task description to a coding
agent, and the same agent can write an application program with computer vision.

Specializations of the program:

- **GUI automation.** Annotating windows and their controls, recording user actions,
  input emulation. This is the most developed one.
- **Industrial computer vision.** Checking and measuring parts, aligning CNC toolpaths
  with workpieces by camera, finding weld joints. Experimental, the main part already works.
- **Aerial drones.** Analyzing frames, finding changes and motion. Experimental.
- **Unmanned ground vehicles.** Analyzing scenes from the cameras of ground robots.
  Experimental, not yet available in the list of modes.

There is a general mode for other tasks.

Website: [screph.com](https://screph.com/en/)

## Screph video overview

[**▶ Watch the full overview on YouTube · 16:53**](https://youtu.be/COyBEuIvtJ8)

**1. What Screph is for** · 1:41

https://github.com/user-attachments/assets/e1a668bd-7f7f-4655-8524-9c18908f33fd

<details>
<summary><strong>▶ Watch chapters 2 to 11 on GitHub</strong></summary>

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

## Features

- **Capture.** The source can be a screen, a window, a camera, a network stream, a video file
  or a folder with images. Frames go to a timeline, where you pick the ones you need.
- **Annotation.** On the canvas you mark elements, features and areas and set relations
  between them. Descriptions can be typed or dictated. Speech is recognized on your computer
  or by a cloud service.
- **Computer vision.** The program finds objects by template, color and contours, reads text,
  and detects and segments objects with neural networks. Operations can be combined
  into chains and graphs, and you can see the result of every step.
- **Model training.** You build a dataset from annotated images and train your own model on it.
- **Agents.** The program has a built-in agent. Claude Code, Codex and other agents connect
  through MCP. The edits of an agent are visible on the canvas.
- **Screph Code.** A built-in editor with a coding agent, a terminal and a way to run programs.
- **Libraries.** The program you write can use Screph libraries for capture, recognition
  and input emulation.

## Requirements

- Windows 11. Linux is partly supported. On Linux and macOS,
  `python3.12 scripts/portable_source.py setup` prepares the program with a limited set
  of functions: working with files, annotation and basic computer vision. Macs with an Intel
  processor are not supported.
- Git and `winget`. One of the Python packages is installed from Git, and the setup script
  gets missing system tools through `winget`.
- Python `3.12`. If you do not have it, the script installs version 3.12.10.
- Several gigabytes of disk space for Qt, OpenCV, PyTorch and other dependencies.
- Optional: Node.js for the Screph Code editor, Tesseract, a microphone, API keys for AI
  and speech recognition services. Some models are downloaded on first use.

## Installation on Windows

Clone the repository into a folder with a short path. Some paths inside the repository are
longer than 200 characters, and by default Windows allows 260 characters for a full path.

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

If you downloaded a ZIP archive, unpack it into a folder with a short path, for example
`C:\screph`. Use 7-Zip or another program that supports long paths, because File Explorer
may fail on them. Then run `.\setup.cmd` in the folder that contains this file. You need Git
in this case too. A copy from an archive cannot be updated with `git pull`.

The setup script:

- installs missing system tools through `winget`: Git, Python 3.12.10, PowerShell 7 and 7-Zip;
- creates the `.python` and `.venv` environments, installs the Python packages and checks
  the result;
- builds the Screph Code editor if Node.js is installed;
- adds the PowerShell, Python and Pylance extensions to VS Code if VS Code is installed.

You can run the script again at any time. The versions and hashes of the packages are listed
in `requirements/locks`. If a package is not in the list or its hash does not match, pip does
not install it. The package from Git is fixed to an exact commit.

The script may ask for administrator rights to enable long paths in Windows. If you decline,
it shows a warning and continues. In that case keep Screph in a folder with a short path.

| Option | What it does |
| --- | --- |
| `-RuntimeOnly` | Installs only the packages that the program itself needs. Skips test tools and the packages and editor of Screph Code |
| `-Run` | Starts Screph after a successful check |
| `-InstallOCR` | Also installs Tesseract OCR |
| `-SkipVSCodeExtensions` | Does not add extensions to VS Code |
| `-DryRun` | Shows the commands without changing anything |

## Running

```powershell
.\.venv\Scripts\python.exe main.py
```

`main.py --help` shows the other options.

A project, a template or a model file (`.pt`) from someone else may contain code that will run
with your rights. Open only files that you trust.

Account sign-in, the chat with the developer and crash reports work through
`https://screph.com`. The chat and crash reports do not need an account. A crash report
is sent only with your consent.

## Changes from the developer

The program has a chat with the developer where you can ask for a change. When the developer
prepares it, the program shows what the change does and which files it affects. You decide
whether to turn it on. The change starts working after a restart and only in this copy of
the program, and it does not edit your files. The program accepts only changes that are
signed with the developer's key and made for your request.

If something goes wrong, start the program without the changes:

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` shows the changes you have received, and
`python -m runtime.program_changes off 214` turns off the change for request 214.
Both commands need the Python from `.venv`.

## Checking your copy

`git status` and `git diff` show what has changed in a cloned copy. They do not show ignored
files or the packages in `.venv`.

## Documentation

- The full help opens in the program on the **Documentation** tab. It is loaded from
  the Screph website and is available in English, Russian and Simplified Chinese. Without
  a network the tab shows the saved help in the same languages: a table of contents and
  the five main guides.
- More guides are listed in [docs/README.md](docs/README.md).

## What you need to add

This repository is meant for running the program from source. It does not contain the build
scripts or the installer.

**Screph Code editor.** It has to be built. This takes Node.js 20.19 or later in the 20.x line,
or 22.12 or later. Install Node.js and run `.\setup.cmd` again, or build the editor yourself:

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

Without the editor, Screph Code and the Python editor in the computer vision node do not open.
The rest of the program works.

**Files for input emulation.** The repository has no third-party executables. They are needed
only for input through a device or a driver. Get `avrdude` and the FakerInput driver from their
publishers. The compiled Arduino firmware and its sources are in `screph_input/arduino`.

**Plugin development kit (CDK).** Screph cannot create a new plugin without it. The archive
with the kit is built from this repository. Do it once after installation:

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

If you change `docs/cdk` and want to build the archive again, delete the old one first.

## License

Copyright (C) 2025-2026 void2byte

Screph is licensed under the GNU Affero General Public License, version 3 only
(`AGPL-3.0-only`). See [LICENSE](LICENSE) for the text. Third-party components have their own
licenses and notices. They are stored next to the components and in
[third_party_notices/](third_party_notices).

</details>

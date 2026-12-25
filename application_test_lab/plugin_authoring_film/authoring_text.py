"""Native authoring requests for each film language.

Russian requests retain their qualified text for artifact reproducibility.
"""
from __future__ import annotations

import json

from .fixtures import HEIGHT, VALUE_MIN, WIDTH, required_parameters

_RU_TITLE = "Плоская обработка — учебный пример"


def _ru_objective(identity):
    parameters = json.dumps(required_parameters(), ensure_ascii=False, separators=(",", ":"))
    return f"""Создай учебное расширение «{_RU_TITLE}» как отдельный предметный контекст промышленного зрения.
Сохрани manifest id {identity}, entry point mode и context {identity}; mode industrial.
Не меняй manifest, его title и entry point. Существующий CNC — отдельный пример.
Используй только поставленный CDK. Читай cdk/START_HERE.md, docs модулей и контракт;
никаких private imports Screph, сети, pip, sys.path, запуска приложения или подключения плагина.
Пользователь загружает синтетический снимок стола и деревянных заготовок:
есть повороты, тени, фактура материала и небольшие обрезки. Цвет и яркость неоднородны.
Размер{WIDTH}×{HEIGHT}; выделение проверяется по фактическим пикселям этого снимка.
Панель QWidget objectName filmPlanarPanel, поле QSpinBox filmValueMin (0..255,
начальное{VALUE_MIN}), кнопки filmPreparePipeline «Предложить схему» и filmApplyPipeline
«Применить схему». Текстовое поле read-only QPlainTextEdit filmPipelineProposal
показывает proposed steps/params. QLabel filmPipelineStatus показывает состояние.
Используй host.service('cv.authoring'), catalog(), preview_pipeline(), apply_pipeline().
Сначала сверяй операции и параметры с catalog текущего host. Штатные шаги:
hsv_mask, затем extract_contours. Точные параметры этих операций (JSON):
{parameters}
v_min связывай с полем filmValueMin; остальные значения сохраняй как указано.
output_mode у hsv_mask имеет вид списка ["binary"]. Имена параметров сверяй с каталогом.
Это первая версия: НЕ добавляй поле площади или фильтрацию мелких объектов;
Все компоненты выделенного дерева должны пройти. Никаких собственных CV алгоритмов.
Preview вызывается кнопкой предложения, явный apply — только второй кнопкой.
Сохрани detached receipt preview и apply как JSON в динамических Qt properties
filmPreviewReceipt и filmApplyReceipt корневой панели (setProperty, json.dumps).
Каждый receipt обязан содержать executed:false. Не запускать CV из плагина:
расчёт пользователь запускает штатной кнопкой панели обработки.
PluginSpec policy разрешает hsv_mask,extract_contours,
allow_temporal_structure=False; не скрывай pipeline UI и штатные Run/preview.
Используй cv.workspace slot; host.parent и обычный Qt layout, переводы tr и
retranslate_ui через PluginHandle.refresh, lifecycle без фоновых задач.
Показываем пример на русском, английском и упрощённом китайском. Все подписи,
статусы и accessible names имеют эти три перевода; читай язык через
host.service('settings.appearance').snapshot(), используй свой конечный каталог
переводов (без private imports), обновляй подписи через refresh/retranslate_ui.
Не меняй технические objectName. Добавь AUTHORING_REPORT.md: изменения, выполненные
проверки и ограничения. Не утверждай живую проверку подключения, если не выполнялась.
Сохрани существующую идентичность и доступный контракт. Создавай/меняй только UTF-8
plugin_src/**/*.py и AUTHORING_REPORT.md, без удаления файлов. Не исполняй shell
команды: проверки синтаксиса и подключения выполнит учебный стенд."""


_RU_REFINE = """Добавь полезный просмотр результата: сортировку заготовок по размеру и один
ползунок с двумя границами, который исключает слишком мелкие и слишком крупные объекты.
Сохрани manifest побайтно, industrial context и существующую схему hsv_mask→extract_contours.
Предыдущая проверка другой попытки обнаружила TypeError: QLabel object is not callable
при первой отрисовке: поле self.metric перекрыло виртуальный QPaintDevice.metric.
Не затеняй методы Qt полями с данными/виджетами: metric, lower и подобные имена;
используй metric_label, lower_spin, upper_spin, is_lower_handle. Настоящие обработчики
paintEvent/resizeEvent и другие корректные overrides по-прежнему допустимы.
НЕ добавляй фильтр площади, connected_components или новый расчёт CV: отбор относится
к представлению уже найденных объектов. Исходный результат сохраняет все контуры.
В компактной панели добавь кнопку filmOpenSizes «Размеры заготовок…». Она открывает
принадлежащее плагину немодальное окно filmSizeWindow; закрытие/повторное открытие
сохраняет границы до смены результата, shutdown закрывает и освобождает окно.
Получай данные только host.service('cv.results').snapshot(); сначала прочитай его CDK.
Снимок содержит image — detached BGR uint8 ROI, contours — список словарей index,
polygon ([[x,y],...]), bbox ([x,y,w,h]), largest_dimension_px; job_id и snapshot_id.
Показывай реальное image и контуры в QWidget filmSizePreview, не рисуй заготовки заново.
Размер явно обозначен как большая сторона рамки в пикселях, не площадь и не миллиметры.
QTableWidget filmSizeTable: строки найденных объектов, размер числом, состояние отбора.
QComboBox filmSortOrder: itemData 'ascending' и 'descending', по умолчанию ascending;
сортировка меняет порядок реальных строк, стабильный index остаётся идентичностью объекта.
Один QWidget filmSizeRange рисует общую шкалу с двумя видимыми перетаскиваемыми ручками.
Ручки также имеют фокусируемые child widgets filmSizeLowerHandle / filmSizeUpperHandle:
стрелки ←/→ меняют выбранную границу на1px, Home/End до допустимого края без пересечения.
Связанные QSpinBox filmSizeLower и filmSizeUpper позволяют точно ввести границы.
Диапазон от0 до ceil(max(largest_dimension_px)); нижняя граница не больше верхней.
При изменении любой границы сразу меняй отбор включительно lower<=size<=upper,
таблицу, счётчик и overlay: подходящие контуры зелёные, исключённые приглушены.
Покажи результат на одном крупном синтетическом снимке и компактной таблице рядом;
не перекрывай изображение длинным техническим JSON. Результат должен быть читаем при
окне1200×760, поддерживать тему и клавиатуру. Кнопка filmResetSizes восстанавливает весь диапазон.
Кнопка filmReadResults перечитывает последний опубликованный результат. Проверяй
port.is_current(snapshot_id) при взаимодействии и периодически пока окно открыто;
при stale/busy/unavailable явно очисти применимый отбор/отключи controls и предложи
перечитать результат. Не держи прошлый снимок как будто он текущий; таймер только
проверяет готовность, никаких фоновых вычислений или обращений к private panel.
Для наблюдаемой проверки на filmSizeWindow установи property filmSizeSelection
JSON: snapshot_id, job_id, lower, upper, sort_order, sorted_indices, selected_indices,
sizes (список {index,size_px}), current (bool). Оно отражает именно видимые строки
и overlay, не заменяет их. На filmSizeTable каждый item первого столбца UserRole=index.
Все новые тексты, подписи, состояние, подсказки переведи на ru/en/zh-CN через тот же
конечный каталог и refresh. Пример ничего не запускает на станке и не меняет разметку.
Обнови AUTHORING_REPORT.md с реальными проверками. Работа только через поставленный
CDK в этой папке; не подключай плагин, не запускай приложение, не меняй среду.
Создавай/меняй только UTF-8 plugin_src/**/*.py и AUTHORING_REPORT.md, без удаления файлов.
Не исполняй shell команды: проверки синтаксиса и подключения выполнит учебный стенд."""


def _locale(locale):
    value = str(locale or "ru").replace("_", "-").lower()
    if value in {"ru", "ru-ru"}:
        return "ru"
    if value in {"en", "en-us", "en-gb"}:
        return "en"
    if value in {"zh", "zh-cn", "zh-hans"}:
        return "zh-CN"
    raise ValueError("Unsupported authoring locale: " + str(locale))


def title(locale):
    return {"ru": _RU_TITLE,
            "en": "Planar processing — teaching example",
            "zh-CN": "平面加工——教学示例"}[_locale(locale)]


def source_title(locale):
    return {"ru": "Учебный снимок заготовок",
            "en": "Teaching image of workpieces",
            "zh-CN": "工件教学图像"}[_locale(locale)]


def objective(identity, locale):
    language = _locale(locale)
    if language == "ru":
        return _ru_objective(identity)
    parameters = json.dumps(required_parameters(), ensure_ascii=False, separators=(",", ":"))
    if language == "en":
        return f"""Create a teaching extension named “{title(language)}” as a separate domain context for industrial vision.
Keep manifest id {identity}, entry point mode and context {identity}; mode industrial.
Do not change the manifest, its title or entry point. The existing CNC is a separate example.
Use only the supplied CDK. Read cdk/START_HERE.md, module documentation and the contract;
no private Screph imports, network, pip, sys.path, application launch or plugin connection.
The user loads a synthetic image of a table and wooden workpieces, with rotations, shadows,
material texture and small scraps. Color and brightness are uneven.
Image dimensions: {WIDTH}×{HEIGHT}; segmentation is checked against this image's actual pixels.
Create QWidget filmPlanarPanel, QSpinBox filmValueMin (0..255, initial {VALUE_MIN}),
buttons filmPreparePipeline “Propose pipeline” and filmApplyPipeline “Apply pipeline”.
A read-only QPlainTextEdit filmPipelineProposal displays proposed steps and parameters.
QLabel filmPipelineStatus displays status.
Use host.service('cv.authoring'), catalog(), preview_pipeline(), apply_pipeline().
First check operations and parameters against the current host catalog. Standard steps:
hsv_mask, then extract_contours. Exact operation parameters (JSON):
{parameters}
Bind v_min to filmValueMin; keep every other value as specified.
hsv_mask output_mode is the list ["binary"]. Check parameter names against the catalog.
This is version one: DO NOT add an area field or filter small objects.
All segmented wood components must pass. Do not implement custom CV algorithms.
The proposal button calls preview; only the second button explicitly calls apply.
Store detached preview and apply receipts as JSON in the root panel's dynamic Qt properties
filmPreviewReceipt and filmApplyReceipt (setProperty, json.dumps).
Every receipt must contain executed:false. Do not run CV from the plugin:
the user starts computation using the standard processing panel button.
PluginSpec policy permits hsv_mask,extract_contours, allow_temporal_structure=False;
do not hide the pipeline UI or standard Run/preview controls.
Use the cv.workspace slot, host.parent and normal Qt layout, tr translations and
retranslate_ui through PluginHandle.refresh; lifecycle has no background tasks.
Support Russian, English and Simplified Chinese labels, statuses and accessible names.
Read the language through host.service('settings.appearance').snapshot(), use your own
finite translation catalog without private imports and update labels through refresh/retranslate_ui.
Keep technical objectName values unchanged. Write AUTHORING_REPORT.md, explanatory comments,
docstrings and the user-facing response in English. Place Russian translations only in separate
plugin_src/localization*.py files; film-visible plugin_src/panel.py and plugin_src/plugin.py
must contain no Cyrillic. Keep all three UI translations, including Russian.
The report must describe changes, actual checks and limitations. Do not claim a live connection
check unless performed. Preserve the existing identity and available contract.
Create or modify only UTF-8 plugin_src/**/*.py and AUTHORING_REPORT.md; delete no files.
Do not execute shell commands: the teaching test harness will check syntax and connection."""
    return f"""创建名为“{title(language)}”的教学扩展，作为工业视觉的独立领域上下文。
保留清单标识 {identity}、入口 mode 和上下文 {identity}；模式为 industrial。
不要修改清单、清单标题或入口。现有 CNC 是另一个独立示例。
仅使用随附 CDK。阅读 cdk/START_HERE.md、模块文档和契约；
禁止导入 Screph 私有模块、访问网络、使用 pip、修改 sys.path、启动应用或连接插件。
用户加载一幅桌面和木质工件的合成图像，其中有旋转、阴影、材料纹理和小块边角料。
颜色和亮度不均匀。图像尺寸为 {WIDTH}×{HEIGHT}；分割将按该图像的实际像素检查。
创建 QWidget filmPlanarPanel、QSpinBox filmValueMin（0..255，初始值 {VALUE_MIN}），
按钮 filmPreparePipeline“建议处理方案”和 filmApplyPipeline“应用处理方案”。
只读 QPlainTextEdit filmPipelineProposal 显示建议的步骤和参数；
QLabel filmPipelineStatus 显示状态。
使用 host.service('cv.authoring')、catalog()、preview_pipeline()、apply_pipeline()。
先对照当前宿主的 catalog 核对操作和参数。标准步骤依次为 hsv_mask、extract_contours。
这些操作的精确参数（JSON）如下：
{parameters}
将 v_min 绑定到 filmValueMin，其余值严格保持不变。
hsv_mask 的 output_mode 为列表 ["binary"]。按目录核对参数名称。
这是第一版：不要添加面积字段，也不要过滤小对象；所有分割出的木材连通部分都必须通过。
不要编写自定义计算机视觉算法。建议按钮调用预览，只有第二个按钮才能显式应用方案。
将预览和应用的独立回执序列化为 JSON，存入根面板的动态 Qt 属性
filmPreviewReceipt 和 filmApplyReceipt（setProperty、json.dumps）。
每个回执必须包含 executed:false。插件不得启动视觉计算；用户通过标准处理面板按钮启动计算。
PluginSpec 策略允许 hsv_mask,extract_contours，allow_temporal_structure=False；
不得隐藏处理方案界面或标准运行和预览控件。
必须先阅读随附 CDK 中实际的宿主公开契约及示例，不要猜测描述字段。
可用控件插槽在 host.describe()["widget_slots"] 中（不是 "slots"）；确认其中包含
"cv.workspace" 后调用 host.add_widget(panel, slot="cv.workspace")。
settings.appearance 的语言位于 snapshot()["values"]["language"]，不是顶层 "language"。
使用 cv.workspace 插槽、host.parent、常规 Qt 布局、tr 翻译，
通过 PluginHandle.refresh 调用 retranslate_ui；生命周期中不运行后台任务。
所有标签、状态和无障碍名称均提供俄语、英语和简体中文翻译。
通过 host.service('settings.appearance').snapshot() 读取语言，使用自己的有限翻译目录，
禁止私有导入，通过 refresh/retranslate_ui 更新文本。不要修改技术 objectName。
AUTHORING_REPORT.md、解释性注释、文档字符串及面向用户的回复必须使用简体中文。
俄语翻译仅放在独立的 plugin_src/localization*.py 文件中；影片中展示的
plugin_src/panel.py 和 plugin_src/plugin.py 不得含有西里尔字母。保留全部三种界面翻译。
报告描述改动、实际执行的检查和限制；未执行连接实测时不得声称已实测。
保留现有标识和可用契约。仅创建或修改 UTF-8 plugin_src/**/*.py 和 AUTHORING_REPORT.md，
不得删除文件。不得执行任何命令行命令：教学测试工具将检查语法和连接。"""


def refinement(locale):
    language = _locale(locale)
    if language == "ru":
        return _RU_REFINE
    if language == "en":
        return """Add a useful result view: workpiece sorting by size and one slider with two bounds
that excludes objects which are too small or too large.
Preserve the manifest byte for byte, the industrial context and existing hsv_mask→extract_contours pipeline.
A previous check of another attempt found TypeError: QLabel object is not callable at first paint:
self.metric shadowed the QPaintDevice.metric virtual method. Do not shadow Qt methods with data
or widget attributes such as metric or lower; use metric_label, lower_spin, upper_spin,
is_lower_handle. Actual paintEvent/resizeEvent and other valid overrides remain allowed.
DO NOT add an area filter, connected_components or another CV computation: selection belongs to
the presentation of objects already found. The original result retains every contour.
Add filmOpenSizes “Workpiece sizes…” to the compact panel. It opens a plugin-owned nonmodal
filmSizeWindow; closing/reopening preserves bounds until the result changes; shutdown closes
and releases the window. Read data only from host.service('cv.results').snapshot(); read its CDK first.
The snapshot contains image — detached BGR uint8 ROI, contours — dictionaries with index,
polygon ([[x,y],...]), bbox ([x,y,w,h]), largest_dimension_px; plus job_id and snapshot_id.
Display the actual image and contours in QWidget filmSizePreview; do not redraw synthetic workpieces.
Label size explicitly as the bounding box's longer side in pixels, not area or millimeters.
QTableWidget filmSizeTable shows found objects, numeric size and selection status.
QComboBox filmSortOrder has itemData 'ascending' and 'descending', default ascending;
sorting changes actual row order while the stable index remains object identity.
One QWidget filmSizeRange draws a shared track with two visible draggable handles.
Handles also have focusable child widgets filmSizeLowerHandle / filmSizeUpperHandle:
left/right arrows change the selected bound by 1px; Home/End move to permitted edges without crossing.
Linked QSpinBox filmSizeLower and filmSizeUpper allow exact bound entry.
Apply typed values only when editing is committed (Enter, Tab or focus loss): use
setKeyboardTracking(False) on both spin boxes or equivalent commit semantics.
A tested earlier attempt clamped the first digit of upper=360 to lower=100 and
overwrote the editor before the remaining digits arrived. Do not rewrite intermediate
typing. With lower=100, Ctrl+A then typing 360 and Tab must select sizes 223 and 305.
Arrow buttons, slider handles and Reset must still update the committed bounds immediately.
Range is 0 through ceil(max(largest_dimension_px)); lower must not exceed upper.
Changing either bound immediately updates inclusive selection lower<=size<=upper,
table, counter and overlay: selected contours green, excluded contours muted.
Show one large synthetic image with a compact adjacent table; do not cover it with long technical JSON.
The result must be readable at window size 1200×760 and support theme and keyboard.
filmResetSizes resets the entire range. filmReadResults rereads the latest published result.
Check port.is_current(snapshot_id) on interactions and periodically while the window is open;
on stale/busy/unavailable explicitly clear applicable selection, disable controls and suggest rereading.
Do not present an old snapshot as current; the timer only checks readiness, with no background
computation or private panel access.
For observable testing set filmSizeWindow property filmSizeSelection to JSON containing:
snapshot_id, job_id, lower, upper, sort_order, sorted_indices, selected_indices,
sizes (list of {index,size_px}), current (bool). It must reflect the visible rows and overlay,
never replace them. Every first-column filmSizeTable item has UserRole=index.
Translate all new text, labels, statuses and tooltips into ru/en/zh-CN using the same finite catalog
and refresh. This example never operates a machine or changes markup.
Rewrite AUTHORING_REPORT.md accurately in English for the implemented V2, removing obsolete V1-only
claims and stating actual checks and limitations. Write explanatory comments, docstrings and your
user-facing response in English. Keep Russian translations only in separate plugin_src/localization*.py
files so film-visible plugin_src/panel.py and plugin_src/plugin.py contain no Cyrillic;
retain all three UI translations. Work only through the supplied CDK in this directory;
do not connect the plugin, launch the application or change the environment. No private imports,
network, pip or sys.path modifications. Create or modify only UTF-8 plugin_src/**/*.py and
AUTHORING_REPORT.md; delete no files. Do not execute shell commands: the teaching test harness
will check syntax and connection."""
    return """增加实用的结果视图：按尺寸对工件排序，并用一个带两个边界的滑块排除过小和过大的对象。
逐字节保留清单、industrial 上下文以及现有 hsv_mask→extract_contours 方案。
另一次尝试的检查发现首次绘制时报 TypeError: QLabel object is not callable：
self.metric 遮蔽了 QPaintDevice.metric 虚方法。不要用数据或控件属性遮蔽 Qt 方法，
例如 metric、lower；请使用 metric_label、lower_spin、upper_spin、is_lower_handle。
真正的 paintEvent/resizeEvent 和其他有效重写仍然允许。
不得添加面积过滤器、connected_components 或新的视觉计算：筛选仅作用于已找到对象的展示。
原始结果保留所有轮廓。在紧凑面板中增加按钮 filmOpenSizes“工件尺寸…”。
它打开插件拥有的非模态窗口 filmSizeWindow；关闭和重新打开时保留边界，直到结果改变；
shutdown 必须关闭并释放窗口。数据仅来自 host.service('cv.results').snapshot()，先阅读其 CDK。
快照包含 image（独立的 BGR uint8 ROI）、contours（字典列表，字段为 index、
polygon ([[x,y],...])、bbox ([x,y,w,h])、largest_dimension_px），以及 job_id、snapshot_id。
在 QWidget filmSizePreview 展示真实 image 和轮廓，不要重新绘制工件。
明确标示尺寸是边界框较长边的像素数，不是面积或毫米。
QTableWidget filmSizeTable 显示找到的对象、数值尺寸及筛选状态。
QComboBox filmSortOrder 的 itemData 为 'ascending' 和 'descending'，默认 ascending；
排序必须改变实际行顺序，稳定的 index 始终标识同一对象。
一个 QWidget filmSizeRange 绘制共用刻度和两个可见、可拖动的手柄。
手柄还具有可聚焦的子控件 filmSizeLowerHandle / filmSizeUpperHandle：
左右方向键每次改变对应边界 1px，Home/End 移到允许的端点且不得交叉。
关联 QSpinBox filmSizeLower、filmSizeUpper 支持精确输入边界。
数字输入应在 Enter、Tab 或失去焦点时提交；两个输入框都使用
setKeyboardTracking(False) 或等效的提交机制。此前实测发现，输入上界 360 时，
首位数字 3 被立即强制改为下界 100，导致后续数字无法正常输入。
不得重写尚未提交的中间输入。下界为 100 时，Ctrl+A 后输入 360 并按 Tab，
必须选中尺寸 223 和 305。箭头按钮、滑块手柄及重置仍应立即更新已提交的边界。
范围从 0 到 ceil(max(largest_dimension_px))，下界不得大于上界。
改变任一边界时，立即按包含端点的 lower<=size<=upper 更新筛选、表格、计数和叠加层：
入选轮廓为绿色，排除轮廓使用淡色。展示一幅较大的合成图像及旁边的紧凑表格，
不要用冗长技术 JSON 遮挡图像。1200×760 窗口下应清晰可读，并支持主题和键盘。
按钮 filmResetSizes 恢复整个范围。按钮 filmReadResults 重新读取最近发布的结果。
交互时以及窗口打开期间定期检查 port.is_current(snapshot_id)；
遇到 stale/busy/unavailable，必须明确清除可应用的筛选、禁用控件并提示重新读取。
不得把旧快照当作当前结果；定时器仅检查就绪状态，禁止后台计算和访问私有面板。
为可观测检查，在 filmSizeWindow 上设置属性 filmSizeSelection，值为 JSON，包含：
snapshot_id、job_id、lower、upper、sort_order、sorted_indices、selected_indices、
sizes（{index,size_px} 列表）、current（bool）。它必须反映实际可见的表格行和叠加层，
不能替代实际视图。filmSizeTable 第一列的每个项目均设置 UserRole=index。
所有新增文本、标签、状态和提示均通过同一有限翻译目录及 refresh 提供 ru/en/zh-CN 翻译。
此示例不控制任何机床，也不修改标注。请用简体中文准确重写 AUTHORING_REPORT.md，
描述已实现的第二版，删除仅适用于第一版的过时结论，并陈述实际检查和限制。
解释性注释、文档字符串及面向用户的回复必须使用简体中文。
俄语翻译仅放在独立的 plugin_src/localization*.py 文件中，确保影片中展示的
plugin_src/panel.py 和 plugin_src/plugin.py 不含西里尔字母；保留全部三种界面翻译。
仅通过本目录中随附的 CDK 工作，不得连接插件、启动应用或改变环境。
禁止私有导入、访问网络、使用 pip 或修改 sys.path。仅创建或修改 UTF-8
plugin_src/**/*.py 和 AUTHORING_REPORT.md，不得删除文件。
不得执行任何命令行命令：教学测试工具将检查语法和连接。"""

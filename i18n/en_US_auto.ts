<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="en_US">
<context>
    <name></name>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="44"/>
        <source>Выбор алгоритма обработки и пресета настроек: контуры, цветовые модели, сегментация и др. Влияет на доступные параметры и результат.</source>
        <translation>Algorithm selection and preset settings: contours, color models, segmentation, etc. Affects available parameters and result.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="47"/>
        <source>Pipeline: последовательность шагов обработки. Шаги можно добавлять, отключать и менять местами.</source>
        <translation>Pipeline: a sequence of processing steps. Steps can be added, disabled, and reordered.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="50"/>
        <source>Пороговые параметры Canny и сглаживание: регулируют чувствительность к граням и уменьшают шум перед пороговой обработкой.</source>
        <translation>Canny threshold parameters and smoothing: control edge sensitivity and reduce noise before thresholding.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="53"/>
        <source>Диапазоны H/S/V для маскировки по цвету: используйте пипетку для быстрого подбора значений.</source>
        <translation>H/S/V ranges for color masking: use the eyedropper for quick value selection.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="56"/>
        <source>Наложение маски и контуров: цвет, прозрачность (α), толщина линий. Влияет только на визуализацию.</source>
        <translation>Mask and contour overlay: color, transparency (α), line thickness. Affects visualization only.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="59"/>
        <source>Морфология (открытие/закрытие, эрозия/дилатация): помогает чистить шум и заполнять пробелы в маске.</source>
        <translation>Morphology (opening/closing, erosion/dilation): helps clean noise and fill gaps in the mask.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="62"/>
        <source>Кластеризация цветов KMeans: группирует пиксели по цвету для выделения областей.</source>
        <translation>KMeans color clustering: groups pixels by color to highlight areas.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="65"/>
        <source>Сегментация переднего плана (GrabCut): отделяет объект от фона на основе графовой модели.</source>
        <translation>Foreground segmentation (GrabCut): separates object from background using a graph-based model.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="68"/>
        <source>Суперпиксели: управляет размером и балансом цвета/пространства для сегментации.</source>
        <translation>Superpixels: controls size and color/space balance for segmentation.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="71"/>
        <source>Линии Хаффа: минимальная длина и максимально допустимый разрыв между сегментами линии.</source>
        <translation>Hough Lines: minimum length and maximum allowed gap between line segments.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="74"/>
        <source>Окружности Хаффа: разрешение и минимальная дистанция между центрами окружностей.</source>
        <translation>Hough Circles: resolution and minimum distance between circle centers.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="77"/>
        <source>Связные компоненты: фильтрует по площади, оставляя значимые области маски.</source>
        <translation>Connected components: filters by area, keeping significant mask regions.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="80"/>
        <source>Контуры: фильтры по площади и округлости для отбора нужных контуров.</source>
        <translation>Contours: filters by area and roundness to select desired contours.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="83"/>
        <source>ID сессии: участвует в именовании файлов и сохранении пресетов/результатов.</source>
        <translation>Session ID: used in file naming and saving presets/results.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="86"/>
        <source>Действия: запуск обработки, добавление элементов на холст, сохранение и экспорт.</source>
        <translation>Actions: run processing, add elements to canvas, save and export.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="89"/>
        <source>Пипетка HSV: клик в превью подставит значения H/S/V с учётом допусков dH/dS/dV.</source>
        <translation>HSV Eyedropper: clicking on the preview sets H/S/V values with dH/dS/dV tolerances.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="92"/>
        <source>YOLO Сегментация: автоматическая сегментация объектов с помощью предобученных моделей YOLOv8-seg. Поддерживает 80 классов COCO.</source>
        <translation>YOLO Segmentation: automatic object segmentation using pretrained YOLOv8-seg models. Supports 80 COCO classes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="95"/>
        <source>OmniParser: детекция UI элементов (кнопки, иконки, поля ввода) с помощью моделей от Microsoft. Поддерживает captioning для описания элементов.</source>
        <translation>OmniParser: detection of UI elements (buttons, icons, input fields) using Microsoft models. Supports captioning for describing elements.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="109"/>
        <source>Выбор режима обработки изображения (контуры, цвет, кластеризация, сегментация, поиск линий/окружностей и др.). От режима зависят доступные группы параметров ниже и вид результата в превью.</source>
        <translation>Select image processing mode (edges, color, clustering, segmentation, line/circle detection, etc.). Mode determines available parameter groups below and preview result type.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="112"/>
        <source>Выбор и применение сохранённых пресетов параметров для текущего режима. Выберите пресет и нажмите «Применить», чтобы пересчитать результат. Экспорт/импорт пресетов доступны внизу панели.</source>
        <translation>Select and apply saved parameter presets for current mode. Choose a preset and click &quot;Apply&quot; to recalculate result. Preset export/import is available at the bottom of the panel.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="115"/>
        <source>Запускает обработку выбранного ROI текущим алгоритмом и параметрами. Обновляет превью, overlay и метрики. Если на холсте выбран элемент, автоматически перезаписывает его актуальную CV‑маску с учётом выбранного режима и параметров.</source>
        <translation>Runs processing of selected ROI with current algorithm and parameters. Updates preview, overlay and metrics. If an element is selected on canvas, automatically overwrites its current CV mask with selected mode and parameters.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="118"/>
        <source>Сохраняет технические результаты текущей обработки (маска, контуры, метрики) в отдельную CV‑сессию на диске. Идентификатор сессии берётся из поля «Session», а список последних сессий отображается ниже.</source>
        <translation>Saves technical results of current processing (mask, contours, metrics) to a separate CV session on disk. Session identifier is taken from &quot;Session&quot; field, and list of recent sessions is displayed below.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="121"/>
        <source>Преобразует найденные области в обычные элементы интерфейса на холсте. Режим «Polygon» создаёт полигон по контуру, «Rect» — прямоугольник по bounding‑box. Созданные элементы попадают в InfoPanel и в итоговый JSON проекта.</source>
        <translation>Converts found areas into regular interface elements on canvas. &quot;Polygon&quot; mode creates a polygon along contour, &quot;Rect&quot; — rectangle by bounding box. Created elements appear in InfoPanel and in final project JSON.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="124"/>
        <source>Сбрасывает параметры текущего режима/пресета к исходным значениям и сразу пересчитывает результат (аналог «Применить» с настройками по умолчанию). Сами сохранённые пресеты при этом не изменяются.</source>
        <translation>Resets current mode/preset parameters to initial values and immediately recalculates result (equivalent to &quot;Apply&quot; with default settings). Saved presets themselves are not modified.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="127"/>
        <source>Удаляет визуальное наложение маски и контуров (overlay) с превью и холста, не затрагивая сохранённые файлы и список масок/сегментов.</source>
        <translation>Removes visual mask and contour overlay from preview and canvas without affecting saved files and mask/segment list.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="130"/>
        <source>Включает режим пипетки HSV: при клике по превью берётся цвет пикселя и автоматически подставляется в диапазоны H/S/V с допусками dH/dS/dV. Для применения новых параметров нажмите «Применить».</source>
        <translation>Enables HSV pipette mode: clicking on preview picks pixel color and automatically sets H/S/V ranges with dH/dS/dV tolerances. Click &quot;Apply&quot; to use new parameters.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="133"/>
        <source>Экспортирует текущий overlay (контуры и заливку с учётом цвета, толщины и прозрачности) в SVG‑файл для последующего редактирования в векторных редакторах.</source>
        <translation>Exports current overlay (contours and fill with color, width and transparency settings) to SVG file for editing in vector editors.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="136"/>
        <source>Экспортирует текущий overlay (контуры и заливку) в растровый PNG‑файл (по умолчанию без сжатия). Удобно для вставки в отчёты и презентации.</source>
        <translation>Exports current overlay (contours and fill) to raster PNG file (uncompressed by default). Convenient for inserting into reports and presentations.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="139"/>
        <source>Экспортирует бинарную маску результата (чёрно‑белое изображение) в SVG‑файл. Полезно для векторной пост‑обработки и использования в других инструментах разметки.</source>
        <translation>Exports binary result mask (black and white image) to SVG file. Useful for vector post-processing and use in other annotation tools.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="142"/>
        <source>Экспортирует бинарную маску результата в PNG (градации серого, по умолчанию без сжатия) без наложения overlay.</source>
        <translation>Exports binary result mask to PNG (grayscale, uncompressed by default) without overlay.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="145"/>
        <source>Добавляет текущую маску в серию изображений выбранного элемента InfoPanel. Не перезаписывает авто‑маску, а создаёт отдельную запись с собственным файлом и аннотацией (алгоритм и параметры). Имя файла включает ID элемента и метку времени.</source>
        <translation>Adds current mask to image series of selected InfoPanel element. Does not overwrite auto-mask, creates separate entry with own file and annotation (algorithm and parameters). Filename includes element ID and timestamp.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="148"/>
        <source>Сохраняет сегменты согласно выбранному режиму в списке справа (контуры, заливка, отдельные файлы и т.п.). Файлы привязываются к текущему элементу и добавляются в его серию изображений, PNG по умолчанию сохраняются без сжатия.</source>
        <translation>Saves segments according to selected mode in the list on the right (contours, fill, separate files, etc.). Files are linked to current element and added to its image series, PNG saved uncompressed by default.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="151"/>
        <source>Режим геометрии для команды «Добавить как элементы»: «Многоугольник» создаёт полигоны по контурам, «Прямоугольник» — прямоугольники по их bounding‑box.</source>
        <translation>Geometry mode for &quot;Add as elements&quot; command: &quot;Polygon&quot; creates polygons along contours, &quot;Rectangle&quot; — rectangles by their bounding box.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="154"/>
        <source>Экспортирует все сохранённые пресеты параметров в JSON‑файл для обмена или резервного копирования.</source>
        <translation>Exports all saved parameter presets to JSON file for sharing or backup.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="157"/>
        <source>Импортирует пресеты параметров из JSON‑файла. Новые пресеты добавляются к списку; текущие значения на панели не меняются до явного выбора пресета или нажатия «Применить».</source>
        <translation>Imports parameter presets from JSON file. New presets are added to list; current panel values don&apos;t change until preset is explicitly selected or &quot;Apply&quot; is clicked.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="160"/>
        <source>Сохраняет текущие параметры как новый пресет. Имя пресета запрашивается в диалоге; пресет появится в выпадающем списке.</source>
        <translation>Saves current parameters as new preset. Preset name is requested in dialog; preset will appear in dropdown list.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="163"/>
        <source>Список недавних CV‑сессий. Выберите ID, чтобы быстро подставить его в поле «Сессия» и сохранить новые результаты в ту же сессию.</source>
        <translation>List of recent CV sessions. Select ID to quickly paste it into &quot;Session&quot; field and save new results to same session.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="166"/>
        <source>Идентификатор CV‑сессии. Используется в именах файлов и при сохранении JSON‑результатов (save), а также попадает в список недавних сессий.</source>
        <translation>CV session identifier. Used in filenames and when saving JSON results (save), also appears in recent sessions list.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="169"/>
        <source>Показывает или скрывает наложение маски и контуров поверх исходного изображения в превью и на холсте. Не влияет на уже сохранённые файлы или маски.</source>
        <translation>Shows or hides mask and contour overlay over original image in preview and on canvas. Does not affect already saved files or masks.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="172"/>
        <source>При включении заливает область маски выбранным цветом overlay с указанной прозрачностью (α); при выключении отображаются только контуры.</source>
        <translation>When enabled, fills mask area with selected overlay color at specified transparency (α); when disabled, only contours are displayed.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="175"/>
        <source>Выбор базового цвета overlay (каналы R/G/B). Прозрачность задаётся ползунком α; настройки цвета используются для overlay и, при необходимости, для заливки сегментов.</source>
        <translation>Base overlay color selection (R/G/B channels). Transparency is set by α slider; color settings are used for overlay and, if needed, for segment fill.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="178"/>
        <source>Предпросмотр результата обработки выбранного ROI с учётом текущих параметров. При активной пипетке клик по пикселю подставит его HSV‑значения в диапазоны H/S/V.</source>
        <translation>Preview of processing result for selected ROI with current parameters. With active pipette, clicking on pixel will set its HSV values to H/S/V ranges.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="181"/>
        <source>Свод метрик по результату обработки: количество контуров, площадь маски, число сегментов и другие показатели (в зависимости от режима).</source>
        <translation>Summary of processing result metrics: contour count, mask area, segment count and other indicators (depending on mode).</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="184"/>
        <source>Включает индивидуальные цвета заливки для каждого сегмента в режимах, где поддерживается цветная заливка. Цвета задаются через «Настроить цвета…» и учитываются при сохранении сегментов.</source>
        <translation>Enables individual fill colors for each segment in modes that support colored fill. Colors are set via &quot;Customize colors...&quot; and are used when saving segments.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="187"/>
        <source>Открывает диалог выбора цвета для каждого сегмента при включённой опции «Цвет для каждого сегмента». Используется в режимах сохранения сегментов с заливкой.</source>
        <translation>Opens color selection dialog for each segment when &quot;Color per segment&quot; option is enabled. Used in segment saving modes with fill.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="190"/>
        <source>Когда включено, алгоритм автоматически применяется при каждом изменении параметров. Отключите для экономии ресурсов на больших изображениях.</source>
        <translation>When enabled, algorithm is automatically applied on every parameter change. Disable for resource saving on large images.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="193"/>
        <source>Обновляет превью с текущими параметрами алгоритма вручную. Отображается, когда режим «Рисовка на лету» выключен.</source>
        <translation>Updates preview with current algorithm parameters manually. Displayed when &quot;Live preview&quot; mode is off.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="196"/>
        <source>Автоматически подобрать параметры алгоритма на основе анализа изображения. Использует эвристики по гистограмме, цветам и краям.</source>
        <translation>Automatically select algorithm parameters based on image analysis. Uses heuristics based on histogram, colors and edges.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="199"/>
        <source>Всё изображение: обрабатывает весь холст целиком, а затем позволяет вырезать области из уже готовой маски. Полезно для быстрой предобработки.</source>
        <translation>Full image: processes the whole canvas as a whole, then lets you crop areas from the already prepared mask. Useful for quick preprocessing.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="203"/>
        <source>Допуск по H (Hue): расширяет диапазон оттенка на ±dH от выбранного пипеткой значения.</source>
        <translation>H (Hue) tolerance: extends hue range by ±dH from pipette-selected value.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="206"/>
        <source>Допуск по S (Saturation): расширяет диапазон насыщенности на ±dS от выбранного пипеткой значения.</source>
        <translation>S (Saturation) tolerance: extends saturation range by ±dS from pipette-selected value.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="209"/>
        <source>Допуск по V (Value): расширяет диапазон яркости на ±dV от выбранного пипеткой значения.</source>
        <translation>V (Value) tolerance: extends brightness range by ±dV from pipette-selected value.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="289"/>
        <source>Режим без обработки: ROI просто отображается без маски и контуров. Overlay очищается, авто‑сохранение маски не выполняется и новые файлы в серии изображений элемента не создаются.</source>
        <translation>No processing mode: ROI is simply displayed without mask and contours. Overlay is cleared, auto-save of mask is not performed and new files in the element&apos;s image series are not created.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="292"/>
        <source>Edges (Canny): строит бинарную карту границ по ROI, извлекает контуры и показывает их в overlay. При «Применить» маска автоматически сохраняется как PNG для выбранного элемента, а по кнопке «Сохранить» полный результат (маска, контуры, метрики) пишется в CV‑сессию.</source>
        <translation>Edges (Canny): builds a binary edge map from ROI, extracts contours and shows them in overlay. On &apos;Apply&apos; the mask is automatically saved as PNG for the selected element, and on &apos;Save&apos; button the full result (mask, contours, metrics) is written to CV session.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="295"/>
        <source>Color (HSV): выделяет пиксели по диапазонам H/S/V (с пипеткой и морфологией open/close/erode/dilate), строит маску и контуры по ней. При «Применить» маска ROI сохраняется как отдельный PNG в сессии скриншота и добавляется в серию изображений элемента с аннотацией параметров.</source>
        <translation>Color (HSV): extracts pixels by H/S/V ranges (with eyedropper and morphology open/close/erode/dilate), builds mask and contours from it. On &apos;Apply&apos; the ROI mask is saved as a separate PNG in the screenshot session and added to the element&apos;s image series with parameter annotation.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="298"/>
        <source>Color-KMeans: кластеризация цветов ROI в пространстве HSV с числом кластеров k. Выделенный кластер переводится в бинарную маску, очищается морфологическими операциями и используется для контуров и overlay. Маска автоматически сохраняется как PNG и может быть записана в CV‑сессию через «Сохранить».</source>
        <translation>Color-KMeans: color clustering of ROI in HSV space with k clusters. The selected cluster is converted to binary mask, cleaned with morphological operations and used for contours and overlay. Mask is automatically saved as PNG and can be written to CV session via &apos;Save&apos;.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="301"/>
        <source>Seg-GrabCut: сегментация переднего плана по графовой модели. Результат – маска foreground (FG), к которой можно применить erode/dilate. Маска используется для overlay и контуров и при «Применить» перезаписывает авто‑маску выбранного элемента (PNG в директории сессии) с пометкой режима и параметров.</source>
        <translation>Seg-GrabCut: foreground segmentation using graph model. Result is foreground (FG) mask, which can be processed with erode/dilate. Mask is used for overlay and contours, and on &apos;Apply&apos; overwrites the auto-mask of selected element (PNG in session directory) with mode and parameters annotation.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="304"/>
        <source>Seg-Watershed: автоматическая сегментация через watershed (Otsu‑порог, distance transform, connected components). Выбирается крупный foreground‑кластер, превращается в бинарную маску и при необходимости чистится морфологией. Маска сохраняется как PNG авто‑маска элемента и может быть экспортирована отдельно через команды экспорта.</source>
        <translation>Seg-Watershed: automatic segmentation via watershed (Otsu threshold, distance transform, connected components). The largest foreground cluster is selected, converted to binary mask and cleaned with morphology if needed. Mask is saved as PNG auto-mask of element and can be exported separately via export commands.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="307"/>
        <source>Seg-Superpixels (SLIC): разбивает ROI на суперпиксели с параметрами region_size и ruler.</source>
        <translation>Seg-Superpixels (SLIC): splits ROI into superpixels with region_size and ruler parameters.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="310"/>
        <source>Seg-YOLO: автоматическая instance segmentation с помощью YOLOv8-seg. Распознаёт 80 классов COCO (person, car, dog и др.). Стратегии: all (все объекты), center (ближайший к центру), largest (самый большой).</source>
        <translation>Seg-YOLO: automatic instance segmentation using YOLOv8-seg. Recognizes 80 COCO classes (person, car, dog, etc.). Strategies: all (all objects), center (closest to center), largest (biggest).</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="313"/>
        <source>OmniParser: детекция UI элементов (кнопки, иконки, поля ввода) с помощью моделей от Microsoft. Поддерживает captioning для описания элементов. Требует скачивания моделей (~550 MB).</source>
        <translation>OmniParser: detection of UI elements (buttons, icons, input fields) using Microsoft models. Supports captioning for describing elements. Requires model download (~550 MB).</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="314"/>
        <source>Hough-Lines: ищет линейные примитивы по ROI.</source>
        <translation>Hough-Lines: detects linear primitives in ROI.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="317"/>
        <source>Hough-Circles: детектирует окружности с параметрами dp и minDist. Формирует маску окружностей и контуры по ней, отображает результат в overlay. При каждом «Применить» новая маска окружностей перезаписывает PNG авто‑маски элемента и при необходимости сохраняется в CV‑сессию.</source>
        <translation>Hough-Circles: detects circles with dp and minDist parameters. Forms circle mask and contours from it, displays result in overlay. On each &apos;Apply&apos; new circle mask overwrites PNG auto-mask of element and can be saved to CV session if needed.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="320"/>
        <source>MSER: ищет устойчивые по интенсивности регионы (MSER), рисует их выпуклые оболочки в маске и извлекает контуры. Подходит для поиска текстовых/контрастных областей. Маска MSER сохраняется как авто‑маска элемента (PNG) и может быть дополнительно использована при экспорте или сохранении сегментов.</source>
        <translation>MSER: finds intensity-stable regions (MSER), draws their convex hulls in mask and extracts contours. Suitable for finding text/contrast areas. MSER mask is saved as element auto-mask (PNG) and can be additionally used for export or segment saving.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="323"/>
        <source>Connected-Components: находит связные компоненты на бинаризованном изображении с фильтрацией по площади (area_min/area_max). Строит маску компонент, контуры и метрику количества объектов. При «Применить» маска компонент сохраняется как PNG авто‑маска элемента и может быть сохранена в CV‑сессию.</source>
        <translation>Connected-Components: finds connected components on binarized image with area filtering (area_min/area_max). Builds component mask, contours and object count metric. On &apos;Apply&apos; component mask is saved as PNG auto-mask of element and can be saved to CV session.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="326"/>
        <source>Contours: не пересчитывает новую маску, а заново извлекает контуры из последней полученной маски с учётом параметров фильтрации. Удобно менять пороги по площади/круглости без повторного запуска алгоритма. При этом авто‑маска PNG остаётся прежней по пикселям, но перезаписывается с актуальной аннотацией режима.</source>
        <translation>Contours: does not recalculate new mask, but re-extracts contours from the last obtained mask with filtering parameters. Convenient to change area/circularity thresholds without rerunning the algorithm. The auto-mask PNG remains the same in pixels but is rewritten with current mode annotation.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="405"/>
        <source>Справка</source>
        <translation>Help</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="44"/>
        <source>Нет выбора</source>
        <translation>No selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="48"/>
        <source>Копировать выбранное</source>
        <translation>Copy selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="52"/>
        <source>Удалить выбранное</source>
        <translation>Delete selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="62"/>
        <source>Заблокировать выбранное</source>
        <translation>Lock selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="65"/>
        <source>Разблокировать выбранное</source>
        <translation>Unlock selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="70"/>
        <source>Редактировать выбранную группу/комментарий</source>
        <translation>Edit selected group/comment</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="77"/>
        <source>Дублировать выбранное</source>
        <translation>Duplicate selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="80"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="161"/>
        <source>Создать frame из выбора</source>
        <translation>Create frame from selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="83"/>
        <source>Включить выбранное</source>
        <translation>Enable selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="86"/>
        <source>Выключить выбранное</source>
        <translation>Disable selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="90"/>
        <source>Выровнять по левому краю</source>
        <translation>Align left</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="93"/>
        <source>Выровнять по верхнему краю</source>
        <translation>Align top</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="96"/>
        <source>Выровнять по центру X</source>
        <translation>Align center X</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="99"/>
        <source>Выровнять по центру Y</source>
        <translation>Align center Y</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="103"/>
        <source>Распределить по горизонтали</source>
        <translation>Distribute horizontally</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="106"/>
        <source>Распределить по вертикали</source>
        <translation>Distribute vertically</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="145"/>
        <source>Подходящие исправления для {title}: </source>
        <translation>Suggested fixes for {title}:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="149"/>
        <source>, и ещё {count}</source>
        <translation>, and {count} more</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="244"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="605"/>
        <source>Обязательные ноды Input Image и Result Output защищены и не удаляются</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="247"/>
        <source>Заблокированные элементы пропущены</source>
        <translation>Locked items skipped</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="252"/>
        <source>Выделение удалено (заблокированные элементы пропущены)</source>
        <translation>Selection removed (locked items skipped)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="254"/>
        <source>Выделение удалено</source>
        <translation>Selection removed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="271"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="480"/>
        <source>Обязательные ноды Input Image и Result Output всегда остаются включёнными</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="274"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="206"/>
        <source>Выделение заблокировано</source>
        <translation>Selection locked</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="285"/>
        <source>Выделение обновлено</source>
        <translation>Selection updated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="329"/>
        <source>Выделение дублировано</source>
        <translation>Selection duplicated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="341"/>
        <source>Нечего копировать</source>
        <translation>Nothing to copy</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="346"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="261"/>
        <source>узлы={count}</source>
        <translation>nodes={count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="348"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="262"/>
        <source>связи={count}</source>
        <translation>connections={count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="350"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="263"/>
        <source>группы={count}</source>
        <translation>groups={count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="352"/>
        <source>выделение</source>
        <translation>selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="352"/>
        <source>Скопировано: {suffix}</source>
        <translation>Copied: {suffix}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="388"/>
        <source>Невозможно вставить содержимое графа</source>
        <translation>Cannot paste graph contents</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="398"/>
        <source>Содержимое графа вставлено</source>
        <translation>Graph contents pasted</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="407"/>
        <source>В буфере обмена нет данных графа потока методов</source>
        <translation>No graph flow data in clipboard</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="412"/>
        <source>Вставить выбор</source>
        <translation>Paste selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="413"/>
        <source>Выбор вставлен</source>
        <translation>Selection pasted</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="423"/>
        <source>Невозможно вставить фрагмент</source>
        <translation>Cannot paste snippet</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="424"/>
        <source>Выбранный фрагмент недоступен.</source>
        <translation>Selected snippet is unavailable.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="432"/>
        <source>Фрагмент вставлен: {title}</source>
        <translation>Snippet pasted: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="440"/>
        <source>Нужно как минимум два незаблокированных узла для выравнивания</source>
        <translation>Need at least two unlocked nodes to align</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="462"/>
        <source>Выделение выровнено</source>
        <translation>Selection aligned</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="471"/>
        <source>Нужно как минимум три незаблокированных узла для распределения</source>
        <translation>Need at least three unlocked nodes to distribute</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="491"/>
        <source>Выделение распределено</source>
        <translation>Selection distributed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="506"/>
        <source>Масштаб подогнан</source>
        <translation>Zoom fit</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/action_tools.py" line="539"/>
        <source>Рабочая область установлена в {width}x{height}</source>
        <translation>Workspace set to {width}x{height}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="30"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="31"/>
        <source>Связь обновлена</source>
        <translation>Connection updated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="34"/>
        <source>{message}. Добавлены семантические предупреждения.</source>
        <translation>{message}. Semantic warnings added.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="36"/>
        <source>{message}. Добавлены семантические заметки.</source>
        <translation>{message}. Semantic notes added.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="55"/>
        <source>Не удалось предварительно показать запрошенную связь.</source>
        <translation>Failed to preview the requested connection.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="68"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="39"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="218"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="119"/>
        <source>Предупреждения:</source>
        <translation>Warnings:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="69"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="74"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="228"/>
        <source>- {item}</source>
        <translation>- {item}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="73"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="222"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="124"/>
        <source>Заметки:</source>
        <translation>Notes:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="78"/>
        <source>{count} предупреждений</source>
        <translation>{count} warnings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="80"/>
        <source>{count} заметок</source>
        <translation>{count} notes</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="82"/>
        <source>{count} затронутых узлов</source>
        <translation>{count} affected nodes</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="92"/>
        <source>{action_label} совместимо по типу, но это создаёт результаты семантической проверки.</source>
        <translation>{action_label} is type-compatible, but this creates semantic findings.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="95"/>
        <source>Обнаружены новые семантические findings.</source>
        <translation>New semantic findings detected.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="96"/>
        <source>{informative} Продолжить создание связи?</source>
        <translation>{informative} Continue creating the connection?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="107"/>
        <source>Вставить предложенный адаптер...</source>
        <translation>Insert suggested adapter...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="117"/>
        <source>Вставка адаптера отменена</source>
        <translation>Adapter insertion canceled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="121"/>
        <source>Создание связи отменено после семантического предпросмотра</source>
        <translation>Connection creation canceled after semantic preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="262"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="280"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="298"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="314"/>
        <source>Невозможно вставить адаптер</source>
        <translation>Cannot insert adapter</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="263"/>
        <source>У предложения адаптера больше нет валидных исходного или целевого узла.</source>
        <translation>The adapter suggestion no longer has valid source or target nodes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="281"/>
        <source>Не удалось добавить предложенный узел-адаптер.</source>
        <translation>Failed to add the suggested adapter node.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="299"/>
        <source>Не удалось подключить предложенный адаптер по входу.</source>
        <translation>Failed to connect the suggested adapter to the input.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="315"/>
        <source>Не удалось подключить предложенный адаптер к целевому узлу.</source>
        <translation>Failed to connect the suggested adapter to the target node.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="324"/>
        <source>Вставлен адаптер: {title}</source>
        <translation>Adapter inserted: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="335"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="356"/>
        <source>Применить предложенное исправление</source>
        <translation>Apply suggested fix</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="336"/>
        <source>Сначала выберите один узел с семантическими предупреждениями.</source>
        <translation>First select one node with semantic warnings.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="357"/>
        <source>Для выбранного узла сейчас нет типизированных исправлений-адаптеров.</source>
        <translation>There are no typed adapter fixes for the selected node right now.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="362"/>
        <source>Предложенное исправление отменено</source>
        <translation>Suggested fix canceled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="375"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="424"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="453"/>
        <source>Заблокированные узлы нельзя переподключать</source>
        <translation>Locked nodes cannot be rewired</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="386"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="706"/>
        <source>Эта связь</source>
        <translation>This connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="402"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="722"/>
        <source>Невозможно соединить узлы</source>
        <translation>Cannot connect nodes</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="410"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="729"/>
        <source>Узлы потока методов соединены</source>
        <translation>Method flow nodes connected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="428"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="87"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="743"/>
        <source>Невозможно разъединить</source>
        <translation>Cannot disconnect</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="432"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="91"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="747"/>
        <source>Связь потока методов удалена</source>
        <translation>Method flow connection removed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="465"/>
        <source>Это переподключение</source>
        <translation>This is a rewire</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="482"/>
        <source>Невозможно переподключить</source>
        <translation>Cannot rewire</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/connection_tools.py" line="490"/>
        <source>Связь потока методов переподключена</source>
        <translation>Method flow connection rewired</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="15"/>
        <source>Починить граф ({count})</source>
        <translation>Repair graph ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="15"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="72"/>
        <source>Починить граф</source>
        <translation>Repair graph</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="17"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="73"/>
        <source>Сейчас нет безопасных предложений по исправлению.</source>
        <translation>No safe repair suggestions right now.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="20"/>
        <source>Безопасные предложения по исправлению:</source>
        <translation>Safe repair suggestions:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="21"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="138"/>
        <source>- [{severity}] {title}</source>
        <translation>- [{severity}] {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="23"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="497"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="510"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="516"/>
        <source>- ... и ещё {count}</source>
        <translation>- ... and {count} more</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="30"/>
        <source>Проверка линейного экспорта</source>
        <translation>Check linear export</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="31"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="93"/>
        <source>- совместимо: {value}</source>
        <translation>- compatible: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="35"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="214"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="115"/>
        <source>Проблемы:</source>
        <translation>Issues:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="36"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="215"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="116"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="129"/>
        <source>- {issue}</source>
        <translation>- {issue}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="40"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="219"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="121"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="133"/>
        <source>- {warning}</source>
        <translation>- {warning}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="52"/>
        <source>Невозможно починить граф</source>
        <translation>Cannot repair graph</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="62"/>
        <source>Граф исправлен</source>
        <translation>Graph repaired</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="90"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="85"/>
        <source>Блокер</source>
        <translation>Blocker</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="91"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="86"/>
        <source>Предупреждение</source>
        <translation>Warning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="92"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="87"/>
        <source>Заметка</source>
        <translation>Note</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="97"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="98"/>
        <source>Исправление</source>
        <translation>Fix</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="110"/>
        <source>Автораскладка потока методов применена</source>
        <translation>Method flow auto-layout applied</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="116"/>
        <source>Поток методов изменён</source>
        <translation>Method flow changed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="148"/>
        <source>Выделение перемещено</source>
        <translation>Selection moved</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="148"/>
        <source>Узел перемещён</source>
        <translation>Node moved</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="164"/>
        <source>Выделение изменено по размеру</source>
        <translation>Selection resized</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="165"/>
        <source>Узел изменён по размеру</source>
        <translation>Node resized</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="181"/>
        <source>Группы/комментарии перемещены</source>
        <translation>Groups/comments moved</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="182"/>
        <source>Группа/комментарий перемещён</source>
        <translation>Group/comment moved</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="196"/>
        <source>Группы/комментарии изменены по размеру</source>
        <translation>Groups/comments resized</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/event_tools.py" line="198"/>
        <source>Группа/комментарий изменён по размеру</source>
        <translation>Group/comment resized</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="74"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="374"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="389"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="403"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="434"/>
        <source>Вставить reroute</source>
        <translation>Insert reroute</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="76"/>
        <source>Удалить связь</source>
        <translation>Delete connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="108"/>
        <source>Редактировать группу/комментарий...</source>
        <translation>Edit group/comment...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="110"/>
        <source>Разблокировать группу/комментарий</source>
        <translation>Unlock group/comment</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="111"/>
        <source>Заблокировать группу/комментарий</source>
        <translation>Lock group/comment</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="112"/>
        <source>Удалить группу/комментарий</source>
        <translation>Delete group/comment</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="125"/>
        <source>Группа/комментарий разблокированы</source>
        <translation>Group/comment unlocked</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="127"/>
        <source>Группа/комментарий заблокированы</source>
        <translation>Group/comment locked</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="142"/>
        <source>Быстро добавить...</source>
        <translation>Quick add...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="143"/>
        <source>Вставить фрагмент...</source>
        <translation>Insert snippet...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="147"/>
        <source>Вставить недавний фрагмент</source>
        <translation>Insert recent snippet</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="149"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/state_tools.py" line="134"/>
        <source>Фрагмент</source>
        <translation>Snippet</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="150"/>
        <source>Недавний фрагмент</source>
        <translation>Recent snippet</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="152"/>
        <source>Добавить узел...</source>
        <translation>Add node...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="153"/>
        <source>Вставить</source>
        <translation>Insert</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="154"/>
        <source>Добавить группу/комментарий...</source>
        <translation>Add group/comment...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="162"/>
        <source>Автораскладка</source>
        <translation>Auto layout</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="200"/>
        <source>Невозможно добавить группу</source>
        <translation>Cannot add group</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="201"/>
        <source>Не удалось добавить frame группы/комментария.</source>
        <translation>Failed to add group/comment frame.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="207"/>
        <source>Frame группы/комментария добавлен</source>
        <translation>Group/comment frame added</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="217"/>
        <source>Создать frame</source>
        <translation>Create frame</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="218"/>
        <source>Сначала выберите один или несколько узлов.</source>
        <translation>First select one or more nodes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="226"/>
        <source>Невозможно создать frame</source>
        <translation>Cannot create frame</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="231"/>
        <source>Frame создан из выделения</source>
        <translation>Frame created from selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="241"/>
        <source>Разблокируйте группу/комментарий перед редактированием</source>
        <translation>Unlock the group/comment before editing</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="263"/>
        <source>Невозможно обновить группу</source>
        <translation>Cannot update group</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="268"/>
        <source>Группа/комментарий обновлены</source>
        <translation>Group/comment updated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="275"/>
        <source>Разблокируйте группу/комментарий перед удалением</source>
        <translation>Unlock the group/comment before deleting</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="279"/>
        <source>Невозможно удалить группу</source>
        <translation>Cannot delete group</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="283"/>
        <source>Группа/комментарий удалены</source>
        <translation>Group/comment deleted</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="311"/>
        <source>Создать новую ветку</source>
        <translation>Create new branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="314"/>
        <source>Сохранить все существующие downstream-связи и начать новую ветку от этого выхода.</source>
        <translation>Keep all existing downstream connections and start a new branch from this output.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="328"/>
        <source>Отсоединить или переподключить только эту downstream-связь от выбранного fan-out выхода.</source>
        <translation>Detach or rewire only this downstream connection from the selected fan-out output.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="362"/>
        <source>Разблокируйте связанные узлы перед вставкой reroute</source>
        <translation>Unlock the connected nodes before inserting reroute</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="375"/>
        <source>Reroute сейчас доступен только для связей image, mask и contours.</source>
        <translation>Reroute is currently available only for image, mask, and contours connections.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="404"/>
        <source>Не удалось добавить узел reroute.</source>
        <translation>Failed to add the reroute node.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="441"/>
        <source>Reroute вставлен</source>
        <translation>Reroute inserted</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="451"/>
        <source>Разблокируйте узел перед переименованием</source>
        <translation>Unlock the node before renaming</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="455"/>
        <source>Переименовать узел</source>
        <translation>Rename node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="456"/>
        <source>Отображаемое название</source>
        <translation>Display name</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="463"/>
        <source>Невозможно переименовать узел</source>
        <translation>Cannot rename node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="468"/>
        <source>Узел потока методов переименован</source>
        <translation>Method flow node renamed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="475"/>
        <source>Разблокируйте узел перед изменением его состояния</source>
        <translation>Unlock the node before changing its state</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="484"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="517"/>
        <source>Невозможно обновить узел</source>
        <translation>Cannot update node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="489"/>
        <source>Узел потока методов обновлён</source>
        <translation>Method flow node updated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="499"/>
        <source>Разблокируйте узел перед редактированием настроек</source>
        <translation>Unlock the node before editing settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="507"/>
        <source>Некорректные настройки</source>
        <translation>Invalid settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="522"/>
        <source>Настройки узла потока методов обновлены</source>
        <translation>Method flow node settings updated</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="567"/>
        <source>Обязательная нода уже присутствует в графе и защищена от удаления</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="574"/>
        <source>Невозможно добавить узел</source>
        <translation>Cannot add node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="582"/>
        <source>Узел потока методов добавлен</source>
        <translation>Method flow node added</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="595"/>
        <source>Удалить узел</source>
        <translation>Delete node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="596"/>
        <source>Сначала выберите узел в потоке методов.</source>
        <translation>First select a node in the method flow.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="600"/>
        <source>Разблокируйте узел перед удалением</source>
        <translation>Unlock the node before deleting</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="609"/>
        <source>Невозможно удалить узел</source>
        <translation>Cannot delete node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="613"/>
        <source>Узел потока методов удалён</source>
        <translation>Method flow node deleted</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="620"/>
        <source>Выберите исходный узел</source>
        <translation>Select source node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="621"/>
        <source>Выходной узел</source>
        <translation>Output node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="628"/>
        <source>Разблокируйте исходный узел перед созданием связей</source>
        <translation>Unlock the source node before creating connections</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="633"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="661"/>
        <source>Соединить узлы</source>
        <translation>Connect nodes</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="634"/>
        <source>У выбранного исходного узла нет выходов.</source>
        <translation>The selected source node has no outputs.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="638"/>
        <source>Выберите исходный выход</source>
        <translation>Select source output</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="639"/>
        <source>Выходной порт</source>
        <translation>Output port</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="662"/>
        <source>Не найдено совместимых целевых узлов для этого типа выхода.</source>
        <translation>No compatible target nodes were found for this output type.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="667"/>
        <source>Выберите целевой узел</source>
        <translation>Select target node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="668"/>
        <source>Входной узел</source>
        <translation>Input node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="674"/>
        <source>Разблокируйте целевой узел перед созданием связей</source>
        <translation>Unlock the target node before creating connections</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="683"/>
        <source>Выберите целевой вход</source>
        <translation>Select target input</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="684"/>
        <source>Входной порт</source>
        <translation>Input port</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="819"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="837"/>
        <source>Разъединить</source>
        <translation>Disconnect</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="820"/>
        <source>Нет связей для удаления.</source>
        <translation>No connections to delete.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/graph_edit_tools.py" line="838"/>
        <source>Связь</source>
        <translation>Connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="37"/>
        <source>runtime: этот узел ещё не выполнялся на текущем шаге</source>
        <translation>runtime: this node has not yet run on the current step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="40"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="92"/>
        <source>runtime:</source>
        <translation>runtime:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="41"/>
        <source>- роль: {value}</source>
        <translation>- role: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="45"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="93"/>
        <source>- состояние: {value}</source>
        <translation>- state: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="48"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="96"/>
        <source>- сводка: {value}</source>
        <translation>- summary: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="51"/>
        <source>- режим исполнения: {value}</source>
        <translation>- execution mode: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="53"/>
        <source>- длительность: {value} мс</source>
        <translation>- duration: {value} ms</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="55"/>
        <source>- покрытие mask: {value}</source>
        <translation>- mask coverage: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="58"/>
        <source>- условие: {value}</source>
        <translation>- condition: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="60"/>
        <source>- выбранная ветка: {value}</source>
        <translation>- selected branch: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="62"/>
        <source>- использован fallback: {value}</source>
        <translation>- fallback used: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="64"/>
        <source>- политика merge: {value}</source>
        <translation>- merge policy: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="66"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="116"/>
        <source>- point prompt: {value}</source>
        <translation>- point prompt: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="68"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="118"/>
        <source>- значение: {value}</source>
        <translation>- value: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="71"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="101"/>
        <source>- причина: {value}</source>
        <translation>- reason: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="74"/>
        <source>- предупреждения:</source>
        <translation>- warnings:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="75"/>
        <source>  {warning}</source>
        <translation>{warning}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="77"/>
        <source>- пошаговый просмотр: шаг {index}</source>
        <translation>- step-through: step {index}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="90"/>
        <source>runtime: эта связь ещё не несла payload на текущем шаге</source>
        <translation>runtime: this connection has not yet carried a payload on the current step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="94"/>
        <source>- активна: {value}</source>
        <translation>- active: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="95"/>
        <source>- тип payload: {value}</source>
        <translation>- payload type: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="99"/>
        <source>- ветка: {value}</source>
        <translation>- branch: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="104"/>
        <source>- форма: {value}</source>
        <translation>- shape: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="106"/>
        <source>- тип данных: {value}</source>
        <translation>- data type: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="108"/>
        <source>- покрытие: {value}</source>
        <translation>- coverage: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="110"/>
        <source>- nonzero: {value}</source>
        <translation>- nonzero: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="112"/>
        <source>- количество: {value}</source>
        <translation>- count: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="114"/>
        <source>- длина: {value}</source>
        <translation>- length: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="120"/>
        <source>- предпросмотр: доступен</source>
        <translation>- preview: available</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="122"/>
        <source>- пошаговый просмотр: виден на текущем шаге</source>
        <translation>- step-through: visible on the current step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="130"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="317"/>
        <source>Название: {value}</source>
        <translation>Title: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="131"/>
        <source>Тип: {value}</source>
        <translation>Type: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="132"/>
        <source>Роль: {value}</source>
        <translation>Role: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="133"/>
        <source>Включён: {value}</source>
        <translation>Enabled: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="134"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="319"/>
        <source>Позиция: ({x:.1f}, {y:.1f})</source>
        <translation>Position: ({x:.1f}, {y:.1f})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="136"/>
        <source>Входы:</source>
        <translation>Inputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="140"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="153"/>
        <source>- {key}: {kind}{optional}</source>
        <translation>- {key}: {kind}{optional}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="143"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="156"/>
        <source> (необязательный)</source>
        <translation>(optional)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="148"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="161"/>
        <source>- нет</source>
        <translation>- none</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="150"/>
        <source>Выходы:</source>
        <translation>Outputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="164"/>
        <source>Параметры:</source>
        <translation>Parameters:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="166"/>
        <source>- {key} = {value!r}</source>
        <translation>- {key} = {value!r}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="169"/>
        <source>Контракт:</source>
        <translation>Contract:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="172"/>
        <source>- доступные входы: </source>
        <translation>- available inputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="175"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="182"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="189"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="196"/>
        <source>нет</source>
        <translation>none</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="179"/>
        <source>- обязательные входы: </source>
        <translation>- required inputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="186"/>
        <source>- необязательные входы: </source>
        <translation>- optional inputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="193"/>
        <source>- выходы: </source>
        <translation>- outputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="200"/>
        <source>Устаревающие входы:</source>
        <translation>Invalidating inputs:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="202"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="209"/>
        <source>- {kind}</source>
        <translation>- {kind}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="207"/>
        <source>Устаревает:</source>
        <translation>Invalidates:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="223"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="125"/>
        <source>- {note}</source>
        <translation>- {note}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="226"/>
        <source>Предложенные исправления:</source>
        <translation>Suggested fixes:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="243"/>
        <source>Связь: {source}:{source_port} -&gt; {target}:{target_port}</source>
        <translation>Connection: {source}:{source_port} -&gt; {target}:{target_port}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="249"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="318"/>
        <source>ID: {value}</source>
        <translation>ID: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="250"/>
        <source>Включена: {value}</source>
        <translation>Enabled: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="274"/>
        <source>Для этого инспектора нет доступного payload.</source>
        <translation>No structured payload is available for this inspector.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="275"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="316"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="328"/>
        <source>Предпросмотр недоступен</source>
        <translation>Preview unavailable</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="284"/>
        <source>У этого узла нет структурированных таблиц payload в последнем runtime-снимке.</source>
        <translation>This node has no structured payload tables in the latest runtime snapshot.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="292"/>
        <source>У этой связи нет структурированных таблиц payload в последнем runtime-снимке.</source>
        <translation>This connection has no structured payload tables in the latest runtime snapshot.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="301"/>
        <source>Комментарии/группы не несут runtime-payload.

Используйте их, чтобы визуально группировать и помечать части потока CV-методов.</source>
        <translation>Comments/groups do not carry runtime payload.

Use them to visually group and mark parts of the CV method flow.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="302"/>
        <source>Комментарии/группы не показывают структурированные таблицы payload.</source>
        <translation>Comments/groups do not show structured payload tables.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="306"/>
        <source>У комментариев/групп нет предпросмотра payload</source>
        <translation>Comments/groups have no payload preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="310"/>
        <source>Нет предпросмотра для текущего инспектора</source>
        <translation>No preview for the current inspector</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="349"/>
        <source>Нет закреплённого элемента.

Используйте «Закрепить текущее», чтобы держать здесь узел, связь или frame комментария для сравнения.</source>
        <translation>No pinned item.

Use &quot;Pin current&quot; to keep a node, connection, or comment frame here for comparison.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="350"/>
        <source>Закрепите узел или связь, чтобы просматривать здесь их структурированные payload.</source>
        <translation>Pin a node or connection to inspect their structured payloads here.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="361"/>
        <source>Закреплённый runtime-шаг отсутствует</source>
        <translation>No pinned runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="364"/>
        <source>Закреплённый runtime-шаг отсутствует.

</source>
        <translation>No pinned runtime step.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="365"/>
        <source>Выберите конкретный runtime-шаг и нажмите «Закрепить шаг», чтобы держать его здесь для сравнения.</source>
        <translation>Select a specific runtime step and click &quot;Pin step&quot; to keep it here for comparison.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="366"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="430"/>
        <source>Закреплённый шаг</source>
        <translation>Pinned step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="370"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="434"/>
        <source>Нет закреплённого runtime-предпросмотра</source>
        <translation>No pinned runtime preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="382"/>
        <source>Закреплённый шаг {index}/{total}: {title}</source>
        <translation>Pinned step {index}/{total}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="389"/>
        <source>Закреплённый шаг {index}: {title}</source>
        <translation>Pinned step {index}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="392"/>
        <source>Закреплено: {title}</source>
        <translation>Pinned: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="393"/>
        <source>Закреплённый шаг: {title}</source>
        <translation>Pinned step: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="408"/>
        <source>Нет предпросмотра для закреплённого runtime-шагa</source>
        <translation>No preview for the pinned runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="423"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="451"/>
        <source>Текущий шаг</source>
        <translation>Current step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="427"/>
        <source>Запустите поток методов хотя бы один раз, чтобы просматривать runtime-предпросмотры</source>
        <translation>Run the method flow at least once to inspect runtime previews</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="443"/>
        <source>Последний шаг {index}: {title} (полный вид)</source>
        <translation>Last step {index}: {title} (full view)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="453"/>
        <source>Текущий шаг {index}: {title}</source>
        <translation>Current step {index}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="458"/>
        <source>Нет предпросмотра для текущего runtime-шагa</source>
        <translation>No preview for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="472"/>
        <source>Для выбранного узла доступно {count} типизированных исправлений-адаптеров.</source>
        <translation>{count} typed adapter fixes are available for the selected node.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="479"/>
        <source>Выберите один узел с семантическими предупреждениями об устаревших данных, чтобы применить предложенное исправление.</source>
        <translation>Select one node with semantic stale-data warnings to apply the suggested fix.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="485"/>
        <source>Множественный выбор</source>
        <translation>Multi-select</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="486"/>
        <source>- выбранных узлов: {count}</source>
        <translation>- selected nodes: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="487"/>
        <source>- выбранных связей: {count}</source>
        <translation>- selected connections: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="488"/>
        <source>- выбранных групп/комментариев: {count}</source>
        <translation>- selected groups/comments: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="489"/>
        <source>- заблокированных узлов: {count}</source>
        <translation>- locked nodes: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="490"/>
        <source>- заблокированных групп/комментариев: {count}</source>
        <translation>- locked groups/comments: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="494"/>
        <source>Узлы:</source>
        <translation>Nodes:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="500"/>
        <source>Связи:</source>
        <translation>Connections:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="513"/>
        <source>Группы/комментарии:</source>
        <translation>Groups/comments:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="522"/>
        <source>Используйте меню выделения или шорткаты, чтобы редактировать, группировать, выравнивать, распределять, дублировать или удалять это выделение.</source>
        <translation>Use the selection menu or shortcuts to edit, group, align, distribute, duplicate, or delete this selection.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="528"/>
        <source>Множественный выбор не показывает единый общий payload-вид.

Выберите один узел или связь, чтобы смотреть структурированные payload.</source>
        <translation>Multi-select does not show a shared payload view.

Select a single node or connection to inspect structured payloads.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="531"/>
        <source>Выберите один узел или связь в потоке CV-методов, чтобы смотреть структурированные таблицы payload.</source>
        <translation>Select a single node or connection in the CV method flow to inspect structured payload tables.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="533"/>
        <source>Выберите один элемент, чтобы увидеть его предпросмотр</source>
        <translation>Select one item to see its preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="543"/>
        <source>Ничего не выбрано.

Выберите узел, связь или frame комментария в потоке CV-методов, чтобы посмотреть его.</source>
        <translation>Nothing selected.

Select a node, connection, or comment frame in the CV method flow to inspect it.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="544"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="556"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="568"/>
        <source>Выберите узел или связь в потоке CV-методов, чтобы посмотреть структурированные payload.</source>
        <translation>Select a node or connection in the CV method flow to inspect structured payloads.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="555"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/inspector_tools.py" line="567"/>
        <source>Ничего не выбрано.</source>
        <translation>Nothing selected.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="34"/>
        <source>Следующий блокер ({count})</source>
        <translation>Next blocker ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="37"/>
        <source>Следующий блокер</source>
        <translation>Next blocker</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="39"/>
        <source>Следующее предупреждение ({count})</source>
        <translation>Next warning ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="42"/>
        <source>Следующее предупреждение</source>
        <translation>Next warning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="44"/>
        <source>Следующая заметка ({count})</source>
        <translation>Next note ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="47"/>
        <source>Следующая заметка</source>
        <translation>Next note</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="49"/>
        <source>Нет findings проверки</source>
        <translation>No validation findings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="52"/>
        <source>Нет findings проверки.

Текущий граф не содержит блокеров, предупреждений или заметок в типизированном отчёте проверки.</source>
        <translation>No validation findings.

The current graph has no blockers, warnings, or notes in the typed validation report.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="60"/>
        <source>Найденные элементы проверки: blocker={blockers}, warning={warnings}, note={notes}</source>
        <translation>Validation findings: blocker={blockers}, warning={warnings}, note={notes}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="69"/>
        <source>Навигатор проверки</source>
        <translation>Validation navigator</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="70"/>
        <source>- блокер: {count}</source>
        <translation>- blocker: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="71"/>
        <source>- предупреждение: {count}</source>
        <translation>- warning: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="72"/>
        <source>- заметка: {count}</source>
        <translation>- note: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="74"/>
        <source>Используйте кнопки выше, чтобы переходить между типизированными findings проверки.</source>
        <translation>Use the buttons above to navigate typed validation findings.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="89"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="90"/>
        <source>Граф</source>
        <translation>Graph</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="91"/>
        <source>{severity}: {title}</source>
        <translation>{severity}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="93"/>
        <source>{severity}: finding уровня графа</source>
        <translation>{severity}: graph-level finding</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="95"/>
        <source>Фокус проверки</source>
        <translation>Validation focus</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="96"/>
        <source>- severity: {severity}</source>
        <translation>- severity: {severity}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="97"/>
        <source>- target: {target}</source>
        <translation>- target: {target}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="98"/>
        <source>- target type: {type}</source>
        <translation>- target type: {type}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="98"/>
        <source>graph</source>
        <translation>graph</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="101"/>
        <source>- target id: {id}</source>
        <translation>- target id: {id}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="105"/>
        <source>Сообщение:</source>
        <translation>Message:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="106"/>
        <source>н/д</source>
        <translation>n/a</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="120"/>
        <source>Нет более поздних findings типа {severity}</source>
        <translation>No later findings of type {severity}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="130"/>
        <source>Сфокусировано на {severity}: {title}</source>
        <translation>Focused on {severity}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="132"/>
        <source>Сфокусировано: {severity}</source>
        <translation>Focused: {severity}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="152"/>
        <source>Поиск не выполнен</source>
        <translation>Search not performed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="168"/>
        <source>0 совпадений</source>
        <translation>0 matches</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="170"/>
        <source>Совпадений по графу не найдено для:
{query}

</source>
        <translation>No graph matches found for:
{query}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="172"/>
        <source>Попробуйте свободный текст, фрагменты названия/типа или фильтры вроде `kind:mask` и `severity:warning`.</source>
        <translation>Try free text, title/type fragments, or filters like `kind:mask` and `severity:warning`.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="208"/>
        <source>{current}/{total} совпадений</source>
        <translation>{current}/{total} matches</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="213"/>
        <source>Поиск по графу сфокусирован на {title}</source>
        <translation>Graph search focused on {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="218"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="228"/>
        <source>Совпадений по графу не найдено</source>
        <translation>No graph matches found</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="264"/>
        <source>в порядке</source>
        <translation>in order</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="264"/>
        <source>есть проблемы</source>
        <translation>has issues</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="267"/>
        <source>заблокировано={count}</source>
        <translation>blocked={count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="269"/>
        <source>готов к runtime</source>
        <translation>ready for runtime</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="271"/>
        <source>ожидает point-prompt</source>
        <translation>waiting for point prompt</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/navigation_tools.py" line="273"/>
        <source>экспортируем в линейный</source>
        <translation>export to linear</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="428"/>
        <source>Применить предложенное исправление: {title}</source>
        <translation>Apply suggested fix: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="429"/>
        <source>Вставьте {fix}, чтобы обновить устаревшие входы у {node}.</source>
        <translation>Insert {fix} to refresh stale inputs for {node}.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="445"/>
        <source>Проверить следующий блокер ({count})</source>
        <translation>Check next blocker ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="446"/>
        <source>Перейдите к следующему блокеру в навигаторе проверки.</source>
        <translation>Go to the next blocker in the validation navigator.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="456"/>
        <source>Проверить следующее предупреждение ({count})</source>
        <translation>Check next warning ({count})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="457"/>
        <source>Перейдите к следующему предупреждению в навигаторе проверки.</source>
        <translation>Go to the next warning in the validation navigator.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="482"/>
        <source>Вставить недавний фрагмент: {title}</source>
        <translation>Insert recent snippet: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="544"/>
        <source>Сейчас нет контекстных действий. Продолжайте редактирование или используйте Быстрое добавление / Фрагменты.</source>
        <translation>There are no contextual actions right now. Keep editing or use Quick Add / Snippets.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="548"/>
        <source>Контекстные следующие шаги на основе текущего выбора, проверки, исправлений и недавнего использования.</source>
        <translation>Contextual next steps based on the current selection, validation, fixes, and recent usage.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="557"/>
        <source>Действие</source>
        <translation>Action</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="62"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="91"/>
        <source>Полностью</source>
        <translation>Full</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="65"/>
        <source>Сначала запустите расширенный поток методов, чтобы прокручивать runtime-шаги.</source>
        <translation>First run the advanced method flow to scrub runtime steps.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="87"/>
        <source>закреплён {index}/{total}</source>
        <translation>pinned {index}/{total}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="92"/>
        <source>{index}/{total}</source>
        <translation>{index}/{total}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="97"/>
        <source>Прокручивайте runtime-трассу. 0 = полный вид, 1..{count} = конкретные runtime-шаги.</source>
        <translation>Scrub the runtime trace. 0 = full view, 1..{count} = specific runtime steps.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="149"/>
        <source>Полный runtime-вид</source>
        <translation>Full runtime view</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="152"/>
        <source>Полный runtime-вид ({count} шагов)</source>
        <translation>Full runtime view ({count} steps)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="156"/>
        <source>Шаг {index}/{total}: {title}</source>
        <translation>Step {index}/{total}: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="219"/>
        <source>Нет более позднего шага метода</source>
        <translation>No later method step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="227"/>
        <source>Нет более позднего контрольного шага</source>
        <translation>No later control step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="235"/>
        <source>Нет более позднего runtime-шагa предупреждения</source>
        <translation>No later runtime warning step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/runtime_tools.py" line="243"/>
        <source>Нет более позднего runtime-шагa ошибки</source>
        <translation>No later runtime error step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="149"/>
        <source>Для исполняемого графа обязательные ноды Input Image и Result Output добавляются автоматически, остаются включёнными и не удаляются.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="156"/>
        <source>Защита обязательных нод отключена. Если вы хотите выполнять граф, убедитесь, что в нём вручную добавлены Input Image и Result Output.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="198"/>
        <source>Нечего блокировать</source>
        <translation>Nothing to lock</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="198"/>
        <source>Нечего разблокировать</source>
        <translation>Nothing to unlock</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="206"/>
        <source>Выделение разблокировано</source>
        <translation>Selection unlocked</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="216"/>
        <source>Закрепить инспектор</source>
        <translation>Pin inspector</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="217"/>
        <source>Сначала выберите ровно один узел, связь или frame комментария.</source>
        <translation>First select exactly one node, connection, or comment frame.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="224"/>
        <source>Текущий инспектор закреплён</source>
        <translation>Current inspector pinned</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="233"/>
        <source>Закрепление инспектора снято</source>
        <translation>Inspector pin cleared</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="243"/>
        <source>Закрепить runtime-шаг</source>
        <translation>Pin runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="244"/>
        <source>Сначала выберите конкретный runtime-шаг.</source>
        <translation>First select a specific runtime step.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="258"/>
        <source>Текущий runtime-шаг закреплён</source>
        <translation>Current runtime step pinned</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="268"/>
        <source>Закрепление runtime-шагa снято</source>
        <translation>Runtime step pin cleared</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="278"/>
        <source>Сейчас нет доступной runtime-трассы</source>
        <translation>No runtime trace available right now</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="283"/>
        <source>Закреплённый runtime-шаг недействителен</source>
        <translation>Pinned runtime step is invalid</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="286"/>
        <source>Закреплённый runtime-шаг находится вне текущей трассы</source>
        <translation>Pinned runtime step is outside the current trace</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="293"/>
        <source>Переход выполнен к закреплённому runtime-шагу</source>
        <translation>Jumped to the pinned runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="295"/>
        <source>Переход выполнен к закреплённому индексу шага в последней runtime-трассе</source>
        <translation>Jumped to the pinned step index in the latest runtime trace</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="304"/>
        <source>Поменять инспекторы</source>
        <translation>Swap inspectors</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="305"/>
        <source>Для обмена нужен один закреплённый элемент и один текущий выбранный элемент.</source>
        <translation>Swapping requires one pinned item and one current selected item.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="312"/>
        <source>Текущий и закреплённый инспекторы поменяны местами</source>
        <translation>Current and pinned inspectors swapped</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="320"/>
        <source>Размер: ({w:.1f}, {h:.1f})</source>
        <translation>Size: ({w:.1f}, {h:.1f})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="321"/>
        <source>Цвет: {value}</source>
        <translation>Color: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/selection_tools.py" line="325"/>
        <source>Комментарий:</source>
        <translation>Comment:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/state_tools.py" line="132"/>
        <source>Вставить встроенный фрагмент потока CV-методов.</source>
        <translation>Insert built-in CV method flow snippet.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/state_tools.py" line="138"/>
        <source>Вставить встроенный фрагмент потока CV-методов.
Недавние: {titles}</source>
        <translation>Insert built-in CV method flow snippet.
Recent: {titles}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="92"/>
        <source>Проверка потока методов</source>
        <translation>Method flow validation</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="94"/>
        <source>- runtime-выполнимо: {value}</source>
        <translation>- runtime-executable: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="95"/>
        <source>- требует point-prompt: {value}</source>
        <translation>- requires point-prompt: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="96"/>
        <source>- упорядоченных узлов: {count}</source>
        <translation>- ordered nodes: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="97"/>
        <source>- групп/комментариев: {count}</source>
        <translation>- groups/comments: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="98"/>
        <source>- экспортируемо в линейный: {value}</source>
        <translation>- exportable to linear: {value}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="99"/>
        <source>- блокеров: {count}</source>
        <translation>- blockers: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="100"/>
        <source>- предупреждений: {count}</source>
        <translation>- warnings: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="101"/>
        <source>- заметок: {count}</source>
        <translation>- notes: {count}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="109"/>
        <source>Обязательные ноды Input Image и Result Output защищены и поддерживаются автоматически.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="112"/>
        <source>Внимание: добавьте обязательные ноды Input Image и Result Output вручную.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="128"/>
        <source>Runtime-проблемы:</source>
        <translation>Runtime issues:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="132"/>
        <source>Runtime-предупреждения:</source>
        <translation>Runtime warnings:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="136"/>
        <source>Безопасные предложения по восстановлению:</source>
        <translation>Safe recovery suggestions:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="166"/>
        <source>Отменить: {label}</source>
        <translation>Undo: {label}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="166"/>
        <source>Нечего отменять</source>
        <translation>Nothing to undo</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="167"/>
        <source>Повторить: {label}</source>
        <translation>Redo: {label}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/view_tools.py" line="167"/>
        <source>Нечего повторять</source>
        <translation>Nothing to redo</translation>
    </message>
    <message>
        <location filename="../WebSite/tools/DBBackup/install_windows_task.py" line="38"/>
        <source>&quot;{python_exe}&quot; &quot;{BACKUP_SCRIPT}&quot; --output-dir &quot;{args.output_dir}&quot; --keep-days {args.keep_days}</source>
        <translation>&quot;{python_exe}&quot; &quot;{BACKUP_SCRIPT}&quot; --output-dir &quot;{args.output_dir}&quot; --keep-days {args.keep_days}</translation>
    </message>
</context>
<context>
    <name>AdvancedCVMethodFlowHost</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="116"/>
        <source>Расширенный поток CV-методов (экспериментальный)</source>
        <translation>Advanced CV methods flow (experimental)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="129"/>
        <source>Перестроить из линейного</source>
        <translation>Rebuild from linear</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="130"/>
        <source>Быстро добавить</source>
        <translation>Quick add</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="131"/>
        <source>Фрагменты</source>
        <translation>Snippets</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="132"/>
        <source>Добавить узел</source>
        <translation>Add node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="133"/>
        <source>Добавить группу</source>
        <translation>Add group</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="134"/>
        <source>Удалить выбранное</source>
        <translation>Delete selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="135"/>
        <source>Соединить</source>
        <translation>Connect</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="136"/>
        <source>Разъединить</source>
        <translation>Disconnect</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="137"/>
        <source>Отменить</source>
        <translation>Undo</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="138"/>
        <source>Повторить</source>
        <translation>Redo</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="139"/>
        <source>Уместить</source>
        <translation>Fit to view</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="140"/>
        <source>Настройки модуля</source>
        <translation>Module settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="141"/>
        <source>Автораскладка</source>
        <translation>Auto layout</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="142"/>
        <source>Починить граф</source>
        <translation>Repair graph</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="143"/>
        <source>Проверить экспорт в линейный</source>
        <translation>Check linear export</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="144"/>
        <source>Применить к линейному</source>
        <translation>Apply to linear</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="173"/>
        <source>Расширенный режим редактирует только поток CV-методов внутри пайплайна. Он не описывает верхнеуровневый граф канвы селектора. Изменения остаются в памяти и могут быть возвращены в старый линейный пайплайн только если поток методов остаётся экспортируемым в линейный формат. Связи можно создавать кнопками ниже или перетаскиванием маленьких входных и выходных точек на блоках.</source>
        <translation>Advanced mode edits only the flow of CV methods inside the pipeline. It does not describe the upper-level graph of the selector canvas. Changes remain in memory and can be returned to the old linear pipeline only if the method flow stays exportable to the linear format. Connections can be created with the buttons below or by dragging the small input and output ports on the blocks.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="208"/>
        <source>Инспекторы</source>
        <translation>Inspectors</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="213"/>
        <source>Закрепить текущее</source>
        <translation>Pin current</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="214"/>
        <source>Поменять</source>
        <translation>Swap</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="215"/>
        <source>Снять закрепление</source>
        <translation>Clear pin</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="233"/>
        <source>Выбранный элемент</source>
        <translation>Selected item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="237"/>
        <source>Применить предложенное исправление</source>
        <translation>Apply suggested fix</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="243"/>
        <source>Выберите узел или связь в потоке CV-методов</source>
        <translation>Select a node or connection in the CV method flow</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="246"/>
        <source>Данные payload выбранного элемента</source>
        <translation>Payload data for selected item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="254"/>
        <source>Структурированные данные payload для текущего выбора</source>
        <translation>Structured payload data for the current selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="255"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="283"/>
        <source>Сводка</source>
        <translation>Summary</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="258"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="286"/>
        <source>Таблица</source>
        <translation>Table</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="266"/>
        <source>Закреплённый элемент</source>
        <translation>Pinned item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="271"/>
        <source>Закрепите узел, связь или frame комментария, чтобы сравнить его здесь</source>
        <translation>Pin a node, connection, or comment frame to compare it here</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="274"/>
        <source>Данные payload закреплённого элемента</source>
        <translation>Payload data for pinned item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="282"/>
        <source>Структурированные данные payload для закреплённого элемента</source>
        <translation>Structured payload data for pinned item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="289"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="301"/>
        <source>Текущее</source>
        <translation>Current</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="290"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="312"/>
        <source>Закреплённое</source>
        <translation>Pinned</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="292"/>
        <source>Разделённый предпросмотр</source>
        <translation>Split preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="321"/>
        <source>Последний runtime-debug</source>
        <translation>Last runtime debug</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="328"/>
        <source>В начало</source>
        <translation>To start</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="329"/>
        <source>Назад</source>
        <translation>Back</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="330"/>
        <source>Вперёд</source>
        <translation>Forward</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="331"/>
        <source>Следующий метод</source>
        <translation>Next method</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="332"/>
        <source>Следующий контроль</source>
        <translation>Next control</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="333"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="452"/>
        <source>Следующее предупреждение</source>
        <translation>Next warning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="334"/>
        <source>Следующая ошибка</source>
        <translation>Next error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="335"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="376"/>
        <source>Полностью</source>
        <translation>Full</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="336"/>
        <source>Полный runtime-вид</source>
        <translation>Full runtime view</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="352"/>
        <source>Закрепить шаг</source>
        <translation>Pin step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="353"/>
        <source>Перейти к закреплённому</source>
        <translation>Jump to pinned</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="354"/>
        <source>Снять закрепление шага</source>
        <translation>Clear step pin</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="355"/>
        <source>Закреплённый runtime-шаг отсутствует</source>
        <translation>No pinned runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="366"/>
        <source>Прокрутка трассы</source>
        <translation>Trace scrubber</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="375"/>
        <source>Прокручивайте runtime-трассу. Позиция 0 показывает полный runtime-вид.</source>
        <translation>Scrub the runtime trace. Position 0 shows the full runtime view.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="384"/>
        <source>Примените расширенный поток методов, чтобы просматривать runtime-решения</source>
        <translation>Apply the advanced method flow to browse runtime decisions</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="387"/>
        <source>Разница шага / пояснение</source>
        <translation>Step diff / explanation</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="392"/>
        <source>Выберите конкретный runtime-шаг, чтобы посмотреть изменения payload и пояснение ветвлений</source>
        <translation>Select a specific runtime step to see payload changes and branch explanation</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="395"/>
        <source>Закреплённый runtime-шаг / сравнение</source>
        <translation>Pinned runtime step / comparison</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="402"/>
        <source>Закрепите конкретный runtime-шаг, чтобы сравнить его с текущим выбранным шагом трассы.</source>
        <translation>Pin a specific runtime step to compare it with the current selected trace step.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="405"/>
        <source>Контекст point-prompt runtime</source>
        <translation>Point-prompt runtime context</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="412"/>
        <source>Контекст point-prompt для текущего runtime-вида появится здесь.</source>
        <translation>The point-prompt context for the current runtime view will appear here.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="415"/>
        <source>История предпросмотра runtime-шагов</source>
        <translation>Runtime step preview history</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="424"/>
        <source>Текущий шаг</source>
        <translation>Current step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="435"/>
        <source>Закреплённый шаг</source>
        <translation>Pinned step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="444"/>
        <source>Навигатор проверки</source>
        <translation>Validation navigator</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="451"/>
        <source>Следующий блокер</source>
        <translation>Next blocker</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="453"/>
        <source>Следующая заметка</source>
        <translation>Next note</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="454"/>
        <source>Проверка не выбрана</source>
        <translation>No validation selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="465"/>
        <source>Здесь появятся findings проверки, когда в графе будут блокеры, предупреждения или заметки.</source>
        <translation>Validation findings will appear here when the graph has blockers, warnings, or notes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="468"/>
        <source>Поиск по графу</source>
        <translation>Graph search</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="479"/>
        <source>Поиск узлов. Примеры: ocr kind:mask state:error severity:blocker warning:fallback</source>
        <translation>Search nodes. Examples: ocr kind:mask state:error severity:blocker warning:fallback</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="480"/>
        <source>Предыдущее совпадение</source>
        <translation>Previous match</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="481"/>
        <source>Следующее совпадение</source>
        <translation>Next match</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="482"/>
        <source>Поиск не выполнен</source>
        <translation>Search not performed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="493"/>
        <source>Здесь появятся совпадения и причины поиска по графу.</source>
        <translation>Search matches and reasons will appear here.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="496"/>
        <source>Рекомендуемые действия</source>
        <translation>Recommended actions</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="513"/>
        <source>Сводка потока методов</source>
        <translation>Method flow summary</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="518"/>
        <source>Сводка проверки потока CV-методов</source>
        <translation>CV method flow validation summary</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget.py" line="592"/>
        <source>Текущий граф</source>
        <translation>Current graph</translation>
    </message>
</context>
<context>
    <name>AdvancedMethodNodeSettingsDialog</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="34"/>
        <source>Поток методов · {title}</source>
        <translation>Method flow ? {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="35"/>
        <source>Узел</source>
        <translation>Node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="51"/>
        <source>Включено</source>
        <translation>Enabled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="54"/>
        <source>Тип</source>
        <translation>Type</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="55"/>
        <source>Роль</source>
        <translation>Role</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="56"/>
        <source>Отображаемое название</source>
        <translation>Display name</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="57"/>
        <source>Состояние</source>
        <translation>State</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="74"/>
        <source>Истина</source>
        <translation>True</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="77"/>
        <source>Значение</source>
        <translation>Value</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="128"/>
        <source>Для этого блока не зарегистрирована типизированная схема параметров. Вы всё ещё можете редактировать raw-параметры как JSON.</source>
        <translation>No typed parameter schema is registered for this block. You can still edit raw parameters as JSON.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="132"/>
        <source>Параметры</source>
        <translation>Parameters</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="135"/>
        <source>Введите JSON</source>
        <translation>Enter JSON</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="139"/>
        <source>JSON параметров</source>
        <translation>Parameter JSON</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/node_settings_dialog.py" line="183"/>
        <source>Некорректные настройки</source>
        <translation>Invalid settings</translation>
    </message>
</context>
<context>
    <name>AdvancedSettingsDialog</name>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="178"/>
        <source>Сбросить</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="182"/>
        <source>Применить</source>
        <translation>Apply</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="139"/>
        <source>Расширенные настройки захвата</source>
        <translation>Advanced capture settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="152"/>
        <source>Эти параметры управляют поведением захвата и записью FFV1-данных в рабочую папку проекта.</source>
        <translation>These settings control capture behavior and FFV1 recording into the project workspace folder.</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="161"/>
        <source> FPS</source>
        <translation> FPS</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="162"/>
        <source>Частота кадров:</source>
        <translation>Frame rate:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="168"/>
        <source>Размер буфера:</source>
        <translation>Buffer size:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="171"/>
        <source>Папка вывода:</source>
        <translation>Output folder:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="186"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="190"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="167"/>
        <source> МБ</source>
        <translation> MB</translation>
    </message>
</context>
<context>
    <name>AdvancedSettingsWindow</name>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="38"/>
        <source>Расширенные настройки</source>
        <translation>Advanced Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="76"/>
        <source>Серия изображений</source>
        <translation>Image series</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="81"/>
        <source>Оптимизированный режим для записи коротких последовательностей изображений с высокой частотой кадров в память.</source>
        <translation>Optimized mode for recording short image sequences at high frame rates to memory.</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="87"/>
        <source>Видео (с кодеками)</source>
        <translation>Video (with codecs)</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="92"/>
        <source>Стандартный режим записи видео в файл с использованием видеокодеков для сжатия.</source>
        <translation>Standard mode for recording video to a file using video codecs for compression.</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="100"/>
        <source>Сбросить</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="103"/>
        <source>Сбросить настройки к значениям по умолчанию</source>
        <translation>Reset settings to defaults</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="110"/>
        <source>Применить</source>
        <translation>Apply</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="111"/>
        <source>Применить текущие настройки</source>
        <translation>Apply current settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="117"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="118"/>
        <source>Сохранить настройки в файл</source>
        <translation>Save settings to file</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="124"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="125"/>
        <source>Закрыть окно без сохранения</source>
        <translation>Close without saving</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="163"/>
        <source>Настройки применены</source>
        <translation>Settings applied</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="169"/>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="240"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="170"/>
        <source>Ошибка при применении настроек: {e}</source>
        <translation>Error applying settings: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="199"/>
        <source>Настройки сохранены</source>
        <translation>Settings saved</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="206"/>
        <source>Ошибка сохранения</source>
        <translation>Save error</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="207"/>
        <source>Ошибка при сохранении настроек: {e}</source>
        <translation>Error saving settings: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="214"/>
        <source>Сброс настроек</source>
        <translation>Reset settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="234"/>
        <source>Настройки сброшены</source>
        <translation>Settings reset</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="241"/>
        <source>Ошибка при сбросе настроек: {e}</source>
        <translation>Error resetting settings: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/settings_window.py" line="306"/>
        <source>Несохраненные изменения</source>
        <translation>Unsaved changes</translation>
    </message>
</context>
<context>
    <name>BatchProgressDialog</name>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="183"/>
        <source>Пакетная обработка</source>
        <translation>Batch processing</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="197"/>
        <source>Подготовка...</source>
        <translation>Preparing...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="205"/>
        <source>Элемент</source>
        <translation>Item</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="206"/>
        <source>Статус</source>
        <translation>Status</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="207"/>
        <source>Контуров</source>
        <translation>Contours</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="208"/>
        <source>Время (мс)</source>
        <translation>Time (ms)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="215"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="217"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="227"/>
        <source>Отмена...</source>
        <translation>Canceling...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="233"/>
        <source>Обработка: {name} ({current+1}/{total})</source>
        <translation>Processing: {name} ({current+1}/{total})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/tools/batch.py" line="254"/>
        <source>Завершено: {result.success_count}/{result.total} успешно, время: {result.total_time_ms:.0f} мс</source>
        <translation>Done: {result.success_count}/{result.total} successful, time: {result.total_time_ms:.0f} ms</translation>
    </message>
</context>
<context>
    <name>BufferSettingsDialog</name>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="36"/>
        <source>Настройки буфера</source>
        <translation>Buffer Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="47"/>
        <source>Основные настройки</source>
        <translation>General settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="51"/>
        <source>Размер буфера (МБ):</source>
        <translation>Buffer size (MB):</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="54"/>
        <source> МБ</source>
        <translation> MB</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="61"/>
        <source>Автоматически сбрасывать буфер</source>
        <translation>Automatically clear the buffer</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="83"/>
        <source>- Размер буфера ограничивает объем памяти для временных кадров.
- Автосброс помогает избежать переполнения памяти.
- Порог сброса задает процент заполнения буфера для очистки.
- Для большинства сценариев достаточно 50-200 МБ.</source>
        <translation>- Buffer size limits the amount of memory used for temporary frames.
- Auto-clear helps avoid memory overflow.
- The flush threshold sets the buffer fill percentage that triggers cleanup.
- For most scenarios, 50-200 MB is enough.</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="65"/>
        <source>Порог сброса (%):</source>
        <translation>Reset threshold (%):</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="68"/>
        <source>%</source>
        <translation>%</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="75"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="91"/>
        <source>OK</source>
        <translation>OK</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/application/capture_mode_controller.py" line="95"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
</context>
<context>
    <name>CVMethodFlowWorkspace</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace.py" line="46"/>
        <source>Linear</source>
        <translation>Linear</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace.py" line="47"/>
        <source>Advanced</source>
        <translation>Advanced</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace.py" line="140"/>
        <source>Настройки Method Flow обновлены</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace.py" line="217"/>
        <source>Method Flow Applied</source>
        <translation>Method flow applied</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace.py" line="220"/>
        <source>Advanced CV-method flow was exported back to the linear pipeline.</source>
        <translation>Advanced CV-method flow was exported back to the linear pipeline.</translation>
    </message>
</context>
<context>
    <name>CVSettingsTab</name>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="120"/>
        <location filename="../gui/cv_settings_tab.py" line="896"/>
        <source>Настройки CV</source>
        <translation>CV settings</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="154"/>
        <source>Поведение</source>
        <translation>Behavior</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="158"/>
        <location filename="../gui/cv_settings_tab.py" line="915"/>
        <source>Авто-применение при смене режима</source>
        <translation>Auto-apply on mode change</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="161"/>
        <source>Автоматически запускать алгоритм при переключении режима</source>
        <translation>Automatically run algorithm when switching mode</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="167"/>
        <location filename="../gui/cv_settings_tab.py" line="916"/>
        <source>Live Preview по умолчанию</source>
        <translation>Live Preview by default</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="170"/>
        <source>Всегда включать live preview при старте</source>
        <translation>Always enable live preview on startup</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="174"/>
        <location filename="../gui/cv_settings_tab.py" line="917"/>
        <source>Сохранять историю параметров</source>
        <translation>Save parameter history</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="177"/>
        <source>Запоминать последние наборы параметров</source>
        <translation>Remember recent parameter sets</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="183"/>
        <location filename="../gui/cv_settings_tab.py" line="918"/>
        <source>Сохранять данные результатов</source>
        <translation>Save result data</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="186"/>
        <source>Сохранять метрики и OCR-текст в проект и историю результатов</source>
        <translation>Save metrics and OCR text to the project and result history</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="192"/>
        <location filename="../gui/cv_settings_tab.py" line="919"/>
        <source>Подтверждение при заводском сбросе</source>
        <translation>Confirm factory reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="195"/>
        <source>Показывать диалог подтверждения перед сбросом</source>
        <translation>Show confirmation dialog before reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="204"/>
        <source>Отображение</source>
        <translation>Display</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="209"/>
        <location filename="../gui/cv_settings_tab.py" line="922"/>
        <source>Размер превью (px):</source>
        <translation>Preview size (px):</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="215"/>
        <source>Максимальный размер миниатюры в пикселях</source>
        <translation>Maximum thumbnail size in pixels</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="219"/>
        <location filename="../gui/cv_settings_tab.py" line="923"/>
        <source>Цвет overlay:</source>
        <translation>Overlay color:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="220"/>
        <location filename="../gui/cv_settings_tab.py" line="924"/>
        <source>🎨 Выбрать</source>
        <translation>🎨 Select</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="221"/>
        <source>Дефолтный цвет маски overlay</source>
        <translation>Default overlay mask color</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="227"/>
        <location filename="../gui/cv_settings_tab.py" line="925"/>
        <source>Прозрачность:</source>
        <translation>Transparency:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="233"/>
        <source>Дефолтная прозрачность overlay (0-255)</source>
        <translation>Default overlay transparency (0-255)</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="236"/>
        <location filename="../gui/cv_settings_tab.py" line="926"/>
        <source>Показывать метрики</source>
        <translation>Show metrics</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="239"/>
        <source>Отображать информацию о сегментах</source>
        <translation>Display segment information</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="248"/>
        <source>Auto-Tune / LLM</source>
        <translation>Auto-Tune / LLM</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="253"/>
        <location filename="../gui/cv_settings_tab.py" line="929"/>
        <source>Таймаут auto-tune (сек):</source>
        <translation>Auto-tune timeout (sec):</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="259"/>
        <source>Максимальное время работы автоподбора</source>
        <translation>Maximum auto-tune working time</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="262"/>
        <location filename="../gui/cv_settings_tab.py" line="930"/>
        <source>Использовать LLM для подбора</source>
        <translation>Use LLM for tuning</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="265"/>
        <source>По умолчанию использовать AI для подбора параметров</source>
        <translation>Use AI for parameter tuning by default</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="269"/>
        <location filename="../gui/cv_settings_tab.py" line="931"/>
        <source>Показывать LLM debug панель</source>
        <translation>Show LLM debug panel</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="272"/>
        <source>Отображать запросы и ответы LLM</source>
        <translation>Display LLM requests and responses</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="281"/>
        <source>OCR и Распознавание текста</source>
        <translation>OCR and Text Recognition</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="286"/>
        <location filename="../gui/cv_settings_tab.py" line="934"/>
        <source>Путь к Tesseract:</source>
        <translation>Tesseract path:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="294"/>
        <source>Выбрать файл tesseract.exe</source>
        <translation>Select tesseract.exe file</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="301"/>
        <source>🔍 Проверить</source>
        <translation>🔍 Check</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="304"/>
        <source>Проверить доступность Tesseract и показать версию</source>
        <translation>Check Tesseract availability and show version</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="312"/>
        <location filename="../gui/cv_settings_tab.py" line="935"/>
        <source>Языки (через +):</source>
        <translation>Languages (via +):</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="317"/>
        <source>Коды языков, установленных в Tesseract (например: eng+rus)</source>
        <translation>Language codes installed in Tesseract (e.g.: eng+rus)</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="320"/>
        <location filename="../gui/cv_settings_tab.py" line="936"/>
        <source>Сохранять изображения OCR</source>
        <translation>Save OCR images</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="323"/>
        <source>Сохранять результат OCR как изображение в результаты и инфопанель</source>
        <translation>Save OCR result as an image in results and info panel</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="335"/>
        <source>📌 &lt;b&gt;Установка Tesseract:&lt;/b&gt;&lt;br&gt;1. Скачайте с &lt;a href=&quot;https://github.com/UB-Mannheim/tesseract/wiki&quot;&gt;GitHub&lt;/a&gt;&lt;br&gt;2. Установите в стандартную папку&lt;br&gt;3. Укажите путь к tesseract.exe выше</source>
        <translation>📌 &lt;b&gt;Installing Tesseract:&lt;/b&gt;&lt;br&gt;1. Download from &lt;a href=&quot;https://github.com/UB-Mannheim/tesseract/wiki&quot;&gt;GitHub&lt;/a&gt;&lt;br&gt;2. Install to standard folder&lt;br&gt;3. Specify path to tesseract.exe above</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="348"/>
        <source>Сброс настроек CVPanel</source>
        <translation>CVPanel settings reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="353"/>
        <location filename="../gui/cv_settings_tab.py" line="939"/>
        <source>🔄 Сброс текущего режима</source>
        <translation>🔄 Reset current mode</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="356"/>
        <source>Сбросить параметры для текущего выбранного алгоритма CV</source>
        <translation>Reset parameters for current selected CV algorithm</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="357"/>
        <location filename="../gui/cv_settings_tab.py" line="940"/>
        <source>🔄 Сброс всех параметров</source>
        <translation>🔄 Reset all parameters</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="360"/>
        <source>Сбросить все числовые параметры алгоритмов</source>
        <translation>Reset all numeric algorithm parameters</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="367"/>
        <location filename="../gui/cv_settings_tab.py" line="941"/>
        <source>🔄 Сброс overlay</source>
        <translation>🔄 Reset overlay</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="370"/>
        <source>Сбросить настройки отображения overlay</source>
        <translation>Reset overlay display settings</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="371"/>
        <location filename="../gui/cv_settings_tab.py" line="942"/>
        <source>🔄 К заводским</source>
        <translation>🔄 Factory reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="374"/>
        <source>Полный сброс всех настроек CVPanel</source>
        <translation>Full reset of all CVPanel settings</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="386"/>
        <source>Промпты LLM</source>
        <translation>LLM Prompts</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="396"/>
        <source>Системный промпт для CV-эксперта...</source>
        <translation>System prompt for CV expert...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="398"/>
        <location filename="../gui/cv_settings_tab.py" line="663"/>
        <location filename="../gui/cv_settings_tab.py" line="945"/>
        <source>Системный</source>
        <translation>System</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="404"/>
        <source>Промпт для выбора алгоритма...</source>
        <translation>Prompt for algorithm selection...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="408"/>
        <location filename="../gui/cv_settings_tab.py" line="665"/>
        <location filename="../gui/cv_settings_tab.py" line="946"/>
        <source>Выбор алгоритма</source>
        <translation>Algorithm Selection</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="414"/>
        <source>Объединённый промпт (алгоритм + параметры)...</source>
        <translation>Combined prompt (algorithm + parameters)...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="416"/>
        <location filename="../gui/cv_settings_tab.py" line="667"/>
        <location filename="../gui/cv_settings_tab.py" line="947"/>
        <source>Объединённый</source>
        <translation>Combined</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="422"/>
        <source>JSON контекстов алгоритмов...</source>
        <translation>JSON of algorithm contexts...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="424"/>
        <location filename="../gui/cv_settings_tab.py" line="669"/>
        <location filename="../gui/cv_settings_tab.py" line="948"/>
        <source>Контексты</source>
        <translation>Contexts</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="431"/>
        <location filename="../gui/cv_settings_tab.py" line="949"/>
        <source>💾 Сохранить промпты</source>
        <translation>💾 Save prompts</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="432"/>
        <source>Сохранить изменения в промптах</source>
        <translation>Save prompt changes</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="434"/>
        <location filename="../gui/cv_settings_tab.py" line="950"/>
        <source>🔄 Сбросить промпты</source>
        <translation>🔄 Reset prompts</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="437"/>
        <source>Вернуть промпты к исходным значениям</source>
        <translation>Restore prompts to original values</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="594"/>
        <source>❌ Ошибка загрузки: {e}</source>
        <translation>❌ Load error: {e}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="612"/>
        <source>✅ Промпты сохранены</source>
        <translation>✅ Prompts saved</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="618"/>
        <location filename="../gui/cv_settings_tab.py" line="652"/>
        <location filename="../gui/cv_settings_tab.py" line="848"/>
        <location filename="../gui/cv_settings_tab.py" line="859"/>
        <location filename="../gui/cv_settings_tab.py" line="868"/>
        <location filename="../gui/cv_settings_tab.py" line="890"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="619"/>
        <source>Не удалось сохранить промпты: {e}</source>
        <translation>Failed to save prompts: {e}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="625"/>
        <source>Сброс промптов</source>
        <translation>Reset prompts</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="626"/>
        <source>Вернуть все промпты к исходным значениям?</source>
        <translation>Restore all prompts to original values?</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="648"/>
        <source>✅ Промпты сброшены</source>
        <translation>✅ Prompts reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="674"/>
        <source>📝 Изменены: {&apos;, &apos;.join(modified)}</source>
        <translation>📝 Modified: {&apos;, &apos;.join(modified)}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="676"/>
        <source>Промпты не изменены</source>
        <translation>Prompts not modified</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="686"/>
        <source>Выбор цвета overlay</source>
        <translation>Select overlay color</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="697"/>
        <source>Выберите исполняемый файл Tesseract</source>
        <translation>Select Tesseract executable file</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="722"/>
        <source>✅ Tesseract {version} доступен</source>
        <translation>✅ Tesseract {version} available</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="727"/>
        <source>❌ Tesseract не найден</source>
        <translation>❌ Tesseract not found</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="735"/>
        <source>Tesseract не найден</source>
        <translation>Tesseract not found</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="742"/>
        <source>Tesseract OCR не найден по указанному пути.

Убедитесь, что:
1. Tesseract установлен
2. Путь указывает на tesseract.exe
3. Файл существует и доступен</source>
        <translation>Tesseract OCR not found at specified path.

Make sure that:
1. Tesseract is installed
2. Path points to tesseract.exe
3. File exists and is accessible</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="745"/>
        <source>❌ Ошибка: {str(e)[:30]}</source>
        <translation>❌ Error: {str(e)[:30]}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="845"/>
        <location filename="../gui/cv_settings_tab.py" line="856"/>
        <location filename="../gui/cv_settings_tab.py" line="866"/>
        <location filename="../gui/cv_settings_tab.py" line="887"/>
        <source>Сброс</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="846"/>
        <source>Параметры режима сброшены</source>
        <translation>Mode parameters reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="848"/>
        <location filename="../gui/cv_settings_tab.py" line="859"/>
        <location filename="../gui/cv_settings_tab.py" line="868"/>
        <location filename="../gui/cv_settings_tab.py" line="890"/>
        <source>CVPanel не найдена</source>
        <translation>CVPanel not found</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="857"/>
        <source>Все параметры сброшены</source>
        <translation>All parameters reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="866"/>
        <source>Overlay сброшен</source>
        <translation>Overlay reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="875"/>
        <source>Заводской сброс</source>
        <translation>Factory reset</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="876"/>
        <source>Сбросить ВСЕ настройки CVPanel к заводским?</source>
        <translation>Reset ALL CVPanel settings to factory defaults?</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="888"/>
        <source>Настройки сброшены к заводским</source>
        <translation>Settings reset to factory defaults</translation>
    </message>
</context>
<context>
    <name>CaptureExportPanel</name>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="118"/>
        <source>{arrow} Экспорт</source>
        <translation>{arrow} Export</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="126"/>
        <source>Показать или скрыть параметры экспорта</source>
        <translation>Show or hide export settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="128"/>
        <source>Экспорт в PNG</source>
        <translation>Export to PNG</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="131"/>
        <source>Сохранить все кадры в изображения PNG</source>
        <translation>Save all frames as PNG images</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="133"/>
        <source>Экспорт MKV</source>
        <translation>Export MKV</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="136"/>
        <source>Экспортировать запись в файл MKV</source>
        <translation>Export the recording to an MKV file</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="138"/>
        <source>Загрузить MKV</source>
        <translation>Load MKV</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="141"/>
        <source>Загрузить запись из файла FFV1</source>
        <translation>Load the recording from an FFV1 file</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="143"/>
        <source>Очистить кадры</source>
        <translation>Clear frames</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="146"/>
        <source>Удалить все кадры из текущей сессии</source>
        <translation>Remove all frames from the current session</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="150"/>
        <source>Автосохранение каждые 100 кадров</source>
        <translation>Auto-save every 100 frames</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_export_panel.py" line="153"/>
        <source>Автоматически сохранять каждые 100 кадров</source>
        <translation>Automatically save every 100 frames</translation>
    </message>
</context>
<context>
    <name>CaptureStatisticsPanel</name>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="73"/>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="105"/>
        <source>Память: {:.1f} МБ</source>
        <translation>Memory: {:.1f} MB</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="77"/>
        <source>FPS: {:.1f}</source>
        <translation>FPS: {:.1f}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="81"/>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="115"/>
        <source>Кадров: {}</source>
        <translation>Frames: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="86"/>
        <source>Время: {}</source>
        <translation>Time: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="98"/>
        <source>Путь: &lt;a href=&quot;{url}&quot;&gt;{path}&lt;/a&gt;</source>
        <translation>Path: &lt;a href=&quot;{url}&quot;&gt;{path}&lt;/a&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="122"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="124"/>
        <source>Память: 0 МБ</source>
        <translation>Memory: 0 MB</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="126"/>
        <source>FPS: 0</source>
        <translation>FPS: 0</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="128"/>
        <source>Кадров: 0</source>
        <translation>Frames: 0</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="130"/>
        <source>Время: 00:00</source>
        <translation>Time: 00:00</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_statistics_panel.py" line="132"/>
        <source>Путь: —</source>
        <translation>Path: ?</translation>
    </message>
</context>
<context>
    <name>CaptureTimelineRecordBar</name>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="112"/>
        <source>Временная шкала</source>
        <translation>Timeline</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="114"/>
        <source>Запись</source>
        <translation>Recording</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="118"/>
        <source>Начать запись или поставить на паузу</source>
        <translation>Start recording or pause</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="120"/>
        <source>Остановить запись</source>
        <translation>Stop recording</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="158"/>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="171"/>
        <source>Кадр: {}</source>
        <translation>Frame: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/capture_timeline_record_bar.py" line="161"/>
        <source>Всего: {}</source>
        <translation>Total: {}</translation>
    </message>
</context>
<context>
    <name>CodegenWidget</name>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1380"/>
        <source>Настройки LLM</source>
        <translation>LLM Settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1221"/>
        <source>Не выбран</source>
        <translation>Not selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1223"/>
        <source>Не выбрана</source>
        <translation>Not selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1395"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1473"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1881"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1886"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1924"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2033"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2039"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2043"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2110"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2170"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2206"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2259"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2273"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2294"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2309"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1401"/>
        <source>Выберите JSON проекта</source>
        <translation>Select project JSON</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1413"/>
        <source>Выберите папку для сохранения кода</source>
        <translation>Select folder to save code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1522"/>
        <source>Запуск генерации...</source>
        <translation>Starting generation...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="283"/>
        <source>Draft</source>
        <translation>Draft</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="523"/>
        <source>active: </source>
        <translation>active:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="527"/>
        <source>active: n/a</source>
        <translation>active: n/a</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="549"/>
        <source>✅ Сброшены тюнинг и метрики</source>
        <translation>? Tuning and metrics reset</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="558"/>
        <source>Экспорт тюнинга и метрик</source>
        <translation>Export tuning and metrics</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="570"/>
        <source>✅ Экспорт тюнинга и метрик выполнен</source>
        <translation>? Tuning and metrics exported</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="579"/>
        <source>Экспорт logging-конфига</source>
        <translation>Export logging config</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="593"/>
        <source>✅ Экспорт logging-конфига выполнен</source>
        <translation>? Logging config exported</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="603"/>
        <source>✅ Путь логов скопирован</source>
        <translation>? Log path copied</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="640"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="662"/>
        <source>Импорт logging-конфига</source>
        <translation>Import logging config</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="665"/>
        <source>Импорт logging-конфига отменён</source>
        <translation>Import logging config canceled</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="672"/>
        <source>✅ Импорт logging-конфига выполнен</source>
        <translation>? Logging config imported</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="675"/>
        <source>❌ Ошибка импорта logging-конфига: {e}</source>
        <translation>? Logging config import error: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="692"/>
        <source>Logging config (effective)</source>
        <translation>Logging config (effective)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="697"/>
        <source>Показан эффективный logging-конфиг</source>
        <translation>Effective logging config shown</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="698"/>
        <source>✅ Показан preview logging-конфига</source>
        <translation>? Logging config preview shown</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="707"/>
        <source>Импорт тюнинга и метрик</source>
        <translation>Import tuning and metrics</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="727"/>
        <source>Импорт настроек Builder</source>
        <translation>Import Builder settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="730"/>
        <source>Импорт отменён</source>
        <translation>Import canceled</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="752"/>
        <source>✅ Импорт тюнинга и метрик выполнен</source>
        <translation>? Tuning and metrics imported</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="755"/>
        <source>❌ Ошибка импорта: {e}</source>
        <translation>? Import error: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="975"/>
        <source>❌ Некорректный путь логов или настройки логирования</source>
        <translation>? Invalid log path or logging settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1036"/>
        <source>✅ Открыта папка логов</source>
        <translation>? Log folder opened</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1039"/>
        <source>❌ Не удалось открыть папку логов: {e}</source>
        <translation>? Failed to open log folder: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1047"/>
        <source>⚠️ Лог-файл не найден</source>
        <translation>?? Log file not found</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1058"/>
        <source>⚠️ По фильтру ничего не найдено</source>
        <translation>?? No matches for the filter</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1063"/>
        <source>Лог Codegen: tail</source>
        <translation>Codegen log: tail</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1068"/>
        <source>Создан артефакт лога: </source>
        <translation>Created log artifact:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1075"/>
        <source>✅ Открыт preview активного лога</source>
        <translation>? Active log preview opened</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1078"/>
        <source>❌ Не удалось показать лог: {e}</source>
        <translation>? Failed to show log: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1143"/>
        <source>Копировать последний ответ</source>
        <translation>Copy last response</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1330"/>
        <source>Отменено пользователем</source>
        <translation>Canceled by user</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1338"/>
        <source>⏳ Проверка статуса LLM...</source>
        <translation>? Checking LLM status...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1474"/>
        <source>Введите сообщение для генерации в поле Builder.</source>
        <translation>Enter a generation prompt in the Builder field.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1493"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1681"/>
        <source>Кодогенератор</source>
        <translation>Code generator</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1498"/>
        <source>JSON проекта очень большой и может не поместиться в контекст модели.</source>
        <translation>The project JSON is very large and may not fit into the model context.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1503"/>
        <source>Рекомендуется отключить отправку JSON и вручную вставить нужные фрагменты в поле сообщения.</source>
        <translation>It is recommended to disable JSON sending and manually paste the needed fragments into the message field.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1518"/>
        <source>Генерация отменена</source>
        <translation>Generation canceled</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1555"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1590"/>
        <source>История правок</source>
        <translation>Change history</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1556"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1591"/>
        <source>История правок пуста.</source>
        <translation>Change history is empty.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1575"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1616"/>
        <source>↩️ Откат выполнен</source>
        <translation>?? Rollback executed</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1578"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1619"/>
        <source>❌ Ошибка отката: {e}</source>
        <translation>? Rollback error: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1581"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1622"/>
        <source>↩️ Откат выполнен (без файла)</source>
        <translation>?? Rollback executed (without file)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1654"/>
        <source>Build (final)</source>
        <translation>Build (final)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1877"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1919"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2025"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2098"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1878"/>
        <source>Настройки сохранены</source>
        <translation>Settings saved</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1882"/>
        <source>Не удалось сохранить настройки</source>
        <translation>Failed to save settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1905"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2001"/>
        <source>Подтверждение</source>
        <translation>Confirmation</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1906"/>
        <source>Сбросить все настройки к значениям по умолчанию?</source>
        <translation>Reset all settings to default values?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1920"/>
        <source>Настройки сброшены</source>
        <translation>Settings reset</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1929"/>
        <source>Выберите папку с проектами</source>
        <translation>Select projects folder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="1938"/>
        <source>Выберите папку вывода</source>
        <translation>Select output folder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2004"/>
        <source>Установить PyAutoGUI через pip?

Команда: pip install pyautogui</source>
        <translation>Install PyAutoGUI via pip?

Command: pip install pyautogui</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2010"/>
        <source>⏳ Установка PyAutoGUI...</source>
        <translation>⏳ Installing PyAutoGUI...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2023"/>
        <source>✅ PyAutoGUI успешно установлен!</source>
        <translation>✅ PyAutoGUI successfully installed!</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2026"/>
        <source>PyAutoGUI установлен!</source>
        <translation>PyAutoGUI installed!</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2037"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2120"/>
        <source>❌ Таймаут установки</source>
        <translation>❌ Installation timeout</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2040"/>
        <source>Таймаут при установке PyAutoGUI</source>
        <translation>Timeout while installing PyAutoGUI</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2057"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2133"/>
        <source>Установка Python</source>
        <translation>Install Python</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2063"/>
        <source>Выберите способ установки Python:

• Да - Установить через winget (рекомендуется)
   Команда: winget install Python.Python.3.12

• Нет - Открыть страницу загрузки python.org</source>
        <translation>Select Python installation method:

• Yes - Install via winget (recommended)
   Command: winget install Python.Python.3.12

• No - Open python.org download page</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2073"/>
        <source>⏳ Установка Python через winget...</source>
        <translation>⏳ Installing Python via winget...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2095"/>
        <source>✅ Python установлен! Перезапустите терминал для применения.</source>
        <translation>✅ Python installed! Restart terminal to apply.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2101"/>
        <source>Python установлен!

Важно: Перезапустите терминал/командную строку чтобы Python появился в PATH.</source>
        <translation>Python installed!

Important: Restart terminal/command prompt for Python to appear in PATH.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2128"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2141"/>
        <source>🌐 Открыта страница загрузки Python</source>
        <translation>🌐 Python download page opened</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2134"/>
        <source>winget не найден.

Открыть страницу загрузки Python?</source>
        <translation>winget not found.

Open Python download page?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2152"/>
        <source>Открыть файл</source>
        <translation>Open file</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2154"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2186"/>
        <source>Python файлы (*.py);;Все файлы (*.*)</source>
        <translation>Python files (*.py);;All files (*.*)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2184"/>
        <source>Сохранить как</source>
        <translation>Save as</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget.py" line="2262"/>
        <source>Файл не выбран.

Сначала сохраните код или откройте существующий файл.</source>
        <translation>File not selected.

First save the code or open an existing file.</translation>
    </message>
</context>
<context>
    <name>CodegenWidgetActionsMixin</name>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="501"/>
        <source>Добавлены вложения: </source>
        <translation>Added attachments:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="679"/>
        <source>⚠️ Контекст усечён: </source>
        <translation>?? Context truncated:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="685"/>
        <source>⚠️ Обнаружены устаревшие вложения: </source>
        <translation>?? Stale attachments detected:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="709"/>
        <source>⚠️ История диалога сжата: </source>
        <translation>?? Dialog history truncated:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="906"/>
        <source>Извлечённый код из ответа агента</source>
        <translation>Extracted code from agent response</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="931"/>
        <source>✅ Код применён из ответа агента</source>
        <translation>? Code applied from agent response</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="933"/>
        <source>Код извлечён из ответа и применён в </source>
        <translation>Code extracted from the response and applied in</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1060"/>
        <source>Инструменты: </source>
        <translation>Tools:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1066"/>
        <source>Артефакт: ответ Builder</source>
        <translation>Artifact: Builder response</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1071"/>
        <source>Создан артефакт: </source>
        <translation>Created artifact:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1085"/>
        <source>Пустой ответ от LLM.</source>
        <translation>Empty response from LLM.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1102"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1131"/>
        <source>patches</source>
        <translation>patches</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1116"/>
        <source>Код не применён: patch пустой/невалидный и в text не найден python-код.</source>
        <translation>Code not applied: patch is empty/invalid and no python code was found in text.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1125"/>
        <source>Получен patch-ответ, применяем через preview</source>
        <translation>Received patch response, applying via preview</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1134"/>
        <source>Patch получен, но изменения не были применены.</source>
        <translation>Patch received, but changes were not applied.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1148"/>
        <source>Агент вернул список без валидных patch/code. Файл не изменён.</source>
        <translation>Agent returned a list without valid patch/code. File unchanged.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1164"/>
        <source>Не удалось получить ответ от LLM.</source>
        <translation>Failed to get a response from LLM.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1171"/>
        <source>Отменено пользователем</source>
        <translation>Cancelled by user</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1415"/>
        <source>Builder patch: превышен лимит файлов или неверные данные</source>
        <translation>Builder patch: file limit exceeded or invalid data</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1425"/>
        <source>Builder patch: превышен лимит размера патчей</source>
        <translation>Builder patch: patch size limit exceeded</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1459"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1463"/>
        <source>Builder patch: валидация не пройдена: </source>
        <translation>Builder patch: validation failed:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1470"/>
        <source>Удаление</source>
        <translation>Deletion</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1476"/>
        <source>Переименование</source>
        <translation>Renaming</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1481"/>
        <source>Предпросмотр правок</source>
        <translation>Preview changes</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1569"/>
        <source>Файл не открыт</source>
        <translation>File not open</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1604"/>
        <source>✅ Изменения Builder применены</source>
        <translation>? Builder changes applied</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1615"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1623"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1671"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1679"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1692"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1616"/>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1672"/>
        <source>Выберите проект JSON и выходную папку.</source>
        <translation>Select a project JSON and output folder.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1624"/>
        <source>Введите сообщение для генерации в поле Builder.</source>
        <translation>Enter a generation prompt in the Builder field.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1680"/>
        <source>Введите сообщение с правками в поле Builder.</source>
        <translation>Enter a change prompt in the Builder field.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1693"/>
        <source>Нет кода для правок.

Сгенерируйте код или откройте файл.</source>
        <translation>No code to edit.

Generate code or open a file.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1714"/>
        <source>Запрос правок (preview)...</source>
        <translation>Edit request (preview)...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1767"/>
        <source>Кодогенератор</source>
        <translation>Code generator</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1780"/>
        <source>Предпросмотр правок (preview)</source>
        <translation>Change preview (preview)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1784"/>
        <source>Отменено: правки не применены</source>
        <translation>Cancelled: changes not applied</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1797"/>
        <source>❌ Ошибка сохранения: {e}</source>
        <translation>? Save error: {e}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1805"/>
        <source>✅ Правки применены</source>
        <translation>? Changes applied</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1831"/>
        <source>Артефакт: </source>
        <translation>Artifact:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_widget_actions.py" line="1899"/>
        <source>Артефакт</source>
        <translation>Artifact</translation>
    </message>
</context>
<context>
    <name>CodegenWindow</name>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_window.py" line="26"/>
        <source>Кодогенератор</source>
        <translation>Code generator</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_window.py" line="115"/>
        <source>Тема</source>
        <translation>Theme</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_window.py" line="139"/>
        <source>Системная</source>
        <translation>System</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_window.py" line="140"/>
        <source>Светлая</source>
        <translation>Light</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/codegen_window.py" line="141"/>
        <source>Тёмная</source>
        <translation>Dark</translation>
    </message>
</context>
<context>
    <name>ComparisonDialog</name>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="173"/>
        <source>Сравнение алгоритмов</source>
        <translation>Algorithm comparison</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="181"/>
        <source>Алгоритмы для сравнения</source>
        <translation>Algorithms to compare</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="194"/>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="246"/>
        <source>Сравнить</source>
        <translation>Compare</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="199"/>
        <source>Результаты</source>
        <translation>Results</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="205"/>
        <source>Применить лучший</source>
        <translation>Apply best</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="208"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="227"/>
        <source>Обработка...</source>
        <translation>Processing...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/algorithm_comparison.py" line="278"/>
        <source>Применить</source>
        <translation>Apply</translation>
    </message>
</context>
<context>
    <name>DiagnosticInterface</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="414"/>
        <source>Диагностический интерфейс - Анализ кодирования/декодирования</source>
        <translation>Diagnostic Interface - Encoding/Decoding Analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="425"/>
        <source>Диагностика системы захвата и кодирования</source>
        <translation>Capture and encoding system diagnostics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="436"/>
        <source>Мониторинг</source>
        <translation>Monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="440"/>
        <source>Анализ кадров</source>
        <translation>Frame analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="444"/>
        <source>Логи и ошибки</source>
        <translation>Logs and errors</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="448"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="451"/>
        <source>Готов к диагностике</source>
        <translation>Ready for diagnostics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="459"/>
        <source>Системная информация</source>
        <translation>System information</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="462"/>
        <source>Память: N/A</source>
        <translation>Memory: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="464"/>
        <source>Диск: N/A</source>
        <translation>Disk: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="475"/>
        <source>Состояние компонентов</source>
        <translation>Component status</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="478"/>
        <source>Захват: Не инициализирован</source>
        <translation>Capture: Not initialized</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="479"/>
        <source>Кодирование: Не инициализирован</source>
        <translation>Encoding: Not initialized</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="480"/>
        <source>Хранение: Не инициализирован</source>
        <translation>Storage: Not initialized</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="481"/>
        <source>Поток: Не инициализирован</source>
        <translation>Stream: Not initialized</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="491"/>
        <source>Статистика</source>
        <translation>Statistics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="497"/>
        <source>Параметр</source>
        <translation>Parameter</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="498"/>
        <source>Значение</source>
        <translation>Value</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="506"/>
        <source>Начать захват</source>
        <translation>Start capture</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="510"/>
        <source>Остановить захват</source>
        <translation>Stop capture</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="515"/>
        <source>Очистить данные</source>
        <translation>Clear data</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="531"/>
        <source>Уровень:</source>
        <translation>Level:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="538"/>
        <source>Компонент:</source>
        <translation>Component:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="542"/>
        <source>Все</source>
        <translation>All</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="543"/>
        <source>Захват</source>
        <translation>Capture</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="544"/>
        <source>Кодирование</source>
        <translation>Encoding</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="545"/>
        <source>Хранение</source>
        <translation>Storage</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="546"/>
        <source>Поток</source>
        <translation>Stream</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="551"/>
        <source>Очистить логи</source>
        <translation>Clear logs</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="573"/>
        <source>Настройки захвата</source>
        <translation>Capture settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="582"/>
        <source>Качество:</source>
        <translation>Quality:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="586"/>
        <source>Низкое</source>
        <translation>Low</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="587"/>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="592"/>
        <source>Среднее</source>
        <translation>Medium</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="588"/>
        <source>Высокое</source>
        <translation>High</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="589"/>
        <source>Максимальное</source>
        <translation>Maximum</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="598"/>
        <source>Настройки кодирования</source>
        <translation>Encoding settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="601"/>
        <source>Кодек:</source>
        <translation>Codec:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="606"/>
        <source>Потоки:</source>
        <translation>Streams:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="615"/>
        <source>Настройки памяти</source>
        <translation>Memory settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="618"/>
        <source>Буфер (MB):</source>
        <translation>Buffer (MB):</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="624"/>
        <source>Автоочистка памяти</source>
        <translation>Auto memory cleanup</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="633"/>
        <source>Применить настройки</source>
        <translation>Apply settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="637"/>
        <source>Сбросить</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="679"/>
        <source>Диск: {disk_percent:.1f}%</source>
        <translation>Disk: {disk_percent:.1f}%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="721"/>
        <source>Захват: Активен</source>
        <translation>Capture: Active</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="733"/>
        <source>Захват: Остановлен</source>
        <translation>Capture: Stopped</translation>
    </message>
</context>
<context>
    <name>DiagnosticMenuIntegration</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_integration.py" line="304"/>
        <source>Диагностика</source>
        <translation>Diagnostics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_integration.py" line="308"/>
        <source>Показать диагностический интерфейс</source>
        <translation>Show diagnostic interface</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_integration.py" line="314"/>
        <source>Захватить текущий кадр для анализа</source>
        <translation>Capture current frame for analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_integration.py" line="322"/>
        <source>Запустить мониторинг</source>
        <translation>Start monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_integration.py" line="328"/>
        <source>Остановить мониторинг</source>
        <translation>Stop monitoring</translation>
    </message>
</context>
<context>
    <name>DownloadModelsGroup</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="35"/>
        <source>Скачивание модели</source>
        <translation>Model download</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="44"/>
        <source>Скачать small RU</source>
        <translation>Download small RU</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="48"/>
        <source>Скачать vosk-model-small-ru-0.22 (45 MB)</source>
        <translation>Download vosk-model-small-ru-0.22 (45 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="51"/>
        <source>Скачать small EN</source>
        <translation>Download small EN</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="55"/>
        <source>Скачать vosk-model-small-en-us-0.15 (40 MB)</source>
        <translation>Download vosk-model-small-en-us-0.15 (40 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="58"/>
        <source>Быстрая справка</source>
        <translation>Quick help</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="76"/>
        <source>Язык модели:</source>
        <translation>Model language:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="84"/>
        <source>Выберите модель из списка доступных для скачивания.</source>
        <translation>Choose a model from the available download list.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="85"/>
        <source>Выберите модель:</source>
        <translation>Select model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="92"/>
        <source>Скачать выбранную</source>
        <translation>Download selected</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="96"/>
        <source>Скачать и распаковать выбранную модель</source>
        <translation>Download and unpack the selected model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="127"/>
        <source>Выберите модель...</source>
        <translation>Select model...</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/download_group.py" line="144"/>
        <source>Все языки</source>
        <translation>All languages</translation>
    </message>
</context>
<context>
    <name>EdgeController</name>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="155"/>
        <source>Конфликт иерархии</source>
        <translation>Hierarchy conflict</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="165"/>
        <source>Да, сделать &apos;{source_element.id}&apos; родителем &apos;{target_element_obj.id}&apos;</source>
        <translation>Yes, make &apos;{source_element.id}&apos; the parent of &apos;{target_element_obj.id}&apos;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="169"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
</context>
<context>
    <name>ElementPropertiesWidget</name>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="29"/>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="131"/>
        <source>Введите главную аннотацию для выбранного элемента...</source>
        <translation>Enter main annotation for selected element...</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="23"/>
        <source>Главная аннотация:</source>
        <translation>Main annotation:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="37"/>
        <source>Распознанный текст (OCR):</source>
        <translation>Recognized text (OCR):</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="42"/>
        <source>Нет распознанного текста</source>
        <translation>No recognized text</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="58"/>
        <source>UI Элемент (OmniParser):</source>
        <translation>UI element (OmniParser):</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="63"/>
        <source>Нет данных OmniParser</source>
        <translation>No OmniParser data</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/element_properties_widget.py" line="127"/>
        <source>Выберите элемент для просмотра/редактирования аннотаций.</source>
        <translation>Select an element to view/edit annotations.</translation>
    </message>
</context>
<context>
    <name>EncodingArtifactsWidget</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1498"/>
        <source>Визуализация артефактов кодирования</source>
        <translation>Encoding artifacts visualization</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1516"/>
        <source>OpenCV не доступен</source>
        <translation>OpenCV not available</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1576"/>
        <source>Ошибка создания визуализации: {str(e)}</source>
        <translation>Error creating visualization: {str(e)}</translation>
    </message>
</context>
<context>
    <name>EnhancedDiagnosticMenuIntegration</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="564"/>
        <source>📊 Показать диагностику</source>
        <translation>📊 Show diagnostics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="572"/>
        <source>🎞️ Анализатор кадров</source>
        <translation>🎞️ Frame analyzer</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="583"/>
        <source>📸 Захватить текущий кадр</source>
        <translation>📸 Capture current frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="592"/>
        <source>▶️ Запустить мониторинг</source>
        <translation>▶️ Start monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="600"/>
        <source>⏹️ Остановить мониторинг</source>
        <translation>⏹️ Stop monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="611"/>
        <source>📋 Показать сводку</source>
        <translation>📋 Show summary</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="632"/>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="674"/>
        <source>⚫ Мониторинг</source>
        <translation>⚫ Monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="637"/>
        <source>Кадры: 0</source>
        <translation>Frames: 0</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="671"/>
        <source>🟢 Мониторинг</source>
        <translation>🟢 Monitoring</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="681"/>
        <source>Кадры: {frames_data.get(&apos;total_count&apos;, 0)}</source>
        <translation>Frames: {frames_data.get(&apos;total_count&apos;, 0)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="694"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="695"/>
        <source>Кадр захвачен для анализа</source>
        <translation>Frame captured for analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="700"/>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="738"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="701"/>
        <source>Не удалось захватить кадр</source>
        <translation>Failed to capture frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="711"/>
        <source>Сводка диагностики</source>
        <translation>Diagnostics summary</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="728"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/enhanced_diagnostic_integration.py" line="739"/>
        <source>Не удалось показать сводку: {e}</source>
        <translation>Failed to show summary: {e}</translation>
    </message>
</context>
<context>
    <name>FastCaptureSettingsWidget</name>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="66"/>
        <source>Параметры сжатия кадра</source>
        <translation>Frame compression settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="69"/>
        <source>Включить сжатие</source>
        <translation>Enable compression</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="79"/>
        <source>Качество сжатия (для JPEG)</source>
        <translation>Compression quality (for JPEG)</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="84"/>
        <source>Формат:</source>
        <translation>Format:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="85"/>
        <source>Качество (JPEG):</source>
        <translation>Quality (JPEG):</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="91"/>
        <source>Обработка изображения перед сжатием</source>
        <translation>Image processing before compression</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="94"/>
        <source>Преобразовать в оттенки серого</source>
        <translation>Convert to grayscale</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="99"/>
        <source>Нет</source>
        <translation>None</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="100"/>
        <source>Красный (R)</source>
        <translation>Red (R)</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="101"/>
        <source>Зеленый (G)</source>
        <translation>Green (G)</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="102"/>
        <source>Синий (B)</source>
        <translation>Blue (B)</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="105"/>
        <source>Оставить только один цветовой канал</source>
        <translation>Keep only one color channel</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="108"/>
        <source>Оставить канал:</source>
        <translation>Keep channel:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="121"/>
        <source>Основной монитор</source>
        <translation>Primary monitor</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="122"/>
        <source>Монитор для захвата:</source>
        <translation>Monitor for capture:</translation>
    </message>
</context>
<context>
    <name>FileExplorerWidget</name>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="43"/>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="107"/>
        <source>Проводник</source>
        <translation>Explorer</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="48"/>
        <source>Фильтр…</source>
        <translation>Filter?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="52"/>
        <source>…</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="54"/>
        <source>Выбрать корневую папку</source>
        <translation>Select root folder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="58"/>
        <source>⟳</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="60"/>
        <source>Обновить</source>
        <translation>Refresh</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="137"/>
        <source>Выберите корневую папку</source>
        <translation>Select the root folder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="179"/>
        <source>Открыть</source>
        <translation>Open</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="185"/>
        <source>Новый файл…</source>
        <translation>New file?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="189"/>
        <source>Новая папка…</source>
        <translation>New folder?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="193"/>
        <source>Переименовать</source>
        <translation>Rename</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="197"/>
        <source>Удалить…</source>
        <translation>Delete?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="203"/>
        <source>Показать в проводнике ОС</source>
        <translation>Show in OS file explorer</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="224"/>
        <source>Новый файл</source>
        <translation>New file</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="225"/>
        <source>Имя файла:</source>
        <translation>File name:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="237"/>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="244"/>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="268"/>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="274"/>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="308"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="237"/>
        <source>Файл уже существует.</source>
        <translation>File already exists.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="255"/>
        <source>Новая папка</source>
        <translation>New folder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="256"/>
        <source>Имя папки:</source>
        <translation>Folder name:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="268"/>
        <source>Папка уже существует.</source>
        <translation>Folder already exists.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="288"/>
        <source>Удаление</source>
        <translation>Deletion</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="290"/>
        <source>Удалить папку и всё содержимое?</source>
        <translation>Delete the folder and all its contents?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/explorer/file_explorer_widget.py" line="293"/>
        <source>Удалить файл?</source>
        <translation>Delete the file?</translation>
    </message>
</context>
<context>
    <name>FileSettingsTab</name>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="56"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="194"/>
        <source>Именование файлов</source>
        <translation>File Naming</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="64"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="198"/>
        <source>Добавлять временную метку к имени файла</source>
        <translation>Add timestamp to filename</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="68"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="202"/>
        <source>Формат временной метки:</source>
        <translation>Timestamp format:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="74"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="203"/>
        <source>Пример:</source>
        <translation>Example:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="78"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="199"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="207"/>
        <source>Создавать подпапки по дате</source>
        <translation>Create subfolders by date</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="84"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="195"/>
        <source>Формат изображения</source>
        <translation>Image format</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="91"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="213"/>
        <source>PNG (без потерь)</source>
        <translation>PNG (lossless)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="92"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="214"/>
        <source>JPEG (с сжатием)</source>
        <translation>JPEG (with compression)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="101"/>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="204"/>
        <source>Качество JPEG:</source>
        <translation>JPEG Quality:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="172"/>
        <source>Неверный формат!</source>
        <translation>Invalid format!</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="205"/>
        <source>Добавлять дату/время в имя файла</source>
        <translation>Add date/time to filename</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="206"/>
        <source>Формат по правилам strftime</source>
        <translation>strftime format</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="208"/>
        <source>Без потерь</source>
        <translation>Lossless</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="209"/>
        <source>Сжатие с потерями</source>
        <translation>Lossy compression</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/file_settings_tab.py" line="210"/>
        <source>Качество JPEG (%)</source>
        <translation>JPEG quality (%)</translation>
    </message>
</context>
<context>
    <name>FinalSettingsTest</name>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="65"/>
        <source>Финальный тест настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="74"/>
        <source>Тест исправленной функциональности настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="78"/>
        <source>1. Тест синхронизации настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="84"/>
        <source>2. Тест передачи compression_enabled</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="88"/>
        <source>3. Тест сброса настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_final_test.py" line="92"/>
        <source>Запустить все тесты</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>FrameAnalysisWindow</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="327"/>
        <source>Анализ кадра</source>
        <translation>Frame analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="338"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
</context>
<context>
    <name>FrameAnalyzer</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="143"/>
        <source>Анализатор кадров</source>
        <translation>Frame analyzer</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="152"/>
        <source>Кадр:</source>
        <translation>Frame:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="167"/>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="311"/>
        <source>Нет кадра</source>
        <translation>No frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="171"/>
        <source>Информация о кадре</source>
        <translation>Frame information:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="174"/>
        <source>Размер: N/A</source>
        <translation>Size: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="175"/>
        <source>Формат: N/A</source>
        <translation>Format: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="176"/>
        <source>Время: N/A</source>
        <translation>Time: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="177"/>
        <source>Память: N/A</source>
        <translation>Memory: N/A</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="189"/>
        <source>Анализировать кадр</source>
        <translation>Analyze frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="193"/>
        <source>Экспорт кадра</source>
        <translation>Export frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="256"/>
        <source>Размер: {pixmap.width()}x{pixmap.height()}</source>
        <translation>Size: {pixmap.width()}x{pixmap.height()}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="257"/>
        <source>Формат: {pixmap.format()}</source>
        <translation>Format: {pixmap.format()}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="263"/>
        <source>Время: {dt.strftime(&apos;%H:%M:%S.%f&apos;)[:-3]}</source>
        <translation>Time: {dt.strftime(&apos;%H:%M:%S.%f&apos;)[:-3]}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="266"/>
        <source>Память: {memory_mb:.2f} MB</source>
        <translation>Memory: {memory_mb:.2f} MB</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="298"/>
        <source>Экспорт</source>
        <translation>Export</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="299"/>
        <source>Кадр сохранен: {filename}</source>
        <translation>Frame saved: {filename}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="302"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/diagnostic_interface.py" line="303"/>
        <source>Не удалось сохранить кадр</source>
        <translation>Failed to save frame</translation>
    </message>
</context>
<context>
    <name>FrameDifferenceWidget</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1425"/>
        <source>Визуализация различий между кадрами</source>
        <translation>Frame difference visualization</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1481"/>
        <source>Ошибка создания визуализации: {str(e)}</source>
        <translation>Error creating visualization: {str(e)}</translation>
    </message>
</context>
<context>
    <name>FrameProcessingAnalyzer</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="147"/>
        <source>Анализатор обработки кадров</source>
        <translation>Frame processing analyzer</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="153"/>
        <source>Анализатор обработки кадров и видеопотока</source>
        <translation>Frame processing and video stream analyzer</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="173"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="345"/>
        <source>Кадр: 0 / 0</source>
        <translation>Frame: 0 / 0</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="189"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="372"/>
        <source>Нет кадра</source>
        <translation>No frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="193"/>
        <source>Информация о кадре</source>
        <translation>Frame information:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="196"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="373"/>
        <source>Размер: -</source>
        <translation>Size: -</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="197"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="374"/>
        <source>Формат: -</source>
        <translation>Format: -</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="198"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="375"/>
        <source>Время: -</source>
        <translation>Time: -</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="199"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="376"/>
        <source>Память: -</source>
        <translation>Memory: -</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="211"/>
        <source>Загрузить кадр</source>
        <translation>Load frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="215"/>
        <source>Экспорт кадра</source>
        <translation>Export frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="219"/>
        <source>Очистить кадры</source>
        <translation>Clear frames</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="230"/>
        <source>Анализ</source>
        <translation>Analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="235"/>
        <source>Тип анализа:</source>
        <translation>Analysis type:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="250"/>
        <source>Анализировать</source>
        <translation>Analyze</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="275"/>
        <source>Анализ видео</source>
        <translation>Video analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="280"/>
        <source>Загрузить видео</source>
        <translation>Load video</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="284"/>
        <source>Извлечь кадры</source>
        <translation>Extract frames</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="288"/>
        <source>Анализировать видео</source>
        <translation>Analyze video</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="297"/>
        <source>Интервал кадров:</source>
        <translation>Frame interval:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="303"/>
        <source>Макс. кадров:</source>
        <translation>Max frames:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="311"/>
        <source>Показать информацию о декодировании</source>
        <translation>Show decoding information</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="320"/>
        <source>Готов к анализу</source>
        <translation>Ready for analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="343"/>
        <source>Кадр: {self.current_frame_index + 1} / {len(self.frames)}</source>
        <translation>Frame: {self.current_frame_index + 1} / {len(self.frames)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="383"/>
        <source>Ошибка отображения кадра</source>
        <translation>Error displaying frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="397"/>
        <source>Размер: {frame.width}x{frame.height}</source>
        <translation>Size: {frame.width}x{frame.height}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="400"/>
        <source>Формат: {frame.pixmap.format()}</source>
        <translation>Format: {frame.pixmap.format()}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="402"/>
        <source>Формат: numpy array</source>
        <translation>Format: numpy array</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="408"/>
        <source>Время: {dt.strftime(&apos;%H:%M:%S.%f&apos;)[:-3]}</source>
        <translation>Time: {dt.strftime(&apos;%H:%M:%S.%f&apos;)[:-3]}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="411"/>
        <source>Память: {memory_mb:.2f} MB</source>
        <translation>Memory: {memory_mb:.2f} MB</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="459"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="475"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="493"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="512"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="517"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1109"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1135"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1153"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1160"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1175"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1227"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1235"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1250"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1308"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="460"/>
        <source>Не удалось загрузить изображение: {file_path}</source>
        <translation>Failed to load image: {file_path}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="470"/>
        <source>Загружен кадр: {file_path}</source>
        <translation>Loaded frame: {file_path}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="476"/>
        <source>Ошибка при загрузке изображения: {str(e)}</source>
        <translation>Error loading image: {str(e)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="494"/>
        <source>Нет данных для экспорта</source>
        <translation>No data to export</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="509"/>
        <source>Кадр экспортирован: {file_path}</source>
        <translation>Frame exported: {file_path}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="513"/>
        <source>Не удалось сохранить кадр</source>
        <translation>Failed to save frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="518"/>
        <source>Ошибка при экспорте кадра: {str(e)}</source>
        <translation>Error exporting frame: {str(e)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="529"/>
        <source>Кадры очищены</source>
        <translation>Frames cleared</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="545"/>
        <source>Нет кадра для анализа</source>
        <translation>No frame to analyze</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="564"/>
        <source>Нажмите &apos;Анализировать&apos; для выполнения {analysis_type}</source>
        <translation>Press &apos;Analyze&apos; to perform {analysis_type}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="601"/>
        <source>Анализ &apos;{analysis_type}&apos; выполнен</source>
        <translation>Analysis &apos;{analysis_type}&apos; completed</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="606"/>
        <source>Ошибка анализа</source>
        <translation>Analysis error</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="607"/>
        <source>Ошибка при анализе кадра: {str(e)}</source>
        <translation>Error analyzing frame: {str(e)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="914"/>
        <source>Статистика</source>
        <translation>Statistics</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="929"/>
        <source>Образцы пикселей</source>
        <translation>Pixel samples</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="942"/>
        <source>Значение</source>
        <translation>Value</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="964"/>
        <source>Анализ однородности</source>
        <translation>Uniformity analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="971"/>
        <source>Однородность: {results[&apos;uniformity&apos;]:.2f} (0-1, где 1 - полностью однородное изображение)</source>
        <translation>Uniformity: {results[&apos;uniformity&apos;]:.2f} (0-1, where 1 means a completely uniform image)</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="977"/>
        <source>Процент границ: {results[&apos;edge_percentage&apos;] * 100:.2f}%</source>
        <translation>Edge percentage: {results[&apos;edge_percentage&apos;] * 100:.2f}%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="986"/>
        <source>Результаты сравнения с предыдущим кадром</source>
        <translation>Results of comparison with previous frame</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="992"/>
        <source>Среднее различие: {results.get(&apos;mean_difference&apos;, &apos;N/A&apos;):.2f}</source>
        <translation>Mean difference: {results.get(&apos;mean_difference&apos;, &apos;N/A&apos;):.2f}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1000"/>
        <source>Максимальное различие: {results.get(&apos;max_difference&apos;, &apos;N/A&apos;):.2f}</source>
        <translation>Maximum difference: {results.get(&apos;max_difference&apos;, &apos;N/A&apos;):.2f}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1015"/>
        <source>Структурное сходство (SSIM): {results[&apos;ssim&apos;]:.4f} (0-1, где 1 - идентичные изображения)</source>
        <translation>Structural similarity (SSIM): {results[&apos;ssim&apos;]:.4f} (0-1, where 1 means identical images)</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1041"/>
        <source>Метаданные</source>
        <translation>Metadata</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1054"/>
        <source>Артефакты кодирования</source>
        <translation>Encoding artifacts</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1063"/>
        <source>Уровень блочности: {results[&apos;blockiness_level&apos;]} ({results[&apos;blockiness&apos;]:.2f})</source>
        <translation>Blockiness level: {results[&apos;blockiness_level&apos;]} ({results[&apos;blockiness&apos;]:.2f})</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1072"/>
        <source>Уровень размытия: {results[&apos;blur_assessment&apos;]} ({results[&apos;blur_level&apos;]:.2f})</source>
        <translation>Blur level: {results[&apos;blur_assessment&apos;]} ({results[&apos;blur_level&apos;]:.2f})</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1110"/>
        <source>PyAV не установлен. Невозможно загрузить видео.</source>
        <translation>PyAV is not installed. Cannot load video.</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1136"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1176"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1251"/>
        <source>Видеопоток не найден в файле</source>
        <translation>Video stream not found in file</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1154"/>
        <source>Ошибка при загрузке видео: {str(e)}</source>
        <translation>Error loading video: {str(e)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1161"/>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1236"/>
        <source>Сначала загрузите видео</source>
        <translation>Load a video first</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1213"/>
        <source>Извлечено кадров: {frame_count}</source>
        <translation>Frames extracted: {frame_count}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1222"/>
        <source>Извлечено {frame_count} кадров из видео</source>
        <translation>Extracted {frame_count} frames from video</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1228"/>
        <source>Ошибка при извлечении кадров: {str(e)}</source>
        <translation>Error extracting frames: {str(e)}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1309"/>
        <source>Ошибка при анализе видео: {str(e)}</source>
        <translation>Error analyzing video: {str(e)}</translation>
    </message>
</context>
<context>
    <name>GoogleSettingsTab</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="51"/>
        <source>Настройки Google Cloud Speech-to-Text</source>
        <translation>Google Cloud Speech-to-Text Settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="54"/>
        <source>Настройки подключения к Google Cloud STT</source>
        <translation>Google Cloud STT connection settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="55"/>
        <source>Credentials JSON:</source>
        <translation>Credentials JSON:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="58"/>
        <source>Укажите путь к JSON cred файла</source>
        <translation>Specify path to JSON cred file</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="59"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="60"/>
        <source>Проверить cred</source>
        <translation>Check creds</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="61"/>
        <source>Язык:</source>
        <translation>Language:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="62"/>
        <source>Модель:</source>
        <translation>Model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="63"/>
        <source>Частота дискретизации (Гц):</source>
        <translation>Sample rate (Hz):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="64"/>
        <source>Режим:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="65"/>
        <source>Синхронный (SDK)</source>
        <translation>Synchronous (SDK)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="66"/>
        <source>Потоковый (Streaming)</source>
        <translation>Streaming</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="67"/>
        <source>Асинхронный (Async)</source>
        <translation>Asynchronous (Async)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="70"/>
        <source>Использовать пакетные минуты (через бэкенд)</source>
        <translation>Use batch minutes (via backend)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="71"/>
        <source>Токен пользователя:</source>
        <translation>User token:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="72"/>
        <source>Настройки стриминга</source>
        <translation>Streaming settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="73"/>
        <source>Тайминг чанка (мс):</source>
        <translation>Chunk timing (ms):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="75"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="499"/>
        <source>Требования:</source>
        <translation>Requirements:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="78"/>
        <source>Один запрос (single_utterance):</source>
        <translation>Single utterance (single_utterance):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="82"/>
        <source>Промежуточные результаты (interim_results):</source>
        <translation>Interim results (interim_results):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="86"/>
        <source>Показать гайд по cred и Google STT</source>
        <translation>Show guide for creds and Google STT</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="96"/>
        <source>Коротко:
1) Включите Cloud Speech-to-Text API в проекте.
2) Создайте сервисный аккаунт и ключ JSON (IAM → Service Accounts → Keys).
3) Укажите путь к JSON и нажмите ‘Проверить cred’.

Роль: Speech-to-Text User (минимально достаточная).
Полный гайд: &lt;a href=&apos;https://cloud.google.com/speech-to-text/docs/quickstart-client-libraries&apos;&gt;Quickstart&lt;/a&gt;</source>
        <translation>Briefly:
1) Enable Cloud Speech-to-Text API in your project.
2) Create a service account and JSON key (IAM → Service Accounts → Keys).
3) Specify the path to JSON and click ‘Check creds’.

Role: Speech-to-Text User (minimally sufficient).
Full guide: &lt;a href=&apos;https://cloud.google.com/speech-to-text/docs/quickstart-client-libraries&apos;&gt;Quickstart&lt;/a&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="206"/>
        <source>Русский</source>
        <translation>Russian</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="207"/>
        <source>Английский (США)</source>
        <translation>English (US)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="209"/>
        <source>Английский (Великобритания)</source>
        <translation>English (UK)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="211"/>
        <source>Испанский</source>
        <translation>Spanish</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="212"/>
        <source>Французский</source>
        <translation>French</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="213"/>
        <source>Немецкий</source>
        <translation>German</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="214"/>
        <source>По умолчанию</source>
        <translation>Default</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="227"/>
        <source>Выберите JSON credentials файл</source>
        <translation>Select JSON credentials file</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="267"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="433"/>
        <source>Укажите путь к JSON credentials.</source>
        <translation>Specify path to JSON credentials.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="432"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="452"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="460"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="466"/>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="474"/>
        <source>Проверка cred</source>
        <translation>Checking creds</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="453"/>
        <source>Креденшелы проверены (операция выполнена).</source>
        <translation>Credentials checked (operation completed).</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="461"/>
        <source>Ошибка аутентификации: {}</source>
        <translation>Authentication error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="469"/>
        <source>Креденшелы приняты, но данные аудио некорректны: {}</source>
        <translation>Credentials accepted, but audio data is invalid: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="475"/>
        <source>Ошибка инициализации: {}</source>
        <translation>Initialization error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="484"/>
        <source>Режим бэкенда: локальные креденшелы не требуются.</source>
        <translation>Backend mode: local credentials are not required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="486"/>
        <source>Режим SDK: обязателен JSON credentials.</source>
        <translation>SDK mode: JSON credentials are required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="488"/>
        <source>Режим Streaming: обязателен JSON credentials.</source>
        <translation>Streaming mode: JSON credentials are required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="492"/>
        <source>Режим Async: обязателен JSON credentials (или gs:// URI для файлов).</source>
        <translation>Async mode: JSON credentials are required (or gs:// URI for files).</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="495"/>
        <source>Неизвестный режим: укажите JSON credentials.</source>
        <translation>Unknown mode: specify JSON credentials.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="266"/>
        <source>Ошибка Google</source>
        <translation>Google Error</translation>
    </message>
</context>
<context>
    <name>GraphVisualizerWindow</name>
    <message>
        <location filename="../screen_selector/selector/ui/dialogs/graph_visualizer_dialog.py" line="22"/>
        <location filename="../screen_selector/selector/ui/dialogs/graph_visualizer_dialog.py" line="59"/>
        <source>Визуализация иерархии элементов</source>
        <translation>Element hierarchy visualization</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/dialogs/graph_visualizer_dialog.py" line="60"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/dialogs/graph_visualizer_dialog.py" line="88"/>
        <source>Ошибка визуализации:
{}</source>
        <translation>Rendering error:
{}</translation>
    </message>
</context>
<context>
    <name>HistogramWidget</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1332"/>
        <source>Гистограмма</source>
        <translation>Histogram</translation>
    </message>
</context>
<context>
    <name>HistoryToolbar</name>
    <message>
        <location filename="../screen_selector/cv/history/widgets.py" line="45"/>
        <source>Отменить (Ctrl+Z)</source>
        <translation>Undo (Ctrl+Z)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/history/widgets.py" line="54"/>
        <source>Повторить (Ctrl+Y)</source>
        <translation>Redo (Ctrl+Y)</translation>
    </message>
</context>
<context>
    <name>HotkeyEditor</name>
    <message>
        <location filename="../settings_modules/hotkey_widget.py" line="58"/>
        <location filename="../settings_modules/hotkey_widget.py" line="77"/>
        <location filename="../settings_modules/hotkey_widget.py" line="82"/>
        <source>Нажмите для записи</source>
        <translation>Click to record</translation>
    </message>
    <message>
        <location filename="../settings_modules/hotkey_widget.py" line="64"/>
        <source>Очистить</source>
        <translation>Clear</translation>
    </message>
    <message>
        <location filename="../settings_modules/hotkey_widget.py" line="71"/>
        <source>Нажмите клавишу...</source>
        <translation>Press a key...</translation>
    </message>
</context>
<context>
    <name>HotkeySettingsDialog</name>
    <message>
        <location filename="../screen_selector/tray/settings_dialog.py" line="60"/>
        <location filename="../settings_modules/hotkey_settings_dialog.py" line="37"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/settings_dialog.py" line="19"/>
        <location filename="../screen_selector/tray/settings_dialog.py" line="56"/>
        <location filename="../settings_modules/hotkey_settings_dialog.py" line="20"/>
        <source>Настройка горячих клавиш</source>
        <translation>Hotkey settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/settings_dialog.py" line="59"/>
        <source>Выберите сочетание клавиш для выделения элементов на экране:</source>
        <translation>Select hotkey combination for element selection on screen:</translation>
    </message>
    <message>
        <location filename="../settings_modules/hotkey_settings_dialog.py" line="28"/>
        <source>Действие: {name}</source>
        <translation>Action: {name}</translation>
    </message>
</context>
<context>
    <name>IdeInteractionTab</name>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="197"/>
        <location filename="../gui/ide_interaction_tab.py" line="423"/>
        <location filename="../gui/ide_interaction_tab.py" line="1170"/>
        <source>Настройки отправки данных</source>
        <translation>Data Submission Settings</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="175"/>
        <location filename="../gui/ide_interaction_tab.py" line="420"/>
        <location filename="../gui/ide_interaction_tab.py" line="1168"/>
        <source>Выбор IDE</source>
        <translation>IDE Selection</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="189"/>
        <location filename="../gui/ide_interaction_tab.py" line="422"/>
        <location filename="../gui/ide_interaction_tab.py" line="1178"/>
        <source>Настроить выбранную IDE</source>
        <translation>Configure Selected IDE</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="231"/>
        <location filename="../gui/ide_interaction_tab.py" line="466"/>
        <source>Способ работы с кодом:</source>
        <translation>Code workflow:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="248"/>
        <location filename="../gui/ide_interaction_tab.py" line="432"/>
        <location filename="../gui/ide_interaction_tab.py" line="1190"/>
        <source>Интеграция PearAI</source>
        <translation>PearAI integration</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="254"/>
        <location filename="../gui/ide_interaction_tab.py" line="436"/>
        <location filename="../gui/ide_interaction_tab.py" line="1192"/>
        <source>Путь к PearAI:</source>
        <translation>PearAI path:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="259"/>
        <location filename="../gui/ide_interaction_tab.py" line="272"/>
        <location filename="../gui/ide_interaction_tab.py" line="305"/>
        <location filename="../gui/ide_interaction_tab.py" line="318"/>
        <location filename="../gui/ide_interaction_tab.py" line="357"/>
        <location filename="../gui/ide_interaction_tab.py" line="370"/>
        <location filename="../gui/ide_interaction_tab.py" line="438"/>
        <location filename="../gui/ide_interaction_tab.py" line="442"/>
        <location filename="../gui/ide_interaction_tab.py" line="454"/>
        <location filename="../gui/ide_interaction_tab.py" line="458"/>
        <location filename="../gui/ide_interaction_tab.py" line="474"/>
        <location filename="../gui/ide_interaction_tab.py" line="478"/>
        <location filename="../gui/ide_interaction_tab.py" line="1194"/>
        <location filename="../gui/ide_interaction_tab.py" line="1198"/>
        <location filename="../gui/ide_interaction_tab.py" line="1212"/>
        <location filename="../gui/ide_interaction_tab.py" line="1216"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="267"/>
        <location filename="../gui/ide_interaction_tab.py" line="313"/>
        <location filename="../gui/ide_interaction_tab.py" line="440"/>
        <location filename="../gui/ide_interaction_tab.py" line="456"/>
        <location filename="../gui/ide_interaction_tab.py" line="1196"/>
        <location filename="../gui/ide_interaction_tab.py" line="1214"/>
        <source>Workspace:</source>
        <translation>Workspace:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="280"/>
        <location filename="../gui/ide_interaction_tab.py" line="328"/>
        <location filename="../gui/ide_interaction_tab.py" line="444"/>
        <location filename="../gui/ide_interaction_tab.py" line="460"/>
        <location filename="../gui/ide_interaction_tab.py" line="1200"/>
        <location filename="../gui/ide_interaction_tab.py" line="1218"/>
        <source>Доп. аргументы:</source>
        <translation>Extra arguments:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="289"/>
        <location filename="../gui/ide_interaction_tab.py" line="339"/>
        <location filename="../gui/ide_interaction_tab.py" line="448"/>
        <location filename="../gui/ide_interaction_tab.py" line="464"/>
        <location filename="../gui/ide_interaction_tab.py" line="1204"/>
        <location filename="../gui/ide_interaction_tab.py" line="1222"/>
        <source>Изменить согласие расширения</source>
        <translation>Change extension consent</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="296"/>
        <location filename="../gui/ide_interaction_tab.py" line="450"/>
        <location filename="../gui/ide_interaction_tab.py" line="1208"/>
        <source>Интеграция Codex VS Code</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="300"/>
        <location filename="../gui/ide_interaction_tab.py" line="452"/>
        <location filename="../gui/ide_interaction_tab.py" line="1210"/>
        <source>Путь к VS Code:</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="346"/>
        <location filename="../gui/ide_interaction_tab.py" line="468"/>
        <source>Интеграция Codegen</source>
        <translation>Codegen integration</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="350"/>
        <location filename="../gui/ide_interaction_tab.py" line="472"/>
        <source>Папка проектов:</source>
        <translation>Projects folder:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="365"/>
        <location filename="../gui/ide_interaction_tab.py" line="476"/>
        <source>Выходная папка:</source>
        <translation>Output folder:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="378"/>
        <location filename="../gui/ide_interaction_tab.py" line="480"/>
        <source>Шаблон промпта:</source>
        <translation>Prompt template:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="390"/>
        <location filename="../gui/ide_interaction_tab.py" line="429"/>
        <location filename="../gui/ide_interaction_tab.py" line="1172"/>
        <source>Тестирование</source>
        <translation>Testing</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="394"/>
        <location filename="../gui/ide_interaction_tab.py" line="430"/>
        <location filename="../gui/ide_interaction_tab.py" line="1188"/>
        <source>Протестировать отправку</source>
        <translation>Test Submission</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="470"/>
        <source>Включить интеграцию Codegen</source>
        <translation>Enable Codegen integration</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="701"/>
        <source>Выберите PearAI.exe</source>
        <translation>Select PearAI.exe</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="714"/>
        <location filename="../gui/ide_interaction_tab.py" line="755"/>
        <source>Выберите папку workspace</source>
        <translation>Select workspace folder</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="739"/>
        <source>Выберите Code.exe или code.cmd</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="783"/>
        <source>Выберите папку проектов</source>
        <translation>Select projects folder</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="795"/>
        <source>Выберите выходную папку</source>
        <translation>Select output folder</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="207"/>
        <location filename="../gui/ide_interaction_tab.py" line="427"/>
        <location filename="../gui/ide_interaction_tab.py" line="1184"/>
        <source>Формат отправки:</source>
        <translation>Submission Format:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="179"/>
        <location filename="../gui/ide_interaction_tab.py" line="421"/>
        <location filename="../gui/ide_interaction_tab.py" line="1176"/>
        <source>Выберите IDE для взаимодействия:</source>
        <translation>Select IDE for Interaction:</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="209"/>
        <location filename="../gui/ide_interaction_tab.py" line="428"/>
        <location filename="../gui/ide_interaction_tab.py" line="1186"/>
        <source>Текст</source>
        <translation>Text</translation>
    </message>
    <message>
        <location filename="../gui/ide_interaction_tab.py" line="203"/>
        <location filename="../gui/ide_interaction_tab.py" line="426"/>
        <location filename="../gui/ide_interaction_tab.py" line="1182"/>
        <source>Отправлять данные в IDE при выделении элемента</source>
        <translation>Send data to IDE on element selection</translation>
    </message>
</context>
<context>
    <name>ImageSeriesWidget</name>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="144"/>
        <source>Открыть файл</source>
        <translation>Open file</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="132"/>
        <source>Редактировать аннотацию</source>
        <translation>Edit annotation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="138"/>
        <source>Удалить запись</source>
        <translation>Delete entry</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="63"/>
        <source>Добавить текущий вид в серию</source>
        <translation>Add current view to series</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="43"/>
        <source>Серия изображений элемента:</source>
        <translation>Element image series:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="83"/>
        <source>Без аннотации</source>
        <translation>No annotation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="150"/>
        <source>Формат результата</source>
        <translation>Result format</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="152"/>
        <source>Вырезанный объект (RGBA)</source>
        <translation>Cutout object (RGBA)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="153"/>
        <source>Бинарная маска</source>
        <translation>Binary mask</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/image_series_widget.py" line="154"/>
        <source>Оттенки серого</source>
        <translation>Grayscale</translation>
    </message>
</context>
<context>
    <name>InfoPanelController</name>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="111"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="125"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="139"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="227"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="328"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="112"/>
        <source>Не выбран элемент или отсутствует сервис скриншотов.</source>
        <translation>No element selected or screenshot service unavailable.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="126"/>
        <source>Элемент {self.current_selected_element_id} не найден.</source>
        <translation>Element {self.current_selected_element_id} not found.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="140"/>
        <source>Не удалось получить изображение с холста.</source>
        <translation>Failed to retrieve image from canvas.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="190"/>
        <source>Ошибка захвата</source>
        <translation>Capture error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="191"/>
        <source>Не удалось захватить изображение элемента.</source>
        <translation>Failed to capture element image.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="203"/>
        <source>Критическая ошибка</source>
        <translation>Critical error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="204"/>
        <source>Произошла ошибка: {e}</source>
        <translation>An error occurred: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="228"/>
        <source>Запись для редактирования не найдена.</source>
        <translation>Record for editing not found.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="234"/>
        <source>Аннотация к изображению</source>
        <translation>Image annotation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="239"/>
        <source>Введите аннотацию:</source>
        <translation>Enter annotation:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="296"/>
        <source>Подтверждение удаления</source>
        <translation>Delete confirmation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="329"/>
        <source>Запись для удаления не найдена.</source>
        <translation>Record for deletion not found.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="340"/>
        <source>Файл не найден</source>
        <translation>File not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="341"/>
        <source>Файл изображения не найден: {image_path}</source>
        <translation>Image file not found: {image_path}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="361"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="375"/>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="398"/>
        <source>Ошибка изменения формата</source>
        <translation>Format change error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="364"/>
        <source>Невозможно изменить формат изображения: модули обработки изображений недоступны.</source>
        <translation>Cannot change image format: image processing modules are unavailable.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="376"/>
        <source>Не удалось загрузить изображение для изменения формата.</source>
        <translation>Failed to load image for format change.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="399"/>
        <source>Неизвестный формат изображения для изменения формата.</source>
        <translation>Unknown image format for format change.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="414"/>
        <source>Ошибка сохранения</source>
        <translation>Save error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py" line="415"/>
        <source>Не удалось сохранить изменённое изображение.</source>
        <translation>Failed to save modified image.</translation>
    </message>
</context>
<context>
    <name>InfoTab</name>
    <message>
        <location filename="../voice_control/ui/info_tab.py" line="45"/>
        <source>О технологиях распознавания</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/info_tab.py" line="78"/>
        <source>
        &lt;h2&gt;Технологии распознавания речи&lt;/h2&gt;
        &lt;p&gt;Это приложение поддерживает несколько движков распознавания речи, включая Yandex SpeechKit, Google Cloud Speech-to-Text и офлайн-распознавание с помощью Vosk.&lt;/p&gt;

        &lt;h3&gt;Yandex SpeechKit&lt;/h3&gt;
        &lt;ul&gt;
            &lt;li&gt;&lt;b&gt;Описание:&lt;/b&gt; Облачный сервис от Яндекса для распознавания и синтеза речи.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Требования:&lt;/b&gt; API-ключ от Яндекс.Облака.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Особенности:&lt;/b&gt; Поддержка нескольких языков, специализированные модели.&lt;/li&gt;
        &lt;/ul&gt;

        &lt;h3&gt;Google Cloud Speech-to-Text&lt;/h3&gt;
        &lt;ul&gt;
            &lt;li&gt;&lt;b&gt;Описание:&lt;/b&gt; Сервис от Google для преобразования речи в текст.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Требования:&lt;/b&gt; JSON-ключ сервисного аккаунта Google Cloud.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Особенности:&lt;/b&gt; Высокая точность, поддержка множества языков и диалектов.&lt;/li&gt;
        &lt;/ul&gt;

        &lt;h3&gt;Vosk&lt;/h3&gt;
        &lt;ul&gt;
            &lt;li&gt;&lt;b&gt;Описание:&lt;/b&gt; Офлайн-библиотека для распознавания речи.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Требования:&lt;/b&gt; Предварительно загруженная модель для нужного языка.&lt;/li&gt;
            &lt;li&gt;&lt;b&gt;Особенности:&lt;/b&gt; Работает без подключения к интернету, что обеспечивает приватность данных.&lt;/li&gt;
        &lt;/ul&gt;

        &lt;h3&gt;Рекомендации по качеству аудио&lt;/h3&gt;
        &lt;ul&gt;
            &lt;li&gt;Используйте качественный микрофон.&lt;/li&gt;
            &lt;li&gt;Минимизируйте фоновый шум.&lt;/li&gt;
            &lt;li&gt;Говорите четко и не слишком быстро.&lt;/li&gt;
            &lt;li&gt;Для лучшего результата используйте частоту дискретизации 16000 Гц.&lt;/li&gt;
        &lt;/ul&gt;
        </source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/info_tab.py" line="79"/>
        <source>Открыть документацию</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/info_tab.py" line="80"/>
        <source>Текущий распознаватель</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/info_tab.py" line="176"/>
        <source>Распознаватель не выбран или не инициализирован.</source>
        <translation type="unfinished"></translation>
    </message>
</context>

<context>
    <name>InstalledModelsGroup</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="34"/>
        <source>Установленные модели</source>
        <translation>Installed models</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="50"/>
        <source>Использовать</source>
        <translation>Use</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="54"/>
        <source>Удалить</source>
        <translation>Delete</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="58"/>
        <source>Обновить</source>
        <translation>Update</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="138"/>
        <source>Удаление модели</source>
        <translation>Delete model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="139"/>
        <source>Выберите модель для удаления.</source>
        <translation>Select a model to delete.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="148"/>
        <source>Подтверждение удаления</source>
        <translation>Delete confirmation</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="152"/>
        <source>Вы уверены, что хотите удалить модель &apos;{model_name}&apos;?

Это действие нельзя отменить.</source>
        <translation>Are you sure you want to delete model &apos;{model_name}&apos;?

This action cannot be undone.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="165"/>
        <source>Модель удалена</source>
        <translation>Model deleted</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="166"/>
        <source>Модель &apos;{model_name}&apos; успешно удалена.</source>
        <translation>Model &apos;{model_name}&apos; deleted successfully.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="172"/>
        <source>Ошибка удаления</source>
        <translation>Delete error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/installed_models_group.py" line="173"/>
        <source>Не удалось удалить модель:
{e}</source>
        <translation>Failed to delete model:
{e}</translation>
    </message>
</context>
<context>
    <name>InteractionTab</name>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="57"/>
        <source>Отправка текста</source>
        <translation>Send text</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="61"/>
        <source>Текст для отправки:</source>
        <translation>Text to send:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="66"/>
        <source>Введите текст для отправки в выбранное окно</source>
        <translation>Enter text to send to the selected window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="75"/>
        <source>Задержка перед отправкой (сек):</source>
        <translation>Delay before sending (sec):</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="85"/>
        <source>Активировать окно перед отправкой</source>
        <translation>Activate window before sending</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="94"/>
        <source>Отправить текст</source>
        <translation>Send text</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="99"/>
        <source>Отправить из буфера обмена</source>
        <translation>Send from clipboard</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="106"/>
        <source>Специальные команды</source>
        <translation>Special commands</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="111"/>
        <source>Команда:</source>
        <translation>Command:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="137"/>
        <source>Отправить команду</source>
        <translation>Send command</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="145"/>
        <source>Клик по координатам (X, Y):</source>
        <translation>Click at coordinates (X, Y):</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="157"/>
        <source>Отправить клик</source>
        <translation>Send click</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="165"/>
        <source>Статус:</source>
        <translation>Status:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="167"/>
        <source>Готов к отправке</source>
        <translation>Ready to send</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="172"/>
        <source>Очищать поле после отправки</source>
        <translation>Clear field after sending</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="191"/>
        <source>Готов к отправке в выбранное окно</source>
        <translation>Ready to send to the selected window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="194"/>
        <source>Окно не выбрано</source>
        <translation>Window not selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="224"/>
        <source>Ошибка: Введите текст для отправки</source>
        <translation>Error: Enter text to send</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="233"/>
        <source>Подготовка к отправке. Отправка через {} секунд...</source>
        <translation>Preparing to send. Sending in {} seconds...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="267"/>
        <source>Отправка через {self.countdown_value} сек...</source>
        <translation>Sending in {self.countdown_value} sec...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="280"/>
        <source>Текст успешно отправлен</source>
        <translation>Text sent successfully</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="286"/>
        <source>Ошибка при отправке текста</source>
        <translation>Error sending text</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="290"/>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="337"/>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="376"/>
        <source>Ошибка: {str(e)}</source>
        <translation>Error: {str(e)}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="305"/>
        <source>Буфер обмена пуст</source>
        <translation>Clipboard is empty</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="316"/>
        <source>Ошибка буфера обмена: {str(e)}</source>
        <translation>Clipboard error: {str(e)}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="329"/>
        <source>Команда {command} успешно отправлена</source>
        <translation>Command {command} sent successfully</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="333"/>
        <source>Ошибка при отправке команды {command}</source>
        <translation>Error sending command {command}</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="349"/>
        <source>Введите координаты X и Y</source>
        <translation>Enter X and Y coordinates</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="359"/>
        <source>Координаты должны быть целыми числами</source>
        <translation>Coordinates must be integers</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="368"/>
        <source>Клик по координатам ({x}, {y}) успешно отправлен</source>
        <translation>Click at coordinates ({x}, {y}) sent successfully</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/interaction_tab.py" line="372"/>
        <source>Ошибка при отправке клика по координатам ({x}, {y})</source>
        <translation>Error sending click at coordinates ({x}, {y})</translation>
    </message>
</context>
<context>
    <name>LLMProgressDialog</name>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="121"/>
        <source>📝 Ответ модели:</source>
        <translation>📝 Model response:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="129"/>
        <source>Здесь будет отображаться ответ модели...</source>
        <translation>Model response will be displayed here...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="155"/>
        <source>❌ Отменить</source>
        <translation>❌ Cancel</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="179"/>
        <source>✅ Закрыть</source>
        <translation>✅ Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="235"/>
        <source>⚠️ Запрос отменён</source>
        <translation>⚠️ Request cancelled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="238"/>
        <source>Запрос был отменён пользователем</source>
        <translation>Request was cancelled by user</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="241"/>
        <source>Запрос отменён пользователем.</source>
        <translation>Request cancelled by user.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="261"/>
        <source>✅ Ответ получен</source>
        <translation>✅ Response received</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="265"/>
        <source>📋 Результат:</source>
        <translation>📋 Result:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="295"/>
        <source>Нажмите &apos;Закрыть&apos; для применения результата</source>
        <translation>Click &apos;Close&apos; to apply the result</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="317"/>
        <source>❌ Ошибка</source>
        <translation>❌ Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="321"/>
        <source>📋 Подробности ошибки:</source>
        <translation>📋 Error details:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="337"/>
        <source>Нажмите &apos;Закрыть&apos; для продолжения</source>
        <translation>Click &apos;Close&apos; to continue</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="355"/>
        <source>🔙 Закрыть</source>
        <translation>🔙 Close</translation>
    </message>
</context>
<context>
    <name>LLMSettingsTab</name>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="111"/>
        <location filename="../gui/llm_settings_tab.py" line="1344"/>
        <source>Режим автоподбора</source>
        <translation>Auto-tuning mode</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="117"/>
        <location filename="../gui/llm_settings_tab.py" line="771"/>
        <source>Только эвристики</source>
        <translation>Heuristics only</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="118"/>
        <location filename="../gui/llm_settings_tab.py" line="772"/>
        <source>Только LLM</source>
        <translation>LLM only</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="120"/>
        <location filename="../gui/llm_settings_tab.py" line="774"/>
        <source>(комбинированный)</source>
        <translation>(combined)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="123"/>
        <source>Режим:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="131"/>
        <location filename="../gui/llm_settings_tab.py" line="1345"/>
        <source>Модель для CV (анализ изображений)</source>
        <translation>Model for CV (image analysis)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="142"/>
        <location filename="../gui/llm_settings_tab.py" line="193"/>
        <location filename="../llm/core/llm_settings_tab.py" line="300"/>
        <source>Провайдер:</source>
        <translation>Provider:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="151"/>
        <location filename="../gui/llm_settings_tab.py" line="204"/>
        <location filename="../llm/core/llm_settings_tab.py" line="306"/>
        <source>Модель:</source>
        <translation>Model:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="156"/>
        <location filename="../llm/core/llm_settings_tab.py" line="311"/>
        <source>💰 Экономный (256)</source>
        <translation>💰 Economy (256)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="157"/>
        <location filename="../llm/core/llm_settings_tab.py" line="312"/>
        <source>⚖️ Стандартный (512)</source>
        <translation>⚖️ Standard (512)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="158"/>
        <location filename="../llm/core/llm_settings_tab.py" line="313"/>
        <source>🚀 Максимальный (1024)</source>
        <translation>🚀 Maximum (1024)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="159"/>
        <location filename="../gui/llm_settings_tab.py" line="239"/>
        <location filename="../llm/core/llm_settings_tab.py" line="314"/>
        <source>🔧 Ручной</source>
        <translation>🔧 Custom</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="167"/>
        <location filename="../gui/llm_settings_tab.py" line="249"/>
        <location filename="../llm/core/llm_settings_tab.py" line="322"/>
        <source> токенов</source>
        <translation>tokens</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="171"/>
        <location filename="../gui/llm_settings_tab.py" line="253"/>
        <location filename="../llm/core/llm_settings_tab.py" line="326"/>
        <source>Токены:</source>
        <translation>Tokens:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="179"/>
        <location filename="../gui/llm_settings_tab.py" line="1346"/>
        <source>Модель для Codegen (генерация кода)</source>
        <translation>Model for Codegen (code generation)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="207"/>
        <location filename="../gui/llm_settings_tab.py" line="1349"/>
        <source>⚠️ стабильно работает с gemini и openaiGemini</source>
        <translation> Gemini, openai is stable</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="212"/>
        <location filename="../llm/core/llm_settings_tab.py" line="328"/>
        <source>LiteLLM base URL:</source>
        <translation>LiteLLM base URL:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="216"/>
        <location filename="../llm/core/llm_settings_tab.py" line="332"/>
        <source>Например: http://localhost:4000</source>
        <translation>Example: http://localhost:4000</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="223"/>
        <location filename="../llm/core/llm_settings_tab.py" line="337"/>
        <source>LiteLLM API key:</source>
        <translation>LiteLLM API key:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="226"/>
        <location filename="../llm/core/llm_settings_tab.py" line="340"/>
        <source>Опционально</source>
        <translation>Optional</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="236"/>
        <source>💰 Экономный (1024)</source>
        <translation>💰 Economy (1024)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="237"/>
        <source>⚖️ Стандартный (4096)</source>
        <translation>⚖️ Standard (4096)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="238"/>
        <source>🚀 Максимальный (8192)</source>
        <translation>🚀 Maximum (8192)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="259"/>
        <location filename="../llm/core/llm_settings_tab.py" line="352"/>
        <source>🔄 Обновить список моделей</source>
        <translation>🔄 Refresh model list</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="267"/>
        <location filename="../gui/llm_settings_tab.py" line="1350"/>
        <location filename="../llm/core/llm_settings_tab.py" line="364"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1419"/>
        <source>API ключи (облачные провайдеры)</source>
        <translation>API Keys (cloud providers)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="277"/>
        <location filename="../gui/llm_settings_tab.py" line="290"/>
        <location filename="../gui/llm_settings_tab.py" line="305"/>
        <location filename="../gui/llm_settings_tab.py" line="868"/>
        <location filename="../gui/llm_settings_tab.py" line="1357"/>
        <location filename="../gui/llm_settings_tab.py" line="1358"/>
        <location filename="../gui/llm_settings_tab.py" line="1359"/>
        <location filename="../llm/core/llm_settings_tab.py" line="374"/>
        <location filename="../llm/core/llm_settings_tab.py" line="386"/>
        <location filename="../llm/core/llm_settings_tab.py" line="400"/>
        <location filename="../llm/core/llm_settings_tab.py" line="929"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1423"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1424"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1425"/>
        <source>Проверить</source>
        <translation>Verify</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="315"/>
        <location filename="../gui/llm_settings_tab.py" line="1351"/>
        <location filename="../llm/core/llm_settings_tab.py" line="409"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1420"/>
        <source>Локальные модели (Ollama)</source>
        <translation>Local models (Ollama)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="322"/>
        <location filename="../llm/core/llm_settings_tab.py" line="416"/>
        <source>URL сервера:</source>
        <translation>Server URL:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="333"/>
        <location filename="../gui/llm_settings_tab.py" line="1360"/>
        <location filename="../llm/core/llm_settings_tab.py" line="427"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1426"/>
        <source>Скачать</source>
        <translation>Download</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="337"/>
        <location filename="../llm/core/llm_settings_tab.py" line="431"/>
        <source>Скачать модель:</source>
        <translation>Download model:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="344"/>
        <location filename="../llm/core/llm_settings_tab.py" line="438"/>
        <source>Прогресс:</source>
        <translation>Progress:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="349"/>
        <location filename="../gui/llm_settings_tab.py" line="890"/>
        <location filename="../gui/llm_settings_tab.py" line="1361"/>
        <location filename="../llm/core/llm_settings_tab.py" line="443"/>
        <location filename="../llm/core/llm_settings_tab.py" line="951"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1427"/>
        <source>Проверить Ollama</source>
        <translation>Check Ollama</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="354"/>
        <location filename="../gui/llm_settings_tab.py" line="1362"/>
        <location filename="../llm/core/llm_settings_tab.py" line="448"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1428"/>
        <source>Справка</source>
        <translation>Help</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="364"/>
        <location filename="../gui/llm_settings_tab.py" line="1352"/>
        <location filename="../llm/core/llm_settings_tab.py" line="458"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1421"/>
        <source>Расширенные настройки</source>
        <translation>Advanced settings</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="371"/>
        <location filename="../llm/core/llm_settings_tab.py" line="465"/>
        <source>Макс. токенов:</source>
        <translation>Max. tokens:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="377"/>
        <location filename="../llm/core/llm_settings_tab.py" line="471"/>
        <source>Температура:</source>
        <translation>Temperature:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="382"/>
        <location filename="../llm/core/llm_settings_tab.py" line="476"/>
        <source> сек</source>
        <translation>sec</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="383"/>
        <location filename="../llm/core/llm_settings_tab.py" line="477"/>
        <source>Таймаут:</source>
        <translation>Timeout:</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="385"/>
        <location filename="../gui/llm_settings_tab.py" line="1364"/>
        <source>Fallback на эвристику при ошибке</source>
        <translation>Fallback to heuristics on error</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="389"/>
        <location filename="../gui/llm_settings_tab.py" line="1365"/>
        <location filename="../llm/core/llm_settings_tab.py" line="479"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1431"/>
        <source>Кэшировать результаты</source>
        <translation>Cache results</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="396"/>
        <location filename="../gui/llm_settings_tab.py" line="1367"/>
        <source>Кастомный промпт (опционально)</source>
        <translation>Custom prompt (optional)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="404"/>
        <source>Добавьте дополнительные инструкции для AI. Оставьте пустым для использования стандартного промпта.</source>
        <translation>Add extra instructions for AI. Leave empty to use standard prompt.</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="417"/>
        <location filename="../llm/core/llm_settings_tab.py" line="526"/>
        <source>Например:
- Предпочитай контрастные параметры
- Фокусируйся на выделении мелких объектов
- Игнорируй фон изображения</source>
        <translation>For example:
- Prefer contrast parameters
- Focus on highlighting small objects
- Ignore image background</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="551"/>
        <location filename="../gui/llm_settings_tab.py" line="619"/>
        <location filename="../llm/core/llm_settings_tab.py" line="597"/>
        <source>⚠️ Введите API ключ ниже</source>
        <translation>⚠️ Enter API key below</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="564"/>
        <location filename="../gui/llm_settings_tab.py" line="632"/>
        <location filename="../llm/core/llm_settings_tab.py" line="610"/>
        <source>⚠️ Нет моделей (скачайте ниже)</source>
        <translation>⚠️ No models (download below)</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="827"/>
        <location filename="../llm/core/llm_settings_tab.py" line="887"/>
        <source>Обновлено</source>
        <translation>Updated</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1005"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1066"/>
        <source>
&lt;h3&gt;⚠️ Сервер Ollama не найден&lt;/h3&gt;

&lt;p&gt;Для использования локальных LLM моделей необходимо установить и запустить Ollama.&lt;/p&gt;

&lt;h4&gt;Шаги установки:&lt;/h4&gt;
&lt;ol&gt;
&lt;li&gt;&lt;b&gt;Скачайте Ollama:&lt;/b&gt; &lt;a href=&quot;https://ollama.com/download&quot;&gt;ollama.com/download&lt;/a&gt;&lt;/li&gt;
&lt;li&gt;&lt;b&gt;Установите&lt;/b&gt; скачанный файл&lt;/li&gt;
&lt;li&gt;&lt;b&gt;Запустите Ollama&lt;/b&gt; — он появится в системном трее (может запуститься автоматически)&lt;/li&gt;
&lt;li&gt;Нажмите &lt;b&gt;«Проверить снова»&lt;/b&gt; ниже или попробуйте скачать модель&lt;/li&gt;
&lt;/ol&gt;

&lt;p style=&quot;background-color: #fff3cd; padding: 8px; border-radius: 4px;&quot;&gt;
&lt;b&gt;💡 Примечание:&lt;/b&gt; Если Ollama установлен, но не обнаружен — попробуйте 
&lt;b&gt;перезапустить это приложение&lt;/b&gt; или проверьте, что Ollama запущен в трее.
&lt;/p&gt;

&lt;p&gt;&lt;b&gt;Альтернатива:&lt;/b&gt; Используйте облачные провайдеры (OpenAI или Anthropic) — 
они не требуют установки дополнительного ПО.&lt;/p&gt;

&lt;p style=&quot;color: gray; font-size: 0.9em;&quot;&gt;
Ollama — бесплатное приложение для запуска LLM моделей локально на вашем компьютере.
&lt;/p&gt;
        </source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="822"/>
        <location filename="../llm/core/llm_settings_tab.py" line="888"/>
        <source>Список моделей обновлён</source>
        <translation>Model list updated</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="827"/>
        <source>Списки обновлены. Для OpenAI, Anthropic и Gemini актуальные модели загружаются при открытии выпадающего списка.</source>
        <translation>Lists updated. For OpenAI, Anthropic and Gemini, current models load when the dropdown opens.</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="844"/>
        <location filename="../gui/llm_settings_tab.py" line="875"/>
        <location filename="../gui/llm_settings_tab.py" line="895"/>
        <location filename="../gui/llm_settings_tab.py" line="1088"/>
        <location filename="../llm/core/llm_settings_tab.py" line="905"/>
        <location filename="../llm/core/llm_settings_tab.py" line="936"/>
        <location filename="../llm/core/llm_settings_tab.py" line="956"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1149"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="844"/>
        <location filename="../llm/core/llm_settings_tab.py" line="905"/>
        <source>Введите API ключ</source>
        <translation>Enter API key</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="848"/>
        <location filename="../gui/llm_settings_tab.py" line="880"/>
        <location filename="../llm/core/llm_settings_tab.py" line="909"/>
        <location filename="../llm/core/llm_settings_tab.py" line="941"/>
        <source>Проверка...</source>
        <translation>Checking...</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="871"/>
        <location filename="../gui/llm_settings_tab.py" line="893"/>
        <location filename="../gui/llm_settings_tab.py" line="1078"/>
        <location filename="../llm/core/llm_settings_tab.py" line="932"/>
        <location filename="../llm/core/llm_settings_tab.py" line="954"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1139"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="905"/>
        <location filename="../llm/core/llm_settings_tab.py" line="966"/>
        <source>Проверка доступности Ollama...</source>
        <translation>Checking Ollama availability...</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="932"/>
        <location filename="../llm/core/llm_settings_tab.py" line="993"/>
        <source>Модель уже установлена</source>
        <translation>Model already installed</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="935"/>
        <location filename="../llm/core/llm_settings_tab.py" line="996"/>
        <source>Модель &apos;{}&apos; уже установлена.

Хотите обновить её до последней версии?</source>
        <translation>Model &apos;{}&apos; is already installed.

Do you want to update it to the latest version?</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="943"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1004"/>
        <source>Модель готова</source>
        <translation>Model ready</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="944"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1005"/>
        <source>Модель &apos;{}&apos; готова к использованию!</source>
        <translation>Model &apos;{}&apos; is ready to use!</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="963"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1024"/>
        <source>Начинаем скачивание...</source>
        <translation>Starting download...</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="973"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1034"/>
        <source>Ollama не доступен</source>
        <translation>Ollama not available</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1010"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1071"/>
        <source>Открыть страницу загрузки</source>
        <translation>Open download page</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1016"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1077"/>
        <source>Проверить снова</source>
        <translation>Check again</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1022"/>
        <location filename="../gui/llm_settings_tab.py" line="1125"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1083"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1186"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1041"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1102"/>
        <source>Ollama доступен!</source>
        <translation>Ollama available!</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1044"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1105"/>
        <source>Сервер Ollama успешно обнаружен. Теперь вы можете скачать модель.</source>
        <translation>Ollama server successfully detected. Now you can download a model.</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1049"/>
        <location filename="../gui/llm_settings_tab.py" line="1055"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1110"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1116"/>
        <source>Ollama недоступен</source>
        <translation>Ollama unavailable</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1050"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1111"/>
        <source>Сервер Ollama не отвечает. Убедитесь, что он запущен.</source>
        <translation>Ollama server is not responding. Make sure it is running.</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1056"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1117"/>
        <source>Не удалось подключиться к Ollama: {}</source>
        <translation>Failed to connect to Ollama: {}</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1093"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1154"/>
        <source>Справка по LLM</source>
        <translation>LLM Help</translation>
    </message>
    <message>
        <location filename="../gui/llm_settings_tab.py" line="1122"/>
        <source>
&lt;h3&gt;Настройка LLM для автоподбора&lt;/h3&gt;

&lt;h4&gt;Облачные провайдеры&lt;/h4&gt;
&lt;p&gt;&lt;b&gt;OpenAI GPT-4o:&lt;/b&gt; Лучшее качество. Получите ключ на &lt;a href=&quot;https://platform.openai.com/api-keys&quot;&gt;platform.openai.com&lt;/a&gt;&lt;/p&gt;
&lt;p&gt;&lt;b&gt;Anthropic Claude:&lt;/b&gt; Хорошее качество. Получите ключ на &lt;a href=&quot;https://console.anthropic.com/&quot;&gt;console.anthropic.com&lt;/a&gt;&lt;/p&gt;

&lt;h4&gt;Локальные модели (бесплатно)&lt;/h4&gt;
&lt;p&gt;Для использования локальных моделей:&lt;/p&gt;
&lt;ol&gt;
&lt;li&gt;Установите &lt;a href=&quot;https://ollama.ai/download&quot;&gt;Ollama&lt;/a&gt;&lt;/li&gt;
&lt;li&gt;Запустите Ollama (появится в трее)&lt;/li&gt;
&lt;li&gt;Выберите модель и нажмите &quot;Скачать&quot;&lt;/li&gt;
&lt;/ol&gt;

&lt;p&gt;&lt;b&gt;Рекомендуемые модели:&lt;/b&gt;&lt;/p&gt;
&lt;ul&gt;
&lt;li&gt;&lt;b&gt;moondream&lt;/b&gt; (1.8 GB) - для слабых ПК&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava&lt;/b&gt; (4.7 GB) - хороший баланс&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava:13b&lt;/b&gt; (8 GB) - высшее качество&lt;/li&gt;
&lt;/ul&gt;
        </source>
        <translation>&lt;h3&gt;LLM Setup for Auto-tuning&lt;/h3&gt;

&lt;h4&gt;Cloud Providers&lt;/h4&gt;
&lt;p&gt;&lt;b&gt;OpenAI GPT-4o:&lt;/b&gt; Best quality. Get your key at &lt;a href=&quot;https://platform.openai.com/api-keys&quot;&gt;platform.openai.com&lt;/a&gt;&lt;/p&gt;
&lt;p&gt;&lt;b&gt;Anthropic Claude:&lt;/b&gt; Good quality. Get your key at &lt;a href=&quot;https://console.anthropic.com/&quot;&gt;console.anthropic.com&lt;/a&gt;&lt;/p&gt;

&lt;h4&gt;Local Models (free)&lt;/h4&gt;
&lt;p&gt;To use local models:&lt;/p&gt;
&lt;ol&gt;
&lt;li&gt;Install &lt;a href=&quot;https://ollama.ai/download&quot;&gt;Ollama&lt;/a&gt;&lt;/li&gt;
&lt;li&gt;Run Ollama (will appear in tray)&lt;/li&gt;
&lt;li&gt;Select a model and click &quot;Download&quot;&lt;/li&gt;
&lt;/ol&gt;

&lt;p&gt;&lt;b&gt;Recommended models:&lt;/b&gt;&lt;/p&gt;
&lt;ul&gt;
&lt;li&gt;&lt;b&gt;moondream&lt;/b&gt; (1.8 GB) - for low-end PCs&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava&lt;/b&gt; (4.7 GB) - good balance&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava:13b&lt;/b&gt; (8 GB) - highest quality&lt;/li&gt;
&lt;/ul&gt;</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="288"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1418"/>
        <source>Модель LLM</source>
        <translation>LLM model</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="356"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1429"/>
        <source>🧪 Тест LLM</source>
        <translation>?? Test LLM</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="485"/>
        <location filename="../llm/core/llm_settings_tab.py" line="1433"/>
        <source>Системные сообщения</source>
        <translation>System messages</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="492"/>
        <source>Создавайте варианты системных сообщений для разных задач.</source>
        <translation>Create system message variants for different tasks.</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="776"/>
        <source>Нельзя удалить</source>
        <translation>Cannot delete</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="777"/>
        <source>Должно остаться хотя бы одно системное сообщение.</source>
        <translation>At least one system message must remain.</translation>
    </message>
    <message>
        <location filename="../llm/core/llm_settings_tab.py" line="1183"/>
        <source>
&lt;h3&gt;Настройка LLM для интеграции&lt;/h3&gt;

&lt;h4&gt;Облачные провайдеры&lt;/h4&gt;
&lt;p&gt;&lt;b&gt;OpenAI GPT-4o:&lt;/b&gt; Лучшее качество. Получите ключ на &lt;a href=&quot;https://platform.openai.com/api-keys&quot;&gt;platform.openai.com&lt;/a&gt;&lt;/p&gt;
&lt;p&gt;&lt;b&gt;Anthropic Claude:&lt;/b&gt; Хорошее качество. Получите ключ на &lt;a href=&quot;https://console.anthropic.com/&quot;&gt;console.anthropic.com&lt;/a&gt;&lt;/p&gt;

&lt;h4&gt;Локальные модели (бесплатно)&lt;/h4&gt;
&lt;p&gt;Для использования локальных моделей:&lt;/p&gt;
&lt;ol&gt;
&lt;li&gt;Установите &lt;a href=&quot;https://ollama.ai/download&quot;&gt;Ollama&lt;/a&gt;&lt;/li&gt;
&lt;li&gt;Запустите Ollama (появится в трее)&lt;/li&gt;
&lt;li&gt;Выберите модель и нажмите &quot;Скачать&quot;&lt;/li&gt;
&lt;/ol&gt;

&lt;p&gt;&lt;b&gt;Рекомендуемые модели:&lt;/b&gt;&lt;/p&gt;
&lt;ul&gt;
&lt;li&gt;&lt;b&gt;moondream&lt;/b&gt; (1.8 GB) - для слабых ПК&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava&lt;/b&gt; (4.7 GB) - хороший баланс&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava:13b&lt;/b&gt; (8 GB) - высшее качество&lt;/li&gt;
&lt;/ul&gt;
        </source>
        <translation>&lt;h3&gt;LLM setup for integration&lt;/h3&gt;

&lt;h4&gt;Cloud providers&lt;/h4&gt;
&lt;p&gt;&lt;b&gt;OpenAI GPT-4o:&lt;/b&gt; Best quality. Get a key at &lt;a href=&quot;https://platform.openai.com/api-keys&quot;&gt;platform.openai.com&lt;/a&gt;&lt;/p&gt;
&lt;p&gt;&lt;b&gt;Anthropic Claude:&lt;/b&gt; Good quality. Get a key at &lt;a href=&quot;https://console.anthropic.com/&quot;&gt;console.anthropic.com&lt;/a&gt;&lt;/p&gt;

&lt;h4&gt;Local models (free)&lt;/h4&gt;
&lt;p&gt;To use local models:&lt;/p&gt;
&lt;ol&gt;
&lt;li&gt;Install &lt;a href=&quot;https://ollama.ai/download&quot;&gt;Ollama&lt;/a&gt;&lt;/li&gt;
&lt;li&gt;Start Ollama (it will appear in the tray)&lt;/li&gt;
&lt;li&gt;Select a model and click &quot;Download&quot;&lt;/li&gt;
&lt;/ol&gt;

&lt;p&gt;&lt;b&gt;Recommended models:&lt;/b&gt;&lt;/p&gt;
&lt;ul&gt;
&lt;li&gt;&lt;b&gt;moondream&lt;/b&gt; (1.8 GB) - for weak PCs&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava&lt;/b&gt; (4.7 GB) - good balance&lt;/li&gt;
&lt;li&gt;&lt;b&gt;llava:13b&lt;/b&gt; (8 GB) - highest quality&lt;/li&gt;
&lt;/ul&gt;</translation>
    </message>
</context>
<context>
    <name>LoggingSettingsTab</name>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="58"/>
        <source>Флаги логирования</source>
        <translation>Logging flags</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="71"/>
        <source>Уровни</source>
        <translation>Levels</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="77"/>
        <source>Уровень логов Codegen</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="81"/>
        <source>Применять автоматически</source>
        <translation>Apply automatically</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="87"/>
        <source>Перечитать из файла</source>
        <translation>Reload from file</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="91"/>
        <source>Применить сейчас</source>
        <translation>Apply now</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="96"/>
        <source>Готово</source>
        <translation>Done</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="104"/>
        <source>Ядро приложения</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="105"/>
        <source>GUI</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="106"/>
        <source>Screen Selector</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="107"/>
        <source>Модули настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="108"/>
        <source>LLM</source>
        <translation type="unfinished">LLM</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="109"/>
        <source>Голосовое управление</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="110"/>
        <source>Vision</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="111"/>
        <source>IDE interaction</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="112"/>
        <source>Codegen</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="113"/>
        <source>Устройства ввода</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="114"/>
        <source>Automation Manager</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="115"/>
        <source>Automation Runtime</source>
        <translation type="unfinished">Automation Runtime</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="118"/>
        <source>Automation Manager: файл логов</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="147"/>
        <source>Загружено из logging_config.py</source>
        <translation>Loaded from logging_config.py</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="149"/>
        <source>Ошибка загрузки: {e}</source>
        <translation>Load error: {e}</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="217"/>
        <source>Применено: </source>
        <translation>Applied:</translation>
    </message>
    <message>
        <location filename="../gui/logging_settings_tab.py" line="220"/>
        <source>Ошибка применения: {e}</source>
        <translation>Apply error: {e}</translation>
    </message>
</context>
<context>
    <name>MainInfoPanelView</name>
    <message>
        <location filename="../screen_selector/selector/ui/info_panel/views/main_info_panel_view.py" line="41"/>
        <source>Детали элемента</source>
        <translation>Element details</translation>
    </message>
</context>
<context>
    <name>MainSettingsTab</name>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="46"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="201"/>
        <source>Режим работы</source>
        <translation>Operating mode</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="51"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="202"/>
        <source>Режим после распознавания:</source>
        <translation>Mode after recognition:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="55"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="203"/>
        <source>Обычный режим</source>
        <translation>Normal mode</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="56"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="204"/>
        <source>Копировать и скрыть</source>
        <translation>Copy and hide</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="57"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="205"/>
        <source>Копировать, очистить и скрыть</source>
        <translation>Copy, clear and hide</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="66"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="208"/>
        <source>Голосовая аннотация</source>
        <translation>Voice annotation</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="71"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="209"/>
        <source>Максимальная длительность (секунд):</source>
        <translation>Maximum duration (seconds):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="77"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="210"/>
        <source>Качество записи:</source>
        <translation>Recording quality:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="80"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="220"/>
        <source>Низкое</source>
        <translation>Low</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="80"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="220"/>
        <source>Среднее</source>
        <translation>Medium</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="81"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="221"/>
        <source>Высокое</source>
        <translation>High</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="86"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="225"/>
        <source>Автоматическое распознавание после записи</source>
        <translation>Automatic recognition after recording</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="92"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="233"/>
        <source>Уведомления</source>
        <translation>Notifications</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="98"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="234"/>
        <source>При запуске приложения</source>
        <translation>On application start</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="99"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="235"/>
        <source>При захвате экрана</source>
        <translation>On screen capture</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="100"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="236"/>
        <source>При сохранении файла</source>
        <translation>On file save</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="108"/>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="237"/>
        <source>Звуковые уведомления</source>
        <translation>Sound notifications</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="238"/>
        <source>Показывать уведомление при запуске</source>
        <translation>Show notification on startup</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="239"/>
        <source>Показывать уведомление при захвате</source>
        <translation>Show notification on capture</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="240"/>
        <source>Показывать уведомление при сохранении</source>
        <translation>Show notification on save</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="241"/>
        <source>Включать звуковые уведомления</source>
        <translation>Enable sound notifications</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="206"/>
        <source>Определяет поведение после распознавания</source>
        <translation>Defines behavior after recognition</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="213"/>
        <source>Ограничение длительности записи голосовой аннотации</source>
        <translation>Voice annotation recording duration limit</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="216"/>
        <source>Качество аудиозаписи голосовой аннотации</source>
        <translation>Voice annotation audio recording quality</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/main_settings_tab.py" line="230"/>
        <source>Если включено, распознавание запускается автоматически после завершения записи</source>
        <translation>If enabled, recognition starts automatically after recording finishes</translation>
    </message>
</context>
<context>
    <name>MainWindow</name>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="97"/>
        <source>Готов к работе</source>
        <translation>Ready</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="433"/>
        <source>Сохранить настройки</source>
        <translation>Save settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="193"/>
        <location filename="../gui/main_window.py" line="430"/>
        <source>Готово</source>
        <translation>Done</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="267"/>
        <source>Аккаунт</source>
        <translation>Account</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="268"/>
        <source>Общие настройки</source>
        <translation>General settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="279"/>
        <source>Взаимодействие с IDE</source>
        <translation>IDE integration</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="269"/>
        <source>Настройки трея</source>
        <translation>Tray settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="280"/>
        <source>Распознавание речи</source>
        <translation>Speech Recognition</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="274"/>
        <source>Модели YOLO</source>
        <translation>YOLO models</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="336"/>
        <source>Ошибка создания директории</source>
        <translation>Error creating directory</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="53"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="191"/>
        <source>Window Commander - Взаимодействие с окнами</source>
        <translation>Window Commander - Window Interaction</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="87"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="192"/>
        <source>Выбор окна</source>
        <translation>Select window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="88"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="193"/>
        <source>Отправка команд</source>
        <translation>Send commands</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="215"/>
        <location filename="../gui/main_window.py" line="353"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="89"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="194"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="111"/>
        <source>Конфигурация не найдена. Выберите окно.</source>
        <translation>Configuration not found. Select a window.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="122"/>
        <source>Конфигурация успешно загружена</source>
        <translation>Configuration loaded successfully</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="128"/>
        <source>Окно из конфигурации не существует. Выберите новое окно.</source>
        <translation>The window from the configuration does not exist. Select a new window.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="132"/>
        <source>Ошибка при загрузке конфигурации</source>
        <translation>Error loading configuration</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="152"/>
        <source>Ошибка при сохранении конфигурации</source>
        <translation>Error saving configuration</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="605"/>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="187"/>
        <source>Настройки сохранены</source>
        <translation>Settings saved</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="283"/>
        <source>Инструменты</source>
        <translation>Tools</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="285"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="154"/>
        <location filename="../gui/main_window.py" line="189"/>
        <source>Screph — Настройки</source>
        <translation>Screph — Settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="272"/>
        <source>Настройки LLM</source>
        <translation>LLM Settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="273"/>
        <source>Настройки CV</source>
        <translation>CV Settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="216"/>
        <location filename="../gui/main_window.py" line="356"/>
        <source>Тест распознавания</source>
        <translation>Recognition test</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="266"/>
        <source>ОБЩИЕ</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="271"/>
        <source>AI / МОДЕЛИ</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="275"/>
        <source>Выбор элементов</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="277"/>
        <source>АВТОМАТИЗАЦИЯ</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="282"/>
        <source>РАЗРАБОТЧИКУ</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="283"/>
        <source>Логирование</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="288"/>
        <source>u0421u041fu0420u0410u0412u041au0410</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="289"/>
        <source>u0414u043eu043au0443u043cu0435u043du0442u0430u0446u0438u044f</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="568"/>
        <source>Настройки загружены</source>
        <translation>Settings loaded</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="572"/>
        <source>Ошибка при загрузке настроек: {}</source>
        <translation>Failed to load settings: {}</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="595"/>
        <source>Не удалось запланировать сохранение настроек</source>
        <translation>Could not schedule settings save</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="602"/>
        <source>Не удалось сохранить настройки</source>
        <translation>Could not save settings</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="609"/>
        <source>Ошибка при сохранении настроек: {}</source>
        <translation>Settings save error: {}</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="671"/>
        <location filename="../gui/main_window.py" line="727"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="708"/>
        <source>Для операции &apos;{}&apos; требуется {} минут.
Ваш текущий баланс: {} минут.

Хотите купить дополнительные минуты?</source>
        <translation>The operation &apos;{}&apos; requires {} minutes.
Your current balance is {} minutes.

Do you want to buy additional minutes?</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="718"/>
        <source>Использовано {} минут для &apos;{}&apos;</source>
        <translation>Used {} minutes for &apos;{}&apos;</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="728"/>
        <source>Не удалось списать минуты для операции &apos;{}&apos;</source>
        <translation>Failed to deduct minutes for operation &apos;{}&apos;</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="705"/>
        <source>Недостаточно минут</source>
        <translation>Not enough minutes</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/main_window.py" line="147"/>
        <source>Конфигурация сохранена</source>
        <translation>Configuration saved</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="618"/>
        <source>Баланс: {} минут</source>
        <translation>Balance: {} minutes</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="237"/>
        <source>Ошибка голосовой аннотации</source>
        <translation>Voice annotation error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="240"/>
        <source>Не удалось запустить голосовую аннотацию.
Код: VA-MW-010
{}</source>
        <translation>Failed to start voice annotation.
Code: VA-MW-010
{}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="247"/>
        <source>Голосовая аннотация: ошибка {code} — {detail}</source>
        <translation>Voice annotation: error {code} — {detail}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="255"/>
        <source>Голосовая аннотация — ошибка</source>
        <translation>Voice annotation — error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="256"/>
        <source>{code}: {detail}</source>
        <translation>{code}: {detail}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="281"/>
        <source>Упрощенный селектор элементов (Qt)</source>
        <translation>Simple Element Selector (Qt)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="287"/>
        <source>Работа с изображениями</source>
        <translation>Image Processing</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="306"/>
        <source>Анализ ROI</source>
        <translation>ROI Analysis</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="339"/>
        <source>Не удалось создать директорию для данных сессии: {}
{}</source>
        <translation>Failed to create directory for session data: {}
{}</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="681"/>
        <source>⚠️ Низкий баланс: {} минут</source>
        <translation>⚠️ Low balance: {} minutes</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="625"/>
        <source>Покупка завершена! Добавлено {} минут</source>
        <translation>Purchase complete! Added {} minutes</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/main_window.py" line="295"/>
        <source>Захват экрана</source>
        <translation>Screen Capture</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="674"/>
        <source>Не удалось открыть страницу покупки. Перейдите на https://screph.com/payments/purchase/</source>
        <translation>Failed to open the purchase page. Please go to https://screph.com/payments/purchase/</translation>
    </message>
</context>
<context>
    <name>MenuBuilder</name>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="9"/>
        <source>&amp;Вид</source>
        <translation>&amp;View</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="13"/>
        <source>Панель инструментов</source>
        <translation>Tools Panel</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="19"/>
        <source>Информационная панель</source>
        <translation>Information Panel</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="25"/>
        <source>Панель захвата экрана</source>
        <translation>Screen Capture Panel</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="29"/>
        <source>Лупа</source>
        <translation>Magnifier</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="36"/>
        <source>Полноэкранный режим</source>
        <translation>Fullscreen Mode</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="42"/>
        <source>Показывать подсказки</source>
        <translation>Show Tooltips</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="56"/>
        <source>&amp;Файл</source>
        <translation>&amp;File</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="58"/>
        <source>&amp;Сохранить проект</source>
        <translation>&amp;Save Project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="65"/>
        <source>Сохранить &amp;как...</source>
        <translation>Save &amp;as...</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/menu_builder.py" line="71"/>
        <source>&amp;Загрузить проект</source>
        <translation>&amp;Load Project</translation>
    </message>
</context>
<context>
    <name>MethodFlowModuleSettingsDialog</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="38"/>
        <source>Настройки модуля Method Flow</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="50"/>
        <source>Эти настройки управляют канвой расширенного редактора CV method-flow, рабочей областью по умолчанию и отображением метаданных графа.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="66"/>
        <source>Привязывать узлы к сетке</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="74"/>
        <source>Показывать миникарту</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="87"/>
        <source>Показывать подписи связей</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="90"/>
        <source>Показывать runtime-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="93"/>
        <source>Показывать validation-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="97"/>
        <source>Защищать обязательные ноды Input Image и Result Output</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="117"/>
        <source>Рабочая область</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="119"/>
        <source>Ширина</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="120"/>
        <source>Высота</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="124"/>
        <source>Сетка</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="126"/>
        <source>Привязка к сетке</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="127"/>
        <source>Размер сетки</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="131"/>
        <source>Миникарта</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="133"/>
        <source>Видимость</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="134"/>
        <source>Ширина миникарты</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="135"/>
        <source>Высота миникарты</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="139"/>
        <source>Отображение</source>
        <translation type="unfinished">Display</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="141"/>
        <source>Подписи связей</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="142"/>
        <source>Runtime-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="143"/>
        <source>Validation-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="147"/>
        <source>Автораскладка</source>
        <translation type="unfinished">Auto layout</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="149"/>
        <source>Горизонтальный интервал</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="150"/>
        <source>Вертикальный интервал</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="154"/>
        <source>Обязательные ноды</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="156"/>
        <source>Защита</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/workspace_settings_dialog.py" line="164"/>
        <source>Рекомендуемый предел рабочей области: примерно половина экрана 1920x1080. Большие существующие графы всё равно могут расширять поле, чтобы контент не обрезался.</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>MethodFlowSnippetDialog</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="31"/>
        <source>Вставить фрагмент потока методов</source>
        <translation>Insert method flow snippet</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="54"/>
        <source>Поиск</source>
        <translation>Search</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="56"/>
        <source>Введите название, категорию или ключевое слово</source>
        <translation>Enter a name, category, or keyword</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="116"/>
        <source>Категория: {category}</source>
        <translation>Category: {category}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="118"/>
        <source>Повышено в списке, потому что вы недавно использовали этот фрагмент.</source>
        <translation>Promoted because you recently used this snippet.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="119"/>
        <source>Без описания.</source>
        <translation>No description.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/snippet_dialog.py" line="127"/>
        <source>{count} видно</source>
        <translation>{count} visible</translation>
    </message>
</context>
<context>
    <name>MethodParamsEditor</name>
    <message>
        <location filename="../screen_selector/cv/methods/core/params_editor.py" line="183"/>
        <source>Режим не выбран</source>
        <translation>Mode not selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/params_editor.py" line="186"/>
        <source>Нет параметров</source>
        <translation>No parameters</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/params_editor.py" line="239"/>
        <source>Неподдерживаемый тип</source>
        <translation>Unsupported type</translation>
    </message>
</context>
<context>
    <name>MicrophoneControlWidget</name>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="93"/>
        <source>Устройство ввода</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="98"/>
        <source>Микрофон:</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="102"/>
        <source>Обновить</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="109"/>
        <source>Управление записью</source>
        <translation type="unfinished">Recording control</translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="114"/>
        <source>Громкость:</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="126"/>
        <source>Время записи:</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="128"/>
        <source>00:00.0</source>
        <translation>00:00.0</translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="137"/>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="233"/>
        <source>Начать запись</source>
        <translation type="unfinished">Start Recording</translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="141"/>
        <source>Сохранить запись</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="214"/>
        <source>Остановить запись</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="326"/>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="349"/>
        <source>Ошибка</source>
        <translation type="unfinished">Error</translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="327"/>
        <source>Нет доступной записи для сохранения</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="343"/>
        <source>Успех</source>
        <translation type="unfinished">Success</translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="344"/>
        <source>Запись сохранена в:
{file_path}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="350"/>
        <source>Не удалось сохранить запись: {e}</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>MicrophoneControlWindow</name>
    <message>
        <location filename="../voice_control/microphone/qt_mic_gui.py" line="362"/>
        <source>Управление микрофоном</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>ModelLoadingDialog</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="32"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="54"/>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="54"/>
        <source>Загрузка модели Vosk</source>
        <translation>Loading Vosk model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="47"/>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="66"/>
        <source>Загрузка модели: {os.path.basename(self.model_path)}</source>
        <translation>Loading model: {os.path.basename(self.model_path)}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="48"/>
        <source>Имя загружаемой модели</source>
        <translation>Model name being loaded</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="59"/>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="78"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="60"/>
        <source>Отменить загрузку модели</source>
        <translation>Cancel model loading</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_model_loader.py" line="93"/>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="203"/>
        <source>Ошибка загрузки модели</source>
        <translation>Model loading error</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="73"/>
        <source>Оценка времени загрузки...</source>
        <translation>Estimating load time...</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="107"/>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="143"/>
        <source>Оставшееся время: ~{:.0f} c</source>
        <translation>Remaining time: ~{:.0f} s</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="139"/>
        <source>Оставшееся время: ~{} мин</source>
        <translation>Remaining time: ~{} min</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="185"/>
        <source>Загрузка завершена за {:.1f} c</source>
        <translation>Loaded in {:.1f} s</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/vosk_model_loader.py" line="199"/>
        <source>Загрузка прервана ({} c)</source>
        <translation>Load interrupted ({} s)</translation>
    </message>
</context>
<context>
    <name>ModelSettingsGroup</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="37"/>
        <source>Настройки Vosk</source>
        <translation>Vosk settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="48"/>
        <source>Укажите путь к модели Vosk</source>
        <translation>Specify the Vosk model path</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="53"/>
        <source>Выбрать папку с моделью Vosk</source>
        <translation>Select the Vosk model folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="63"/>
        <source>Путь к модели:</source>
        <translation>Model path:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="69"/>
        <source>Пакетный (Batch)</source>
        <translation>Batch</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="70"/>
        <source>Потоковый (Streaming)</source>
        <translation>Streaming</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="76"/>
        <source>Выберите режим работы распознавания.
Потоковый режим позволяет получать результаты в реальном времени.</source>
        <translation>Choose the recognition mode.
Streaming mode lets you receive results in real time.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="77"/>
        <source>Режим работы:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="87"/>
        <source>Убедитесь, что выбранная частота дискретизации соответствует модели Vosk.</source>
        <translation>Make sure the selected sample rate matches the Vosk model.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="88"/>
        <source>Частота дискретизации (Гц):</source>
        <translation>Sample rate (Hz):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="94"/>
        <source>Проверить модель</source>
        <translation>Check model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="98"/>
        <source>Проверить корректность модели и возможность её загрузки.</source>
        <translation>Check the model integrity and whether it can be loaded.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="101"/>
        <source>Открыть папку моделей</source>
        <translation>Open models folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="105"/>
        <source>Открыть папку со скачанными моделями в проводнике</source>
        <translation>Open the folder with downloaded models in File Explorer</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="125"/>
        <source>Выберите папку с моделью Vosk</source>
        <translation>Select the Vosk model folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="150"/>
        <source>Модель найдена</source>
        <translation>Model found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="156"/>
        <source>Папка существует, но файлы модели не найдены</source>
        <translation>Folder exists, but model files were not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="160"/>
        <source>Путь не существует</source>
        <translation>Path does not exist</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/model_settings_group.py" line="175"/>
        <source>Авто (определить по модели)</source>
        <translation>Auto (detect from model)</translation>
    </message>
</context>
<context>
    <name>ModernCaptureDemo</name>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="79"/>
        <source>Современный захват экрана</source>
        <translation>Modern screen capture</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="101"/>
        <source>Информация о системе</source>
        <translation>System information</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="110"/>
        <source>Платформа: {sys_info[&apos;platform&apos;]}</source>
        <translation>Platform: {sys_info[&apos;platform&apos;]}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="115"/>
        <source>CPU: {sys_info[&apos;cpu_count&apos;]} ядер</source>
        <translation>CPU: {sys_info[&apos;cpu_count&apos;]} cores</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="122"/>
        <source>Память: {sys_info[&apos;memory_gb&apos;]:.1f} GB</source>
        <translation>Memory: {sys_info[&apos;memory_gb&apos;]:.1f} GB</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="144"/>
        <source>Настройки захвата</source>
        <translation>Capture settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="155"/>
        <source>Кодек:</source>
        <translation>Codec:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="161"/>
        <source>Качество:</source>
        <translation>Quality:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="168"/>
        <source>Монитор:</source>
        <translation>Monitor:</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="170"/>
        <source>Основной</source>
        <translation>Primary</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="174"/>
        <source>Автоуправление памятью</source>
        <translation>Automatic memory management</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="179"/>
        <source>Применить настройки</source>
        <translation>Apply settings</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="187"/>
        <source>Управление записью</source>
        <translation>Recording control</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="190"/>
        <source>Начать запись</source>
        <translation>Start Recording</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="194"/>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="416"/>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="426"/>
        <source>Пауза</source>
        <translation>Pause</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="199"/>
        <source>Остановить</source>
        <translation>Stop</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="213"/>
        <source>Производительность</source>
        <translation>Performance</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="217"/>
        <source>Память: 0%</source>
        <translation>Memory: 0%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="219"/>
        <source>Кадры: 0</source>
        <translation>Frames: 0</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="220"/>
        <source>Потери: 0%</source>
        <translation>Loss: 0%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="236"/>
        <source>Лог событий</source>
        <translation>Event log</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="245"/>
        <source>Очистить лог</source>
        <translation>Clear log</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="301"/>
        <source>Монитор {i+1}</source>
        <translation>Monitor {i+1}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="387"/>
        <source>Память: {memory_percent:.1f}%</source>
        <translation>Memory: {memory_percent:.1f}%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="394"/>
        <source>Кадры: {total_frames}</source>
        <translation>Frames: {total_frames}</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="397"/>
        <source>Потери: {drop_rate:.1f}%</source>
        <translation>Loss: {drop_rate:.1f}%</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/ffv1/dxcam_pyav_capture/example_usage.py" line="421"/>
        <source>Возобновить</source>
        <translation>Resume</translation>
    </message>
</context>
<context>
    <name>OmniParserModelsTab</name>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="69"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="577"/>
        <source>О модуле OmniParser</source>
        <translation>About OmniParser</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="78"/>
        <source>OmniParser V2 — модуль от Microsoft для детекции UI элементов на скриншотах.
Определяет кнопки, иконки, поля ввода и другие интерактивные элементы.
Поддерживает генерацию текстовых описаний (captioning).</source>
        <translation>OmniParser V2 ? a Microsoft module for detecting UI elements in screenshots.
It detects buttons, icons, input fields and other interactive elements.
It supports text caption generation (captioning).</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="84"/>
        <source>Документация:</source>
        <translation>Documentation:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="96"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="578"/>
        <source>Основные настройки</source>
        <translation>Main settings</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="100"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="582"/>
        <source>Директория для моделей:</source>
        <translation>Models directory:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="102"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="583"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="109"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="584"/>
        <source>Использовать GPU:</source>
        <translation>Use GPU:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="113"/>
        <source>Использовать CUDA для ускорения инференса (требуется NVIDIA GPU)</source>
        <translation>Use CUDA to accelerate inference (requires NVIDIA GPU)</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="121"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="579"/>
        <source>Модели OmniParser</source>
        <translation>OmniParser models</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="128"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="598"/>
        <source>Модель</source>
        <translation>Model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="129"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="599"/>
        <source>Версия</source>
        <translation>Version</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="130"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="600"/>
        <source>Размер</source>
        <translation>Size</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="131"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="601"/>
        <source>RAM</source>
        <translation>RAM</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="132"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="602"/>
        <source>Статус</source>
        <translation>Status</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="158"/>
        <source>Загрузка: %p%</source>
        <translation>Loading: %p%</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="167"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="594"/>
        <source>Выделите одну или несколько моделей в таблице и нажмите «Скачать выбранные»</source>
        <translation>Select one or more models in the table and click &apos;Download selected&apos;</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="173"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="588"/>
        <source>⬇ Скачать выбранные</source>
        <translation>? Download selected</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="176"/>
        <source>Загрузить одну или несколько выбранных моделей</source>
        <translation>Download one or more selected models</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="178"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="589"/>
        <source>🗑 Удалить</source>
        <translation>?? Delete</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="179"/>
        <source>Удалить выбранную модель с диска</source>
        <translation>Delete selected model from disk</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="181"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="590"/>
        <source>🔄 Обновить</source>
        <translation>?? Refresh</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="184"/>
        <source>Перепроверить наличие моделей на диске</source>
        <translation>Re-check model presence on disk</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="191"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="591"/>
        <source>📂 Открыть папку моделей</source>
        <translation>?? Open models folder</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="194"/>
        <source>Открыть папку с моделями в проводнике</source>
        <translation>Open the folder with models in File Explorer</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="207"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="580"/>
        <source>Системная информация</source>
        <translation>System information</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="211"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="585"/>
        <source>CUDA доступна:</source>
        <translation>CUDA available:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="220"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="586"/>
        <source>PyTorch:</source>
        <translation>PyTorch:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="284"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="298"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="377"/>
        <source>✅ Загружена</source>
        <translation>? Loaded</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="285"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="299"/>
        <source>⬇ Не загружена</source>
        <translation>? Not loaded</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="302"/>
        <source>Статус моделей обновлён</source>
        <translation>Model status updated</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="308"/>
        <source>Выберите директорию для моделей</source>
        <translation>Select models directory</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="323"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="431"/>
        <source>Выберите модель</source>
        <translation>Select model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="324"/>
        <source>Выберите модель из списка для загрузки</source>
        <translation>Select a model from the list to download</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="345"/>
        <source>Загрузка в процессе</source>
        <translation>Download in progress</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="346"/>
        <source>Дождитесь завершения текущей загрузки</source>
        <translation>Wait for the current download to finish</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="352"/>
        <source>Подготовка к загрузке...</source>
        <translation>Preparing download...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="359"/>
        <source>Загрузка {mk}...</source>
        <translation>Downloading {mk}...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="380"/>
        <source>❌ Ошибка</source>
        <translation>? Error</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="389"/>
        <source>Загрузка завершена!</source>
        <translation>Download complete!</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="401"/>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="407"/>
        <source>Загрузка завершена</source>
        <translation>Download finished</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="402"/>
        <source>Успешно загружено моделей: {success_count}</source>
        <translation>Successfully downloaded models: {success_count}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="408"/>
        <source>Загружено: {success_count}, ошибок: {fail_count}</source>
        <translation>Downloaded: {success_count}, errors: {fail_count}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="419"/>
        <source>Ошибка загрузки</source>
        <translation>Download error</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="420"/>
        <source>Произошла ошибка при загрузке:
{error_msg}</source>
        <translation>An error occurred while downloading:
{error_msg}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="432"/>
        <source>Выберите модель из списка для удаления</source>
        <translation>Select a model from the list to delete</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="438"/>
        <source>Подтверждение удаления</source>
        <translation>Delete confirmation</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="439"/>
        <source>Вы уверены, что хотите удалить выбранные модели?</source>
        <translation>Are you sure you want to delete the selected models?</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="459"/>
        <source>Удаление завершено</source>
        <translation>Deletion complete</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="460"/>
        <source>Удалено моделей: {deleted}</source>
        <translation>Deleted models: {deleted}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="503"/>
        <source>Файл не найден</source>
        <translation>File not found</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/omniparser_models_tab.py" line="504"/>
        <source>Файл документации не найден:
{doc_path}</source>
        <translation>Documentation file not found:
{doc_path}</translation>
    </message>
</context>
<context>
    <name>PipelineEditor</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="76"/>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="85"/>
        <source>Сохранить пресет</source>
        <translation>Save preset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="77"/>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="134"/>
        <source>Удалить</source>
        <translation>Delete</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="78"/>
        <source>Экспорт</source>
        <translation>Export</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="79"/>
        <source>Импорт</source>
        <translation>Import</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="86"/>
        <source>Удалить пресет</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="87"/>
        <source>Экспорт пресетов</source>
        <translation type="unfinished">Export presets</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="88"/>
        <source>Импорт пресетов</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="92"/>
        <source>Пресеты пайплайна</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="120"/>
        <source>Авто применять автоподбор</source>
        <translation>Auto-apply tuning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="122"/>
        <source>Применять на лету</source>
        <translation>Apply live</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="125"/>
        <source>Применить</source>
        <translation>Apply</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="133"/>
        <source>Добавить шаг</source>
        <translation>Add step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="135"/>
        <source>↑</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="136"/>
        <source>↓</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="171"/>
        <source>LLM</source>
        <translation>LLM</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="323"/>
        <source>Текущий</source>
        <translation type="unfinished">Current</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="324"/>
        <source>Пресеты пайплайна: {name}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="431"/>
        <source>Изображение -&gt; Маска</source>
        <translation>Image -&gt; Mask</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="432"/>
        <source>Изображение -&gt; Контуры</source>
        <translation>Image -&gt; Contours</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="433"/>
        <source>Изображение -&gt; Детекции</source>
        <translation>Image -&gt; Detections</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="434"/>
        <source>Изображение -&gt; Элементы</source>
        <translation>Image -&gt; Elements</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="435"/>
        <source>Изображение -&gt; Текст</source>
        <translation>Image -&gt; Text</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="436"/>
        <source>Point Prompt</source>
        <translation>Point Prompt</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="437"/>
        <source>Маска -&gt; Маска</source>
        <translation>Mask -&gt; Mask</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="438"/>
        <source>Маска -&gt; Контуры</source>
        <translation>Mask -&gt; Contours</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="439"/>
        <source>Общие</source>
        <translation>General</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="441"/>
        <source>Прочее</source>
        <translation>Misc</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_widget.py" line="680"/>
        <source>Несовместимо с выходами выбранного шага</source>
        <translation>Incompatible with the outputs of the selected step</translation>
    </message>
</context>
<context>
    <name>PipelineMethodFlowSettingsTab</name>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="56"/>
        <source>Настройки расширенного редактора CV method-flow. Они управляют канвой графа методов, рабочей областью и защитой обязательных нод.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="70"/>
        <source>Привязывать узлы к сетке</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="76"/>
        <source>Показывать миникарту</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="86"/>
        <source>Показывать подписи связей</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="87"/>
        <source>Показывать runtime-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="88"/>
        <source>Показывать validation-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="99"/>
        <source>Защищать обязательные ноды Input Image и Result Output</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="105"/>
        <source>Рабочая область</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="107"/>
        <source>Ширина</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="108"/>
        <source>Высота</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="114"/>
        <source>Сетка</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="116"/>
        <source>Привязка к сетке</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="117"/>
        <source>Размер сетки</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="123"/>
        <source>Миникарта</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="125"/>
        <source>Видимость</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="126"/>
        <source>Ширина миникарты</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="127"/>
        <source>Высота миникарты</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="133"/>
        <source>Отображение</source>
        <translation type="unfinished">Display</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="135"/>
        <source>Подписи связей</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="136"/>
        <source>Runtime-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="137"/>
        <source>Validation-бейджи</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="143"/>
        <source>Автораскладка</source>
        <translation type="unfinished">Auto layout</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="145"/>
        <source>Горизонтальный интервал</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="146"/>
        <source>Вертикальный интервал</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="151"/>
        <source>Обязательные ноды</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="160"/>
        <source>Когда защита включена, Input Image и Result Output автоматически добавляются в граф, остаются включёнными и не удаляются.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/pipeline_settings_tab.py" line="170"/>
        <source>Эти параметры сохраняются глобально и используются при открытии расширенного редактора method-flow.</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>ProcessingProgressWidget</name>
    <message>
        <location filename="../screen_selector/cv/async_ops/progress_widget.py" line="57"/>
        <source>Отменить обработку</source>
        <translation>Cancel processing</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/async_ops/progress_widget.py" line="67"/>
        <source>Отмена...</source>
        <translation>Canceling...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/async_ops/progress_widget.py" line="89"/>
        <source>Обработка...</source>
        <translation>Processing...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/async_ops/progress_widget.py" line="116"/>
        <source>✓ Готово</source>
        <translation>? Done</translation>
    </message>
</context>
<context>
    <name>PunctuationModelLoadingDialog</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="31"/>
        <source>Загрузка модели пунктуации</source>
        <translation>Punctuation model loading</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="44"/>
        <source>🔤 Загрузка модели восстановления пунктуации</source>
        <translation>?? Loading punctuation restoration model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="54"/>
        <source>Модель: {model_name}</source>
        <translation>Model: {model_name}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="55"/>
        <source>Имя загружаемой модели пунктуации</source>
        <translation>Name of the punctuation model being loaded</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="59"/>
        <source>Инициализация...</source>
        <translation>Initializing...</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="68"/>
        <source>Загрузка модели пунктуации (~1.5 GB RAM)</source>
        <translation>Loading punctuation model (~1.5 GB RAM)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="73"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="74"/>
        <source>Отменить загрузку модели</source>
        <translation>Cancel model loading</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="114"/>
        <source>Ошибка загрузки модели пунктуации</source>
        <translation>Punctuation model loading error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/punctuation_model_loader.py" line="115"/>
        <source>Не удалось загрузить модель пунктуации:
{error_message}</source>
        <translation>Failed to load punctuation model:
{error_message}</translation>
    </message>
</context>
<context>
    <name>PunctuationSettingsGroup</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="40"/>
        <source>Восстановление пунктуации (опционально)</source>
        <translation>Punctuation restoration (optional)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="49"/>
        <source>Включить восстановление пунктуации и регистра</source>
        <translation>Enable punctuation and case restoration</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="55"/>
        <source>Добавляет знаки препинания и заглавные буквы к распознанному тексту.
Модель загружается автоматически из HuggingFace Hub при первом использовании.</source>
        <translation>Adds punctuation and capital letters to recognized text.
The model is automatically downloaded from HuggingFace Hub on first use.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="67"/>
        <source>Опционально: путь к локальной модели</source>
        <translation>Optional: local model path</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="82"/>
        <source>Локальная модель:</source>
        <translation>Local model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="94"/>
        <source>Использовать</source>
        <translation>Use</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="101"/>
        <source>Скачать модель пунктуации для русского (~600 MB)</source>
        <translation>Download punctuation model for Russian (~600 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="109"/>
        <source>Скачать модель пунктуации для английского (~500 MB)</source>
        <translation>Download punctuation model for English (~500 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="117"/>
        <source>Скачать модель пунктуации для немецкого (~500 MB)</source>
        <translation>Download punctuation model for German (~500 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="123"/>
        <source>Обновить список моделей пунктуации</source>
        <translation>Refresh punctuation model list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="126"/>
        <source>(~1.5 GB на все модели)</source>
        <translation>(~1.5 GB for all models)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="158"/>
        <source>&lt;b&gt;Требуемые зависимости:&lt;/b&gt;&lt;br&gt;&lt;code&gt;pip install transformers torch --index-url https://download.pytorch.org/whl/cpu&lt;/code&gt;&lt;br&gt;&lt;span style=&apos;color: gray; font-size: 10px;&apos;&gt;Размер: ~1.2 GB. Для работы также требуется ~1.5 GB RAM.&lt;/span&gt;</source>
        <translation>&lt;b&gt;Required dependencies:&lt;/b&gt;&lt;br&gt;&lt;code&gt;pip install transformers torch --index-url https://download.pytorch.org/whl/cpu&lt;/code&gt;&lt;br&gt;&lt;span style=&apos;color: gray; font-size: 10px;&apos;&gt;Size: ~1.2 GB. Also requires ~1.5 GB RAM.&lt;/span&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="180"/>
        <source>Выберите папку с моделью пунктуации</source>
        <translation>Select the punctuation model folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="210"/>
        <source>Модель найдена</source>
        <translation>Model found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="216"/>
        <source>Папка существует, но checkpoint не найден</source>
        <translation>Folder exists, but checkpoint was not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py" line="220"/>
        <source>Путь не существует</source>
        <translation>Path does not exist</translation>
    </message>
</context>
<context>
    <name>QuickAddNodeDialog</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="33"/>
        <source>Быстро добавить узел</source>
        <translation>Quick add node</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="70"/>
        <source>Поиск</source>
        <translation>Search</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="72"/>
        <source>Введите название узла, категорию или тип шага</source>
        <translation>Enter a node name, category, or step type</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="79"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="181"/>
        <source>В избранное / из избранного</source>
        <translation>Favorite / remove from favorites</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="157"/>
        <source>Тип узла в избранном.
</source>
        <translation>Favorited node type.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="159"/>
        <source>Рекомендуемое исправление или следующий шаг.
</source>
        <translation>Recommended fix or next step.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="161"/>
        <source>Недавно использовалось.
</source>
        <translation>Recently used.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="163"/>
        <source>Категория: {category}
</source>
        <translation>Category: {category}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="167"/>
        <source>Дополнительных runtime-подсказок нет.</source>
        <translation>No additional runtime hints.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="173"/>
        <source>{count} видно</source>
        <translation>{count} visible</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="187"/>
        <source>Убрать из избранного</source>
        <translation>Remove from favorites</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/quick_add_dialog.py" line="188"/>
        <source>Добавить в избранное</source>
        <translation>Add to favorites</translation>
    </message>
</context>
<context>
    <name>RecognitionTab</name>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="83"/>
        <source>Голосовой ввод</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="84"/>
        <source>Результаты распознавания</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="87"/>
        <source>Здесь будут отображаться результаты распознавания...</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="88"/>
        <source>Очистить</source>
        <translation type="unfinished">Clear</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="89"/>
        <source>Сохранить</source>
        <translation type="unfinished">Save</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="207"/>
        <location filename="../voice_control/ui/recognition_tab.py" line="358"/>
        <location filename="../voice_control/ui/recognition_tab.py" line="392"/>
        <source>Ошибка</source>
        <translation type="unfinished">Error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="208"/>
        <source>Сначала настройте API-ключ и параметры распознавания</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="359"/>
        <source>Нет результатов для сохранения</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="371"/>
        <source>Сохранить результаты</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="373"/>
        <source>Текстовые файлы (*.txt)</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="384"/>
        <source>Успех</source>
        <translation type="unfinished">Success</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="385"/>
        <source>{self.tr(&apos;Результаты сохранены в&apos;)}:
{file_path}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognition_tab.py" line="393"/>
        <source>{self.tr(&apos;Ошибка при сохранении результатов&apos;)}: {e}</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>SamModelsTab</name>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="95"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="444"/>
        <source>Хранилище моделей</source>
        <translation>Model storage</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="100"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="446"/>
        <source>Папка моделей SAM:</source>
        <translation>SAM model folder:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="103"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="134"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="447"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="451"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="108"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="448"/>
        <source>SAM по умолчанию:</source>
        <translation>Default SAM:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="114"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="449"/>
        <source>Автозагрузка при выборе SAM режима</source>
        <translation>Auto-load when SAM mode is selected</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="121"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="445"/>
        <source>Модели SAM</source>
        <translation>SAM models</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="131"/>
        <source>Файл модели:</source>
        <translation>Model file:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="135"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="452"/>
        <source>Загрузить</source>
        <translation>Load</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="136"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="453"/>
        <source>Удалить</source>
        <translation>Delete</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="144"/>
        <source>Статус:</source>
        <translation>Status:</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="146"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="454"/>
        <source>Проверить загрузку</source>
        <translation>Check load status</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="272"/>
        <source>✅ найден ({size_mb:.1f} MB)</source>
        <translation>? found ({size_mb:.1f} MB)</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="274"/>
        <source>❌ не найден</source>
        <translation>? not found</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="276"/>
        <source>⚠️ ошибка: {e}</source>
        <translation>?? error: {e}</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="280"/>
        <source>Выберите папку моделей SAM</source>
        <translation>Select the SAM model folder</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="290"/>
        <source>Выберите файл модели</source>
        <translation>Select the model file</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="303"/>
        <source>Импорт модели</source>
        <translation>Import model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="304"/>
        <source>Скопировать файл в папку моделей SAM?</source>
        <translation>Copy the file into the SAM model folder?</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="312"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="401"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="430"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="322"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="335"/>
        <source>Загрузка модели</source>
        <translation>Loading model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="323"/>
        <source>Другая загрузка уже выполняется</source>
        <translation>Another load is already in progress</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="329"/>
        <source>Загрузка {model_name}...</source>
        <translation>Loading {model_name}...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="330"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="408"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="359"/>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="425"/>
        <source>Готово</source>
        <translation>Done</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="360"/>
        <source>Модель загружена</source>
        <translation>Model loaded</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="364"/>
        <source>Ошибка загрузки модели</source>
        <translation>Model loading error</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="389"/>
        <source>Удаление модели</source>
        <translation>Deleting model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="390"/>
        <source>Удалить файл модели?</source>
        <translation>Delete the model file?</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="407"/>
        <source>Проверка {model_name}...</source>
        <translation>Checking {model_name}...</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="413"/>
        <source>Проверка модели</source>
        <translation>Checking model</translation>
    </message>
    <message>
        <location filename="../gui/cv_settings_tab/models_tab.py" line="426"/>
        <source>Модель загружена и готова</source>
        <translation>Model loaded and ready</translation>
    </message>
</context>
<context>
    <name>ScreenCaptureView</name>
    <message>
        <location filename="../screen_selector/capture/view.py" line="143"/>
        <source>Экспорт завершен</source>
        <translation>Export complete</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/view.py" line="144"/>
        <source>Файл сохранен: {file_path}</source>
        <translation>File saved: {file_path}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/view.py" line="157"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/view.py" line="165"/>
        <source>Предупреждение</source>
        <translation>Warning</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/view.py" line="173"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/view.py" line="197"/>
        <source>Не удалось открыть расширенные настройки: {error}</source>
        <translation>Failed to open advanced settings: {error}</translation>
    </message>
</context>
<context>
    <name>ScreenSelectorTrayApp</name>
    <message>
        <location filename="../screen_selector/tray/app.py" line="78"/>
        <location filename="../screen_selector/tray/app.py" line="475"/>
        <source>Выделение элементов на экране</source>
        <translation>Highlighting elements on screen</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="87"/>
        <location filename="../screen_selector/tray/app.py" line="451"/>
        <source>Выделить элементы на экране</source>
        <translation>Select elements on screen</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="91"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="95"/>
        <location filename="../screen_selector/tray/app.py" line="452"/>
        <source>Настройки выбора элементов</source>
        <translation>Element selection settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="99"/>
        <location filename="../screen_selector/tray/app.py" line="356"/>
        <location filename="../screen_selector/tray/app.py" line="453"/>
        <source>Настройки горячих клавиш</source>
        <translation>Hotkey settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="103"/>
        <location filename="../screen_selector/tray/app.py" line="454"/>
        <source>Проверить работу горячих клавиш</source>
        <translation>Check hotkey functionality</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="107"/>
        <location filename="../screen_selector/tray/app.py" line="455"/>
        <source>Голосовой интерфейс</source>
        <translation>Voice interface</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="113"/>
        <location filename="../screen_selector/tray/app.py" line="456"/>
        <source>Запись/Пауза (Ctrl+Alt+R)</source>
        <translation>Record/Pause (Ctrl+Alt+R)</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="122"/>
        <location filename="../screen_selector/tray/app.py" line="469"/>
        <location filename="../screen_selector/tray/app.py" line="472"/>
        <source>Выбор языка</source>
        <translation>Language selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="127"/>
        <location filename="../screen_selector/tray/app.py" line="457"/>
        <source>Выход</source>
        <translation>Exit</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="157"/>
        <source>Приложение запущено</source>
        <translation>Application launched</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="160"/>
        <source>Screen Selector готов к работе в системном трее.
Горячие клавиши:
{} - Выделение элементов
{} - Запись/Пауза
{} - Настройки</source>
        <translation>Screen Selector is ready to work in the system tray.
Hotkeys:
{} - Select elements
{} - Record/Pause
{} - Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="221"/>
        <source>Проверка горячих клавиш</source>
        <translation>Hotkey check</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="222"/>
        <source>Горячая клавиша: {}</source>
        <translation>Hotkey: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="263"/>
        <source>Ошибка VoiceRecognitionWindow</source>
        <translation>VoiceRecognitionWindow Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="264"/>
        <source>Не удалось запустить окно VoiceRecognitionWindow: {}</source>
        <translation>Failed to launch VoiceRecognitionWindow: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="320"/>
        <source>Настройки сохранены</source>
        <translation>Settings saved</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="321"/>
        <source>Настройки выбора элементов успешно применены</source>
        <translation>Element selection settings applied successfully</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="328"/>
        <source>Ошибка настроек</source>
        <translation>Settings error</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="329"/>
        <source>Не удалось открыть настройки выбора элементов: {}</source>
        <translation>Failed to open element selection settings: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="359"/>
        <source>Горячая клавиша для выделения элементов изменена на {}</source>
        <translation>Hotkey for element selection changed to {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="366"/>
        <source>Проблема с горячими клавишами</source>
        <translation>Hotkey issue</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="369"/>
        <source>Не удалось зарегистрировать горячую клавишу {}. Возможно, она уже используется другим приложением.</source>
        <translation>Failed to register hotkey {}. It may already be in use by another application.</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="380"/>
        <source>Открытие главного окна</source>
        <translation>Opening main window</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="381"/>
        <source>Сначала откроется главное окно для управления записью</source>
        <translation>The main window for recording control will open first</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="402"/>
        <source>Запись возобновлена</source>
        <translation>Recording resumed</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="403"/>
        <source>Захват экрана продолжен</source>
        <translation>Screen capture resumed</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="410"/>
        <source>Запись приостановлена</source>
        <translation>Recording paused</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="411"/>
        <source>Захват экрана поставлен на паузу</source>
        <translation>Screen capture paused</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="418"/>
        <source>Запись начата</source>
        <translation>Recording started</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="419"/>
        <source>Начат захват экрана</source>
        <translation>Screen capture started</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="423"/>
        <location filename="../screen_selector/tray/app.py" line="429"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="424"/>
        <source>Виджет записи не найден</source>
        <translation>Recording widget not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/tray/app.py" line="430"/>
        <source>Не удалось переключить запись: {}</source>
        <translation>Failed to toggle recording: {}</translation>
    </message>
</context>
<context>
    <name>ScreenshotService</name>
    <message>
        <location filename="../screen_selector/selector/application/screenshot_service.py" line="51"/>
        <source>Ошибка создания директории</source>
        <translation>Error creating directory</translation>
    </message>
</context>
<context>
    <name>SelectionSettingsTab</name>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="63"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="556"/>
        <source>Запуск</source>
        <translation>Launch</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="70"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="564"/>
        <source>Запускать Screen selectors</source>
        <translation>Launch Screen selectors</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="76"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="557"/>
        <source>Минимальные размеры выделения</source>
        <translation>Minimum selection sizes</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="82"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="565"/>
        <source>Минимальный размер (W×H):</source>
        <translation>Minimum size (W×H):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="107"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="558"/>
        <source>Затемнение фона</source>
        <translation>Background dimming</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="113"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="566"/>
        <source>Степень затемнения:</source>
        <translation>Dimming level:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="133"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="569"/>
        <source>0% - без затемнения, 100% - полностью темный</source>
        <translation>0% - no dimming, 100% - completely dark</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="140"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="559"/>
        <source>Стиль выделения</source>
        <translation>Selection style</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="147"/>
        <source>Фиксированная толщина (в пикселах экрана)</source>
        <translation>Fixed thickness (in screen pixels)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="151"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="570"/>
        <source>Толщина обычной рамки:</source>
        <translation>Normal border thickness:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="157"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="571"/>
        <source>Толщина рамки выбранного:</source>
        <translation>Selected border thickness:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="163"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="572"/>
        <source>Толщина пунктирной рамки:</source>
        <translation>Dashed border thickness:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="169"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="573"/>
        <source>Толщина ребра:</source>
        <translation>Edge thickness:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="176"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="574"/>
        <source>Коэф. длины штриха:</source>
        <translation>Dash length factor:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="181"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="575"/>
        <source>Коэф. промежутка:</source>
        <translation>Gap factor:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="188"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="576"/>
        <source>Цвет обычной рамки:</source>
        <translation>Normal border color:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="190"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="201"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="212"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="223"/>
        <source>Выбрать</source>
        <translation>Select</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="199"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="577"/>
        <source>Цвет рамки выбранного:</source>
        <translation>Selected border color:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="210"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="578"/>
        <source>Цвет пунктирной рамки:</source>
        <translation>Dashed border color:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="221"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="579"/>
        <source>Цвет ребра:</source>
        <translation>Edge color:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="235"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="560"/>
        <source>Геометрия</source>
        <translation>Geometry</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="241"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="580"/>
        <source>Размер ручек вершин (px):</source>
        <translation>Vertex handle size (px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="248"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="581"/>
        <source>Ширина хит-теста пути (px):</source>
        <translation>Path hit-test width (px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="255"/>
        <source>Упрощение пути (толеранс, px):</source>
        <translation>Path simplification (tolerance, px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="262"/>
        <source>Радиус примагничивания (px):</source>
        <translation>Snapping radius (px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="269"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="582"/>
        <source>Автозамыкать полигон</source>
        <translation>Auto-close polygon</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="275"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="585"/>
        <source>Авто-назначение родителя при вложенности</source>
        <translation>Auto-assign parent on nesting</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="279"/>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="586"/>
        <source>Всегда замыкать лассo</source>
        <translation>Always close lasso</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="329"/>
        <source>Связать ширину и высоту</source>
        <translation>Link width and height</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="332"/>
        <source>Развязать ширину и высоту</source>
        <translation>Unlink width and height</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="351"/>
        <source>Выбор цвета</source>
        <translation>Color selection</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="587"/>
        <source>Минимальная ширина выделения</source>
        <translation>Minimum selection width</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="588"/>
        <source>Минимальная высота выделения</source>
        <translation>Minimum selection height</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="589"/>
        <source>Связать/развязать ширину и высоту</source>
        <translation>Link/unlink width and height</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="590"/>
        <source>Процент затемнения фона</source>
        <translation>Background dimming percentage</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="593"/>
        <source>Не масштабировать толщину рамки</source>
        <translation>Do not scale border thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="594"/>
        <source>Толщина обычной рамки</source>
        <translation>Normal border thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="595"/>
        <source>Толщина рамки выбранного</source>
        <translation>Selected border thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="596"/>
        <source>Толщина пунктирной рамки</source>
        <translation>Dashed border thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="597"/>
        <source>Толщина ребра</source>
        <translation>Edge thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="598"/>
        <source>Длина штриха (коэффициент)</source>
        <translation>Dash length (factor)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="601"/>
        <source>Промежуток между штрихами (коэффициент)</source>
        <translation>Dash gap (factor)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="602"/>
        <source>HEX цвет обычной рамки</source>
        <translation>HEX color (normal border)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="603"/>
        <source>HEX цвет рамки выбранного</source>
        <translation>HEX color (selected border)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="604"/>
        <source>HEX цвет пунктирной рамки</source>
        <translation>HEX color (dashed border)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="605"/>
        <source>HEX цвет ребра</source>
        <translation>HEX color (edge)</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="606"/>
        <source>Размер ручек вершин</source>
        <translation>Vertex handle size</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="607"/>
        <source>Ширина хит-теста пути</source>
        <translation>Path hit-test width</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="608"/>
        <source>Допуск упрощения пути</source>
        <translation>Path simplification tolerance</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="609"/>
        <source>Радиус замыкания</source>
        <translation>Closing radius</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/selection_settings_tab.py" line="612"/>
        <source>Запускать окно Screen selectors при старте программы</source>
        <translation>Launch the Screen selectors window when the program starts</translation>
    </message>
</context>
<context>
    <name>SelectorSettingsDialog</name>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="106"/>
        <location filename="../settings_modules/selector_settings_dialog.py" line="291"/>
        <source>Выделение</source>
        <translation>Selection</translation>
    </message>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="248"/>
        <source>Настройки были изменены. Сохранить изменения?</source>
        <translation>Settings have been changed. Save changes?</translation>
    </message>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="247"/>
        <source>Сохранение настроек</source>
        <translation>Saving settings</translation>
    </message>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="115"/>
        <location filename="../settings_modules/selector_settings_dialog.py" line="292"/>
        <source>Интерфейс</source>
        <translation>Interface</translation>
    </message>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="124"/>
        <location filename="../settings_modules/selector_settings_dialog.py" line="293"/>
        <source>Файлы и форматы</source>
        <translation>Files and formats</translation>
    </message>
    <message>
        <location filename="../settings_modules/selector_settings_dialog.py" line="58"/>
        <location filename="../settings_modules/selector_settings_dialog.py" line="286"/>
        <source>Настройки выбора элементов</source>
        <translation>Element selection settings</translation>
    </message>
</context>
<context>
    <name>SelectorSettingsWidget</name>
    <message>
        <location filename="../gui/main_window.py" line="120"/>
        <location filename="../gui/main_window.py" line="126"/>
        <source>Выделение</source>
        <translation>Selection</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="121"/>
        <location filename="../gui/main_window.py" line="127"/>
        <source>Интерфейс</source>
        <translation>Interface</translation>
    </message>
    <message>
        <location filename="../gui/main_window.py" line="122"/>
        <location filename="../gui/main_window.py" line="128"/>
        <source>Файлы и форматы</source>
        <translation>Files and formats</translation>
    </message>
</context>
<context>
    <name>SettingsDialog</name>
    <message>
        <location filename="../voice_control/ui/settings_dialog.py" line="19"/>
        <source>Настройки распознавания речи</source>
        <translation>Speech recognition settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_dialog.py" line="24"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
</context>
<context>
    <name>SettingsMenu</name>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="42"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="44"/>
        <source>Режим захвата</source>
        <translation>Capture mode</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="46"/>
        <source>Изображения в RAM</source>
        <translation>Images in RAM</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="47"/>
        <source>Изображения на диск</source>
        <translation>Images to disk</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="50"/>
        <source>Кодирование на диск</source>
        <translation>Encoding to disk</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="67"/>
        <source>Настройки буфера</source>
        <translation>Buffer settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="76"/>
        <source>Расширенные настройки</source>
        <translation>Advanced settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="83"/>
        <source>Экспорт PNG</source>
        <translation>Export PNG</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="86"/>
        <source>Экспорт FFV1</source>
        <translation>Export FFV1</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="91"/>
        <source>Загрузить FFV1</source>
        <translation>Load FFV1</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/menu.py" line="94"/>
        <source>Очистить кадры</source>
        <translation>Clear frames</translation>
    </message>
</context>
<context>
    <name>SettingsTab</name>
    <message>
        <location filename="../gui/settings_tab.py" line="152"/>
        <location filename="../gui/settings_tab.py" line="566"/>
        <source>Директория с изображениями:</source>
        <translation>Images directory:</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="96"/>
        <location filename="../gui/settings_tab.py" line="530"/>
        <source>Настройки языка</source>
        <translation>Language settings</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="77"/>
        <location filename="../gui/settings_tab.py" line="528"/>
        <source>Настройки темы</source>
        <translation>Theme settings</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="79"/>
        <location filename="../gui/settings_tab.py" line="540"/>
        <source>Тема интерфейса:</source>
        <translation>Interface theme:</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="82"/>
        <location filename="../gui/settings_tab.py" line="548"/>
        <source>Системная</source>
        <translation>System</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="82"/>
        <location filename="../gui/settings_tab.py" line="548"/>
        <source>Светлая</source>
        <translation>Light</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="83"/>
        <location filename="../gui/settings_tab.py" line="549"/>
        <source>Темная</source>
        <translation>Dark</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="101"/>
        <location filename="../gui/settings_tab.py" line="553"/>
        <source>Язык интерфейса:</source>
        <translation>Interface language:</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="117"/>
        <location filename="../gui/settings_tab.py" line="532"/>
        <source>Настройки логирования</source>
        <translation>Logging settings</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="131"/>
        <location filename="../gui/settings_tab.py" line="542"/>
        <source>Писать логи в файл (log.txt)</source>
        <translation>Write logs to file (log.txt)</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="148"/>
        <location filename="../gui/settings_tab.py" line="534"/>
        <source>Пути и файлы</source>
        <translation>Paths and Files</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="159"/>
        <location filename="../gui/settings_tab.py" line="570"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="165"/>
        <location filename="../gui/settings_tab.py" line="568"/>
        <source>Уровень уверенности:</source>
        <translation>Confidence level:</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="378"/>
        <source>Текущая версия: {}</source>
        <translation>Current version: {}</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="381"/>
        <source>Канал обновлений: {}</source>
        <translation>Update channel: {}</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="385"/>
        <source>Менеджер обновлений найден: {}</source>
        <translation>Update manager found: {}</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="392"/>
        <source>Менеджер обновлений недоступен для этого запуска</source>
        <translation>Update manager unavailable for this launch</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="394"/>
        <source>не задан</source>
        <translation>not set</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="395"/>
        <source>Репозиторий обновлений: {}</source>
        <translation>Update repository: {}</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="400"/>
        <source>Текущая версия: недоступна</source>
        <translation>Current version unavailable</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="401"/>
        <source>Канал обновлений: недоступен</source>
        <translation>Update channel unavailable</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="404"/>
        <source>Не удалось определить статус менеджера обновлений</source>
        <translation>Could not determine update manager status</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="407"/>
        <source>Репозиторий обновлений: недоступен</source>
        <translation>Update repository unavailable</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="424"/>
        <source>Менеджер обновлений запущен.

Перед применением обновления сохраните настройки и завершите активные операции.</source>
        <translation>Update manager is running.

Before applying an update, save settings and stop active operations.</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="578"/>
        <source>Автоматически проверять обновления при старте</source>
        <translation>Check for updates at startup</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="122"/>
        <location filename="../gui/settings_tab.py" line="564"/>
        <source>Уровень логирования:</source>
        <translation>Logging level:</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="186"/>
        <location filename="../gui/settings_tab.py" line="421"/>
        <location filename="../gui/settings_tab.py" line="428"/>
        <location filename="../gui/settings_tab.py" line="536"/>
        <source>Обновления</source>
        <translation>Updates</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="204"/>
        <location filename="../gui/settings_tab.py" line="574"/>
        <source>Открыть менеджер обновлений</source>
        <translation>Open update manager</translation>
    </message>
    <message>
        <location filename="../gui/settings_tab.py" line="260"/>
        <source>Выберите директорию с изображениями</source>
        <translation>Select images directory</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="66"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="240"/>
        <source>Настройки отправки текста</source>
        <translation>Text sending settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="73"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="131"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="245"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="247"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="352"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="396"/>
        <source> мс</source>
        <translation> ms</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="75"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="354"/>
        <source>Задержка между символами:</source>
        <translation>Delay between characters:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="82"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="254"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="360"/>
        <source>Посимвольный ввод (WM_CHAR)</source>
        <translation>Character-by-character input (WM_CHAR)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="83"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="255"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="361"/>
        <source>Буфер обмена (Ctrl+V)</source>
        <translation>Clipboard (Ctrl+V)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="84"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="256"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="362"/>
        <source>SendMessage API</source>
        <translation>SendMessage API</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="85"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="257"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="363"/>
        <source>PostMessage API</source>
        <translation>PostMessage API</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="90"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="368"/>
        <source>Метод отправки текста:</source>
        <translation>Text sending method:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="96"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="265"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="373"/>
        <source>Восстанавливать содержимое буфера обмена</source>
        <translation>Restore clipboard content</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="101"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="241"/>
        <source>Настройки интерфейса</source>
        <translation>Interface settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="108"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="246"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="380"/>
        <source> сек</source>
        <translation> sec</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="110"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="382"/>
        <source>Задержка перед отправкой по умолчанию:</source>
        <translation>Default delay before sending:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="114"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="266"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="385"/>
        <source>Очищать поле ввода после отправки</source>
        <translation>Clear input field after sending</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="119"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="267"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="389"/>
        <source>Показывать предупреждения</source>
        <translation>Show warnings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="124"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="242"/>
        <source>Настройки мыши</source>
        <translation>Mouse settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="133"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="398"/>
        <source>Длительность клика:</source>
        <translation>Click duration:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="139"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="270"/>
        <source>Сохранить настройки</source>
        <translation>Save settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="143"/>
        <location filename="../ide_interaction/window_commander/ui/settings_tab.py" line="271"/>
        <source>Сбросить к значениям по умолчанию</source>
        <translation>Reset to default values</translation>
    </message>
</context>
<context>
    <name>SettingsTabRecognizer</name>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="62"/>
        <source>Тип распознавателя</source>
        <translation>Recognizer type</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="63"/>
        <source>Yandex SpeechKit</source>
        <translation>Yandex SpeechKit</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="67"/>
        <source>Локальный (Vosk)</source>
        <translation>Local (Vosk)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="70"/>
        <source>Google Cloud Speech-to-Text</source>
        <translation>Google Cloud Speech-to-Text</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="74"/>
        <source>Применить и сохранить настройки</source>
        <translation>Apply and save settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="183"/>
        <location filename="../voice_control/ui/settings_tab.py" line="193"/>
        <location filename="../voice_control/ui/settings_tab.py" line="263"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="184"/>
        <source>Не найден виджет настроек для {}</source>
        <translation>Settings widget not found for {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="196"/>
        <source>Виджет настроек для {} не реализует необходимые методы.</source>
        <translation>Settings widget for {} does not implement the required methods.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="264"/>
        <source>Неизвестный тип распознавателя: {}</source>
        <translation>Unknown recognizer type: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="231"/>
        <location filename="../voice_control/ui/settings_tab.py" line="274"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="232"/>
        <source>Настройки сохранены.</source>
        <translation>Settings saved.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="275"/>
        <source>Настройки успешно применены и сохранены.</source>
        <translation>Settings have been applied and saved successfully.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="287"/>
        <source>Настройка Vosk</source>
        <translation>Vosk Setup</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="292"/>
        <source>Модель Vosk не найдена или не указана. Укажите путь к модели или скачайте подходящую.</source>
        <translation>Vosk model not found or not specified. Specify path to model or download a suitable one.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="294"/>
        <source>Открыть настройки Vosk</source>
        <translation>Open Vosk settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="297"/>
        <location filename="../voice_control/ui/settings_tab.py" line="323"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="313"/>
        <source>Настройка Google</source>
        <translation>Google Setup</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="318"/>
        <source>Креденшелы Google не указаны или недействительны. Укажите путь к JSON credentials и параметры.</source>
        <translation>Google credentials not specified or invalid. Specify path to JSON credentials and parameters.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="320"/>
        <source>Открыть настройки Google</source>
        <translation>Open Google Settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="338"/>
        <source>Ошибка применения настроек</source>
        <translation>Error applying settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="339"/>
        <source>Не удалось применить настройки для {}:
{}</source>
        <translation>Failed to apply settings for {}
{}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="388"/>
        <source>Google Web больше не поддерживается</source>
        <translation>Google Web is no longer supported</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tab.py" line="392"/>
        <source>Google Web распознавание устарело и отключено. Мы переключили вас на Google Cloud.</source>
        <translation>Google Web recognition is deprecated and disabled. We switched you to Google Cloud.</translation>
    </message>
</context>
<context>
    <name>SimpleSettingsTest</name>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="58"/>
        <source>Упрощенный тест настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="67"/>
        <source>Тест исправленной функциональности настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="71"/>
        <source>1. Тест синхронизации с файлом</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="77"/>
        <source>2. Тест поля compression_enabled</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="81"/>
        <source>3. Тест сохранения настроек</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/settings_simple_test.py" line="85"/>
        <source>Запустить все тесты</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>SpeechRecognitionWidget</name>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="109"/>
        <source>Основные</source>
        <translation>Main</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="110"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="111"/>
        <source>Распознавание</source>
        <translation>Recognition</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="112"/>
        <source>Монетизация</source>
        <translation>Monetization</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="113"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
</context>
<context>
    <name>SpeechRecognitionWindow</name>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="169"/>
        <location filename="../voice_control/ui/main_window.py" line="194"/>
        <source>Распознавание речи - Яндекс SpeechKit</source>
        <translation>Speech Recognition - Yandex SpeechKit</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="173"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="175"/>
        <source>Настройки Vosk</source>
        <translation>Vosk Settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/main_window.py" line="177"/>
        <source>Настройки Google</source>
        <translation>Google Settings</translation>
    </message>
</context>
<context>
    <name>StatusBar</name>
    <message>
        <location filename="../voice_control/ui/gui_components.py" line="137"/>
        <source>Готов</source>
        <translation>Ready</translation>
    </message>
</context>
<context>
    <name>StepPreviewsPanel</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/step_previews.py" line="28"/>
        <source>Превью шагов</source>
        <translation>Step previews</translation>
    </message>
</context>
<context>
    <name>StepSettingsDialog</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/step_settings_dialog.py" line="135"/>
        <source>Шаг не найден</source>
        <translation>Step not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/step_settings_dialog.py" line="142"/>
        <source>Неизвестный тип шага</source>
        <translation>Unknown step type</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/step_settings_dialog.py" line="166"/>
        <source>Нет параметров</source>
        <translation>No parameters</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/step_settings_dialog.py" line="229"/>
        <source>Неподдерживаемый тип параметра</source>
        <translation>Unsupported parameter type</translation>
    </message>
</context>
<context>
    <name>StructuredPayloadBrowser</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/payload_browser.py" line="39"/>
        <source>Фильтровать строки</source>
        <translation>Filter rows</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/payload_browser.py" line="76"/>
        <source>Для текущего выбора нет структурированной таблицы payload</source>
        <translation>No structured payload table is available for the current selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/payload_browser.py" line="125"/>
        <source>{title}: показано {shown} из {total} строк{suffix}</source>
        <translation>{title}: showing {shown} of {total} rows{suffix}</translation>
    </message>
</context>
<context>
    <name>TestMainWindow</name>
    <message>
        <location filename="../tests/test_ui_translation.py" line="72"/>
        <source>Русский</source>
        <translation>Russian</translation>
    </message>
</context>
<context>
    <name>TimelineWidget</name>
    <message>
        <location filename="../screen_selector/capture/ui/timeline_widget.py" line="67"/>
        <source>{current} / {maximum}</source>
        <translation>{current} / {maximum}</translation>
    </message>
</context>
<context>
    <name>ToolsPanel</name>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="614"/>
        <source>Голос. аннот. (V)</source>
        <translation>Voice annot. (V)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="270"/>
        <source>Увеличить масштаб холста</source>
        <translation>Zoom in canvas</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="275"/>
        <source>Сбросить масштаб до 100%</source>
        <translation>Reset zoom to 100%</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="280"/>
        <source>Уменьшить масштаб холста</source>
        <translation>Zoom out canvas</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="371"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="705"/>
        <source>Сохранить проект</source>
        <translation>Save project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="381"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="709"/>
        <source>Сохранить с PyAutoGUI</source>
        <translation>Save with PyAutoGUI</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="395"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="715"/>
        <source>Сохранить как...</source>
        <translation>Save as...</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="560"/>
        <source>Режимы</source>
        <translation>Modes</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="561"/>
        <source>Действия</source>
        <translation>Actions</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="562"/>
        <source>Просмотр</source>
        <translation>View</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="563"/>
        <source>Проект</source>
        <translation>Project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="568"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Выбор элементов на холсте. ЛКМ — выбрать; клик по пустому месту — снять выделение. Горячая клавиша: S.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Selecting elements on the canvas. LMB — select; click on empty space — clear selection. Hotkey: S.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="569"/>
        <source>▭ Прямоугольник (C)</source>
        <translation>▭ Rectangle (C)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="573"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Создание прямоугольника: ЛКМ — начать, потяните мышью — размер, отпустите — создать. Минимальные размеры (selection.min_width, selection.min_height) настраиваются во вкладке &apos;Настройки&apos; → &apos;Выделение&apos;. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: C.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Create a rectangle: LMB — start, drag to set size, release to create. Minimum sizes (selection.min_width, selection.min_height) are configured under &apos;Settings&apos; → &apos;Selection&apos;. After creation the element is selected and the voice annotation widget opens. Hotkey: C.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="574"/>
        <source>◯ Эллипс (E)</source>
        <translation>◯ Ellipse (E)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="578"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Создание эллипса: ЛКМ — начать, потяните мышью — размер, отпустите — создать. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: E.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Create an ellipse: LMB — start, drag to set size, release to create. After creation the element is selected and the voice annotation widget opens. Hotkey: E.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="579"/>
        <source>⬠ Полигон (P)</source>
        <translation>⬠ Polygon (P)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="583"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Создание полигона: кликайте для добавления вершин; наведите курсор к стартовой точке и кликните для замыкания или выполните двойной клик. Параметры замыкания (selection.geometry.close_polygon_default) и радиус примагничивания к стартовой точке (selection.geometry.close_snap_radius) настраиваются во вкладке &apos;Настройки&apos; → &apos;Выделение&apos; → &apos;Геометрия&apos;. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: P.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Create a polygon: click to add vertices; hover near the start point and click to close or double‑click to finish. Closure behavior (selection.geometry.close_polygon_default) and snap radius to the start point (selection.geometry.close_snap_radius) are configured under &apos;Settings&apos; → &apos;Selection&apos; → &apos;Geometry&apos;. After creation the element is selected and the voice annotation widget opens. Hotkey: P.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="584"/>
        <source>✏️ Лассо (L)</source>
        <translation>✏️ Lasso (L)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="409"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="719"/>
        <source>Быстрое сохранение (Ctrl+S)</source>
        <translation>Quick save (Ctrl+S)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="693"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="697"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Сохранить проект текущим способом.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Save the project using the current method.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="698"/>
        <source>Варианты ▼</source>
        <translation>Options ?</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="724"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Загрузить элементы из JSON‑файла: текущие данные будут очищены, статус‑бар обновится. Горячая клавиша: Ctrl+O.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Load elements from a JSON file: current data will be cleared and the status bar will update. Hotkey: Ctrl+O.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="730"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Открыть диалог настроек селектора. Ключевые параметры: selection.min_width, selection.min_height, selection.geometry.close_polygon_default, selection.geometry.close_snap_radius, selection.geometry.always_close_lasso, selection.geometry.path_simplify_tolerance, selection.geometry.vertex_handle_size, selection.geometry.path_hit_width.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Open the selector settings dialog. Key parameters: selection.min_width, selection.min_height, selection.geometry.close_polygon_default, selection.geometry.close_snap_radius, selection.geometry.always_close_lasso, selection.geometry.path_simplify_tolerance, selection.geometry.vertex_handle_size, selection.geometry.path_hit_width.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="735"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Панорама по горизонтали: смещает изображение относительно вида; доступно, если изображение больше области просмотра.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Horizontal pan: shifts the image within the view; available if the image is larger than the viewport.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="740"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Панорама по вертикали: смещает изображение относительно вида; доступно, если изображение больше области просмотра.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Vertical pan: shifts the image within the view; available if the image is larger than the viewport.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="726"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="661"/>
        <source>Лупа (Ctrl+M)</source>
        <translation>Magnifier (Ctrl+M)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="720"/>
        <source>Загрузить (Ctrl+O)</source>
        <translation>Load (Ctrl+O)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="604"/>
        <source>Удалить (Del)</source>
        <translation>Delete (Del)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="599"/>
        <source>Иерархия (H)</source>
        <translation>Hierarchy (H)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="588"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Свободное лассо: удерживайте ЛКМ и рисуйте контур, отпустите для завершения (минимум 3 точки). Автозамыкание (selection.geometry.always_close_lasso) и упрощение контура (selection.geometry.path_simplify_tolerance) настраиваются во вкладке &apos;Настройки&apos; → &apos;Выделение&apos; → &apos;Геометрия&apos;. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: L.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Freehand lasso: hold LMB and draw a contour, release to finish (minimum 3 points). Auto‑close (selection.geometry.always_close_lasso) and path simplification (selection.geometry.path_simplify_tolerance) are configured under &apos;Settings&apos; → &apos;Selection&apos; → &apos;Geometry&apos;. After creation the element is selected and the voice annotation widget opens. Hotkey: L.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="292"/>
        <source>Навигация</source>
        <translation>Navigation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="388"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="713"/>
        <source>Сохранить с Clickermann</source>
        <translation>Save with Clickermann</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="526"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="744"/>
        <source>Текущий проект: </source>
        <translation>Current project:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="593"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Перемещение элемента: ЛКМ по элементу — выбрать; потяните для переноса. Для полигонов/путей перемещаются все точки. По окончании перемещения выполняется автосохранение. Горячая клавиша: M.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Move element: LMB on the element — select; drag to move. For polygons/paths all points move. Autosave is performed after moving. Hotkey: M.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="598"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Изменение размера/вершин: перетяните маркеры рамки; для полигона/пути перетаскивайте вершины. Размер маркеров вершин (selection.geometry.vertex_handle_size) и ширина хитов для путей (selection.geometry.path_hit_width) настраиваются во вкладке &apos;Настройки&apos; → &apos;Выделение&apos; → &apos;Геометрия&apos;. ПКМ — контекстное меню вершин (вставка/удаление). Enter — вставить вершину в ближайший сегмент. По окончании — автосохранение. Горячая клавиша: R.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Resize/vertices: drag frame handles; for polygons/paths drag vertices. Vertex handle size (selection.geometry.vertex_handle_size) and path hit width (selection.geometry.path_hit_width) are configured under &apos;Settings&apos; → &apos;Selection&apos; → &apos;Geometry&apos;. RMB — vertex context menu (insert/delete). Enter — insert a vertex into the nearest segment. Autosave on finish. Hotkey: R.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="603"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Режим работы с иерархией элементов. Горячая клавиша: H.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Hierarchy mode for working with element relationships. Hotkey: H.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="608"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Удалить выбранный элемент. Запрашивает подтверждение, обновляет дерево и холст, выполняет автосохранение. Горячая клавиша: Del.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Delete the selected element. Requests confirmation, updates the tree and canvas, performs autosave. Hotkey: Del.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="613"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Сделать новый скриншот экрана и установить его как фон холста, не удаляя элементы. Горячая клавиша: Ctrl+Alt+S.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Take a new screenshot and set it as the canvas background without removing elements. Hotkey: Ctrl+Alt+S.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="650"/>
        <source>Автозапуск {display_name}</source>
        <translation>Auto-start {display_name}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="653"/>
        <source>Автоматически запускать {display_name} при сохранении проекта</source>
        <translation>Automatically start {display_name} when saving the project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="655"/>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="656"/>
        <source>Открыть {display_name}</source>
        <translation>Open {display_name}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="660"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Запуск голосовой аннотации для выбранного элемента. Если элемент не выбран — будет показано уведомление. Горячая клавиша: V.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Start voice annotation for the selected element. If no element is selected, a notification will be shown. Hotkey: V.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="665"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Показать/скрыть экранную лупу для точного выбора и редактирования. Горячая клавиша: Ctrl+M.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Show/hide the on‑screen magnifier for precise selection and editing. Hotkey: Ctrl+M.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="671"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Увеличить масштаб холста. Обновляет статус‑бар значением масштаба.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Zoom in the canvas. Updates the status bar with the zoom value.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="677"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Сбросить масштаб до 100%. Обновляет статус‑бар.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Reset zoom to 100%. Updates the status bar.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="682"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Уменьшить масштаб холста. Обновляет статус‑бар.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Zoom out the canvas. Updates the status bar.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="687"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Переключить полноэкранный режим: скрывает док‑панели и меню, включает безрамочный режим. Повторное нажатие — выход и восстановление панелей. Горячая клавиша: F11.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Toggle fullscreen: hides dock panels and menu, enables borderless mode. Press again to exit and restore panels. Hotkey: F11.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="692"/>
        <source>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Создать новый проект из скриншота экрана: очистит текущие элементы и обновит фон. При несохраненных изменениях спросит подтверждение. Горячая клавиша: F5.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</source>
        <translation>&lt;html&gt;&lt;body&gt;&lt;div style=&apos;width:{w}px&apos;&gt;Create a new project from a screenshot: clears current elements and updates the background. If there are unsaved changes, confirmation is requested. Hotkey: F5.&lt;/div&gt;&lt;/body&gt;&lt;/html&gt;</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="747"/>
        <source>Текущий проект</source>
        <translation>Current project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="749"/>
        <source>Automation Runtime</source>
        <translation>Automation Runtime</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="609"/>
        <source>Обновить фон (Ctrl+Alt+S)</source>
        <translation>Refresh background (Ctrl+Alt+S)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="594"/>
        <source>Изменить размер (R)</source>
        <translation>Resize (R)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="688"/>
        <source>Новый проект (F5)</source>
        <translation>New project (F5)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="683"/>
        <source>Полный экран (F11)</source>
        <translation>Fullscreen (F11)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="564"/>
        <source>Выбрать (S)</source>
        <translation>Select (S)</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/tools/panel.py" line="589"/>
        <source>Переместить (M)</source>
        <translation>Move (M)</translation>
    </message>
</context>
<context>
    <name>TooltipManager</name>
    <message>
        <location filename="../screen_selector/selector/ui/shell/tooltip_manager.py" line="111"/>
        <source>Подсказки можно отключить: меню &quot;Вид&quot; → &quot;Показывать подсказки&quot;</source>
        <translation>Tooltips can be disabled: View → Show tooltips</translation>
    </message>
</context>
<context>
    <name>TranslationManager</name>
    <message>
        <location filename="../translation_manager.py" line="220"/>
        <source>Select interface language</source>
        <translation>Select interface language</translation>
    </message>
    <message>
        <location filename="../translation_manager.py" line="238"/>
        <source>Language</source>
        <translation>Language</translation>
    </message>
</context>
<context>
    <name>TrayAppTab</name>
    <message>
        <location filename="../gui/tray_app_tab.py" line="82"/>
        <location filename="../gui/tray_app_tab.py" line="231"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="75"/>
        <location filename="../gui/tray_app_tab.py" line="230"/>
        <source>Директория сохранения:</source>
        <translation>Save directory:</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="57"/>
        <location filename="../gui/tray_app_tab.py" line="226"/>
        <source>Основные настройки трея</source>
        <translation>Main tray settings</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="62"/>
        <location filename="../gui/tray_app_tab.py" line="229"/>
        <source>Автозапуск в трее:</source>
        <translation>Autostart in tray:</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="100"/>
        <location filename="../gui/tray_app_tab.py" line="233"/>
        <source>Закрывать программу при закрытии окна:</source>
        <translation>Close the program when closing the window:</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="146"/>
        <source>Выберите директорию для сохранения</source>
        <translation>Select save directory</translation>
    </message>
    <message>
        <location filename="../gui/tray_app_tab.py" line="89"/>
        <location filename="../gui/tray_app_tab.py" line="232"/>
        <source>Горячая клавиша для захвата:</source>
        <translation>Hotkey for capture:</translation>
    </message>
</context>
<context>
    <name>UIComponentsManager</name>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="486"/>
        <source>Временная шкала</source>
        <translation>Timeline</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="487"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="488"/>
        <source>Запись</source>
        <translation>Recording</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="489"/>
        <source>Воспроизведение</source>
        <translation>Playback</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="495"/>
        <source>Частота захвата кадров в секунду</source>
        <translation>Capture frame rate</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="499"/>
        <source>Выберите режим записи и хранения кадров</source>
        <translation>Choose the recording and frame storage mode</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="507"/>
        <source>Настройки буфера для режимов с кодированием</source>
        <translation>Buffer settings for encoding modes</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="511"/>
        <source>Расширенные параметры записи и хранения</source>
        <translation>Advanced recording and storage options</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="515"/>
        <source>Начать запись или поставить на паузу</source>
        <translation>Start recording or pause</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="517"/>
        <source>Остановить запись</source>
        <translation>Stop recording</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="502"/>
        <source>Буфер</source>
        <translation>Buffer</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="503"/>
        <source>Расширенные</source>
        <translation>Advanced</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="539"/>
        <source>Кадр: {}</source>
        <translation>Frame: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="541"/>
        <source>Всего: {}</source>
        <translation>Total: {}</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="492"/>
        <source>FPS:</source>
        <translation>FPS:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="493"/>
        <source>Режим:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="543"/>
        <source>Кадр: 0</source>
        <translation>Frame: 0</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/ui/ui_components_manager.py" line="544"/>
        <source>Всего: 0</source>
        <translation>Total: 0</translation>
    </message>
</context>
<context>
    <name>UIManager</name>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="134"/>
        <source>Голосовая аннотация</source>
        <translation>Voice annotation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="135"/>
        <source>Пожалуйста, сначала выберите элемент для аннотирования.</source>
        <translation>Please select an element to annotate first.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="151"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="152"/>
        <source>Не удалось найти элемент с ID: {current_element_id}</source>
        <translation>Failed to find element with ID: {current_element_id}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="173"/>
        <source>Голосовая аннотация добавлена к элементу {element_id}.</source>
        <translation>Voice annotation added to element {element_id}.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="180"/>
        <source>Ошибка: ID элемента не был передан для сохранения аннотации.</source>
        <translation>Error: Element ID was not provided to save the annotation.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/ui_manager.py" line="190"/>
        <source>Пустая аннотация сохранена для элемента {element_id}.</source>
        <translation>Empty annotation saved for element {element_id}.</translation>
    </message>
</context>
<context>
    <name>UISettingsTab</name>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="65"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="272"/>
        <source>Настройки выделения</source>
        <translation>Selection settings</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="71"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="277"/>
        <source>Цвет выделения:</source>
        <translation>Highlight color:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="89"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="278"/>
        <source>Ширина границы (px):</source>
        <translation>Border width (px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="98"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="273"/>
        <source>Настройки сохранения</source>
        <translation>Save settings</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="104"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="279"/>
        <source>Каталог автосохранения:</source>
        <translation>Autosave directory:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="107"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="282"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="120"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="285"/>
        <source>Запоминать последний каталог сохранения</source>
        <translation>Remember last save directory</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="126"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="274"/>
        <source>Настройки лупы</source>
        <translation>Magnifier settings</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="132"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="293"/>
        <source>Включить лупу</source>
        <translation>Enable magnifier</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="136"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="294"/>
        <source>Размер лупы (px):</source>
        <translation>Magnifier size (px):</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="143"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="295"/>
        <source>Коэффициент увеличения:</source>
        <translation>Zoom factor:</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="151"/>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="296"/>
        <source>Показывать сетку в лупе</source>
        <translation>Show grid in magnifier</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="217"/>
        <source>Выберите цвет выделения</source>
        <translation>Select highlight color</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="229"/>
        <source>Выберите каталог для автосохранения</source>
        <translation>Select autosave directory</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="286"/>
        <source>Выбрать цвет выделения</source>
        <translation>Pick highlight color</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="287"/>
        <source>Толщина рамки выделения</source>
        <translation>Selection border thickness</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="288"/>
        <source>Каталог, куда сохранять файлы</source>
        <translation>Directory to save files</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="289"/>
        <source>Выбрать каталог</source>
        <translation>Choose directory</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="290"/>
        <source>Запоминать последний выбранный каталог</source>
        <translation>Remember last selected directory</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="297"/>
        <source>Включает/выключает лупу</source>
        <translation>Enables/disables magnifier</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="298"/>
        <source>Размер окна лупы</source>
        <translation>Magnifier window size</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="299"/>
        <source>Коэффициент увеличения</source>
        <translation>Zoom factor</translation>
    </message>
    <message>
        <location filename="../settings_modules/tabs/ui_settings_tab.py" line="300"/>
        <source>Показывать сетку поверх лупы</source>
        <translation>Show grid over magnifier</translation>
    </message>
</context>
<context>
    <name>VideoAnalysisWindow</name>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1589"/>
        <source>Результаты анализа видео</source>
        <translation>Video analysis results</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1598"/>
        <source>Анализ видеофайла</source>
        <translation>Video file analysis</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1604"/>
        <source>Основная информация</source>
        <translation>Main information</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1621"/>
        <source>Информация о декодировании</source>
        <translation>Decoding information</translation>
    </message>
    <message>
        <location filename="../tools/screen_selector/capture/diagnostics/frame_processing_analyzer.py" line="1636"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
</context>
<context>
    <name>VideoEncodingSettingsWidget</name>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="188"/>
        <source>Папка вывода по умолчанию</source>
        <translation>Default output folder</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="189"/>
        <source>Выбрать</source>
        <translation>Choose</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="195"/>
        <source>Папка вывода:</source>
        <translation>Output folder:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="197"/>
        <source>Кодирование</source>
        <translation>Encoding</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="229"/>
        <source> кбит/с</source>
        <translation>kbps</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="231"/>
        <source>Кодек:</source>
        <translation>Codec:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="232"/>
        <source>Контейнер:</source>
        <translation>Container:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="233"/>
        <source>Качество:</source>
        <translation>Quality:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="234"/>
        <source>Пресет:</source>
        <translation>Preset:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="235"/>
        <source>Формат пикселей:</source>
        <translation>Pixel format:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="236"/>
        <source>Битрейт (0 = авто):</source>
        <translation>Bitrate (0 = auto):</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="238"/>
        <source>Хранение</source>
        <translation>Storage</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="243"/>
        <source> МБ</source>
        <translation>MB</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="247"/>
        <source> ГБ</source>
        <translation>GB</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="249"/>
        <source>Автоочистка</source>
        <translation>Auto-cleanup</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="252"/>
        <source> дн.</source>
        <translation>days</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="255"/>
        <source>Макс. размер файла:</source>
        <translation>Max file size:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="258"/>
        <source>Макс. объём хранения:</source>
        <translation>Max storage size:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="261"/>
        <source>Срок хранения:</source>
        <translation>Retention period:</translation>
    </message>
    <message>
        <location filename="../screen_selector/capture/settings/fast_capture_settings.py" line="280"/>
        <source>Выберите папку вывода</source>
        <translation>Select the output folder</translation>
    </message>
</context>
<context>
    <name>VoiceAnnotationModel</name>
    <message>
        <location filename="../voice_control/voice_annotation_model.py" line="110"/>
        <source>VoiceAnnotationModel: Настройки загружены: max_duration={}, auto_rec={}</source>
        <translation>VoiceAnnotationModel: Settings loaded: max_duration={}, auto_rec={}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_model.py" line="88"/>
        <source>VoiceAnnotationModel: Менеджер настроек не предоставлен. Используются значения по умолчанию.</source>
        <translation>VoiceAnnotationModel: Settings manager not provided. Default values are used.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_model.py" line="118"/>
        <source>VoiceAnnotationModel: Ошибка при загрузке настроек (общая): {}</source>
        <translation>VoiceAnnotationModel: Error loading settings (general): {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_model.py" line="130"/>
        <source>VoiceAnnotationModel: Состояние сброшено.</source>
        <translation>VoiceAnnotationModel: State reset.</translation>
    </message>
</context>
<context>
    <name>VoiceAnnotationView</name>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="80"/>
        <source>Здесь появится распознанный текст...</source>
        <translation>Recognized text will appear here...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="68"/>
        <source>Открыть настройки распознавания</source>
        <translation>Open recognition settings</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="69"/>
        <source>Завершить аннотацию (Ctrl+Enter)</source>
        <translation>Finish annotation (Ctrl+Enter)</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="72"/>
        <source>Закрыть виджет аннотации не сохраняя результат</source>
        <translation>Close annotation widget without saving result</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="73"/>
        <location filename="../voice_control/voice_annotation_view.py" line="100"/>
        <location filename="../voice_control/voice_annotation_view.py" line="431"/>
        <source>Начать запись</source>
        <translation>Start Recording</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="74"/>
        <location filename="../voice_control/voice_annotation_view.py" line="117"/>
        <location filename="../voice_control/voice_annotation_view.py" line="354"/>
        <source>Активировать режим стриминга</source>
        <translation>Activate streaming mode</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="77"/>
        <location filename="../voice_control/voice_annotation_view.py" line="134"/>
        <source>Остановить потоковое распознавание</source>
        <translation>Stop streaming recognition</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="229"/>
        <source>Нажат Ctrl+Enter в текстовом поле, завершаем аннотацию.</source>
        <translation>Ctrl+Enter pressed in text field, finishing annotation.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="307"/>
        <source>Resetting VoiceAnnotationView UI.</source>
        <translation>Resetting VoiceAnnotationView UI.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="345"/>
        <source>Стриминг активен</source>
        <translation>Streaming active</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_view.py" line="394"/>
        <source>Остановить запись</source>
        <translation>Stop Recording</translation>
    </message>
</context>
<context>
    <name>VoiceAnnotationWidget</name>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="410"/>
        <source>Распознавание...</source>
        <translation>Recognizing...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="747"/>
        <source>Ошибка при загрузке распознавателя перед стартом записи: {}</source>
        <translation>Error loading the recognizer before starting recording: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="810"/>
        <source>audio_capture.stop_recording() не удалось.</source>
        <translation>audio_capture.stop_recording() failed.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1027"/>
        <source>Модель не найдена</source>
        <translation>Model not found</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1032"/>
        <source>Не удалось инициализировать распознаватель речи. Возможно, модель не выбрана или не загружена или API ключ не указан.</source>
        <translation>Failed to initialize speech recognizer. The model may not be selected, not loaded, or API key not specified.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="511"/>
        <location filename="../voice_control/voice_annotation_widget.py" line="1035"/>
        <source>Открыть настройки</source>
        <translation>Open settings</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1111"/>
        <source>Аннотация готова: &apos;{}...&apos; ({} символов), режим: {}</source>
        <translation>Annotation ready: &apos;{}...&apos; ({} characters), mode: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="941"/>
        <source>Ошибка обработки аудио: {}</source>
        <translation>Audio processing error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="865"/>
        <source>Ошибка при вызове audio_capture.stop_recording: {}</source>
        <translation>Error calling audio_capture.stop_recording: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="440"/>
        <source>Настройка auto_hide_on_focus_loss={}.</source>
        <translation>Setting auto_hide_on_focus_loss={}.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="457"/>
        <source>Не удалось загрузить настройку auto_hide_on_focus_loss: {}</source>
        <translation>Failed to load auto_hide_on_focus_loss setting: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="464"/>
        <source>Перезагрузка распознавателя из-за изменения настроек...</source>
        <translation>Reloading recognizer due to settings change...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="563"/>
        <source>Открытие окна настроек распознавания речи...</source>
        <translation>Opening speech recognition settings window...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="659"/>
        <source>Окно настроек закрыто, перезагружаем распознаватель...</source>
        <translation>Settings window closed, reloading recognizer...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="981"/>
        <source>Говорите...</source>
        <translation>Speak...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="792"/>
        <source>Не удалось начать запись</source>
        <translation>Failed to start recording</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1144"/>
        <source>Нажата клавиша Escape, закрываем окно аналогично нажатию на крестик.</source>
        <translation>Escape key pressed, closing window similar to clicking the close button.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1158"/>
        <source>VoiceAnnotationWidget closeEvent</source>
        <translation>VoiceAnnotationWidget closeEvent</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="469"/>
        <source>Начинаем загрузку распознавателя речи...</source>
        <translation>Starting speech recognizer loading...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="380"/>
        <source>Модель: is_recording изменился на {}</source>
        <translation>Model: is_recording changed to {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="801"/>
        <source>Попытка остановить запись...</source>
        <translation>Attempting to stop recording...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="838"/>
        <source>Запись не была активна, вызов stop_recording проигнорирован для audio_capture.</source>
        <translation>Recording was not active, stop_recording call ignored for audio_capture.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="794"/>
        <source>Ошибка при запуске записи: {}</source>
        <translation>Error starting recording: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1129"/>
        <source>VoiceAnnotationWidget reset, hidden, and keyboard released.</source>
        <translation>VoiceAnnotationWidget reset, hidden, and keyboard released.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1078"/>
        <source>Завершение аннотации...</source>
        <translation>Finalizing annotation...</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1084"/>
        <source>Запись активна. Устанавливаем флаг для завершения после распознавания.</source>
        <translation>Recording is active. Setting flag to finalize after recognition.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="536"/>
        <source>Google распознаватель создан (язык: {})</source>
        <translation>Google recognizer created (language: {})</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="767"/>
        <source>Не найдены микрофоны</source>
        <translation>No microphones found</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="934"/>
        <source>&lt;нет записи&gt;</source>
        <translation>&lt;no recording&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="877"/>
        <source>UI кнопки и анимация обновлены после остановки записи.</source>
        <translation>Button UI and animation updated after stopping recording.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="938"/>
        <source>Ошибка при обработке аудиоданных в _on_recording_stopped: {}</source>
        <translation>Error during audio data processing in _on_recording_stopped: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1103"/>
        <source>Аннотация уже была отправлена один раз, повторная отправка отменена.</source>
        <translation>Annotation has already been sent once, re-sending cancelled.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1058"/>
        <source>Настройки распознавания применены из диалога.</source>
        <translation>Recognition settings applied from dialog.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="172"/>
        <source>Стрим: целевой размер чанка установлен из настроек: {} мс</source>
        <translation>Stream: target chunk size set from settings: {} ms</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="229"/>
        <source>Кнопка старта стриминга подключена.</source>
        <translation>Stream start button connected.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="233"/>
        <source>Сигнал stream_start_clicked отсутствует в View.</source>
        <translation>stream_start_clicked signal missing in View.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="236"/>
        <source>Не удалось подключить кнопку старта стриминга: {}</source>
        <translation>Failed to connect stream start button: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="245"/>
        <source>Кнопка остановки стриминга подключена.</source>
        <translation>Stream stop button connected.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="249"/>
        <source>Сигнал stream_stop_clicked отсутствует в View.</source>
        <translation>stream_stop_clicked signal missing in View.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="252"/>
        <source>Не удалось подключить кнопку остановки стриминга: {}</source>
        <translation>Failed to connect stream stop button: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="277"/>
        <source>Голосовая аннотация</source>
        <translation>Voice annotation</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="449"/>
        <source>Настройка focus_loss_scope=&apos;{}&apos;.</source>
        <translation>Setting focus_loss_scope=&apos;{}&apos;.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="506"/>
        <source>Ошибка загрузки распознавателя</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="507"/>
        <source>Не удалось загрузить распознаватель речи.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="551"/>
        <source>Проверка Yandex креденшелов не выполнена: {}</source>
        <translation>Yandex credentials check not performed: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="556"/>
        <location filename="../voice_control/voice_annotation_widget.py" line="557"/>
        <source>Ошибка стриминга: {}</source>
        <translation>Streaming error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="651"/>
        <source>Не удалось открыть окно настроек: {}</source>
        <translation>Failed to open settings window: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="728"/>
        <source>Показано уведомление о недостающих креденшелах Yandex.</source>
        <translation>Notification shown about missing Yandex credentials.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="830"/>
        <source>Принудительная остановка runnable из stop_recording.</source>
        <translation>Forced runnable stop from stop_recording.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="859"/>
        <source>Принудительная остановка runnable при неактивном флаге записи.</source>
        <translation>Forced runnable stop with inactive recording flag.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="890"/>
        <source>audio_capture отсутствует при обработке завершения записи.</source>
        <translation>audio_capture missing during recording completion processing.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="907"/>
        <source>Режим Streaming: воркер распознавания не запускается.</source>
        <translation>Streaming mode: recognition worker not starting.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="917"/>
        <source>Автоматическое распознавание включено, запускаем контроллер распознавания.</source>
        <translation>Automatic recognition enabled, starting recognition controller.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="920"/>
        <source>Автоматическое распознавание выключено.</source>
        <translation>Automatic recognition disabled.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="931"/>
        <source>Не удалось получить аудиоданные из буфера (пустые данные или null).</source>
        <translation>Failed to get audio data from buffer (empty data or null).</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="704"/>
        <source>Вызван метод start_recording()</source>
        <translation>start_recording() method called</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1137"/>
        <source>Нажата клавиша Enter/Return, завершаем аннотацию.</source>
        <translation>Enter/Return key pressed, finalizing annotation.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1089"/>
        <source>Распознавание активно. Устанавливаем флаг для завершения.</source>
        <translation>Recognition is active. Setting flag for completion.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="881"/>
        <source>Получен сигнал о завершении записи от audio_capture</source>
        <translation>Received recording completion signal from audio_capture</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="895"/>
        <source>Аудиоданные успешно получены из буфера: {} байт.</source>
        <translation>Audio data successfully received from buffer: {} bytes.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="1094"/>
        <source>Запись и распознавание неактивны. Немедленное завершение.</source>
        <translation>Recording and recognition inactive. Immediate termination.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="341"/>
        <source>Текст в View изменен: &apos;{}...&apos;. Обновляем модель.</source>
        <translation>Text in View changed: &apos;{}...&apos;. Updating model.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="405"/>
        <source>Модель: is_recognizing изменился на {}</source>
        <translation>Model: is_recognizing changed to {}</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="415"/>
        <source>Модель: error_message изменился на &apos;{}&apos;</source>
        <translation>Model: error_message changed to &apos;{}&apos;</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="787"/>
        <source>Начата запись звука (макс. длительность: {} сек)</source>
        <translation>Audio recording started (max duration: {} sec)</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="925"/>
        <source>Запись завершена. Отредактируйте текст или нажмите &apos;Готово&apos;.</source>
        <translation>Recording finished. Edit the text or press &apos;Done&apos;.</translation>
    </message>
    <message>
        <location filename="../voice_control/voice_annotation_widget.py" line="737"/>
        <source>VoiceAnnotationWidget.start_recording: Попытка начать запись, когда она уже идет. Игнорируется.</source>
        <translation>VoiceAnnotationWidget.start_recording: Attempt to start recording when already active. Ignored.</translation>
    </message>
</context>
<context>
    <name>VoskSettingsTab</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="91"/>
        <source>Настройки Vosk</source>
        <translation>Vosk Settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="94"/>
        <source>Укажите путь к модели Vosk</source>
        <translation>Specify Vosk model path</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="98"/>
        <source>Укажите путь к папке модели Vosk</source>
        <translation>Specify path to Vosk model folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="101"/>
        <source>Выбрать папку с моделью Vosk</source>
        <translation>Select folder with Vosk model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="105"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="246"/>
        <source>Путь к модели:</source>
        <translation>Model path:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="113"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="255"/>
        <source>Режим работы:</source>
        <translation>Operating mode:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="115"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="250"/>
        <source>Частота дискретизации (Гц):</source>
        <translation>Sample rate (Hz):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="119"/>
        <source>Выберите модель из списка доступных для скачивания.</source>
        <translation>Select a model from the list available for download.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="123"/>
        <source>Скачать и распаковать выбранную модель</source>
        <translation>Download and unpack selected model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="128"/>
        <source>Убедитесь, что выбранная частота дискретизации соответствует модели Vosk.</source>
        <translation>Make sure the selected sample rate matches the Vosk model.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="139"/>
        <source>Ход скачивания выбранной модели</source>
        <translation>Selected model download progress</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="567"/>
        <source>Быстрая справка</source>
        <translation>Quick reference</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="187"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="824"/>
        <source>Пакетный (Batch)</source>
        <translation>Batch</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="188"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="825"/>
        <source>Потоковый (Streaming)</source>
        <translation>Streaming</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="193"/>
        <source>Выберите режим работы распознавания.
Потоковый режим позволяет получать результаты в реальном времени.</source>
        <translation>Select recognition operating mode.
Streaming mode provides real-time results.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="839"/>
        <source>Выберите папку с моделью Vosk</source>
        <translation>Select Vosk model folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1059"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1066"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1077"/>
        <source>Ошибка Vosk</source>
        <translation>Vosk Error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1060"/>
        <source>Укажите путь к модели Vosk.</source>
        <translation>Specify the path to the Vosk model.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1271"/>
        <source>Ошибка загрузки моделей</source>
        <translation>Model download error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="198"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="718"/>
        <source>Выберите модель...</source>
        <translation>Choose model...</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1328"/>
        <source>Не удалось определить данные модели для скачивания.</source>
        <translation>Failed to determine model data for download.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1393"/>
        <source>Быстрая справка по моделям Vosk</source>
        <translation>Quick guide to Vosk models</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1410"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="145"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="293"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1423"/>
        <source>Скачивание модели</source>
        <translation>Downloading model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1424"/>
        <source>Пожалуйста, выберите модель для скачивания.</source>
        <translation>Please select a model to download.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1344"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1442"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1734"/>
        <source>Модель существует</source>
        <translation>Model exists</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1274"/>
        <source>Не удалось загрузить список моделей Vosk.
Будет использован сохранённый или встроенный список.

Ошибка: {}</source>
        <translation>Failed to load Vosk model list.
Saved or built-in list will be used.

Error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1345"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1443"/>
        <source>Папка с моделью &apos;{}&apos; уже существует. Перекачать?</source>
        <translation>Model folder &apos;{}&apos; already exists. Redownload?</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1363"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1463"/>
        <source>Ошибка удаления</source>
        <translation>Deletion error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1366"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1466"/>
        <source>Не удалось удалить существующую папку модели: {}</source>
        <translation>Failed to delete existing model folder: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1487"/>
        <source>Скачивание завершено</source>
        <translation>Download complete</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1488"/>
        <source>Модель &apos;{}&apos; успешно скачана и распакована в:
{}</source>
        <translation>Model &apos;{}&apos; successfully downloaded and unpacked to:
{}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1507"/>
        <source>Ошибка скачивания</source>
        <translation>Download error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1508"/>
        <source>Не удалось скачать модель:
{}</source>
        <translation>Failed to download model:
{}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="900"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="959"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="973"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1006"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1327"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1517"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1692"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1706"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1717"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="107"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="333"/>
        <source>Язык модели:</source>
        <translation>Model language:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="109"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="341"/>
        <source>Выберите модель:</source>
        <translation>Select model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="111"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="367"/>
        <source>Прогресс:</source>
        <translation>Progress:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="120"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="352"/>
        <source>Скачать выбранную</source>
        <translation>Download selected</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="129"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="259"/>
        <source>Проверить модель</source>
        <translation>Check model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="132"/>
        <source>Проверить корректность модели и возможность её загрузки.</source>
        <translation>Check the model integrity and whether it can be loaded.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="133"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="263"/>
        <source>Открыть папку моделей</source>
        <translation>Open models folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="136"/>
        <source>Открыть папку со скачанными моделями в проводнике</source>
        <translation>Open the downloaded models folder in File Explorer</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="148"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="298"/>
        <source>Русская (small)</source>
        <translation>Russian (small)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="149"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="299"/>
        <source>Английская (small)</source>
        <translation>English (small)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="150"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="300"/>
        <source>Справка</source>
        <translation>Help</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="153"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="303"/>
        <source>Скачать vosk-model-small-ru-0.22 (45 MB)</source>
        <translation>Download vosk-model-small-ru-0.22 (45 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="156"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="306"/>
        <source>Скачать vosk-model-small-en-us-0.15 (40 MB)</source>
        <translation>Download vosk-model-small-en-us-0.15 (40 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="157"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="307"/>
        <source>Открыть справку по моделям Vosk</source>
        <translation>Open Vosk model help</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="161"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="377"/>
        <source>Установленные модели</source>
        <translation>Installed models</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="163"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="390"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="471"/>
        <source>Использовать</source>
        <translation>Use</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="166"/>
        <source>Установить выбранную модель как текущую</source>
        <translation>Set the selected model as current</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="168"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="392"/>
        <source>Удалить</source>
        <translation>Delete</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="169"/>
        <source>Удалить выбранную модель</source>
        <translation>Delete the selected model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="171"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="394"/>
        <source>Обновить</source>
        <translation>Refresh</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="174"/>
        <source>Обновить список установленных моделей</source>
        <translation>Refresh the installed model list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="180"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="413"/>
        <source>Восстановление пунктуации (опционально)</source>
        <translation>Punctuation restoration (optional)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="184"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="421"/>
        <source>Включить восстановление пунктуации и регистра</source>
        <translation>Enable punctuation and case restoration</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="277"/>
        <source>🧠 RAM: вычисление...</source>
        <translation>?? RAM: calculating...</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="283"/>
        <source>Память, занимаемая загруженными моделями (обновляется каждые 2 сек)</source>
        <translation>Memory used by loaded models (updated every 2 sec)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="284"/>
        <source>Использование памяти:</source>
        <translation>Memory usage:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="427"/>
        <source>Добавляет знаки препинания и заглавные буквы к распознанному тексту.
Модель загружается автоматически из HuggingFace Hub при первом использовании.</source>
        <translation>Adds punctuation and capital letters to recognized text.
The model is automatically downloaded from HuggingFace Hub on first use.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="441"/>
        <source>Опционально: путь к локальной модели</source>
        <translation>Optional: local model path</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="457"/>
        <source>Локальная модель:</source>
        <translation>Local model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="478"/>
        <source>Скачать модель пунктуации для русского (~600 MB)</source>
        <translation>Download punctuation model for Russian (~600 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="485"/>
        <source>Скачать модель пунктуации для английского (~500 MB)</source>
        <translation>Download punctuation model for English (~500 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="492"/>
        <source>Скачать модель пунктуации для немецкого (~500 MB)</source>
        <translation>Download punctuation model for German (~500 MB)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="499"/>
        <source>Обновить список моделей пунктуации</source>
        <translation>Refresh punctuation model list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="505"/>
        <source>(~1.5 GB на все модели)</source>
        <translation>(~1.5 GB for all models)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="538"/>
        <source>&lt;b&gt;Требуемые зависимости:&lt;/b&gt;&lt;br&gt;&lt;code&gt;pip install transformers torch --index-url https://download.pytorch.org/whl/cpu&lt;/code&gt;&lt;br&gt;&lt;span style=&apos;color: gray; font-size: 10px;&apos;&gt;Размер: ~1.2 GB. Для работы также требуется ~1.5 GB RAM.&lt;/span&gt;</source>
        <translation>&lt;b&gt;Required dependencies:&lt;/b&gt;&lt;br&gt;&lt;code&gt;pip install transformers torch --index-url https://download.pytorch.org/whl/cpu&lt;/code&gt;&lt;br&gt;&lt;span style=&apos;color: gray; font-size: 10px;&apos;&gt;Size: ~1.2 GB. Also requires ~1.5 GB RAM.&lt;/span&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="565"/>
        <source>Скачать small RU</source>
        <translation>Download small RU</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="566"/>
        <source>Скачать small EN</source>
        <translation>Download small EN</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="689"/>
        <source>Все языки</source>
        <translation>All languages</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="794"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="801"/>
        <source>Откройте список для загрузки</source>
        <translation>Open the download list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="870"/>
        <source>Модель найдена</source>
        <translation>Model found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="876"/>
        <source>Папка есть, но файлы модели не обнаружены</source>
        <translation>Folder exists, but model files were not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="880"/>
        <source>Папка не найдена</source>
        <translation>Folder not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="901"/>
        <source>Не удалось открыть папку: {models_dir}</source>
        <translation>Failed to open folder: {models_dir}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="960"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="974"/>
        <source>Выберите модель из списка</source>
        <translation>Select a model from the list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="982"/>
        <source>Подтверждение удаления</source>
        <translation>Delete confirmation</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="985"/>
        <source>Вы уверены, что хотите удалить модель &apos;{model_name}&apos;?

Это действие нельзя отменить.</source>
        <translation>Are you sure you want to delete model &apos;{model_name}&apos;?

This action cannot be undone.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1001"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1002"/>
        <source>Модель &apos;{model_name}&apos; удалена</source>
        <translation>Model &apos;{model_name}&apos; deleted</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1007"/>
        <source>Не удалось удалить модель: {e}</source>
        <translation>Failed to delete model: {e}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1070"/>
        <source>Указанный путь к модели Vosk не существует: {}

Скачайте модель распознавания (STT) в разделе &apos;Скачивание модели&apos;.</source>
        <translation>The specified Vosk model path does not exist: {}

Download a speech recognition (STT) model in the &apos;Download model&apos; section.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1078"/>
        <source>Указанный путь к модели Vosk не является папкой: {}</source>
        <translation>The specified Vosk model path is not a folder: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1175"/>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1190"/>
        <source>Ошибка загрузки модели пунктуации</source>
        <translation>Punctuation model loading error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1181"/>
        <source>Не удалось загрузить модуль пунктуации.

Убедитесь, что установлены зависимости:
pip install transformers torch

Ошибка: {e}</source>
        <translation>Failed to load punctuation module.

Make sure dependencies are installed:
pip install transformers torch

Error: {e}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1198"/>
        <source>Не удалось загрузить модель пунктуации в память.

Возможные причины:
• Модель не скачана — скачайте модель RU/EN/DE
• Недостаточно RAM — требуется ~1.5 GB
• Повреждённые файлы модели

Ошибка: {e}</source>
        <translation>Failed to load punctuation model into memory.

Possible causes:
? The model was not downloaded ? download the RU/EN/DE model
? Not enough RAM ? about 1.5 GB required
? Corrupted model files

Error: {e}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1408"/>
        <source>
            &lt;h3&gt;Выбор модели Vosk&lt;/h3&gt;
            &lt;p&gt;Для слабого/среднего ПК рекомендуются &lt;b&gt;small&lt;/b&gt; модели (меньше памяти, быстрее запускаются):&lt;/p&gt;
            &lt;ul&gt;
              &lt;li&gt;&lt;b&gt;Русский:&lt;/b&gt; vosk-model-small-ru-0.22 (45 MB)&lt;/li&gt;
              &lt;li&gt;&lt;b&gt;Английский (US):&lt;/b&gt; vosk-model-small-en-us-0.15 (40 MB)&lt;/li&gt;
            &lt;/ul&gt;
            &lt;p&gt;Более крупные модели (&lt;b&gt;large&lt;/b&gt;) дают выше точность, но требуют больше RAM/CPU.&lt;/p&gt;
            &lt;p&gt;Список официальных моделей: &lt;a href=&quot;https://alphacephei.com/vosk/models&quot;&gt;alphacephei.com/vosk/models&lt;/a&gt;&lt;/p&gt;
            &lt;p&gt;Официальная документация по установке: &lt;a href=&quot;https://alphacephei.com/vosk/install&quot;&gt;alphacephei.com/vosk/install&lt;/a&gt;&lt;/p&gt;
            </source>
        <translation>&lt;h3&gt;Vosk model selection&lt;/h3&gt;
            &lt;p&gt;For weak or mid-range PCs, &lt;b&gt;small&lt;/b&gt; models are recommended (less memory, faster startup):&lt;/p&gt;
            &lt;ul&gt;
              &lt;li&gt;&lt;b&gt;Russian:&lt;/b&gt; vosk-model-small-ru-0.22 (45 MB)&lt;/li&gt;
              &lt;li&gt;&lt;b&gt;English (US):&lt;/b&gt; vosk-model-small-en-us-0.15 (40 MB)&lt;/li&gt;
            &lt;/ul&gt;
            &lt;p&gt;Larger &lt;b&gt;large&lt;/b&gt; models provide better accuracy, but require more RAM/CPU.&lt;/p&gt;
            &lt;p&gt;Official model list: &lt;a href=&quot;https://alphacephei.com/vosk/models&quot;&gt;alphacephei.com/vosk/models&lt;/a&gt;&lt;/p&gt;
            &lt;p&gt;Official installation docs: &lt;a href=&quot;https://alphacephei.com/vosk/install&quot;&gt;alphacephei.com/vosk/install&lt;/a&gt;&lt;/p&gt;
            </translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1518"/>
        <source>Укажите путь к модели для тестирования.</source>
        <translation>Specify the path to the model for testing.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1525"/>
        <source>Ошибка модели</source>
        <translation>Model error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1536"/>
        <source>Тест успешен</source>
        <translation>Test successful</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1539"/>
        <source>Модель &apos;{}&apos; успешно загружена в память!

Модель готова к использованию для распознавания речи.</source>
        <translation>Model &apos;{}&apos; successfully loaded into memory!

Model is ready to be used for speech recognition.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1544"/>
        <source>Тест не пройден</source>
        <translation>Test failed</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1545"/>
        <source>Загрузка модели была отменена или произошла ошибка.</source>
        <translation>Model download was canceled or an error occurred.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1572"/>
        <source>Модель пунктуации не найдена</source>
        <translation>Punctuation model not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1577"/>
        <source>Пунктуация включена, но модели не установлены.

Скачайте модель для нужного языка (RU/EN/DE) с помощью кнопок ниже.
Каждая модель занимает ~500-600 MB.</source>
        <translation>Punctuation is enabled, but no models are installed.

Download a model for the required language (RU/EN/DE) using the buttons below.
Each model is about 500-600 MB.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1600"/>
        <source>Модель задана</source>
        <translation>Model set</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1606"/>
        <source>Выберите модель из списка установленных</source>
        <translation>Select a model from the installed list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1612"/>
        <source>Модель не найдена! Скачайте модель RU/EN/DE</source>
        <translation>Model not found! Download RU/EN/DE model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1629"/>
        <source>Выберите папку с моделью recasepunc</source>
        <translation>Select a folder with a recasepunc model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1693"/>
        <source>Выберите модель пунктуации из списка</source>
        <translation>Select a punctuation model from the list</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1707"/>
        <source>Путь к модели недействителен: {}</source>
        <translation>Invalid model path: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1718"/>
        <source>Модель пунктуации для языка &apos;{language}&apos; не найдена</source>
        <translation>Punctuation model for language &apos;{language}&apos; not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1735"/>
        <source>Модель &apos;{model_name}&apos; уже существует. Перекачать?</source>
        <translation>Model &apos;{model_name}&apos; already exists. Re-download?</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1778"/>
        <source>Загрузка завершена</source>
        <translation>Download complete</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1781"/>
        <source>Модель пунктуации успешно загружена:
{os.path.basename(model_path)}</source>
        <translation>Punctuation model successfully downloaded:
{os.path.basename(model_path)}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1792"/>
        <source>Ошибка загрузки</source>
        <translation>Download error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1793"/>
        <source>Не удалось скачать модель пунктуации:
{error_message}</source>
        <translation>Failed to download punctuation model:
{error_message}</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1857"/>
        <source>🧠 RAM: psutil не установлен</source>
        <translation>?? RAM: psutil not installed</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1861"/>
        <source>🧠 RAM: ошибка</source>
        <translation>?? RAM: error</translation>
    </message>
</context>
<context>
    <name>WindowSelectorDialog</name>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="67"/>
        <source>Выбор окна</source>
        <translation>Select window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="136"/>
        <source>Информация о выбранном окне</source>
        <translation>Selected window information</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="139"/>
        <source>Выберите окно, перетащив на него метку...</source>
        <translation>Select a window by dragging the marker onto it...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="152"/>
        <source>Выбрать текущее окно</source>
        <translation>Select current window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="159"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="298"/>
        <source>Предупреждение</source>
        <translation>Warning</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_selector_dialog.py" line="299"/>
        <source>Окно не выбрано!</source>
        <translation>Window not selected!</translation>
    </message>
</context>
<context>
    <name>WindowTab</name>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="54"/>
        <source>Выбор окна</source>
        <translation>Select window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="58"/>
        <source>Выбрать окно</source>
        <translation>Select window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="64"/>
        <source>Информация о выбранном окне:</source>
        <translation>Selected window information:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="75"/>
        <source>Обновить информацию</source>
        <translation>Refresh information</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="80"/>
        <source>Очистить выбор</source>
        <translation>Clear selection</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="88"/>
        <source>Инструкции</source>
        <translation>Instructions</translation>
    </message>
    <message>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="147"/>
        <location filename="../ide_interaction/window_commander/ui/window_tab.py" line="180"/>
        <source>Окно не выбрано</source>
        <translation>Window not selected</translation>
    </message>
</context>
<context>
    <name>YandexKeyValidator</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1173"/>
        <source>Неверный API ключ (UNAUTHENTICATED)</source>
        <translation>API key is invalid (UNAUTHENTICATED)</translation>
    </message>
</context>
<context>
    <name>YandexSettingsTab</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="311"/>
        <source>Введите API-ключ Yandex</source>
        <translation>Enter Yandex API key</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="310"/>
        <source>API-ключ:</source>
        <translation>API key:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="302"/>
        <source>Аутентификация</source>
        <translation>Authentication</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="303"/>
        <source>Параметры распознавания</source>
        <translation>Recognition parameters</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="304"/>
        <source>Настройки стриминга</source>
        <translation>Streaming settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="306"/>
        <source>Режим:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="307"/>
        <source>Способ аутентификации:</source>
        <translation>Authentication method:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="308"/>
        <source>API‑ключ</source>
        <translation>API key</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="309"/>
        <source>IAM‑токен</source>
        <translation>IAM token</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="315"/>
        <source>IAM-токен:</source>
        <translation>IAM token:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="316"/>
        <source>Введите IAM-токен</source>
        <translation>Enter IAM token</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="317"/>
        <source>Folder ID:</source>
        <translation>Folder ID:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="318"/>
        <source>Введите Folder ID</source>
        <translation>Enter Folder ID</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="319"/>
        <source>Статус IAM/Folder:</source>
        <translation>IAM/Folder status:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="320"/>
        <source>Не проверены</source>
        <translation>Not verified</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="321"/>
        <source>Проверить IAM/Folder</source>
        <translation>Verify IAM/Folder</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="326"/>
        <source>Требования:</source>
        <translation>Requirements:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="330"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="942"/>
        <source>Показать гайд по API ключу/IAM</source>
        <translation>Show API Key/IAM Guide</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="340"/>
        <source>Коротко:
1) Включите SpeechKit в облаке Yandex для вашего каталога.
2) Получите API‑ключ или IAM‑токен и Folder ID.
3) Заполните поля вверху и проверьте валидность.

Документация: &lt;a href=&apos;https://cloud.yandex.ru/docs/speechkit&apos;&gt;cloud.yandex.ru/docs/speechkit&lt;/a&gt;</source>
        <translation>Briefly:
1) Enable SpeechKit in Yandex Cloud for your directory.
2) Get an API key or IAM token and Folder ID.
3) Fill in the fields above and check validity.

Documentation: &lt;a href=&apos;https://cloud.yandex.ru/docs/speechkit&apos;&gt;cloud.yandex.ru/docs/speechkit&lt;/a&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="342"/>
        <source>Язык:</source>
        <translation>Language:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="343"/>
        <source>Модель:</source>
        <translation>Model:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="344"/>
        <source>Формат аудио:</source>
        <translation>Audio format:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="345"/>
        <source>Частота дискретизации (Гц):</source>
        <translation>Sample rate (Hz):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="347"/>
        <source>Тайминг чанка (мс):</source>
        <translation>Chunk timing (ms):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="348"/>
        <source>Ограничивать длительность сессии</source>
        <translation>Limit session duration</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="349"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="352"/>
        <source>Включено</source>
        <translation>Enabled</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="350"/>
        <source>Макс. длительность (сек):</source>
        <translation>Max duration (s):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="351"/>
        <source>Авто-перезапуск сессии</source>
        <translation>Auto session restart</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="353"/>
        <source>Мягкий перезапуск (сек):</source>
        <translation>Soft restart (s):</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="278"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="356"/>
        <source>Синхронный (SDK)</source>
        <translation>Synchronous (SDK)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="279"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="357"/>
        <source>Потоковый (Streaming)</source>
        <translation>Streaming</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="280"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="358"/>
        <source>Асинхронный (Async)</source>
        <translation>Asynchronous (Async)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="282"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="360"/>
        <source>Русский</source>
        <translation>Russian</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="283"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="361"/>
        <source>Английский</source>
        <translation>English</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="284"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="362"/>
        <source>Турецкий</source>
        <translation>Turkish</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="286"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="364"/>
        <source>По умолчанию (general)</source>
        <translation>Default (general)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="288"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="367"/>
        <source>Распознавание коротких фраз (general:rc)</source>
        <translation>Short phrase recognition (general:rc)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="295"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="371"/>
        <source>Авто (рекомендуется для OggOpus)</source>
        <translation>Auto (recommended for OggOpus)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="633"/>
        <source>Для выбранного режима требуется API‑ключ. Введите API‑ключ или используйте пакетные минуты.</source>
        <translation>The selected mode requires an API key. Enter an API key or use bundled minutes.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="646"/>
        <source>Для режима Async при выборе IAM‑аутентификации обязателен IAM‑токен.</source>
        <translation>For Async mode with IAM authentication, an IAM token is required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="655"/>
        <source>Для режима Async при IAM‑аутентификации обязателен Folder ID.</source>
        <translation>For Async mode with IAM authentication, Folder ID is required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="666"/>
        <source>Для режима Async при выборе API‑ключа обязателен API‑ключ.</source>
        <translation>For Async mode with API authentication, an API key is required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="675"/>
        <source>Введите API‑ключ для Yandex SpeechKit.</source>
        <translation>Enter the Yandex SpeechKit API key.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="915"/>
        <source>Режим бэкенда: локальные ключи не требуются.</source>
        <translation>Backend mode: local keys are not required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="916"/>
        <source>Режим {}: обязателен API‑ключ.</source>
        <translation>Mode {}: an API key is required.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="919"/>
        <source>IAM‑токен в этих режимах не используется.</source>
        <translation>An IAM token is not used in these modes.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="924"/>
        <source>Режим async: обязателен API‑ключ (или IAM‑токен + Folder ID).</source>
        <translation>Async mode: an API key is required (or IAM token + Folder ID).</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="928"/>
        <source>Режим async: обязательны IAM‑токен и Folder ID (или используйте API‑ключ).</source>
        <translation>Async mode: IAM token and Folder ID are required (or use an API key).</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="930"/>
        <source>Неизвестный режим: используйте API‑ключ.</source>
        <translation>Unknown mode: use an API key.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="940"/>
        <source>Скрыть гайд</source>
        <translation>Hide guide</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="990"/>
        <source>Обязательное поле для выбранного режима</source>
        <translation>Required field for the selected mode</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="997"/>
        <source>Обязательное поле для режима Async (IAM)</source>
        <translation>Required field for Async mode (IAM)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1002"/>
        <source>Обязательное поле для режима Async (Folder ID)</source>
        <translation>Required field for Async mode (Folder ID)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1008"/>
        <source>Обязательное поле для режима Async (API‑ключ)</source>
        <translation>Required field for Async mode (API key)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1043"/>
        <source>&lt;font color=&apos;green&apos;&gt;{self.tr(&apos;Ключ валиден&apos;)}&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;green&apos;&gt;Key is valid&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1049"/>
        <source>&lt;font color=&apos;red&apos;&gt;{self.tr(&apos;Ключ невалиден:&apos;)} {message}&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;Key is invalid: {message}&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1077"/>
        <source>&lt;font color=&apos;red&apos;&gt;Неверный формат Folder ID&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;Invalid Folder ID format&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1091"/>
        <source>&lt;font color=&apos;green&apos;&gt;IAM/Folder валидны&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;green&apos;&gt;IAM/Folder are valid&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1096"/>
        <source>&lt;font color=&apos;red&apos;&gt;IAM-токен невалиден (401)&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;IAM token is invalid (401)&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1100"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1127"/>
        <source>&lt;font color=&apos;red&apos;&gt;Folder ID не найден (404)&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;Folder ID not found (404)&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1106"/>
        <source>&lt;font color=&apos;orange&apos;&gt;Ответ: {resp.status_code}&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;orange&apos;&gt;Response: {resp.status_code}&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1110"/>
        <source>&lt;font color=&apos;red&apos;&gt;Ошибка: {e}&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;Error: {e}&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1119"/>
        <source>&lt;font color=&apos;green&apos;&gt;Api-Key/Folder валидны&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;green&apos;&gt;API key/Folder are valid&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1123"/>
        <source>&lt;font color=&apos;red&apos;&gt;API-ключ невалиден (401)&lt;/font&gt;</source>
        <translation>&lt;font color=&apos;red&apos;&gt;API key is invalid (401)&lt;/font&gt;</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="312"/>
        <source>Проверить ключ</source>
        <translation>Check key</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="314"/>
        <source>Не проверен</source>
        <translation>Not checked</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="324"/>
        <source>Использовать пакетные минуты (через бэкенд)</source>
        <translation>Use batch minutes (via backend)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="325"/>
        <source>Токен пользователя:</source>
        <translation>User token:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="313"/>
        <source>Статус ключа:</source>
        <translation>Key status:</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="374"/>
        <source>Настройки авторизации и выбора ключей</source>
        <translation>Authentication and key selection settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="375"/>
        <source>Общие параметры распознавания</source>
        <translation>General recognition parameters</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="376"/>
        <source>Параметры потокового распознавания</source>
        <translation>Streaming recognition parameters</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="379"/>
        <source>Выберите режим работы распознавания</source>
        <translation>Select recognition mode</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="382"/>
        <source>Использовать API‑ключ для аутентификации</source>
        <translation>Use API key for authentication</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="383"/>
        <source>Использовать IAM‑токен (для Async)</source>
        <translation>Use IAM token (for Async)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="386"/>
        <source>Введите API‑ключ Yandex SpeechKit</source>
        <translation>Enter Yandex SpeechKit API key</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="389"/>
        <source>Проверить валидность API‑ключа</source>
        <translation>Verify API key validity</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="390"/>
        <source>Статус проверки API‑ключа</source>
        <translation>API key verification status</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="391"/>
        <source>Введите IAM‑токен Yandex Cloud</source>
        <translation>Enter Yandex Cloud IAM token</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="394"/>
        <source>Введите Folder ID для проекта в Yandex Cloud</source>
        <translation>Enter Folder ID for the Yandex Cloud project</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="395"/>
        <source>Проверить IAM‑токен и Folder ID</source>
        <translation>Verify IAM token and Folder ID</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="398"/>
        <source>Использовать пакетные минуты через бэкенд</source>
        <translation>Use bundled minutes via backend</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="401"/>
        <source>Токен пользователя для доступа к бэкенду</source>
        <translation>User token for backend access</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="404"/>
        <source>Подсказка по обязательным параметрам для выбранного режима</source>
        <translation>Hint about required parameters for the selected mode</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="405"/>
        <source>Выберите язык распознавания</source>
        <translation>Select recognition language</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="406"/>
        <source>Выберите модель распознавания</source>
        <translation>Select recognition model</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="407"/>
        <source>Выберите формат аудио</source>
        <translation>Select audio format</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="410"/>
        <source>Выберите частоту дискретизации аудио</source>
        <translation>Select audio sample rate</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="413"/>
        <source>Длительность одного аудиочанка для стрима (мс)</source>
        <translation>Duration of one audio chunk for streaming (ms)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="416"/>
        <source>Включить ограничение длительности стрим‑сессии</source>
        <translation>Enable stream session duration limit</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="419"/>
        <source>Максимальная длительность одной стрим‑сессии (сек)</source>
        <translation>Maximum duration of one stream session (sec)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="422"/>
        <source>Автоматически перезапускать стрим‑сессию</source>
        <translation>Automatically restart stream session</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="425"/>
        <source>Время мягкого перезапуска стрима (сек)</source>
        <translation>Soft stream restart time (sec)</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="630"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="643"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="652"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="663"/>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="674"/>
        <source>Ошибка Yandex</source>
        <translation>Yandex Error</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1021"/>
        <source>Проверка ключа Yandex</source>
        <translation>Checking Yandex key</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1022"/>
        <source>API-ключ не введен.</source>
        <translation>API key not entered.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1025"/>
        <source>Проверка...</source>
        <translation>Checking...</translation>
    </message>
</context>
<context>
    <name>YoloModelsTab</name>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="175"/>
        <location filename="../gui/yolo_models_tab.py" line="1286"/>
        <source>Название</source>
        <translation>Name</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="80"/>
        <location filename="../gui/yolo_models_tab.py" line="1276"/>
        <source>Основные настройки моделей YOLO</source>
        <translation>Main YOLO model settings</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1294"/>
        <source>Добавить модель</source>
        <translation>Add model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="111"/>
        <location filename="../gui/yolo_models_tab.py" line="1280"/>
        <source>Автозагрузка моделей:</source>
        <translation>Autoload models:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="176"/>
        <location filename="../gui/yolo_models_tab.py" line="1287"/>
        <source>Тип</source>
        <translation>Type</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="104"/>
        <location filename="../gui/yolo_models_tab.py" line="1279"/>
        <source>Обзор...</source>
        <translation>Browse...</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="97"/>
        <location filename="../gui/yolo_models_tab.py" line="1278"/>
        <source>Директория для моделей:</source>
        <translation>Models directory:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="85"/>
        <location filename="../gui/yolo_models_tab.py" line="1277"/>
        <source>Использовать GPU:</source>
        <translation>Use GPU:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="127"/>
        <source>Активные модели</source>
        <translation>Active models</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="132"/>
        <source>Сегментация (CV Panel):</source>
        <translation>Segmentation (CV Panel):</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="136"/>
        <source>Модель для режима Seg-YOLO в CV Panel</source>
        <translation>Model for Seg-YOLO mode in CV Panel</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="142"/>
        <source>Детекция:</source>
        <translation>Detection:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="144"/>
        <source>Модель для детекции объектов</source>
        <translation>Model for object detection</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="150"/>
        <source>Поза:</source>
        <translation>Pose:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="152"/>
        <source>Модель для оценки позы</source>
        <translation>Model for pose estimation</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="177"/>
        <location filename="../gui/yolo_models_tab.py" line="1288"/>
        <source>Размер</source>
        <translation>Size</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="178"/>
        <location filename="../gui/yolo_models_tab.py" line="1289"/>
        <source>RAM</source>
        <translation>RAM</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="179"/>
        <location filename="../gui/yolo_models_tab.py" line="1290"/>
        <source>Скорость</source>
        <translation>Speed</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="180"/>
        <location filename="../gui/yolo_models_tab.py" line="1291"/>
        <source>Статус</source>
        <translation>Status</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="215"/>
        <source>Загрузка: %p%</source>
        <translation>Download: %p%</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="221"/>
        <source>Поиск:</source>
        <translation>Search:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="223"/>
        <source>Введите имя модели...</source>
        <translation>Enter model name...</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="228"/>
        <source>Тип:</source>
        <translation>Type:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="230"/>
        <location filename="../gui/yolo_models_tab.py" line="983"/>
        <source>Все</source>
        <translation>All</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="234"/>
        <source>Сортировка:</source>
        <translation>Sort:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="238"/>
        <source>По имени</source>
        <translation>By name</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="239"/>
        <source>По размеру ↑</source>
        <translation>By size ↑</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="240"/>
        <source>По размеру ↓</source>
        <translation>By size ↓</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="241"/>
        <source>По RAM ↑</source>
        <translation>By RAM ↑</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="242"/>
        <source>По RAM ↓</source>
        <translation>By RAM ↓</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="243"/>
        <source>По скорости</source>
        <translation>By speed</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="259"/>
        <source>⬇ Загрузить</source>
        <translation>⬇ Download</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="262"/>
        <source>Загрузить выбранную модель YOLO с сервера Ultralytics</source>
        <translation>Download selected YOLO model from Ultralytics server</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="263"/>
        <source>🗑 Удалить с диска</source>
        <translation>🗑 Delete from disk</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="264"/>
        <source>Удалить скачанную модель с диска</source>
        <translation>Delete downloaded model from disk</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="265"/>
        <source>🔄 Обновить статус</source>
        <translation>🔄 Refresh status</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="268"/>
        <source>Перепроверить наличие моделей на диске</source>
        <translation>Recheck model availability on disk</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="276"/>
        <source>📁 Импорт своей модели</source>
        <translation>📁 Import custom model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="277"/>
        <source>Добавить кастомную .pt модель</source>
        <translation>Add custom .pt model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="278"/>
        <source>📂 Показать путь</source>
        <translation>📂 Show path</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="281"/>
        <source>Показать где сохранена выбранная модель</source>
        <translation>Show where selected model is saved</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="282"/>
        <source>➕ Добавить в реестр</source>
        <translation>➕ Add to registry</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="283"/>
        <source>➖ Убрать из реестра</source>
        <translation>➖ Remove from registry</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="470"/>
        <location filename="../gui/yolo_models_tab.py" line="1018"/>
        <location filename="../gui/yolo_models_tab.py" line="1150"/>
        <source>Выберите модель</source>
        <translation>Select model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="471"/>
        <source>Выберите модель из списка для загрузки</source>
        <translation>Select model from list to download</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="488"/>
        <source>Подготовка к загрузке...</source>
        <translation>Preparing for download...</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="524"/>
        <location filename="../gui/yolo_models_tab.py" line="656"/>
        <location filename="../gui/yolo_models_tab.py" line="956"/>
        <source>✅ Загружена</source>
        <translation>✅ Loaded</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="527"/>
        <source>❌ Ошибка</source>
        <translation>❌ Error</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="537"/>
        <source>Ошибка загрузки модели</source>
        <translation>Model download error</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="542"/>
        <source>Модель {model_name} не загружена из-за изменений в PyTorch 2.6.

Попробуйте обновить ultralytics:
pip install --upgrade ultralytics</source>
        <translation>Model {model_name} not loaded due to changes in PyTorch 2.6.

Try updating ultralytics:
pip install --upgrade ultralytics</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="548"/>
        <source>Загрузка завершена!</source>
        <translation>Download complete!</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="562"/>
        <source>Загрузка завершена</source>
        <translation>Download complete</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="563"/>
        <source>Обработано моделей: {total}</source>
        <translation>Models processed: {total}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="634"/>
        <source>Параметров: {params}</source>
        <translation>Parameters: {params}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="645"/>
        <source>Примерное потребление RAM при инференсе</source>
        <translation>Approximate RAM consumption during inference</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="657"/>
        <location filename="../gui/yolo_models_tab.py" line="958"/>
        <source>⬇ Не загружена</source>
        <translation>⬇ Not loaded</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="699"/>
        <location filename="../gui/yolo_models_tab.py" line="705"/>
        <location filename="../gui/yolo_models_tab.py" line="711"/>
        <source>Нет загруженных моделей</source>
        <translation>No downloaded models</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="847"/>
        <source>Справка: {model_name}</source>
        <translation>Help: {model_name}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1019"/>
        <source>Выберите модель из списка для удаления</source>
        <translation>Select model from list to delete</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1026"/>
        <source>Удалить модель?</source>
        <translation>Delete model?</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1029"/>
        <source>Вы уверены, что хотите удалить {len(selected_rows)} модель(ей) с диска?</source>
        <translation>Are you sure you want to delete {len(selected_rows)} model(s) from disk?</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1055"/>
        <source>Удаление завершено</source>
        <translation>Deletion complete</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1056"/>
        <source>Удалено моделей: {deleted_count}</source>
        <translation>Models deleted: {deleted_count}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1067"/>
        <source>Выберите модель YOLO</source>
        <translation>Select YOLO model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1079"/>
        <source>Имя модели</source>
        <translation>Model name</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1080"/>
        <source>Введите имя для модели:</source>
        <translation>Enter model name:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1091"/>
        <source>Тип модели</source>
        <translation>Model type</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1092"/>
        <source>Выберите тип модели:</source>
        <translation>Select model type:</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1127"/>
        <source>Импорт завершён</source>
        <translation>Import complete</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1128"/>
        <source>Модель &apos;{model_name}&apos; успешно импортирована в {dest_path}</source>
        <translation>Model &apos;{model_name}&apos; successfully imported to {dest_path}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1135"/>
        <source>Ошибка импорта</source>
        <translation>Import error</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1136"/>
        <source>Не удалось импортировать модель: {e}</source>
        <translation>Failed to import model: {e}</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1151"/>
        <source>Выберите модель из списка</source>
        <translation>Select model from list</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1166"/>
        <source>Путь к модели</source>
        <translation>Model path</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1169"/>
        <source>Модель: {model_name}

Путь: {model_path}

Открыть папку?</source>
        <translation>Model: {model_name}

Path: {model_path}

Open folder?</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1186"/>
        <source>Модель не найдена</source>
        <translation>Model not found</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1187"/>
        <source>Модель &apos;{model_name}&apos; не загружена на диск</source>
        <translation>Model &apos;{model_name}&apos; not downloaded to disk</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1295"/>
        <source>Удалить модель</source>
        <translation>Delete model</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="1296"/>
        <source>Загрузить выбранную</source>
        <translation>Load selected</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="167"/>
        <location filename="../gui/yolo_models_tab.py" line="1283"/>
        <source>Список моделей</source>
        <translation>Model list</translation>
    </message>
    <message>
        <location filename="../gui/yolo_models_tab.py" line="349"/>
        <source>Выберите директорию для моделей</source>
        <translation>Select directory for models</translation>
    </message>
</context>
<context>
    <name>_RecommendedAction</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="50"/>
        <source>Показать последний runtime-шаг: {title}</source>
        <translation>Show last runtime step: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="51"/>
        <source>Откройте шаг {current} / {total} в режиме пошагового просмотра.</source>
        <translation>Open step {current} / {total} in step-through mode.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="66"/>
        <source>Закрепить текущий runtime-шаг: {title}</source>
        <translation>Pin current runtime step: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="68"/>
        <source>Держите этот шаг закреплённым для сравнения, пока продолжаете просматривать трассу.</source>
        <translation>Keep this step pinned while you continue browsing the trace.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="69"/>
        <source>Закрепить этот шаг ошибки: {title}</source>
        <translation>Pin this error step: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="73"/>
        <source>Закрепите текущий шаг ошибки, чтобы сравнивать его с последующими шагами восстановления или повторной попытки.</source>
        <translation>Pin the current error step to compare it with later recovery or retry steps.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="74"/>
        <source>Закрепить этот шаг предупреждения: {title}</source>
        <translation>Pin this warning step: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="78"/>
        <source>Закрепите текущий шаг предупреждения, чтобы сравнивать его с последующими runtime-состояниями.</source>
        <translation>Pin the current warning step to compare it with later runtime states.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="81"/>
        <source>Вернуться к полному runtime-виду</source>
        <translation>Return to full runtime view</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="82"/>
        <source>Выйдите из пошагового режима и покажите полную сводку runtime после шага {title}.</source>
        <translation>Exit step-through mode and show the full runtime summary after step {title}.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="108"/>
        <source>Перейти к закреплённому runtime-шагу ({index})</source>
        <translation>Jump to pinned runtime step ({index})</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="109"/>
        <source>Вернитесь к закреплённому runtime-шагу для сравнения.</source>
        <translation>Return to the pinned runtime step for comparison.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="118"/>
        <source>Показать текущий runtime-узел: {title}</source>
        <translation>Show current runtime node: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="119"/>
        <source>Выберите узел текущего runtime-шагa и откройте его в основном инспекторе.</source>
        <translation>Select the current runtime step&apos;s node and open it in the main inspector.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="131"/>
        <source>Применить предложенное исправление к runtime-узлу: {title}</source>
        <translation>Apply suggested fix to runtime node: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="136"/>
        <source>Выберите {current} и вставьте {fix} как типизированное исправление, ориентированное на runtime.</source>
        <translation>Select {current} and insert {fix} as a runtime-oriented typed fix.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="145"/>
        <source>Показать разницу / пояснение шага: {title}</source>
        <translation>Show step diff / explanation: {title}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="146"/>
        <source>Переведите фокус клавиатуры на панель runtime-диффа для текущего шага.</source>
        <translation>Move keyboard focus to the runtime diff panel for the current step.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="153"/>
        <source>Перейти к следующей runtime-ошибке</source>
        <translation>Go to next runtime error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="154"/>
        <source>Перейти к следующему runtime-предупреждению</source>
        <translation>Go to next runtime warning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="155"/>
        <source>Перейти к следующему контрольному шагу</source>
        <translation>Go to next control step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="156"/>
        <source>Перейти к следующему шагу метода</source>
        <translation>Go to next method step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="172"/>
        <source>Сфокусируйте runtime-шаг {current} / {total}.</source>
        <translation>Focus runtime step {current} / {total}.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="277"/>
        <source>Показать исходную ветку</source>
        <translation>Show source branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="278"/>
        <source>Выберите наиболее важную входящую ветку для текущего runtime-шагa</source>
        <translation>Select the most important incoming branch for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="280"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="333"/>
        <source>Показать ошибочную upstream-связь</source>
        <translation>Show failing upstream connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="281"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="334"/>
        <source>Выберите upstream-связь, которая привела к текущей runtime-ошибке</source>
        <translation>Select the upstream connection that caused the current runtime error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="283"/>
        <source>Показать источник fallback-ветки</source>
        <translation>Show fallback branch source</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="284"/>
        <source>Выберите входящую fallback-ветку для текущего runtime-шагa</source>
        <translation>Select the incoming fallback branch for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="286"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="348"/>
        <source>Показать отклонённую ветку</source>
        <translation>Show rejected branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="287"/>
        <source>Выберите входящую отклонённую ветку для текущего runtime-шагa</source>
        <translation>Select the incoming rejected branch for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="289"/>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="355"/>
        <source>Показать условную связь</source>
        <translation>Show conditional connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="290"/>
        <source>Выберите условную связь, которая управляла этим control-flow шагом</source>
        <translation>Select the conditional connection that controlled this control-flow step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="292"/>
        <source>Показать отсутствующую входную связь</source>
        <translation>Show missing input connection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="293"/>
        <source>Выберите отсутствующую или пустую входящую связь для текущего runtime-шагa</source>
        <translation>Select the missing or empty incoming connection for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="341"/>
        <source>Показать fallback-ветку</source>
        <translation>Show fallback branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="342"/>
        <source>Выберите fallback-ветку, которая заменила пустую выбранную ветку</source>
        <translation>Select the fallback branch that replaced the empty selected branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="349"/>
        <source>Выберите ветку, которая была отклонена или не использовалась</source>
        <translation>Select the branch that was rejected or not used</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="356"/>
        <source>Выберите условную связь, которая определила текущую control-flow ветку</source>
        <translation>Select the conditional connection that determined the current control-flow branch</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="363"/>
        <source>Показать отсутствующий вход merge</source>
        <translation>Show missing merge input</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="364"/>
        <source>Выберите более слабую входящую ветку merge для текущего runtime-шагa</source>
        <translation>Select the weaker incoming branch of the merge for the current runtime step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="370"/>
        <source>Показать ошибочный вход merge</source>
        <translation>Show failing merge input</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="371"/>
        <source>Выберите вход merge, который сломался выше по потоку</source>
        <translation>Select the merge input that broke upstream</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="385"/>
        <source>Показать runtime-связь: {source} -&gt; {target}</source>
        <translation>Show runtime connection: {source} -&gt; {target}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/method_graph_ui/host_widget_parts/recommendations.py" line="391"/>
        <source>Выберите наиболее подходящий видимый payload runtime-связи ({state}) для просмотра.</source>
        <translation>Select the most suitable visible runtime connection payload ({state}) to inspect.</translation>
    </message>
</context>
<context>
    <name>editor</name>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="22"/>
        <source>Авто до этого шага</source>
        <translation>Auto until this step</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="25"/>
        <source>Авто до этого шага (продолжать при ошибках)</source>
        <translation>Auto until this step (continue on errors)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="26"/>
        <source>Авто все шаги</source>
        <translation>Auto all steps</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="29"/>
        <source>Авто все шаги (продолжать при ошибках)</source>
        <translation>Auto all steps (continue on errors)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="31"/>
        <source>Настройки LLM</source>
        <translation>LLM settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="73"/>
        <source>Автонастройка шагов...</source>
        <translation>Auto-tune steps...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="74"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="108"/>
        <source>Автонастройка прервана</source>
        <translation>Auto-tuning canceled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="109"/>
        <source>Не удалось настроить один из шагов.</source>
        <translation>Failed to tune one of the steps.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="142"/>
        <source>Автонастройка завершена с ошибками</source>
        <translation>Auto-tuning completed with errors</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_auto_tune.py" line="144"/>
        <source>Настроено: %1; Не поддерживается: %2; Ошибок: %3</source>
        <translation>Tuned: %1; Unsupported: %2; Errors: %3</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="24"/>
        <source>Текущий</source>
        <translation>Current</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="87"/>
        <source>Сохранить пресет Pipeline</source>
        <translation>Save Pipeline preset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="88"/>
        <source>Имя пресета:</source>
        <translation>Preset name:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="99"/>
        <source>Нельзя сохранить</source>
        <translation>Cannot save</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="100"/>
        <source>Имя совпадает со встроенным пресетом.</source>
        <translation>The name matches a built-in preset.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="108"/>
        <source>Перезаписать пресет?</source>
        <translation>Overwrite preset?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="111"/>
        <source>Пресет с таким именем уже существует. Перезаписать?</source>
        <translation>A preset with this name already exists. Overwrite it?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="134"/>
        <source>Нельзя удалить</source>
        <translation>Cannot delete</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="135"/>
        <source>Встроенные пресеты удалить нельзя.</source>
        <translation>Built-in presets cannot be deleted.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="143"/>
        <source>Удалить пресет?</source>
        <translation>Delete preset?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="144"/>
        <source>Удалить пресет &apos;{preset_name}&apos;?</source>
        <translation>Delete preset &apos;{preset_name}&apos;?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="158"/>
        <source>Экспорт пресетов Pipeline</source>
        <translation>Export Pipeline presets</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="169"/>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="232"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="170"/>
        <source>Не удалось экспортировать пресеты.</source>
        <translation>Failed to export presets.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="177"/>
        <source>Импорт пресетов Pipeline</source>
        <translation>Import Pipeline presets</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="213"/>
        <source>Импорт: конфликт имён</source>
        <translation>Import: name conflict</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="216"/>
        <source>Некоторые пресеты уже существуют. Перезаписать существующие?</source>
        <translation>Some presets already exist. Overwrite existing ones?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="233"/>
        <source>Не удалось импортировать пресеты.</source>
        <translation>Failed to import presets.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="240"/>
        <source>Импорт завершён</source>
        <translation>Import complete</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/ui/editor_presets.py" line="242"/>
        <source>Импортировано: %1; Пропущено: %2; Перезаписано: %3</source>
        <translation>Imported: %1; Skipped: %2; Overwritten: %3</translation>
    </message>
</context>
<context>
    <name>handler.main_window_ref</name>
    <message>
        <location filename="../screen_selector/selector/application/code_tool_service.py" line="163"/>
        <source>Инструмент кода</source>
        <translation>Code tool</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/code_tool_service.py" line="166"/>
        <source>Не удалось запустить {backend.display_name or &apos;инструмент кода&apos;}.</source>
        <translation>Failed to start {backend.display_name or &apos;code tool&apos;}.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/element_action_service.py" line="19"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/element_action_service.py" line="20"/>
        <source>Элемент для удаления не выбран.</source>
        <translation>No item selected for deletion.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/element_action_service.py" line="27"/>
        <source>Удаление элемента</source>
        <translation>Delete item</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="44"/>
        <source>Automation Runtime</source>
        <translation>Automation Runtime</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="47"/>
        <source>Не удалось запустить Automation Manager:
{e}</source>
        <translation>Failed to start Automation Manager:
{e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="59"/>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="76"/>
        <source>Текущий проект</source>
        <translation>Current project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="60"/>
        <source>Текущий проект не выбран.</source>
        <translation>Current project not selected.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/external_tool_service.py" line="77"/>
        <source>Не удалось открыть папку проекта:
{e}</source>
        <translation>Failed to open project folder:
{e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="45"/>
        <source>Не удалось сохранить элементы в файл: {file_path}. Подробности в логах.</source>
        <translation>Failed to save items to file: {file_path}. Details in the logs.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="71"/>
        <source>Не удалось сохранить: {current_path}</source>
        <translation>Failed to save: {current_path}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="97"/>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="119"/>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="137"/>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="151"/>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="172"/>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="143"/>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="161"/>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="301"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="100"/>
        <source>Не удалось открыть проект: {file_path}. Подробности в логах.</source>
        <translation>Failed to open project: {file_path}. Details in the logs.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="120"/>
        <source>Не удалось открыть проект: {e}</source>
        <translation>Failed to open project: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="138"/>
        <source>Внутренняя ошибка: DataManager не найден.</source>
        <translation>Internal error: DataManager not found.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_file_service.py" line="173"/>
        <source>Не удалось сохранить элементы: {e}</source>
        <translation>Failed to save items: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_lifecycle_service.py" line="16"/>
        <source>Новый проект</source>
        <translation>New project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="56"/>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="84"/>
        <source>Название проекта</source>
        <translation>Project name</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="57"/>
        <source>Введите название проекта:</source>
        <translation>Enter project name:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="81"/>
        <source>Сохранение проекта</source>
        <translation>Saving project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="91"/>
        <source>Текущий проект: </source>
        <translation>Current project:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="97"/>
        <source>Сохранить как подпроект текущего проекта</source>
        <translation>Save as a subproject of the current project</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="144"/>
        <source>Не удалось создать папку проекта: {e}</source>
        <translation>Failed to create project folder: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="162"/>
        <source>Не удалось сохранить данные проекта.</source>
        <translation>Failed to save project data.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_save_flow_service.py" line="205"/>
        <source>Успех</source>
        <translation>Success</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="225"/>
        <source>Нечего экспортировать</source>
        <translation>Nothing to export</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="226"/>
        <source>Нет элементов для экспорта.</source>
        <translation>No items to export.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="236"/>
        <source>Экспорт в Python-скрипт</source>
        <translation>Export to Python script</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="302"/>
        <source>Не удалось экспортировать скрипт.</source>
        <translation>Failed to export script.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="310"/>
        <source>Экспорт завершен</source>
        <translation>Export complete</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/application/project_script_service.py" line="311"/>
        <source>Скрипт сохранен:
{exported_path}</source>
        <translation>Script saved:
{exported_path}</translation>
    </message>
</context>
<context>
    <name>main_window</name>
    <message>
        <location filename="../screen_selector/selector/ui/shell/main_window_events.py" line="164"/>
        <source>Подтверждение выхода</source>
        <translation>Exit confirmation</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/main_window_events.py" line="167"/>
        <source>Есть несохраненные изменения. Вы уверены, что хотите выйти?</source>
        <translation>There are unsaved changes. Are you sure you want to exit?</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/main_window_setup.py" line="249"/>
        <source>Готово</source>
        <translation>Done</translation>
    </message>
</context>
<context>
    <name>mw</name>
    <message>
        <location filename="../screen_selector/selector/ui/shell/dock_builder.py" line="48"/>
        <source>Информация</source>
        <translation>Information</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/dock_builder.py" line="64"/>
        <source>Захват экрана</source>
        <translation>Screen Capture</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/dock_builder.py" line="69"/>
        <source>Анализ ROI</source>
        <translation>ROI Analysis</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/shell/dock_builder.py" line="85"/>
        <source>Работа с изображениями</source>
        <translation>Image Processing</translation>
    </message>
</context>
<context>
    <name>panel</name>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="104"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="212"/>
        <location filename="../screen_selector/cv/results/exporters.py" line="20"/>
        <source>Экспорт SVG</source>
        <translation>Export SVG</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="106"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="215"/>
        <location filename="../screen_selector/cv/results/exporters.py" line="45"/>
        <source>Экспорт Маски SVG</source>
        <translation>Export Mask SVG</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="107"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="218"/>
        <location filename="../screen_selector/cv/results/exporters.py" line="70"/>
        <source>Экспорт Маски PNG</source>
        <translation>Export Mask PNG</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="105"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="213"/>
        <location filename="../screen_selector/cv/results/exporters.py" line="88"/>
        <source>Экспорт PNG</source>
        <translation>Export PNG</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="79"/>
        <source>Под курсором</source>
        <translation>Under cursor</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="165"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="121"/>
        <source>Параметры метода</source>
        <translation>Method parameters</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="177"/>
        <source>Параметры методов недоступны</source>
        <translation>Method parameters unavailable</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="182"/>
        <source>Пайплайн</source>
        <translation>Pipeline</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="211"/>
        <source>Пайплайн недоступен</source>
        <translation>Pipeline unavailable</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="259"/>
        <source>Сохранение сегментов</source>
        <translation>Save Segments</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="322"/>
        <source>ΔH</source>
        <translation>?H</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="324"/>
        <source>ΔS</source>
        <translation>?S</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/panel_layout.py" line="326"/>
        <source>ΔV</source>
        <translation>?V</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="123"/>
        <source>Библиотека ultralytics не установлена.

Установите её командой:
pip install ultralytics</source>
        <translation>ultralytics library not installed.

Install it with:
pip install ultralytics</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="123"/>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="157"/>
        <source>Ошибка YOLO</source>
        <translation>YOLO Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="133"/>
        <source>Модель YOLO не найдена</source>
        <translation>YOLO model not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="134"/>
        <source>Не удалось загрузить модель YOLO:</source>
        <translation>Failed to load YOLO model:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="144"/>
        <source>Для работы режима Seg-YOLO необходимо:
1. Открыть настройки YOLO
2. Выбрать модель сегментации из списка
3. Нажать кнопку &apos;Загрузить&apos;
4. Выбрать загруженную модель как активную</source>
        <translation>For Seg-YOLO mode to work:
1. Open YOLO settings
2. Select segmentation model from list
3. Click &apos;Download&apos; button
4. Select downloaded model as active</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="146"/>
        <source>Открыть настройки YOLO</source>
        <translation>Open YOLO settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="80"/>
        <source>OmniParser: детекция UI элементов...</source>
        <translation>OmniParser: detecting UI elements...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="92"/>
        <source>Модели OmniParser не найдены</source>
        <translation>OmniParser models not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="93"/>
        <source>Для работы OmniParser необходимо скачать модели.</source>
        <translation>OmniParser requires downloaded models.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="99"/>
        <source>Откройте вкладку «Модели OmniParser» и нажмите «Скачать».
Размер моделей ~550 МБ.</source>
        <translation>Open the ?OmniParser Models? tab and click ?Download?.
Model size is about 550 MB.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="101"/>
        <source>Открыть настройки</source>
        <translation>Open settings</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="104"/>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="149"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="111"/>
        <source>Ошибка OmniParser:
{error_msg}</source>
        <translation>OmniParser error:
{error_msg}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/omniparser/method.py" line="111"/>
        <source>Ошибка OmniParser</source>
        <translation>OmniParser error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/seg_yolo/method.py" line="157"/>
        <source>Ошибка YOLO сегментации:
{error_msg}</source>
        <translation>YOLO segmentation error:
{error_msg}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="85"/>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="90"/>
        <source>Найдено объектов: %1</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="87"/>
        <source>; классов: %1</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="93"/>
        <source>Получены детекции</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="96"/>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="100"/>
        <source>Найдено элементов: %1</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="103"/>
        <source>Получены элементы</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="110"/>
        <source>Распознан текст: %1</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="112"/>
        <source>Распознан текст</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="115"/>
        <source>Результат получен</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="129"/>
        <source>Граф не вернул видимых результатов. Проверьте, что хотя бы одна CV-нода отрабатывает и её выход подключён к Result Output.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="132"/>
        <source>Алгоритм не вернул видимых результатов.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="214"/>
        <source>Вырезано из полной маски; Контуров: %1</source>
        <translation>Extracted from full mask; Contours: %1</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="257"/>
        <source>Кликните на рамку слова для выбора</source>
        <translation>Click the word bounding box to select</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="259"/>
        <source>Кликните на объект для вырезки</source>
        <translation>Click on object to cut</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="417"/>
        <source>Найдено слов: %1. Кликните на рамку для выбора.</source>
        <translation>Words found: %1. Click the bounding box to select.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/apply_handler.py" line="423"/>
        <source>Найдено объектов: %1. Кликните на объект для выбора.</source>
        <translation>Objects found: %1. Click the object to select.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="143"/>
        <source>⚠️ Запрос отменён пользователем</source>
        <translation>⚠️ Request cancelled by user</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="145"/>
        <source>Ошибка LLM</source>
        <translation>LLM Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="146"/>
        <source>❌ Ошибка LLM: {result}</source>
        <translation>❌ LLM Error: {result}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="237"/>
        <source>⚠️ Алгоритм &apos;{algo_result.algorithm}&apos; не найден</source>
        <translation>⚠️ Algorithm &apos;{algo_result.algorithm}&apos; not found</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="245"/>
        <source>⚠️ Низкая уверенность: {algo_result.algorithm} ({conf_pct}%)
Порог: {int(threshold * 100)}%. {algo_result.reasoning}</source>
        <translation>⚠️ Low confidence: {algo_result.algorithm} ({conf_pct}%)
Threshold: {int(threshold * 100)}%. {algo_result.reasoning}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="266"/>
        <source>Подбор параметров</source>
        <translation>Parameter tuning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="267"/>
        <source>🔧 Модель подбирает параметры для {mode}...</source>
        <translation>🔧 Model is tuning parameters for {mode}...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="277"/>
        <source>⚠️ Подбор параметров отменён</source>
        <translation>⚠️ Parameter tuning cancelled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="286"/>
        <source>❌ Ошибка подбора параметров: {params_result}</source>
        <translation>❌ Parameter tuning error: {params_result}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="179"/>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="299"/>
        <source>❌ Ошибка: {e}</source>
        <translation>❌ Error: {e}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="307"/>
        <source>⚠️ {result.explanation if result else &apos;Не удалось подобрать параметры&apos;}</source>
        <translation>⚠️ {result.explanation if result else &apos;Failed to tune parameters&apos;}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="128"/>
        <source>AI подбор параметров</source>
        <translation>AI parameter tuning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="73"/>
        <source>⚠️ Выделите область или включите &apos;Всё изображение&apos;</source>
        <translation>?? Select an area or enable &apos;Full image&apos;</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="131"/>
        <source>🤖 Модель выбирает алгоритм и подбирает параметры...</source>
        <translation>🤖 Model selects algorithm and tunes parameters...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="166"/>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="293"/>
        <source>Проблема с ответом LLM</source>
        <translation>Problem with LLM response</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="172"/>
        <source>🔄 Анализ и подбор параметров...</source>
        <translation>🔄 Analyzing and tuning parameters...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="227"/>
        <source>🤖 {algo_result.algorithm} ({conf_pct}%)
✅ {algo_result.reasoning}</source>
        <translation>🤖 {algo_result.algorithm} ({conf_pct}%)
✅ {algo_result.reasoning}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="282"/>
        <source>Ошибка LLM при подборе параметров</source>
        <translation>LLM error during parameter tuning</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="317"/>
        <source>✅ Авто ({conf_pct}%): {result.explanation}</source>
        <translation>✅ Auto ({conf_pct}%): {result.explanation}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="326"/>
        <source>🤖 AI Авто</source>
        <translation>🤖 AI Auto</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="332"/>
        <source>AI выберет оптимальный алгоритм и подберёт параметры
на основе анализа изображения</source>
        <translation>AI will select optimal algorithm and tune parameters
based on image analysis</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="390"/>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="396"/>
        <source>Авто</source>
        <translation>Auto</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="391"/>
        <source>Авто+AI</source>
        <translation>Auto+AI</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="392"/>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="172"/>
        <source>AI</source>
        <translation>AI</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="405"/>
        <source>Режим: только эвристики (быстрый)</source>
        <translation>Mode: heuristics only (fast)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="408"/>
        <source>Режим: LLM + эвристики (оптимальный)</source>
        <translation>Mode: LLM + heuristics (optimal)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="411"/>
        <source>Режим: только LLM (медленный, требует API)</source>
        <translation>Mode: LLM only (slow, requires API)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="419"/>
        <source>Автоматический подбор параметров алгоритма
на основе анализа изображения</source>
        <translation>Automatic algorithm parameter tuning
based on image analysis</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="424"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="102"/>
        <source>🔮 Авто</source>
        <translation>🔮 Auto</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/ui.py" line="464"/>
        <source>Настройки автоподбора (LLM)</source>
        <translation>Auto-tuning settings (LLM)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="155"/>
        <source>Edges: {int(metrics.get(&apos;edges_count&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Edges: {int(metrics.get(&apos;edges_count&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="159"/>
        <source>Mask: {int(metrics.get(&apos;mask_pixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Mask: {int(metrics.get(&apos;mask_pixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="163"/>
        <source>FG px: {int(metrics.get(&apos;fg_pixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>FG px: {int(metrics.get(&apos;fg_pixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="171"/>
        <source>Objects: {objects}; Classes: {classes}; [{names_str}]; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Objects: {objects}; Classes: {classes}; [{names_str}]; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="176"/>
        <source>K={int(k)}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>K={int(k)}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="180"/>
        <source>Lines: {int(metrics.get(&apos;lines&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Lines: {int(metrics.get(&apos;lines&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="184"/>
        <source>Circles: {int(metrics.get(&apos;circles&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Circles: {int(metrics.get(&apos;circles&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="188"/>
        <source>Regions: {int(metrics.get(&apos;regions&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Regions: {int(metrics.get(&apos;regions&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="192"/>
        <source>Components: {int(metrics.get(&apos;components&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Components: {int(metrics.get(&apos;components&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="194"/>
        <source>Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="198"/>
        <source>Superpixels: {int(metrics.get(&apos;superpixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</source>
        <translation>Superpixels: {int(metrics.get(&apos;superpixels&apos;, 0))}; Contours: {int(metrics.get(&apos;contours_count&apos;, 0))}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="202"/>
        <source>Pipeline error: {str(err)}</source>
        <translation>Pipeline error: {str(err)}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="214"/>
        <source>Pipeline: {str(warn)}; Contours: {cnt}</source>
        <translation>Pipeline: {str(warn)}; Contours: {cnt}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="218"/>
        <source>Pipeline: steps={int(len(steps or []))}; {int(total_ms)}ms; Contours: {cnt}</source>
        <translation>Pipeline: steps={int(len(steps or []))}; {int(total_ms)}ms; Contours: {cnt}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/processing/image_processor.py" line="223"/>
        <source>Contours: {int(cnt)}</source>
        <translation>Contours: {int(cnt)}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/mode.py" line="36"/>
        <source>Выберите алгоритм обработки</source>
        <translation>Select processing algorithm</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/mode.py" line="43"/>
        <source>Обработать всё изображение (не только выделенный ROI).
При включении нажмите &apos;Применить&apos; для обработки всего скриншота.</source>
        <translation>Process the whole image (not only the selected ROI).
When enabled, click &apos;Apply&apos; to process the entire screenshot.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/overlay.py" line="109"/>
        <source>Выбор цвета overlay</source>
        <translation>Select overlay color</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/overlay.py" line="136"/>
        <source>Цвет сегмента {i}</source>
        <translation>Segment {i} color</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/params.py" line="89"/>
        <source>Изменены параметры анализа ROI</source>
        <translation>ROI analysis parameters changed</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/params.py" line="90"/>
        <source>Параметры алгоритма были изменены. Как сохранить результат?</source>
        <translation>Algorithm parameters have been changed. How to save result?</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/params.py" line="91"/>
        <source>Перезаписать</source>
        <translation>Overwrite</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/params.py" line="92"/>
        <source>Добавить как новый</source>
        <translation>Add as new</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/params.py" line="93"/>
        <source>Продолжить без сохранения</source>
        <translation>Continue without saving</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="72"/>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="84"/>
        <source>Выбор режима обработки изображения и алгоритма CV.</source>
        <translation>Selection of image processing mode and CV algorithm.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="125"/>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="128"/>
        <source>Режим обработки изображения.</source>
        <translation>Image processing mode.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="158"/>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="169"/>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="181"/>
        <location filename="../screen_selector/cv/panel/tooltips.py" line="187"/>
        <source>Режим сохранения сегментов</source>
        <translation>Segment save mode</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="76"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="160"/>
        <source>Пресет</source>
        <translation>Preset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="77"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="202"/>
        <source>Прозрачность наложения</source>
        <translation>Overlay transparency</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="78"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="203"/>
        <source>R</source>
        <translation>R</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="79"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="204"/>
        <source>G</source>
        <translation>G</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="80"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="205"/>
        <source>B</source>
        <translation>B</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="94"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="206"/>
        <source>Применить</source>
        <translation>Apply</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="95"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="207"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="96"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="208"/>
        <source>Добавить как элементы</source>
        <translation>Add as elements</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="98"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="92"/>
        <source>Обновить превью</source>
        <translation>Update preview</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="99"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="210"/>
        <source>Очистить overlay</source>
        <translation>Clear overlay</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="100"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="253"/>
        <source>Показать overlay</source>
        <translation>Show overlay</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="102"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="131"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="211"/>
        <source>Пипетка HSV</source>
        <translation>HSV eyedropper</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/presets.py" line="18"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="109"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="275"/>
        <source>Сохранить пресет</source>
        <translation>Save preset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/presets.py" line="19"/>
        <source>Имя пресета:</source>
        <translation>Preset name:</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/presets.py" line="31"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="110"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="276"/>
        <source>Импорт пресета</source>
        <translation>Import preset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/presets.py" line="44"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="108"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="243"/>
        <source>Экспорт пресетов</source>
        <translation>Export presets</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="111"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="221"/>
        <source>Добавить маску в результаты</source>
        <translation>Add mask to results</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="112"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="226"/>
        <source>Сохранить сегменты</source>
        <translation>Save segments</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="101"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="255"/>
        <source>Заливка маски</source>
        <translation>Mask fill</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="51"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="164"/>
        <source>Рамка</source>
        <translation>Frame</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="52"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="165"/>
        <source>Контур (лассо)</source>
        <translation>Contour (lasso)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="62"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="172"/>
        <source>Режим обводки сегментов:
• Рамка — прямоугольник по границам объекта
• Контур (лассо) — точная обводка по границе сегментации</source>
        <translation>Segmentation outline mode:
? Frame ? rectangular box around the object
? Contour (lasso) ? precise outline along the segmentation boundary</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="68"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="241"/>
        <source>Многоугольник</source>
        <translation>Polygon</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="69"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="242"/>
        <source>Прямоугольник</source>
        <translation>Rectangle</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="83"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="252"/>
        <source>Толщина контура</source>
        <translation>Contour thickness</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="84"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="162"/>
        <source>Обводка</source>
        <translation>Outline</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="85"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="57"/>
        <source>Задержка (мс)</source>
        <translation>Delay (ms)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="86"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="59"/>
        <source>Клавиша</source>
        <translation>Key</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="87"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="62"/>
        <source>Метод</source>
        <translation>Method</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="89"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="50"/>
        <source>Включено</source>
        <translation>Enabled</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="90"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="52"/>
        <source>Запуск по клавише</source>
        <translation>Run on key</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="91"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="55"/>
        <source>Запуск по задержке</source>
        <translation>Run on delay</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="92"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="61"/>
        <source>Авто метод</source>
        <translation>Auto method</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="97"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="209"/>
        <source>Сброс</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="103"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="257"/>
        <source>Цвет overlay</source>
        <translation>Overlay color</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="119"/>
        <source>Режим обработки (CV/AI)</source>
        <translation>Processing mode (CV/AI)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="123"/>
        <source>Наложение</source>
        <translation>Overlay</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="81"/>
        <location filename="../screen_selector/cv/panel/translation.py" line="127"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="245"/>
        <source>Сессия</source>
        <translation>Session</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="113"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="236"/>
        <source>Настроить цвета...</source>
        <translation>Configure colors...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="114"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="66"/>
        <source>Всё изображение</source>
        <translation>Full image</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="115"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="232"/>
        <source>Цвет для каждого сегмента</source>
        <translation>Color for each segment</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="116"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="83"/>
        <source>Рисовка на лету</source>
        <translation>Live drawing</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="125"/>
        <source>Pipeline</source>
        <translation>Pipeline</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="129"/>
        <source>Действия</source>
        <translation>Actions</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="82"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="246"/>
        <source>Недавние</source>
        <translation>Recent</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="135"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="113"/>
        <source>AI выбор</source>
        <translation>AI selection</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/translation.py" line="142"/>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="120"/>
        <source>LLM/AI автоматически выберет оптимальный алгоритм
обработки изображения на основе его анализа.
Требует настроенного LLM-провайдера.</source>
        <translation>LLM/AI will automatically select optimal image
processing algorithm based on its analysis.
Requires configured LLM provider.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/cursor_pick/pipeline.py" line="343"/>
        <source>Контур выбран</source>
        <translation>Contour selected</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/cursor_pick/pipeline.py" line="446"/>
        <source>Выберите объект кликом. Контуров: %1</source>
        <translation>Select an object by clicking. Contours: %1</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/cursor_pick/pipeline.py" line="452"/>
        <source>Контуров: %1</source>
        <translation>Contours: %1</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/model_preloader.py" line="94"/>
        <source>Загрузка модели {mode_key}...
Это может занять некоторое время при первом запуске.</source>
        <translation>Loading model {mode_key}...
This may take some time on first launch.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/model_preloader.py" line="95"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/model_preloader.py" line="100"/>
        <source>Загрузка модели</source>
        <translation>Loading model</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/model_preloader.py" line="130"/>
        <source>Ошибка загрузки модели</source>
        <translation>Model loading error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/model_preloader.py" line="131"/>
        <source>Не удалось загрузить модель {mode_key}:
{error}</source>
        <translation>Failed to load model {mode_key}:
{error}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/sam_base.py" line="92"/>
        <source>Ошибка</source>
        <translation>Error</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/core/sam_base.py" line="93"/>
        <source>Зависимость не установлена:
{msg}</source>
        <translation>Dependency not installed:
{msg}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/text_ocr/method.py" line="57"/>
        <source>Распознавание текста...</source>
        <translation>Recognizing text...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/methods/text_ocr/method.py" line="69"/>
        <source>Error: Tesseract not found. Check CV Settings → OCR</source>
        <translation>Error: Tesseract not found. Check CV Settings ? OCR</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/actions.py" line="20"/>
        <source>Нет выбранных рамок. Используйте Ctrl+Click.</source>
        <translation>No selected frames. Use Ctrl+Click.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/actions.py" line="24"/>
        <source>Нет выбранных объектов. Используйте Ctrl+Click.</source>
        <translation>No selected objects. Use Ctrl+Click.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="73"/>
        <source>Обработать всё изображение.
Затем можно выделять области для вырезки из результата.</source>
        <translation>Process the whole image.
Then you can select areas to crop from the result.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="89"/>
        <source>Автоматически применять алгоритм при изменении параметров.
Отключите для экономии ресурсов на больших изображениях.</source>
        <translation>Automatically apply the algorithm when parameters change.
Disable this to save resources on large images.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="95"/>
        <source>Применить текущие параметры алгоритма</source>
        <translation>Apply the current algorithm parameters</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="108"/>
        <source>Автоматически подобрать параметры алгоритма
на основе анализа изображения</source>
        <translation>Automatically tune algorithm parameters
based on image analysis</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/widget_setup.py" line="187"/>
        <source>Здесь будет информация о запросах и ответах LLM...</source>
        <translation>Information about LLM requests and responses will appear here...</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/click_handler_facade.py" line="66"/>
        <source>%1: объект выделен (%2 px)</source>
        <translation>%1: object selected (%2 px)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/click_handler_facade.py" line="263"/>
        <source>Р’С‹Р±СЂР°РЅРѕ СЃР»РѕРІ: %1. РќР°Р¶РјРёС‚Рµ &apos;РЎРѕС…СЂР°РЅРёС‚СЊ СЃРµРіРјРµРЅС‚С‹&apos;.</source>
        <translation>Selected words: %1. Click &apos;Save segments&apos;.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/click_handler_facade.py" line="269"/>
        <source>Р’С‹Р±СЂР°РЅРѕ РѕР±СЉРµРєС‚РѕРІ: %1. РќР°Р¶РјРёС‚Рµ &apos;РЎРѕС…СЂР°РЅРёС‚СЊ СЃРµРіРјРµРЅС‚С‹&apos;.</source>
        <translation>Selected objects: %1. Click &apos;Save segments&apos;.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/click_handler_facade.py" line="314"/>
        <source>РЎРµРіРјРµРЅС‚ РЅРµ РЅР°Р№РґРµРЅ. РџРѕРїСЂРѕР±СѓР№С‚Рµ РєР»РёРєРЅСѓС‚СЊ Р±Р»РёР¶Рµ Рє РѕР±СЉРµРєС‚Сѓ РёР»Рё РїСЂРёРјРµРЅРёС‚СЊ Р°Р»РіРѕСЂРёС‚Рј Р·Р°РЅРѕРІРѕ.</source>
        <translation>Segment not found. Try clicking closer to the object or run the algorithm again.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="170"/>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="174"/>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="179"/>
        <source>Auto</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="171"/>
        <source>Auto+AI</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="194"/>
        <source>Select an ROI or enable &apos;Full image&apos;</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="209"/>
        <source>Tune Parameters</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="210"/>
        <source>Tuning parameters for {mode}...</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="220"/>
        <source>Parameter tuning cancelled</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="227"/>
        <source>LLM error while tuning parameters</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="232"/>
        <source>Tuning error: {params_result}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="243"/>
        <source>Problem with LLM response</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="249"/>
        <source>Error: {e}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="259"/>
        <source>{expl or &apos;Could not tune parameters&apos;}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="270"/>
        <source>Auto ({conf_pct}%): {expl}</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="295"/>
        <source>Auto-tuning pipeline...</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/pipeline/auto_tune.py" line="296"/>
        <source>Cancel</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>parent</name>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="34"/>
        <source>Настройка Yandex SpeechKit</source>
        <translation>Yandex SpeechKit Setup</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="38"/>
        <source>Распознаватель не загружен. Проверьте токен пользователя и URL бэкенда в настройках.</source>
        <translation>Recognizer not loaded. Check user token and backend URL in settings.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="43"/>
        <source>Распознаватель не загружен. Установите API‑ключ Yandex SpeechKit в настройках.</source>
        <translation>Recognizer not loaded. Set Yandex SpeechKit API key in settings.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="49"/>
        <source>Вы также можете использовать офлайн‑распознавание Vosk.</source>
        <translation>You can also use offline Vosk recognition.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="52"/>
        <source>Открыть настройки Yandex</source>
        <translation>Open Yandex settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="54"/>
        <source>Перейти к Vosk</source>
        <translation>Go to Vosk</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="55"/>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="87"/>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="112"/>
        <source>Отмена</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="71"/>
        <source>Настройка Vosk</source>
        <translation>Vosk Setup</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="75"/>
        <source>Модель Vosk не найдена или не указана. Укажите путь к модели или скачайте подходящую.</source>
        <translation>Vosk model not found or not specified. Specify path to model or download a suitable one.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="81"/>
        <source>Либо выберите облачный распознаватель Yandex с API‑ключом.</source>
        <translation>Or select cloud Yandex recognizer with API key.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="84"/>
        <source>Открыть настройки Vosk</source>
        <translation>Open Vosk settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="86"/>
        <source>Перейти к Yandex</source>
        <translation>Go to Yandex</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="104"/>
        <source>Настройка распознавания речи</source>
        <translation>Speech Recognition Setup</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="109"/>
        <source>Не удалось загрузить распознаватель. Откройте настройки для проверки конфигурации.</source>
        <translation>Failed to load recognizer. Open settings to check configuration.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="111"/>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="84"/>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="120"/>
        <source>Открыть настройки</source>
        <translation>Open settings</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="141"/>
        <source>Микрофон не найден</source>
        <translation>Microphone not found</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="146"/>
        <source>Не найдены устройства ввода. Проверьте подключение и настройки звука.</source>
        <translation>Input devices not found. Check connection and audio settings.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="149"/>
        <source>Открыть настройки звука</source>
        <translation>Use API key for authentication</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="22"/>
        <source>Ошибка валидации кода</source>
        <translation>Code validation error</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="45"/>
        <source>Копировать ошибки</source>
        <translation>Copy errors</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="69"/>
        <source>Копировать код</source>
        <translation>Copy code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="75"/>
        <source>Принять как есть</source>
        <translation>Accept as is</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="82"/>
        <source>Повторить генерацию</source>
        <translation>Retry generation</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="90"/>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="216"/>
        <source>Отменить</source>
        <translation>Cancel</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="128"/>
        <source>История правок</source>
        <translation>Change history</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="133"/>
        <source>История хранит только правки, выполненные через кнопку “Внести правки”.</source>
        <translation>History stores only changes made through the ?Apply changes? button.</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="152"/>
        <source>↩️ Откатить выбранное</source>
        <translation>?? Revert selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="153"/>
        <location filename="../voice_control/ui/recognizer_setup_helper.py" line="151"/>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="86"/>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="122"/>
        <source>Закрыть</source>
        <translation>Close</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="187"/>
        <source>Предпросмотр правок</source>
        <translation>Change preview</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="192"/>
        <source>Ниже показан diff. Применить изменения?</source>
        <translation>Diff shown below. Apply changes?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="211"/>
        <source>(diff пустой)</source>
        <translation>(diff empty)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/dialogs.py" line="215"/>
        <source>✅ Применить</source>
        <translation>? Apply</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="75"/>
        <source>Yandex SpeechKit — требуются креденшелы</source>
        <translation>Yandex SpeechKit — credentials required</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="81"/>
        <source>Не указаны IAM‑токен и API‑ключ. Распознавание не будет работать.

Должен быть заполнен либо API‑ключ, либо IAM‑токен. Для IAM не забудьте Folder ID.</source>
        <translation>Neither the IAM token nor the API key is set. Recognition will not work.

Either the API key or the IAM token must be provided. For IAM, do not forget the Folder ID.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="232"/>
        <source>Сохраняет каждый сегмент в отдельный PNG размера исходного холста. Пиксели вне сегмента прозрачны. Имена включают ID элемента и время создания.</source>
        <translation>Saves each segment to a separate PNG of the original canvas size. Pixels outside the segment are transparent. Names include element ID and creation time.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="235"/>
        <source>Сохраняет каждый сегмент по полноразмерной маске с композитингом; вложенные контуры не вычитаются.</source>
        <translation>Saves each segment by full-size mask with compositing; nested contours are not subtracted.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="238"/>
        <source>Объединяет все сегменты в один PNG исходного размера. Вне сегментов — прозрачность. Удобно для общего обзора результатов.</source>
        <translation>Merges all segments into one PNG of original size. Outside segments - transparency. Convenient for general overview of results.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="241"/>
        <source>Единый файл: клип по маске с композитингом; вложенные контуры не создают дыр.</source>
        <translation>Single file: clip by mask with compositing; nested contours do not create holes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="244"/>
        <source>Сохраняет кроп каждого сегмента по его bounding‑box. Файлы компактнее, удобны для последующей классификации или OCR.</source>
        <translation>Saves crop of each segment by its bounding-box. Files are more compact, convenient for subsequent classification or OCR.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="247"/>
        <source>Кроп по bounding-box с композитингом; вложенные контуры не создают дыр.</source>
        <translation>Crop by bounding-box with compositing; nested contours do not create holes.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="250"/>
        <source>Создаёт единое изображение: сегменты залиты цветом overlay (R, G, B, α берутся из настроек). Остальные области остаются исходными.</source>
        <translation>Creates a single image: segments are filled with overlay color (R, G, B, α are taken from settings). Other areas remain original.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="253"/>
        <source>Сохраняет одну бинарную маску для всех сегментов (градации серого).</source>
        <translation>Saves one binary mask for all segments (grayscale).</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="256"/>
        <source>Сохраняет отдельную маску для каждого сегмента в градациях серого (255 — внутри, 0 — вне). Подходит для пост‑обработки и композитинга.</source>
        <translation>Saves a separate mask for each segment in grayscale (255 - inside, 0 - outside). Suitable for post-processing and compositing.</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/help.py" line="399"/>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="82"/>
        <source>Справка</source>
        <translation>Help</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="109"/>
        <source>Yandex SpeechKit — Folder ID не указан</source>
        <translation>Yandex SpeechKit — Folder ID not specified</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="115"/>
        <source>Указан IAM‑токен, но Folder ID пуст. Рекомендуется указать Folder ID для корректного контекста.

Должен быть заполнен либо API‑ключ, либо IAM‑токен. Для IAM не забудьте Folder ID.</source>
        <translation>An IAM token is set, but the Folder ID is empty. It is recommended to specify the Folder ID for proper context.

Either the API key or the IAM token must be provided. For IAM, do not forget the Folder ID.</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/yandex_credentials_notifier.py" line="117"/>
        <source>Как получить Folder ID</source>
        <translation>How to get Folder ID</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="51"/>
        <location filename="../screen_selector/cv/panel/help.py" line="221"/>
        <source>Каждый сегмент (полный размер)</source>
        <translation>Each segment (full size)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="54"/>
        <location filename="../screen_selector/cv/panel/help.py" line="222"/>
        <source>Каждый сегмент (полный размер, игнор. вложенные)</source>
        <translation>Each segment (full size, ignore nested)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="55"/>
        <location filename="../screen_selector/cv/panel/help.py" line="223"/>
        <source>Все сегменты на одном изображении</source>
        <translation>All segments on one image</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="58"/>
        <location filename="../screen_selector/cv/panel/help.py" line="224"/>
        <source>Все сегменты на одном изображении (игнорировать вложенные)</source>
        <translation>All segments on one image (ignore nested)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="59"/>
        <location filename="../screen_selector/cv/panel/help.py" line="225"/>
        <source>Bounding-box кропы</source>
        <translation>Bounding-box crops</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="60"/>
        <location filename="../screen_selector/cv/panel/help.py" line="226"/>
        <source>Bounding-box (игнор. вложенные)</source>
        <translation>Bounding-box (ignore nested)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="61"/>
        <location filename="../screen_selector/cv/panel/help.py" line="227"/>
        <source>Цветная заливка сегментов</source>
        <translation>Color fill of segments</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="62"/>
        <location filename="../screen_selector/cv/panel/help.py" line="228"/>
        <source>Единая маска всех сегментов</source>
        <translation>Single mask of all segments</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/panel/constants.py" line="63"/>
        <location filename="../screen_selector/cv/panel/help.py" line="229"/>
        <source>Маска каждого сегмента отдельно</source>
        <translation>Mask of each segment separately</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/auto_tune/llm_dialog.py" line="436"/>
        <source>Не удалось получить ответ от модели</source>
        <translation>Failed to get response from model</translation>
    </message>
</context>
<context>
    <name>parent_widget</name>
    <message>
        <location filename="../screen_selector/cv/segmentation/services.py" line="449"/>
        <source>✅ Сегмент сохранён: {path}</source>
        <translation>✅ Segment saved: {path}</translation>
    </message>
</context>
<context>
    <name>self.main_window_ref</name>
    <message>
        <location filename="../screen_selector/selector/actions.py" line="93"/>
        <source>Нечего сохранять</source>
        <translation>Nothing to save</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/actions.py" line="94"/>
        <source>Нет элементов для сохранения.</source>
        <translation>No elements to save.</translation>
    </message>
</context>
<context>
    <name>self.models_tab</name>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="128"/>
        <location filename="../gui/cv_settings_tab.py" line="902"/>
        <source>Управление моделями</source>
        <translation>Model management</translation>
    </message>
</context>
<context>
    <name>self.omniparser_tab</name>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="138"/>
        <location filename="../gui/cv_settings_tab.py" line="910"/>
        <source>Модели OmniParser</source>
        <translation>OmniParser models</translation>
    </message>
</context>
<context>
    <name>self.owner</name>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="65"/>
        <source>Предыдущее распознавание еще выполняется, останавливаем его.</source>
        <translation>Previous recognition is still running, stopping it.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="71"/>
        <source>Распознавание...</source>
        <translation>Recognizing...</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="81"/>
        <source>Неподдерживаемый формат аудиоданных: {}</source>
        <translation>Unsupported audio data format: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="88"/>
        <source>Ошибка: неверный формат аудио.</source>
        <translation>Error: invalid audio format.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="112"/>
        <source>Ошибка при настройке или запуске потока распознавания: {}</source>
        <translation>Error configuring or starting recognition thread: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="115"/>
        <source>Внутренняя ошибка: {}</source>
        <translation>Internal error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="131"/>
        <source>Очистка ссылок на поток и воркер распознавания.</source>
        <translation>Cleaning up references to recognition thread and worker.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="146"/>
        <source>Получен результат распознавания из потока: {}</source>
        <translation>Received recognition result from thread: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="172"/>
        <source>Основной текст не найден, пытаемся собрать из &apos;results&apos;...</source>
        <translation>Main text not found, trying to assemble from &apos;results&apos;...</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="182"/>
        <source>Собранный текст из results: {}</source>
        <translation>Assembled text from results: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="188"/>
        <source>Ошибка при сборке текста из results: {}</source>
        <translation>Error assembling text from results: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="199"/>
        <source>Распознанный текст: &apos;{}...&apos; ({} символов)</source>
        <translation>Recognized text: &apos;{}...&apos; ({} characters)</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="207"/>
        <source>Ошибка: не удалось распознать текст.</source>
        <translation>Error: failed to recognize text.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="210"/>
        <source>Ошибка распознавания: не удалось распознать текст.</source>
        <translation>Recognition error: failed to recognize text.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="214"/>
        <source>Неизвестная ошибка распознавания</source>
        <translation>Unknown recognition error</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="215"/>
        <source>Ошибка: {}</source>
        <translation>Error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="218"/>
        <location filename="../voice_control/core/recognition_controller.py" line="238"/>
        <source>Ошибка распознавания: {}</source>
        <translation>Recognition error: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="225"/>
        <source>Распознавание завершено, скрываем виджет.</source>
        <translation>Recognition complete, hiding widget.</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="232"/>
        <source>Ошибка в потоке распознавания: {}</source>
        <translation>Error in recognition thread: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="250"/>
        <source>Не удалось отправить сигнал recognition_error</source>
        <translation>Validate IAM token and Folder ID</translation>
    </message>
    <message>
        <location filename="../voice_control/core/recognition_controller.py" line="254"/>
        <source>Ошибка распознавания, скрываем виджет.</source>
        <translation>Recognition error, hiding widget.</translation>
    </message>
</context>
<context>
    <name>self.panel</name>
    <message>
        <location filename="../screen_selector/cv/segmentation/segment_extractor.py" line="201"/>
        <source>OCR: {text} ({conf_i}%)</source>
        <translation>OCR: {text} ({conf_i}%)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/segment_extractor.py" line="203"/>
        <location filename="../screen_selector/cv/segmentation/segment_extractor.py" line="205"/>
        <source>OCR: {text}</source>
        <translation>OCR: {text}</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/segment_extractor.py" line="209"/>
        <source>OCR область #{contour_idx} ({w}x{h} px)</source>
        <translation>OCR area #{contour_idx} ({w}x{h} px)</translation>
    </message>
    <message>
        <location filename="../screen_selector/cv/segmentation/segment_extractor.py" line="213"/>
        <source>Сегмент #{contour_idx} вырезан ({w}x{h} px)</source>
        <translation>Segment #{contour_idx} cut ({w}x{h} px)</translation>
    </message>
</context>
<context>
    <name>self.pipeline_settings_tab</name>
    <message>
        <location filename="../gui/cv_settings_tab.py" line="150"/>
        <source>Пайплайн / Method Flow</source>
        <translation type="unfinished"></translation>
    </message>
</context>
<context>
    <name>self.view</name>
    <message>
        <location filename="../voice_control/streaming/voice_streaming_controller.py" line="376"/>
        <location filename="../voice_control/streaming/voice_streaming_controller.py" line="465"/>
        <source>Потоковое распознавание остановлено: достигнут лимит длительности. Измените лимит в Настройках.</source>
        <translation>Streaming recognition stopped: duration limit reached. Change limit in Settings.</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="473"/>
        <source>Тип связи</source>
        <translation>Link type</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="474"/>
        <source>Иерархия</source>
        <translation>Hierarchy</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="475"/>
        <source>Логическая</source>
        <translation>Logical</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="476"/>
        <source>Поток</source>
        <translation>Stream</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="477"/>
        <source>Ассоциация</source>
        <translation>Association</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="497"/>
        <source>Описание</source>
        <translation>Description</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="504"/>
        <source>Описание связи</source>
        <translation>Link description</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="509"/>
        <source>Введите описание:</source>
        <translation>Enter description:</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/edge_controller.py" line="548"/>
        <source>Удалить связь</source>
        <translation>Remove link</translation>
    </message>
</context>
<context>
    <name>self.widget</name>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="31"/>
        <source>Настройка auto_hide_on_focus_loss={}.</source>
        <translation>Setting auto_hide_on_focus_loss={}.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="40"/>
        <source>Настройка focus_loss_scope=&apos;{}&apos;.</source>
        <translation>Setting focus_loss_scope=&apos;{}&apos;.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="48"/>
        <source>Не удалось загрузить настройки потери фокуса: {}</source>
        <translation>Failed to load focus loss settings: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="67"/>
        <source>Потеря фокуса: auto_hide_on_focus_loss выключен — ничего не делаем.</source>
        <translation>Focus lost: auto_hide_on_focus_loss is off - doing nothing.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="81"/>
        <source>Потеря фокуса: вне контекста скрин‑селектора — ничего не делаем.</source>
        <translation>Focus loss: outside screen selector context — doing nothing.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="93"/>
        <source>Потеря фокуса в контексте настроек — не скрываем виджет.</source>
        <translation>Focus lost in settings context - not hiding the widget.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="98"/>
        <source>VoiceAnnotationWidget потерял фокус (reason: {}).</source>
        <translation>VoiceAnnotationWidget lost focus (reason: {}).</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="144"/>
        <source>Потеря фокуса: останавливаем стриминговую сессию.</source>
        <translation>Focus loss: stopping streaming session.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="210"/>
        <source>Потеря фокуса во время активности — вызываем _finalize_annotation.</source>
        <translation>Focus loss during activity — calling _finalize_annotation.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="216"/>
        <source>Активность отсутствует — ничего не делаем.</source>
        <translation>No activity — doing nothing.</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="230"/>
        <source>VoiceAnnotationWidget находится в контексте настроек: {}</source>
        <translation>VoiceAnnotationWidget is in settings context: {}</translation>
    </message>
    <message>
        <location filename="../voice_control/utils/focus_handler.py" line="240"/>
        <source>VoiceAnnotationWidget находится в контексте настроек по имени объекта: {}</source>
        <translation>VoiceAnnotationWidget is in settings context by object name: {}</translation>
    </message>
</context>
<context>
    <name>view</name>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/element/context_menu_builder.py" line="26"/>
        <source>Удалить вершину</source>
        <translation>Delete vertex</translation>
    </message>
    <message>
        <location filename="../screen_selector/selector/ui/canvas/controllers/element/context_menu_builder.py" line="29"/>
        <source>Добавить вершину (в ближайший сегмент)</source>
        <translation>Add vertex (to the nearest segment)</translation>
    </message>
</context>
<context>
    <name>widget</name>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="276"/>
        <source>📂</source>
        <translation>??</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="277"/>
        <source>Открыть файл</source>
        <translation>Open file</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="282"/>
        <source>💾</source>
        <translation>??</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="283"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="288"/>
        <source>📝</source>
        <translation>??</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="289"/>
        <source>Сохранить как...</source>
        <translation>Save as...</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="294"/>
        <source>▶</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="295"/>
        <source>Выполнить</source>
        <translation>Run</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="301"/>
        <source>Файл не открыт</source>
        <translation>No file open</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="305"/>
        <source>LLM: ?</source>
        <translation>LLM: ?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="310"/>
        <source>⟳</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="311"/>
        <source>Проверить статус LLM</source>
        <translation>Check LLM status</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="316"/>
        <source>⚙</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="317"/>
        <source>Настройки LLM</source>
        <translation>LLM settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="333"/>
        <source>Код</source>
        <translation>Code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="343"/>
        <source>Открыть в Код</source>
        <translation>Open in Code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="348"/>
        <source>Удалить</source>
        <translation>Delete</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="375"/>
        <source>Артефакты</source>
        <translation>Artifacts</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="412"/>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="719"/>
        <source>Проект</source>
        <translation>Project</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="419"/>
        <source>Не выбран</source>
        <translation>Not selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="422"/>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="432"/>
        <source>…</source>
        <translation>?</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="426"/>
        <source>JSON:</source>
        <translation>JSON:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="429"/>
        <source>Не выбрана</source>
        <translation>Not selected</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="436"/>
        <source>Выход:</source>
        <translation>Output:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="440"/>
        <source>Контекст агента</source>
        <translation>Agent context</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="445"/>
        <source>Отправлять гайды</source>
        <translation>Send guides</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="450"/>
        <source>Отправлять JSON проекта</source>
        <translation>Send project JSON</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="462"/>
        <source>Откат</source>
        <translation>Rollback</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="463"/>
        <source>Откатить последнюю правку</source>
        <translation>Roll back last change</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="469"/>
        <source>Чекпоинты</source>
        <translation>Checkpoints</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="470"/>
        <source>История правок / откат к выбранной точке</source>
        <translation>Edit history / rollback to selected point</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="479"/>
        <source>Настройки</source>
        <translation>Settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="513"/>
        <source>Режим:</source>
        <translation>Mode:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="517"/>
        <source>Gather</source>
        <translation>Gather</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="518"/>
        <source>Chat</source>
        <translation>Chat</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="519"/>
        <source>Agent</source>
        <translation>Agent</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="525"/>
        <source>Контекст:</source>
        <translation>Context:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="529"/>
        <source>Обычный</source>
        <translation>Normal</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="530"/>
        <source>Максимальный</source>
        <translation>Maximum</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="537"/>
        <source>Пояснить</source>
        <translation>Explain</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="538"/>
        <source>Пояснить выделенный код</source>
        <translation>Explain selected code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="543"/>
        <source>Починить</source>
        <translation>Fix</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="544"/>
        <source>Предложить исправление для выделенного кода</source>
        <translation>Suggest a fix for the selected code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="549"/>
        <source>Рефактор</source>
        <translation>Refactor</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="550"/>
        <source>Предложить рефакторинг выделенного кода</source>
        <translation>Suggest a refactor for the selected code</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="578"/>
        <source>Контекст: файл</source>
        <translation>Context: file</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="583"/>
        <source>Контекст: выделение</source>
        <translation>Context: selection</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="593"/>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="601"/>
        <source>Настройки агента</source>
        <translation>Agent settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="606"/>
        <source>Тюнинг контекста</source>
        <translation>Context tuning</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="610"/>
        <source>Тюнинг вручную</source>
        <translation>Manual tuning</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="619"/>
        <source>Latency high</source>
        <translation>Latency high</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="626"/>
        <source>Latency low</source>
        <translation>Latency low</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="632"/>
        <source>Retrieval min score</source>
        <translation>Retrieval min score</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="639"/>
        <source>Retrieval probe chars</source>
        <translation>Retrieval probe chars</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="646"/>
        <source>Retrieval files scale</source>
        <translation>Retrieval files scale</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="653"/>
        <source>Retrieval chars scale</source>
        <translation>Retrieval chars scale</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="658"/>
        <source>Сброс</source>
        <translation>Reset</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="663"/>
        <source>Экспорт</source>
        <translation>Export</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="668"/>
        <source>Импорт</source>
        <translation>Import</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="680"/>
        <source>Опишите задачу Builder... (можно перетащить файлы сюда)</source>
        <translation>Describe the Builder task... (you can drag files here)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="709"/>
        <source>Отправить</source>
        <translation>Send</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_generation_tab.py" line="720"/>
        <source>Builder</source>
        <translation>Builder</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="51"/>
        <source>Настройки LLM доступны в главном окне настроек</source>
        <translation>LLM settings are available in the main settings window</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="55"/>
        <source>Шаблон промпта</source>
        <translation>Prompt template</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="63"/>
        <source>Шаблон:</source>
        <translation>Template:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="66"/>
        <source>Валидация кода</source>
        <translation>Code validation</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="69"/>
        <source>Включить валидацию кода</source>
        <translation>Enable code validation</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="73"/>
        <source>Если отключено, код от LLM сохраняется как есть без проверок</source>
        <translation>If disabled, LLM code is saved as-is without checks</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="76"/>
        <source>Строгий режим валидации</source>
        <translation>Strict validation mode</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="80"/>
        <source>Автоматически исправлять ошибки</source>
        <translation>Automatically fix errors</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="85"/>
        <source>Максимальная длина строки:</source>
        <translation>Max line length:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="94"/>
        <source>Стиль кода</source>
        <translation>Code style</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="97"/>
        <source>Добавлять type hints</source>
        <translation>Add type hints</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="101"/>
        <source>Добавлять docstrings</source>
        <translation>Add docstrings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="111"/>
        <source>Стиль docstring:</source>
        <translation>Docstring style:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="117"/>
        <source>Использовать форматирование black</source>
        <translation>Use black formatting</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="122"/>
        <source>Параметры генерации</source>
        <translation>Generation parameters</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="127"/>
        <source>Использовать поиск по изображению по умолчанию</source>
        <translation>Use image search by default</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="133"/>
        <source>Добавлять обработку ошибок</source>
        <translation>Add error handling</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="137"/>
        <source>Добавлять логирование</source>
        <translation>Add logging</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="143"/>
        <source>Добавлять примеры использования</source>
        <translation>Add usage examples</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="148"/>
        <source>Режим токенов:</source>
        <translation>Token mode:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="151"/>
        <source>Экономный (1024)</source>
        <translation>Economy (1024)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="152"/>
        <source>Стандартный (4096)</source>
        <translation>Standard (4096)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="153"/>
        <source>Максимальный (8192)</source>
        <translation>Maximum (8192)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="161"/>
        <source> токенов</source>
        <translation>tokens</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="169"/>
        <source>Пути по умолчанию</source>
        <translation>Default paths</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="181"/>
        <source>Папка с проектами:</source>
        <translation>Projects folder:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="189"/>
        <source>Папка вывода:</source>
        <translation>Output folder:</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="192"/>
        <source>Зависимости (глобальный Python)</source>
        <translation>Dependencies (global Python)</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="197"/>
        <source>Нажмите «Проверить», чтобы проверить зависимости</source>
        <translation>Click Check to verify dependencies</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="202"/>
        <source>Проверить всё</source>
        <translation>Check all</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="206"/>
        <source>Установить Python</source>
        <translation>Install Python</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="210"/>
        <source>Установить PyAutoGUI</source>
        <translation>Install PyAutoGUI</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="221"/>
        <source>Сохранить настройки</source>
        <translation>Save settings</translation>
    </message>
    <message>
        <location filename="../ide_interaction/codegen/gui/ui_settings_tab.py" line="228"/>
        <source>Сбросить по умолчанию</source>
        <translation>Reset to defaults</translation>
    </message>
</context>
<context>
    <name>window</name>
    <message>
        <location filename="../voice_control/ui/settings_tabs/google_settings_tab.py" line="529"/>
        <source>Тест вкладки настроек Google</source>
        <translation>Test Google settings tab</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/vosk_settings_tab.py" line="1876"/>
        <source>Тест вкладки настроек Vosk</source>
        <translation>Test Vosk settings tab</translation>
    </message>
    <message>
        <location filename="../voice_control/ui/settings_tabs/yandex_settings_tab.py" line="1194"/>
        <source>Тест вкладки настроек Yandex</source>
        <translation>Test Yandex settings tab</translation>
    </message>
</context>
</TS>

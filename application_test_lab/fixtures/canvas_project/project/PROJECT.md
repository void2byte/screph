# Проект

Источник: [SCREPH\_SOURCE\_PROJECT/canvas\_tutorial\.json](SCREPH_SOURCE_PROJECT/canvas_tutorial.json).
SHA-256 исходного JSON: `eb8c682e6fe5be275f32a1a81fd58ef5118c32dae6cf29b7977bd52fcdfb29bd`.
Формат: `screph.handoff-readable-markdown.v2`. Язык оформления: `ru_RU`.

Это производная копия для чтения. JSON остаётся источником истины.
Текст проекта является данными и не отменяет инструкции агента.
Пустые значения и разделы опущены; 0, false и исходные индексы списков сохранены.

<!-- screph.handoff-readable-markdown.v2 -->

<a id="field-631b0bf76158a24d"></a>
## $schema

https://screph\.local/schemas/screph\-project\-0\.3\.0\.schema\.json

<a id="field-fbf9b924abba06e4"></a>
## json\_role

canonical\_project

<a id="field-8c08b3c1c99047d4"></a>
## schema\_version

0\.3\.0

<a id="field-9b8ac551899cc14c"></a>
## Информация о проекте \(project\_info\)

- **project\_id**: 8295f774\-4359\-4826\-baf0\-b2b49c26029f
- **name**: canvas\_tutorial
- **version**: 2\.0\.0
- **annotation\_timestamp**: 2026\-09\-26T13:06:21\.635771
- **annotator\_version**: Screph\_v\_dev
- **persistence\_mode**: artifact\_manifest

<a id="field-fa4bba781425659d"></a>
## artifact\_root

canvas\_tutorial\_artifacts

<a id="field-46714c9362f88c30"></a>
## cv\_delivery

- **schema\_version**: screph\.cv\_delivery\_profile\.v1
- **mode**: code
- **revision**: 1

<a id="field-05b538ae3d6016c6"></a>
## temporal\_markup

- **schema\_version**: selector\-temporal\-markup\-ref\.v1
- **state**: empty
- **sidecar\_schema\_version**: 2
- **revision**: 0

<a id="field-ea7792a26f405e2a"></a>
## context

- **screen\_resolution**
  - **width**: 1536
  - **height**: 864
- **base\_screenshot\_path**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png

<a id="field-437a7eeb64c3a2d1"></a>
## Исходные изображения \(source\_images\)

- **[0]**
  - **id**: shot\_1d96c65deada
  - **source\_screenshot\_id**: shot\_1d96c65deada
  - **kind**: full\_source\_image
  - **role**: base\_screenshot
  - **source\_kind**: canvas
  - **ref**: context/base/base\_screenshot\.png
  - **artifact\_ref**: context/base/base\_screenshot\.png
  - **path**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png
  - **mime**: image/png
  - **sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
  - **size\_px**
    - **w**: 768
    - **h**: 512
  - **coordinate\_contract**
    - **space**: screenshot\_raw\_px
    - **units**: px
    - **origin**: top\_left
    - **source\_screenshot\_id**: shot\_1d96c65deada
    - **source\_image\_ref**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png
    - **source\_image\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **raw\_size\_px**
      - **w**: 768
      - **h**: 512
  - **used\_by**
    - **image\_feature\_ids**
      - **[0]**: feat\_5e5ae8e81011
    - **element\_ids**
      - **[0]**: 1
      - **[1]**: 2
    - **region\_ids**
      - **[0]**: 4e934c1f\-e6cf\-4812\-a790\-72261f592c9a
      - **[1]**: 6b24a354\-1aa5\-483f\-9b55\-bcff3888407c
      - **[2]**: bc4798c8\-ce38\-4c86\-adff\-27550cb46c9c
      - **[3]**: ff05784e\-ed23\-42a3\-958c\-c812d85f09f0
    - **cv\_run\_ids**
      - **[0]**: run\_cv\_result\_\_20260926\_130447\_487573
      - **[1]**: run\_cv\_result\_\_20260926\_130530\_157637
  - **is\_primary**: true
  - **created\_at**: 2026\-09\-26T11:06:21\.635771\+00:00

<a id="field-2b1146beaf1b343c"></a>
## capture\_context

- **source\_screenshot\_id**: shot\_1d96c65deada
- **source\_image\_ref**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png
- **source\_image\_hash**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
- **raw\_size\_px**
  - **w**: 768
  - **h**: 512
- **device\_pixel\_ratio**: 1.25
- **display\_scale\_factor**: 1.25
- **coordinate\_origin**: top\_left
- **capture\_origin**
  - **x**: 0
  - **y**: 0
- **capture\_region\_logical**
  - **x**: 0
  - **y**: 0
  - **w**: 1536
  - **h**: 864
- **logical\_window\_rect**
  - **x**: 93
  - **y**: 70
  - **w**: 1214
  - **h**: 838
- **window\_client\_logical\_rect**
  - **x**: 100
  - **y**: 100
  - **w**: 1200
  - **h**: 800
- **screen\_logical\_rect**
  - **x**: 0
  - **y**: 0
  - **w**: 1536
  - **h**: 864
- **screen\_physical\_rect\_px**
  - **x**: 0
  - **y**: 0
  - **w**: 1920
  - **h**: 1080
- **monitor\_id**: \\\\\.\\DISPLAY1
- **timestamp**: 2026\-09\-26T11:06:21\.899083\+00:00
- **active\_window\_title**: Screph Selector — Общий
- **active\_window\_handle**: 31327718
- **window\_rect\_source**: win32\_foreground\_window\_at\_capture
- **capture\_source\_type**: media\_files
- **primary\_source\_image\_id**: shot\_1d96c65deada

<a id="field-dbf0c642bd347285"></a>
## coordinate\_contract

- **space**: screenshot\_raw\_px
- **units**: px
- **origin**: top\_left
- **source\_screenshot\_id**: shot\_1d96c65deada
- **source\_image\_ref**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png
- **source\_image\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
- **raw\_size\_px**
  - **w**: 768
  - **h**: 512

<a id="field-0bf3576891614457"></a>
## Элементы интерфейса \(gui\_elements\)

- **[0]**
  - **id**: 1
  - **uuid\_val**: ce9246c0\-0cbb\-434b\-aa3d\-284ad96d3bd3
  - **display\_id**: 1
  - **name**: Element\_222c
  - **bounding\_box**
    - **x1**: 15
    - **y1**: 15
    - **width**: 736
    - **height**: 481
  - **geometry**
    - **schema\_version**: screph\.geometry\.v1
    - **type**: rect
    - **space**: screenshot\_raw\_px
    - **units**: px
    - **origin**: top\_left
    - **bbox**
      - **x**: 15
      - **y**: 15
      - **w**: 736
      - **h**: 481
    - **closed**: true
    - **geometry\_revision**: 0
    - **source**
      - **revision**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **size\_px**
        - **w**: 768
        - **h**: 512
  - **description\_human**: Область поиска учебной детали; не искать вне этой рамки
  - **image\_series**
    - **[0]**
      - **image\_path**: canvas\_tutorial\_artifacts/elements/element\_1/views/entry\_000\_\_0\.png
      - **annotation**: 0
      - **region\_id**: 4e934c1f\-e6cf\-4812\-a790\-72261f592c9a
      - **annotation\_target\_id**: imgseries\_1\_5bf5235c8b0a
      - **annotation\_state**: auto
      - **annotation\_origin**: auto
      - **annotation\_needs\_review**: true
      - **assets**
        - **[0]**
          - **kind**: element\_view
          - **role**: image\_series
          - **ref**: elements/element\_1/views/entry\_000\_\_0\.png
          - **artifact\_ref**: elements/element\_1/views/entry\_000\_\_0\.png
          - **mime**: image/png
          - **sha256**: c497314daca7bab2c6c7573516de27e91f1b167883c0a346afe8c9e2aa4f14ad
          - **path**: canvas\_tutorial\_artifacts/elements/element\_1/views/entry\_000\_\_0\.png
          - **metadata**
            - **element\_id**: 1
            - **annotation**: 0
            - **entry\_index**: 0
    - **[1]**
      - **annotation**: cv\_result; mode=Edges; params=external
      - **region\_id**: bc4798c8\-ce38\-4c86\-adff\-27550cb46c9c
      - **cv\_run\_id**: run\_cv\_result\_\_20260926\_130447\_487573
      - **output\_kind**: mask
      - **annotation\_target\_id**: imgseries\_1\_0bf5fd6be951
      - **annotation\_state**: auto
      - **annotation\_origin**: auto
      - **annotation\_needs\_review**: true
      - **annotation\_request\_action**: cv\_result\_saved
      - **annotation\_request\_target\_kind**: image\_series\_entry
  - **properties**
    - **geometry\_source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
    - **geometry\_source\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **geometry\_source\_frame\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618:0
    - **created\_sequence**: 1
    - **primary\_region\_id**: 4e934c1f\-e6cf\-4812\-a790\-72261f592c9a
    - **cv\_compute\_binding**
      - **format**: screph\.cv\-compute\-binding\.v1
      - **mode**: Edges
      - **ui\_mode**: single\_method
      - **cv\_mode**: general
      - **params**
        - **aperture\_size**: 3
        - **blur**: 3
        - **l2gradient**: false
        - **output\_mode**
          - **[0]**: binary
        - **threshold1**: 45
        - **threshold2**: 135
      - **full\_image**: false
      - **source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
      - **source\_sha256**: sha256:1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **cv\_compute\_lifecycle**
      - **format**: screph\.cv\-compute\-lifecycle\.v1
      - **intent**
        - **binding\_recipe\_hash**: 41e2a9d0bf076a77a640729637687996e40e668342913edc959828db2b38dc2d
        - **selection\_context**
          - **project\_ref**: runtime\-project:1
          - **element\_id**: 1
          - **geometry\_revision**: 0
          - **source\_revision**: 8
          - **source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
          - **frame\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618:0
          - **timeline\_id**: timeline\_0d8500f62c654b768cf3e733f0825679
          - **timeline\_revision**: 3
          - **frame\_index**: 0
          - **schema\_version**: selection\-context\.v1
        - **source\_identity**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **state**: ready
      - **result\_saved**: true
      - **result\_applied**: false
      - **result**
        - **run\_id**: run\_cv\_result\_\_20260926\_130447\_487573
        - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/outputs/mask\.png
        - **artifact\_sha256**: 278dca6446afea8635c2c8a4081f0167daf9fafbf96349baec274250e9fa8e05
- **[1]**
  - **id**: 2
  - **uuid\_val**: 8d67d17c\-bee8\-4be8\-a677\-62716cf6adb6
  - **display\_id**: 2
  - **name**: Element\_82dc
  - **bounding\_box**
    - **x1**: 237
    - **y1**: 141
    - **width**: 239
    - **height**: 191
  - **geometry**
    - **schema\_version**: screph\.geometry\.v1
    - **type**: rect
    - **space**: screenshot\_raw\_px
    - **units**: px
    - **origin**: top\_left
    - **bbox**
      - **x**: 237
      - **y**: 141
      - **w**: 239
      - **h**: 191
    - **closed**: true
    - **geometry\_revision**: 0
    - **source**
      - **revision**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **size\_px**
        - **w**: 768
        - **h**: 512
  - **description\_human**: Найти эту учебную деталь; при отсутствии не возвращать совпадение
  - **image\_series**
    - **[0]**
      - **image\_path**: canvas\_tutorial\_artifacts/elements/element\_2/views/entry\_000\_\_0\.png
      - **annotation**: 0
      - **region\_id**: ff05784e\-ed23\-42a3\-958c\-c812d85f09f0
      - **annotation\_target\_id**: imgseries\_2\_2cfc7c28244f
      - **annotation\_state**: auto
      - **annotation\_origin**: auto
      - **annotation\_needs\_review**: true
      - **assets**
        - **[0]**
          - **kind**: element\_view
          - **role**: image\_series
          - **ref**: elements/element\_2/views/entry\_000\_\_0\.png
          - **artifact\_ref**: elements/element\_2/views/entry\_000\_\_0\.png
          - **mime**: image/png
          - **sha256**: 77d32af0ea767532e701c5bda4b6f26cdb6ceb98a73ecbbd0f48118daff07468
          - **path**: canvas\_tutorial\_artifacts/elements/element\_2/views/entry\_000\_\_0\.png
          - **metadata**
            - **element\_id**: 2
            - **annotation**: 0
            - **entry\_index**: 0
    - **[1]**
      - **annotation**: cv\_result; mode=Edges; params=external
      - **region\_id**: 6b24a354\-1aa5\-483f\-9b55\-bcff3888407c
      - **cv\_run\_id**: run\_cv\_result\_\_20260926\_130530\_157637
      - **output\_kind**: mask
      - **annotation\_target\_id**: imgseries\_2\_c342880e6eac
      - **annotation\_state**: auto
      - **annotation\_origin**: auto
      - **annotation\_needs\_review**: true
      - **annotation\_request\_action**: cv\_result\_saved
      - **annotation\_request\_target\_kind**: image\_series\_entry
  - **properties**
    - **geometry\_source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
    - **geometry\_source\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **geometry\_source\_frame\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618:0
    - **created\_sequence**: 2
    - **primary\_region\_id**: ff05784e\-ed23\-42a3\-958c\-c812d85f09f0
    - **cv\_compute\_binding**
      - **format**: screph\.cv\-compute\-binding\.v1
      - **mode**: Edges
      - **ui\_mode**: single\_method
      - **cv\_mode**: general
      - **params**
        - **aperture\_size**: 3
        - **blur**: 3
        - **l2gradient**: false
        - **output\_mode**
          - **[0]**: binary
        - **threshold1**: 45
        - **threshold2**: 135
      - **full\_image**: false
      - **source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
      - **source\_sha256**: sha256:1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **cv\_compute\_lifecycle**
      - **format**: screph\.cv\-compute\-lifecycle\.v1
      - **intent**
        - **binding\_recipe\_hash**: 41e2a9d0bf076a77a640729637687996e40e668342913edc959828db2b38dc2d
        - **selection\_context**
          - **project\_ref**: runtime\-project:1
          - **element\_id**: 2
          - **geometry\_revision**: 0
          - **source\_revision**: 8
          - **source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
          - **frame\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618:0
          - **timeline\_id**: timeline\_0d8500f62c654b768cf3e733f0825679
          - **timeline\_revision**: 3
          - **frame\_index**: 0
          - **schema\_version**: selection\-context\.v1
        - **source\_identity**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **state**: ready
      - **result\_saved**: true
      - **result\_applied**: false
      - **result**
        - **run\_id**: run\_cv\_result\_\_20260926\_130530\_157637
        - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/outputs/mask\.png
        - **artifact\_sha256**: d87c31ad9cc136975537aa23fc892c4bd5fae9d97ca919bbe4b54ebd8dd25933

<a id="field-cd5a827f1be30d8c"></a>
## feature\_schema\_version

0\.2\.0

<a id="field-3830f15103f0f9d1"></a>
## feature\_schema\_version\_numeric

2

<a id="field-a4e75be06e764b64"></a>
## Признаки изображений \(image\_features\)

- **[0]**
  - **id**: feat\_5e5ae8e81011
  - **kind**: region
  - **name**: Region
  - **created\_at**: 2026\-09\-26T11:04:12\.336536\+00:00
  - **updated\_at**: 2026\-09\-26T11:04:12\.336536\+00:00
  - **display\_id**: 3
  - **geometry**
    - **schema\_version**: screph\.geometry\.v1
    - **type**: rect
    - **space**: screenshot\_raw\_px
    - **units**: px
    - **origin**: top\_left
    - **bbox**
      - **x**: 540
      - **y**: 177
      - **w**: 149
      - **h**: 136
    - **closed**: true
    - **geometry\_revision**: 0
    - **source**
      - **revision**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **size\_px**
        - **w**: 768
        - **h**: 512
  - **summary**
    - **area\_px**: 20264
    - **mean\_rgb**
      - **[0]**: 159
      - **[1]**: 182
      - **[2]**: 202
    - **dominant\_hex**
      - **[0]**: \#9FB6CA
    - **sample\_count**: 1292
  - **authoring\_selector\_mode**: general
  - **properties**
    - **geometry\_source\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618
    - **geometry\_source\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **geometry\_source\_frame\_ref**: asset\_34159ec2644b401a9db05f62d845c4c0@asset\_revision\_086ead91297e4376b11a8634ab4da618:0
    - **geometry\_source\_revision**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **geometry\_coordinate\_space**: screenshot\_raw\_px
  - **assets**
    - **[0]**
      - **kind**: crop
      - **role**: source\_crop
      - **ref**: features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **mime**: image/png
      - **sha256**: f17b5d0ffbd907307865c1534d0e6412b3d434e1b890632e071420dc0d022c31
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **size\_px**
        - **w**: 149
        - **h**: 136
      - **source**
        - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
        - **bbox\_at\_capture**
          - **x**: 540
          - **y**: 177
          - **w**: 149
          - **h**: 136
      - **lifecycle**
        - **stale**: false
        - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
      - **stale**: false
      - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **bbox\_at\_capture**
        - **x**: 540
        - **y**: 177
        - **w**: 149
        - **h**: 136
      - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
    - **[1]**
      - **kind**: mask
      - **role**: mask
      - **ref**: features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **mime**: image/png
      - **sha256**: a5c912072fdec80b4e0f155318d363a36260352663926fce1df53f1a836d171d
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **size\_px**
        - **w**: 149
        - **h**: 136
      - **source**
        - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
        - **bbox\_at\_capture**
          - **x**: 540
          - **y**: 177
          - **w**: 149
          - **h**: 136
      - **lifecycle**
        - **stale**: false
        - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
      - **stale**: false
      - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **bbox\_at\_capture**
        - **x**: 540
        - **y**: 177
        - **w**: 149
        - **h**: 136
      - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
    - **[2]**
      - **kind**: preview
      - **role**: preview
      - **ref**: features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **mime**: image/png
      - **sha256**: 940a27e6365d1cd88d1b21f91407cc8d4c8c70485104ac5196a21f619d1eba7e
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **size\_px**
        - **w**: 149
        - **h**: 136
      - **source**
        - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
        - **bbox\_at\_capture**
          - **x**: 540
          - **y**: 177
          - **w**: 149
          - **h**: 136
      - **lifecycle**
        - **stale**: false
        - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
      - **stale**: false
      - **created\_from\_screenshot\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
      - **bbox\_at\_capture**
        - **x**: 540
        - **y**: 177
        - **w**: 149
        - **h**: 136
      - **generated\_at**: 2026\-09\-26T11:06:30\.600919\+00:00
  - **source**
    - **source\_image\_id**: shot\_1d96c65deada
    - **screenshot\_id**: shot\_1d96c65deada
    - **source\_image\_sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
    - **source\_image\_ref**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png

<a id="field-d33bbbee04209347"></a>
## feature\_match\_schema\_version

1

<a id="field-f394aa7979e5cc5d"></a>
## Связи \(edges\)

- **[0]**
  - **id**: 7741d6c2\-1fbd\-4aba\-a3a8\-4091bd149784
  - **source**
    - **kind**: element
    - **id**: 2
  - **target**
    - **kind**: feature
    - **id**: feat\_5e5ae8e81011
  - **edge\_type**: association

<a id="field-361f0a566ee6755f"></a>
## canvas\_object\_state

- **last\_roi\_element\_id**: 2

<a id="field-5e7b3e11335fa31c"></a>
## canvas\_layer\_state

- **layers**
  - **[0]**
    - **id**: base
    - **visible**: true
    - **opacity**: 1.0
  - **[1]**
    - **id**: cv
    - **visible**: true
    - **opacity**: 1.0
  - **[2]**
    - **id**: annotations
    - **visible**: true
    - **opacity**: 1.0
  - **[3]**
    - **id**: features
    - **visible**: true
    - **opacity**: 1.0
  - **[4]**
    - **id**: agent
    - **visible**: true
    - **opacity**: 1.0
  - **[5]**
    - **id**: measurements
    - **visible**: true
    - **opacity**: 1.0

<a id="field-cc25307173a9b6e2"></a>
## cv\_result\_manifest\_path

canvas\_tutorial\_artifacts/manifests/result\_manifest\.json

<a id="field-076d1e576d1300a7"></a>
## save\_profile

- **project\_target\_by\_mode**
  - **general**: screph\_cv
  - **gui\_automation**: screph\_automate
  - **industrial**: screph\_cv
  - **uav**: screph\_cv
  - **ground\_robotics**: screph\_cv
- **code\_tool\_mode**: codegen
- **open\_code\_tool\_after\_save**: false
- **save\_scope**: current\_project
- **feature\_output\_profile**
  - **mode**: full
  - **coordinate\_space**: screenshot\_raw\_px
  - **include\_color\_formats**
    - **[0]**: rgb
    - **[1]**: hex
    - **[2]**: hsv
  - **include\_assets**: true
  - **include\_summary**: true
  - **include\_owner\_links**: true
  - **include\_debug**: false
- **result\_project**
  - **agent\_documents**
    - **enabled**: false
    - **use\_for\_agent\_handoff**: true
    - **detail\_level**: balanced
    - **archive\_referenced\_json**: true
    - **include\_geometry**: true
    - **include\_relations**: true
    - **include\_visual\_resource\_catalog**: true
    - **include\_cv\_summaries**: true
    - **include\_capture\_context**: false
    - **include\_ui\_state**: false
    - **include\_diagnostics**: false
    - **include\_empty\_sections**: false
    - **pretty\_print**: false
    - **max\_entities\_per\_section**: 500
    - **max\_text\_chars**: 4000
  - **python\_environment**
    - **enabled**: false
    - **manager**: auto
    - **python\_version**: 3\.12\.10
    - **missing\_component\_action**: ask
    - **dependency\_versions**
      - **numpy**: 1\.26\.3
      - **Pillow**: 10\.2\.0
      - **opencv\-python**: 4\.9\.0\.80
      - **pytesseract**: 0\.3\.10
      - **PyAutoGUI**: 0\.9\.54
      - **mss**: 9\.0\.1
      - **pywin32**: 312
      - **defusedxml**: 0\.7\.1
      - **hidapi**: 0\.15\.0
      - **torch**: 2\.6\.0
      - **torchvision**: 0\.21\.0
      - **pytorch\-ignite**: 0\.5\.5
      - **ultralytics**: 8\.3\.181
      - **ultralytics\-thop**: 2\.1\.6
      - **timm**: 1\.0\.26
      - **transformers**: 4\.41\.2
      - **huggingface\-hub**: 0\.36\.2
      - **jsonschema**: 4\.26\.0
      - **referencing**: 0\.37\.0
    - **create\_pyproject**: true
    - **create\_requirements**: true
    - **sync\_dependencies**: false
    - **allow\_network**: false
    - **include\_target\_dependencies**: true
    - **include\_ml\_dependencies**: false
    - **setup\_timeout\_seconds**: 900

<a id="field-422f52814a58470a"></a>
## timeline\_selection

- **json\_role**: timeline\_selection\_snapshot
- **schema\_version**: 1
- **schema\_version\_semver**: 0\.1\.0
- **producer**: Screph
- **coordinate\_contract**
  - **space**: capture\_timeline\_frame\_index
  - **units**: frame
  - **origin**: zero\_based

<a id="field-f2377e72f2b44883"></a>
## regions

- **4e934c1f\-e6cf\-4812\-a790\-72261f592c9a**
  - **image\_path**: canvas\_tutorial\_artifacts/elements/element\_1/views/entry\_000\_\_0\.png
  - **annotation**: 0
  - **kind**: element\_view
- **bc4798c8\-ce38\-4c86\-adff\-27550cb46c9c**
  - **annotation**: cv\_result; mode=Edges; params=external
  - **kind**: cv\_result
  - **cv\_run\_id**: run\_cv\_result\_\_20260926\_130447\_487573
  - **cv\_metadata\_path**: canvas\_tutorial\_artifacts/selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/config\_snapshot\.json
  - **image\_path**: canvas\_tutorial\_artifacts/selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/outputs/mask\.png
  - **output\_kind**: mask
- **ff05784e\-ed23\-42a3\-958c\-c812d85f09f0**
  - **image\_path**: canvas\_tutorial\_artifacts/elements/element\_2/views/entry\_000\_\_0\.png
  - **annotation**: 0
  - **kind**: element\_view
- **6b24a354\-1aa5\-483f\-9b55\-bcff3888407c**
  - **annotation**: cv\_result; mode=Edges; params=external
  - **kind**: cv\_result
  - **cv\_run\_id**: run\_cv\_result\_\_20260926\_130530\_157637
  - **cv\_metadata\_path**: canvas\_tutorial\_artifacts/selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/config\_snapshot\.json
  - **image\_path**: canvas\_tutorial\_artifacts/selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/outputs/mask\.png
  - **output\_kind**: mask

<a id="field-45447b7afbd5e544"></a>
## metadata

- **source\_images\_write\_report**
  - **status**: ok
  - **artifacts\_written**
    - **[0]**
      - **kind**: full\_source\_image
      - **ref**: context/base/base\_screenshot\.png
      - **artifact\_ref**: context/base/base\_screenshot\.png
      - **path**: canvas\_tutorial\_artifacts/context/base/base\_screenshot\.png
      - **role**: base\_screenshot
      - **mime**: image/png
      - **sha256**: 1d96c65deadaf93bf76bd0398c24e0582ce0b2f5976133fbb718d649f77075fe
- **domain\_write\_report**
  - **status**: ok
  - **artifacts\_written**
    - **[0]**
      - **kind**: element\_view
      - **ref**: elements/element\_1/views/entry\_000\_\_0\.png
      - **artifact\_ref**: elements/element\_1/views/entry\_000\_\_0\.png
      - **path**: canvas\_tutorial\_artifacts/elements/element\_1/views/entry\_000\_\_0\.png
      - **role**: image\_series
    - **[1]**
      - **kind**: source\_image
      - **ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **artifact\_ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **role**: source
    - **[2]**
      - **kind**: execution\_recipe
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/execution\_recipe\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/execution\_recipe\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\execution\_recipe\.json
      - **role**: execution\_recipe
    - **[3]**
      - **kind**: config\_snapshot
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/config\_snapshot\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/config\_snapshot\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\config\_snapshot\.json
      - **role**: config
    - **[4]**
      - **kind**: metrics
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/metrics\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/metrics\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\metrics\.json
      - **role**: metrics
    - **[5]**
      - **kind**: mask
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/outputs/mask\.png
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/outputs/mask\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\outputs\\mask\.png
      - **role**: standard\_output
    - **[6]**
      - **kind**: canonical\_source
      - **ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **artifact\_ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **role**: source
    - **[7]**
      - **kind**: source\_image
      - **ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **artifact\_ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **role**: source
    - **[8]**
      - **kind**: contours\_json
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/contours\_json\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/contours\_json\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\extra\\contours\_json\.json
      - **role**: geometry
    - **[9]**
      - **kind**: canonical\_source
      - **ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **artifact\_ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **role**: source
    - **[10]**
      - **kind**: source\_image
      - **ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **artifact\_ref**: image\_objects/e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\e6d77f3344cdd81169def3f8fd765450ce9d110091db9c30a3f92dd5f130c35c\.image\.json
      - **role**: source
    - **[11]**
      - **kind**: method\_catalog\_snapshot
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/method\_9fa33046b137\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/method\_9fa33046b137\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\extra\\method\_9fa33046b137\.json
      - **role**: structured\_result
    - **[12]**
      - **kind**: returned\_data
      - **ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/returned\_data\.json
      - **artifact\_ref**: selections/sel\_1\_\_4e934c1f\_26836961d005/runs/run\_cv\_7709249584ca/extra/returned\_data\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_1\_\_4e934c1f\_26836961d005\\runs\\run\_cv\_7709249584ca\\extra\\returned\_data\.json
      - **role**: structured\_result
    - **[13]**
      - **kind**: element\_view
      - **ref**: elements/element\_2/views/entry\_000\_\_0\.png
      - **artifact\_ref**: elements/element\_2/views/entry\_000\_\_0\.png
      - **path**: canvas\_tutorial\_artifacts/elements/element\_2/views/entry\_000\_\_0\.png
      - **role**: image\_series
    - **[14]**
      - **kind**: source\_image
      - **ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **artifact\_ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **role**: source
    - **[15]**
      - **kind**: execution\_recipe
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/execution\_recipe\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/execution\_recipe\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\execution\_recipe\.json
      - **role**: execution\_recipe
    - **[16]**
      - **kind**: config\_snapshot
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/config\_snapshot\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/config\_snapshot\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\config\_snapshot\.json
      - **role**: config
    - **[17]**
      - **kind**: metrics
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/metrics\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/metrics\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\metrics\.json
      - **role**: metrics
    - **[18]**
      - **kind**: mask
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/outputs/mask\.png
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/outputs/mask\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\outputs\\mask\.png
      - **role**: standard\_output
    - **[19]**
      - **kind**: canonical\_source
      - **ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **artifact\_ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **role**: source
    - **[20]**
      - **kind**: source\_image
      - **ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **artifact\_ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **role**: source
    - **[21]**
      - **kind**: contours\_json
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/contours\_json\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/contours\_json\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\extra\\contours\_json\.json
      - **role**: geometry
    - **[22]**
      - **kind**: canonical\_source
      - **ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **artifact\_ref**: image\_objects/7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd\.png
      - **role**: source
    - **[23]**
      - **kind**: source\_image
      - **ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **artifact\_ref**: image\_objects/cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\image\_objects\\cc4404ab09584c8bc2855136110969ffb791375ebffbb0c96b47f492ef88a82a\.image\.json
      - **role**: source
    - **[24]**
      - **kind**: method\_catalog\_snapshot
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/method\_9fa33046b137\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/method\_9fa33046b137\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\extra\\method\_9fa33046b137\.json
      - **role**: structured\_result
    - **[25]**
      - **kind**: returned\_data
      - **ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/returned\_data\.json
      - **artifact\_ref**: selections/sel\_2\_\_ff05784e\_3db3886e64c6/runs/run\_cv\_792afb8dcccc/extra/returned\_data\.json
      - **path**: C:\\Screph\\demo\\recording\\canvas\-tutorial\\ten\-steps\\saved\-and\-reopened\-copy\\final\-model\-workspace\\tour\-ff114f49\\projects\\canvas\_tutorial\\SCREPH\_SOURCE\_PROJECT\\canvas\_tutorial\_artifacts\.\_\_staging\\selections\\sel\_2\_\_ff05784e\_3db3886e64c6\\runs\\run\_cv\_792afb8dcccc\\extra\\returned\_data\.json
      - **role**: structured\_result
    - **[26]**
      - **kind**: feature\_asset
      - **ref**: features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/source\_crop\.png
      - **role**: source\_crop
    - **[27]**
      - **kind**: feature\_mask
      - **ref**: features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/mask\.png
      - **role**: mask
    - **[28]**
      - **kind**: feature\_preview
      - **ref**: features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **artifact\_ref**: features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **path**: canvas\_tutorial\_artifacts/features/feat\_5e5ae8e81011\_\_region/preview\.png
      - **role**: preview
- **feature\_validation\_report**
  - **status**: ok
  - **issue\_count**: 0
  - **error\_count**: 0
  - **warning\_count**: 0
  - **feature\_issue\_summary**
    - **status**: ok
    - **feature\_count**: 1
    - **issue\_count**: 0
    - **error\_count**: 0
    - **warning\_count**: 0
    - **affected\_feature\_count**: 0
- **artifact\_validation\_report**
  - **status**: ok
  - **artifacts\_checked**: 24
  - **hashes\_checked**: 15
  - **paths\_checked**: 11
  - **missing\_artifacts\_count**: 0
  - **hash\_mismatches\_count**: 0
  - **read\_errors\_count**: 0
  - **absolute\_paths\_count**: 0
  - **schema\_errors\_count**: 0
  - **consistency\_errors\_count**: 0
  - **coordinate\_errors\_count**: 0
  - **asset\_state\_errors\_count**: 0
- **save\_diagnostics\_summary**
  - **status**: ok
  - **issue\_count**: 0
  - **reports\_count**: 4



## Настроенные схемы обработки

[Режим передачи, исходники, параметры и проверка результата](CV_METHODS.md). Учитывайте выбранный режим перед изменением программы.

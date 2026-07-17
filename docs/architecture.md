
各层职责：

- **UI 层**：负责所有用户交互，包含主窗口、画布、工具栏、属性面板以及各种对话框。不直接操作 PDF 底层，而是通过核心层接口完成操作。
- **渲染层**：负责将 PDF 原始内容与编辑覆盖层（选中框、控制点等）混合渲染为位图供 UI 显示，同时提供 LaTeX 公式的栅格化输出。
- **核心编辑引擎**：是系统的中心，包含文档模型、页面、内容项（文本、图片、形状等）的定义，以及各类编辑器（文本编辑器、图像编辑器等）。同时维护编辑历史（撤销/重做），并提供书签、注释、表单、安全等子系统的管理接口。
- **底层 I/O 层**：封装对第三方库（PyMuPDF, pikepdf, Pillow, pytesseract 等）的调用，实现 PDF 解析、内容流生成、字体嵌入、图像处理、OCR 和打印功能。
- **命令行与插件层**：提供 CLI 子命令（合并、拆分、水印等）和插件系统，使功能可通过脚本批量执行，并支持第三方扩展。
- **工具库**：提供跨模块的基础类（Point, Rect, Matrix）、配置管理、日志初始化、剪贴板操作、文件工具、网络工具和国际化支持。

## 3. 核心模块详述

### 3.1 文档模型 (`core/document.py`)

- `Document` 类封装了整个 PDF 文档，包含页面列表、文件路径、修改标记等。
- 支持新建空白文档、从文件加载、增量/全量保存。
- 提供页面级的增删改查，并可通过 `insert_document` 和 `extract_pages` 实现合并与拆分。

### 3.2 页面与内容项 (`core/page.py`, `core/content_items.py`)

- `Page` 管理页面属性（媒体框、裁剪框、旋转）和内容项列表（Z 序）。
- `ContentItem` 是所有可编辑对象的抽象基类，定义了位置、大小、旋转、透明度等公共属性，并规定子类实现 `to_operators()`（生成 PDF 操作符）和 `contains_point()`（命中测试）。
- 具体子类包括 `TextItem`、`ImageItem`、`ShapeItem`、`FormulaItem`、`AnnotationItem`、`FormFieldItem`、`LinkItem`，各自携带领域特有属性。

### 3.3 命令与撤销/重做 (`core/operators.py`)

- 采用**命令模式**，所有编辑动作被封装为 `Command` 子类（如 `AddContentCommand`、`EditTextCommand`）。
- `CommandHistory` 维护撤销/重做栈，支持最大历史数限制和修改回调。
- 复合命令 `CompositeCommand` 可将多个原子操作组合为一个整体，保证撤销时的一致性。

### 3.4 编辑器模块 (`core/text_editor.py` 等)

- 每种内容类型对应一个编辑器类（`TextEditor`, `ImageEditor`, `ShapeEditor`, `FormulaEditor`），它们通过调用 `CommandHistory.execute()` 来执行命令，从而自动获得撤销/重做能力。
- 编辑器提供高级操作，如文本样式批量设置、图片滤镜、路径点编辑等。

### 3.5 功能管理器

为降低耦合，核心层将各独立功能拆分为专门的管理器类：

| 模块 | 类名 | 职责 |
|------|------|------|
| 页面管理 | `PageManager` | 页面插入/删除/复制/旋转/替换 |
| 注释 | `AnnotationEngine` | 高亮、下划线、便签、自由画笔的增删改 |
| 表单 | `FormEditor` | 表单域（文本框、复选框等）设计 |
| 数字签名 | `SignatureManager` | 签名域管理、签名/验证/外观设置 |
| 水印 | `WatermarkEngine` | 文字/图片水印添加与移除 |
| 页眉页脚 | `HeaderFooterManager` | 页眉/页脚文本及占位符管理 |
| 书签 | `BookmarkManager` | 书签树的增删改查 |
| 超链接 | `LinkManager` | URL 和页面跳转链接管理 |
| 元数据 | `MetadataEditor` | 标题、作者等文档信息读写 |
| 安全 | `SecurityManager` | 密码、权限、加密算法设置 |
| 合并拆分 | `DocumentMerger` | 文档合并、按范围拆分、插入外部页面 |
| 测量 | `MeasurementTools` | 距离、面积、周长计算，支持校准 |
| 拼写检查 | `SpellChecker` | 文本拼写错误检查与建议 |
| 搜索替换 | `TextSearcher` | 全文本搜索（支持正则）及替换 |
| 自动保存 | `AutoSaver` | 定时保存至恢复文件 |
| 版本历史 | `VersionHistory` | 文档快照保存与恢复 |
| 渲染缓存 | `RenderCache` | 页面预览、图像、公式渲染结果缓存 |
| 脚本引擎 | `ScriptEngine` | 宏录制与回放，支持 JS 执行（可选） |

所有管理器均通过依赖注入接收 `Document` 和 `CommandHistory`，确保它们的行为可测试、可扩展。

### 3.6 渲染层 (`rendering/`)

- `PageRenderer`：接收 `Page` 对象，调用 PyMuPDF 渲染底层 PDF 内容（若可用），再使用 QPainter 绘制所有内容项的编辑覆盖层（文字、形状、选择框等），最终生成 QImage 供 UI 显示。
- `SelectionManager`：计算选中对象的包围盒和 8 个缩放控制点 + 1 个旋转控制点，提供命中测试和绘制方法。
- `FormulaRenderer`：利用 matplotlib 将 LaTeX 源码渲染为 PNG 图像，返回字节流及尺寸信息。

### 3.7 底层 I/O (`io_utils/`)

- `pdf_reader.py`：利用 PyMuPDF 解析页面文本、图像、矢量图形、链接、表单域，结合 pikepdf 提取页面属性，构建 `Page` 对象树。
- `pdf_writer.py`：根据 `Page` 内容项列表生成 PDF 内容流（文本、图像、路径操作符），处理坐标转换和资源引用。
- `font_manager.py`：字体发现、嵌入与子集化。
- `image_io.py`：图片尺寸获取、格式转换、压缩、缩略图生成。
- `ocr_engine.py`：封装 Tesseract 和 PaddleOCR，提供文本提取。
- `print_handler.py`：管理打印设置并生成打印数据。

### 3.8 用户界面 (`ui/`)

- `MainWindow`：管理菜单栏、工具栏、状态栏、可停靠面板（属性、缩略图）。
- `CanvasWidget`：核心画布，处理缩放/平移、鼠标事件（选择、拖拽、绘图）、渲染刷新。
- `ToolBar`：提供编辑模式（选择、文字、图片、形状、公式、链接、测量）和常用动作。
- `PropertyPanel`：根据选中对象动态显示可编辑属性，并通过信号传递修改请求。
- 对话框系列：`FormulaDialog`, `SearchDialog`, `WatermarkDialog`, `HeaderFooterDialog`, `SignatureDialog`, `PrintDialog`, `SettingsDialog` 等，各自封装相关功能界面。

### 3.9 命令行 (`cli/`)

- `cli_parser.py`：基于 argparse 定义子命令（merge, split, watermark, extract, compress, convert, info）。
- `commands.py`：实现对应子命令的具体逻辑，调用核心模块完成批量任务。

### 3.10 插件系统 (`plugins/`)

- `BasePlugin`：插件基类，定义 `name`, `version`, `activate()`, `deactivate()` 接口。
- `PluginManager`：管理插件目录，扫描并加载 `BasePlugin` 子类，支持激活/停用和生命周期管理。

### 3.11 工具库 (`utils/`)

- `geometry.py`：`Point`, `Rect`, `Matrix` 等基础几何类，支持变换、碰撞检测。
- `clipboard.py`：封装系统剪贴板读写，支持内容项序列化传输。
- `logger.py`：统一日志配置函数。
- `config.py`：基于 JSON 的应用配置读写。
- `file_utils.py`：文件类型检测、临时文件、哈希计算等。
- `network_utils.py`：网络连通性检查、文件下载、版本更新查询。
- `i18n.py`：多语言支持（中/英），支持外部翻译文件扩展。

## 4. 数据流

### 4.1 文档打开流程

1. 用户通过 UI 或 CLI 选择文件。
2. `Document.open()` 使用 pikepdf 打开 PDF，并用 PyMuPDF（fitz）解析每一页，调用 `parse_page_content` 生成 `Page` 对象列表。
3. 渲染层按需将页面内容光栅化显示。

### 4.2 编辑操作流程

1. 用户在画布上选择工具（如文本工具）并执行操作。
2. 画布将操作委托给对应的编辑器（如 `TextEditor.add_text`）。
3. 编辑器创建对应的命令对象（如 `AddContentCommand`），并通过 `CommandHistory.execute()` 执行。
4. 命令修改文档模型（`Page` 内容项），并记录到撤销栈。
5. 历史管理器通知主窗口状态更新（撤销/重做按钮、文档修改标记）。
6. 渲染层重新生成受影响页面的预览图像，更新画布显示。
7. 保存时，导出器根据内容项重新生成 PDF 内容流，通过 pikepdf 写回文件。

### 4.3 撤销/重做流程

1. 用户点击撤销或按 Ctrl+Z。
2. `CommandHistory.undo()` 调用栈顶命令的 `undo()` 方法，将状态恢复到执行前。
3. 命令被移至重做栈。
4. 同样触发 UI 刷新和渲染更新。

## 5. 关键设计模式

- **命令模式**：所有编辑操作封装为命令，支持撤销/重做。
- **策略/工厂模式**：内容项采用多态设计，不同子类实现各自的绘制与命中测试。
- **观察者模式**：历史管理器通过回调通知 UI 状态变化；信号/槽机制用于 UI 组件间通信。
- **单例模式**：配置管理 (`AppConfig`)、剪贴板 (`Clipboard`)、国际化 (`I18n`) 等使用单例确保全局一致。
- **依赖注入**：编辑器和管理器通过构造函数接收 `Document` 和 `CommandHistory`，便于测试和替换。
- **外观模式**：`Document` 和 `PageManager` 等封装复杂的子模块调用，为上层提供统一接口。

## 6. 扩展性

- **插件系统**：允许动态加载外部 Python 模块，实现额外功能（如批量导出、自动化脚本），而无需修改主程序代码。
- **多语言支持**：翻译文件可轻松扩展，只需增加新的 `lang_code` 字典。
- **配置系统**：用户偏好通过 JSON 持久化，新增设置项只需在 `AppConfig` 默认字典中添加键值。
- **命令模式**：新增编辑操作只需实现新的 `Command` 子类，不影响已有代码。

## 7. 可测试性

- 核心逻辑完全与 UI 解耦，可在无图形环境（如 CI）中进行单元测试。
- 通过 `conftest.py` 提供常用 fixtures（内存 PDF、空文档、命令历史等），简化测试编写。
- 渲染层和 UI 层使用 pytest-qt 及 QTest 进行自动化 GUI 测试。
- 命令行接口可通过模拟 `argparse.Namespace` 独立测试。

## 8. 技术栈

| 技术领域 | 主要依赖 |
|----------|----------|
| PDF 读写 | PyMuPDF, pikepdf, reportlab |
| 图像处理 | Pillow |
| 公式渲染 | matplotlib（需 LaTeX 环境） |
| GUI | PyQt6 |
| OCR | pytesseract 或 PaddleOCR |
| 拼写检查 | pyenchant |
| 字体工具 | fonttools |
| 测试 | pytest, pytest-qt |
| 打包 | setuptools |

## 9. 部署与运行

- 通过 `setup.py` 可安装为系统命令 `pdf-editor`。
- `Makefile` 提供开发阶段的常用命令（虚拟环境、lint、测试、运行）。
- 支持通过 `python -m pdf_editor.app` 启动 GUI，或通过子命令执行批处理任务。

---

本文档描述了 PDF 编辑器的整体架构与模块划分，为开发者理解代码结构和进行后续开发提供指导。
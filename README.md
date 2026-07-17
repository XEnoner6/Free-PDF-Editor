# 🆓 Free_PDF_Editor

## 项目简介

**Free_PDF_Editor** 是一款基于 Python + PyQt6 开发的**开源免费 PDF 编辑器**，提供类 WPS/Word 风格的可视化编辑体验。支持打开 PDF 文件后直接对其中的文字、图片、图形等元素进行编辑、移动、缩放、旋转，编辑结果可以无损保存为新的 PDF 文件，**完整保留原始字体、字号、颜色及排版信息**。

---

## 项目结构

```
Free_PDF_Editor/
├── run_gui.py                     # 主启动脚本（GUI 图形界面）
├── run_tests.py                   # 测试套件入口
├── setup.py                       # 安装配置
├── requirements.txt               # 依赖清单
│
└── pdf_editor/                    # 核心代码包
    │
    ├── core/                      # 🔧 核心引擎层
    │   ├── document.py            #   文档模型：打开/保存/页面管理
    │   ├── page.py                #   单页模型：内容项管理、增量保存
    │   ├── content_items.py       #   可编辑对象：TextItem/ImageItem/ShapeItem...
    │   ├── exporter.py            #   全量导出引擎
    │   ├── text_editor.py         #   文本编辑引擎（命令模式）
    │   ├── image_editor.py        #   图像编辑引擎
    │   ├── shape_editor.py        #   矢量图形编辑引擎
    │   ├── formula_editor.py      #   公式编辑引擎
    │   ├── operators.py           #   命令模式：撤销/重做支持
    │   ├── layer_manager.py       #   图层管理
    │   ├── page_manager.py        #   页面增删移动
    │   ├── decomposer.py          #   元素分离引擎（字符级分解）
    │   ├── search.py              #   文本搜索替换
    │   ├── annotations.py         #   注释引擎（高亮/下划线/批注）
    │   ├── bookmarks.py           #   书签管理
    │   ├── links.py               #   超链接管理
    │   ├── header_footer.py       #   页眉页脚
    │   ├── watermark.py           #   水印引擎
    │   ├── security.py            #   文档安全
    │   ├── metadata.py            #   文档元数据
    │   ├── merger.py              #   文档合并拆分
    │   ├── measure.py             #   测量工具
    │   ├── signature.py           #   签名管理
    │   ├── form_editor.py         #   表单编辑器
    │   ├── spell_checks.py        #   拼写检查
    │   ├── autosave.py            #   自动保存
    │   ├── history.py             #   版本历史
    │   ├── cache.py               #   渲染缓存
    │   └── scripting.py           #   脚本引擎
    │
    ├── io_utils/                  # 📂 IO 工具层
    │   ├── pdf_reader.py          #   PDF 解析器（PyMuPDF + pikepdf）
    │   ├── pdf_writer.py          #   PDF 内容流生成器（BytesIO + UTF-16BE）
    │   ├── mupdf_utils.py         #   PyMuPDF 错误抑制
    │   ├── font_manager.py        #   字体资源管理
    │   ├── image_io.py            #   图像加载/导出
    │   ├── ocr_engine.py          #   OCR 文字识别
    │   └── print_handler.py       #   打印支持
    │
    ├── rendering/                 # 🎨 渲染层
    │   ├── page_renderer.py       #   页面渲染器（QImage + 双重编码）
    │   ├── selection.py           #   选择管理器（8 控制点 + 旋转）
    │   └── formula_editor.py      #   公式渲染编辑器
    │
    ├── ui/                        # 🖥️ 用户界面层
    │   ├── main_window.py         #   主窗口（菜单/工具栏/状态栏）
    │   ├── canvas_widget.py       #   画布控件（连续多页/缩放/拖拽/编辑）
    │   ├── toolbar.py             #   工具栏
    │   ├── property_panel.py      #   属性面板（字体/颜色/位置）
    │   ├── page_thumbnails.py     #   页面缩略图导航
    │   ├── formula_dialog.py      #   公式编辑对话框
    │   ├── table_dialog.py        #   表格编辑对话框
    │   ├── shape_toolbar.py       #   图形工具栏
    │   ├── search_dialog.py       #   搜索对话框
    │   ├── annotation_tool.py     #   注释工具条
    │   ├── signature_dialog.py    #   签名对话框
    │   ├── form_designer.py       #   表单设计器
    │   ├── header_footer_dialog.py#   页眉页脚对话框
    │   ├── watermark_dialog.py    #   水印对话框
    │   ├── print_dialog.py        #   打印对话框
    │   ├── settings_dialog.py     #   设置对话框
    │   ├── help_browser.py        #   帮助浏览器
    │   ├── recent_files.py        #   最近文件管理
    │   └── resources/             #   📦 资源文件
    │       ├── icons/             #      32 个 SVG 图标
    │       ├── styles/            #      3 个 QSS 主题 (default/light/dark)
    │       └── templates/         #      4 个预置 PDF 模板
    │
    ├── utils/                     # 🛠️ 工具模块
    │   ├── config.py              #   应用配置
    │   ├── geometry.py            #   几何对象（Rect/Point/Matrix）
    │   ├── logger.py              #   日志系统
    │   ├── clipboard.py           #   剪贴板工具
    │   ├── i18n.py                #   国际化
    │   ├── file_utils.py          #   文件工具
    │   └── network_utils.py       #   网络工具
    │
    ├── cli/                       # ⌨️ 命令行接口
    │   ├── cli_parser.py          #   CLI 参数解析
    │   └── commands.py            #   CLI 命令
    │
    └── plugins/                   # 🔌 插件系统
        ├── plugin_manager.py      #   插件管理器
        └── base_plugin.py         #   插件基类
```

---

## 快速开始

### 环境要求

- Python 3.10+
- Windows / Linux / macOS

### 安装

```bash
# 克隆项目
git clone <repository-url>
cd Free_PDF_Editor

# 安装依赖
pip install -r requirements.txt
```

### 运行

```bash
# 启动 GUI 图形界面
python run_gui.py

# 启动并打开指定 PDF
python run_gui.py document.pdf

# 深色主题
python run_gui.py --theme dark

# 列出可用资源
python run_gui.py --list-resources
```

### 基本操作

| 操作 | 方式 |
|------|------|
| 打开 PDF | `Ctrl+O` 或 菜单 → 文件 → 打开 |
| 保存 | `Ctrl+S` |
| 另存为 | `Ctrl+Shift+S` |
| 选择元素 | 单击文字/图片/图形 |
| 多选 | `Shift+单击` 或 框选 |
| 移动元素 | 拖拽绿色移动控制点 |
| 缩放元素 | 拖拽 8 个蓝色控制点 |
| 旋转元素 | 拖拽顶部绿色旋转控制点 |
| 编辑文字 | **双击文字** → 输入新内容 → 回车确认 |
| 删除元素 | `Delete` 键 |
| 撤销/重做 | `Ctrl+Z` / `Ctrl+Y` |
| 缩放页面 | `Ctrl+滚轮` 或状态栏滑块 |
| 适合宽度 | 菜单 → 视图 → 适合宽度 |
| 截图捕获 | `Ctrl+Shift+C` → 框选区域 → 生成可编辑图片 |

---

## 核心优势

### 1. 🎯 精确的 PDF 解析与字体保持

```
打开 PDF → 提取文本/图片/矢量图形
         → 注解原始字体资源键（如 /FT9 → YMVEVT+MicrosoftYaHei）
         → ASCII 文本自动匹配 TrueType 字体
         → CJK 文本自动匹配 Type0/CID 嵌入字体
```

不依赖 OCR，直接读取 PDF 内部字体资源。编辑后保存**字体、字号、颜色、排版完全一致**。

### 2. 💾 完善的保存机制

| 保存模式 | 说明 |
|----------|------|
| **增量保存** | 仅替换修改页面的内容流，保留原始对象结构 |
| **全量保存** | 从内部模型重建整个 PDF，确保文件一致性 |
| **自动保存** | 定时备份，防止意外丢失 |
| **版本历史** | 保存多版本，随时回溯 |

保存时自动：
- 复用原始嵌入字体（CID/Type0/TrueType）
- 合并而非替换 Resources 字典（保留 ExtGState/ColorSpace 等）
- 中文使用 UTF-16BE 十六进制编码，ASCII 使用标准 literal string

### 3. 🖌️ WPS/Word 风格编辑体验

- **双击编辑**：双击任意文字区域，直接修改内容
- **拖拽移动**：选中后拖拽到任意位置
- **8 控制点缩放**：等比例/非等比例缩放
- **旋转手柄**：任意角度旋转
- **框选多选**：按住 Shift 或框选选择多个元素
- **右键菜单**：剪切/复制/粘贴/层级调整/对齐方式

### 4. 📐 精确的居中显示

```
渲染区域 = MediaBox ∪ 所有内容边界（永不裁切）
居中计算 = (视口宽度 - 图像宽度) / 2.0（直接计算，不依赖滚动状态）
最小字号 = max(6, 原字号 × 缩放)（低缩放仍可读）
```

391 级缩放（0.10× ~ 4.00×）全部验证：左右空白精确相等。

### 5. 🔄 完整的撤消/重做

所有编辑操作通过**命令模式**（Command Pattern）实现，天然支持：
- 无限次撤消（Undo）
- 无限次重做（Redo）
- 操作原子性（要么完全执行，要么完全不执行）

### 6. 🧩 丰富的功能模块

| 功能 | 说明 |
|------|------|
| 文本编辑 | 字体/字号/颜色/粗体/斜体/对齐 |
| 图像编辑 | 插入/替换/缩放/旋转/裁剪 |
| 矢量图形 | 矩形/椭圆/直线/多边形/贝塞尔曲线 |
| 公式编辑 | LaTeX 公式渲染 |
| 表格 | 行列编辑、单元格文本 |
| 注释 | 高亮/下划线/删除线/便签/自由画笔 |
| 表单 | 文本框/复选框/单选按钮 |
| 水印 | 文字水印/图片水印 |
| 页眉页脚 | 自定义页眉页脚 |
| 超链接 | 外部 URL / 内部页面跳转 |
| 书签 | 文档书签导航 |
| 测量 | 距离/面积测量工具 |
| 搜索替换 | 全文搜索与替换 |
| 拼写检查 | 文本拼写校验 |
| OCR | 图片文字识别（可选） |
| 文档合并拆分 | 多文档合并/页面提取 |
| 文档安全 | 加密/权限设置 |

### 7. 🎨 美观的界面

- 3 套 QSS 主题（default / light / dark）
- 32 个 SVG 矢量图标
- 属性面板实时显示选中元素信息
- 页面缩略图导航
- 状态栏缩放滑块

---

## 技术亮点

| 技术 | 说明 |
|------|------|
| **PDF 双引擎** | pikepdf（对象级）+ PyMuPDF/fitz（渲染级） |
| **字体分离策略** | ASCII→TrueType / CJK→Type0/CID，动态切换 |
| **双重编码** | CID 字体：2字节 Unicode hex（无 BOM）；Type1 字体：literal/BOM+hex |
| **命令模式** | 所有编辑可撤消重做 |
| **渲染扩展** | 自动包含超 MediaBox 内容 |
| **资源合并** | 保留原始 ExtGState/ColorSpace，仅插入新字体 |

---

## 依赖项

```
PyQt6          # GUI 框架
pikepdf        # PDF 对象级操作
PyMuPDF (fitz) # PDF 解析与渲染
Pillow (PIL)   # 图像处理
matplotlib     # 图表/公式渲染（可选）
```

---

## 许可证

MIT License

---

*Free_PDF_Editor — 开源、免费、专业的 PDF 编辑解决方案*


# 🆓 Free_PDF_Editor

## Project Overview 
**Free_PDF_Editor** is an open-source, free PDF editor developed with Python and PyQt6, offering a WPS/Word-style visual editing experience. It allows users to directly edit, move, scale, and rotate text, images, and graphics within a PDF file after opening it. The edited content can be saved as a new PDF file without loss, **fully preserving the original fonts, font sizes, colors, and layout information**. 
---

## Project Structure 
```
Free_PDF_Editor/
├── run_gui.py                     # Main startup script (GUI interface)  
├── run_tests.py                   # Test suite entry point  
├── setup.py                       # Installation configuration  
├── requirements.txt               # Dependency list  
│  
└── pdf_editor/                    # Core code package  
│  
├── core/                      # 🔧 Core engine layer  
│   ├── document.py            # Document model: open/save/page management  
│   ├── page.py                # Page model: content item management, incremental saving  
│   ├── content_items.py       # Editable objects: TextItem/ImageItem/ShapeItem...  
│   ├── exporter.py            # Full export engine  
│   ├── text_editor.py         # Text editing engine (command pattern)  
│   ├── image_editor.py        # Image editing engine  
│   ├── shape_editor.py        # Vector graphics editing engine  
│   ├── formula_editor.py      # Formula editing engine  
│   ├── operators.py           # Command pattern: undo/redo support  
│   ├── layer_manager.py       # Layer management  
│   ├── page_manager.py        # Page add/delete/move operations  
│   ├── decomposer.py          # Element decomposition engine (character-level breakdown)  
│   ├── search.py              # Text search and replace  
│   ├── annotations.py         # Annotation engine (highlight/underline/comments)  
│   ├── bookmarks.py           # Bookmark management  
│   ├── links.py               # Hyperlink management  
│   ├── header_footer.py       # Header and footer  
│   ├── watermark.py           # Watermark engine  
│   ├── security.py            # Document security  
│   ├── metadata.py            # Document metadata │   ├── merger.py              # Document merging and splitting  
│   ├── measure.py             # Measurement tools  
│   ├── signature.py           # Signature management  
│   ├── form_editor.py         # Form editor  
│   ├── spell_checks.py        # Spell checking  
│   ├── autosave.py            # Auto-save functionality  
│   ├── history.py             # Version history  
│   ├── cache.py               # Rendering cache  
│   └── scripting.py           # Scripting engine  

├── io_utils/                  # 📂 I/O utilities layer  
│   ├── pdf_reader.py          # PDF parser (PyMuPDF + pikepdf)  
│   ├── pdf_writer.py          # PDF content stream generator (BytesIO + UTF-16BE)  
│   ├── mupdf_utils.py         # PyMuPDF error suppression  
│   ├── font_manager.py        # Font resource management  
│   ├── image_io.py            # Image loading/export  
│   ├── ocr_engine.py          # OCR text recognition  
│   └── print_handler.py       # Print support  

├── rendering/                 # 🎨 Rendering layer  
│   ├── page_renderer.py       # Page renderer (QImage + dual encoding)  
│   ├── selection.py           # Selection manager (8 control points + rotation)  
│   └── formula_editor.py      # Formula rendering editor  

├── ui/                        # 🖥️ User interface layer  
│   ├── main_window.py         # Main window (menu/toolbar/status bar)  
│   ├── canvas_widget.py       # Canvas widget (continuous multi-page, zoom, drag, editing)  
│   ├── toolbar.py             # Toolbar  
│   └── property_panel.py      # Property panel (font/color/position) │   ├── page_thumbnails.py     # Page thumbnails navigation  
│   ├── formula_dialog.py      # Formula editing dialog  
│   ├── table_dialog.py        # Table editing dialog  
│   ├── shape_toolbar.py       # Shape toolbar  
│   ├── search_dialog.py       # Search dialog  
│   ├── annotation_tool.py     # Annotation toolbar  
│   ├── signature_dialog.py    # Signature dialog  
│   ├── form_designer.py       # Form designer  
│   ├── header_footer_dialog.py # Header and footer dialog  
│   ├── watermark_dialog.py    # Watermark dialog  
│   ├── print_dialog.py        # Print dialog  
│   ├── settings_dialog.py     # Settings dialog  
│   ├── help_browser.py        # Help browser  
│   ├── recent_files.py        # Recent files management  
│   └── resources/             # ?? Resource files  
│       ├── icons/             # 32 SVG icons  
│       ├── styles/            # 3 QSS themes (default/light/dark)  
│       └── templates/         # 4 preset PDF templates  
│
├── utils/                     # 🛠️ Utility modules  
│   ├── config.py              # Application configuration  
│   ├── geometry.py            # Geometric objects (Rect/Point/Matrix)  
│   ├── logger.py              # Logging system  
│   ├── clipboard.py           # Clipboard utilities  
│   ├── i18n.py                # Internationalization  
│   ├── file_utils.py          # File utilities  
│   └── network_utils.py       # Network utilities  
│
├── cli/                       # ⌨️ Command-line interface │   ├── cli_parser.py          # CLI argument parsing  
│   └── commands.py            # CLI commands  
│  
└── plugins/                   # 🔌 Plugin system  
├── plugin_manager.py      # Plugin manager  
└── base_plugin.py         # Base plugin class ```

---

## Getting Started 
### Environmental Requirements 
- Python 3.10+ - Windows / Linux / macOS

### Installation 
```bash
# Clone Project git clone <repository-url>
cd Free_PDF_Editor

# Install dependencies pip install -r requirements.txt
```

### Run 
```bash
# Launch GUI interface python run_gui.py

Launch and open the specified PDF python run_gui.py document.pdf

# Dark Theme python run_gui.py --theme dark

# List available resources python run_gui.py --list-resources
```

### Basic Operations 
| Operation | Method | |------|------|
| Open PDF | `Ctrl+O` or Menu → File → Open |
| Save | `Ctrl+S` |
| Save As | `Ctrl+Shift+S` |
| Select Element | Click on text/image/shape |
| Multiple Selection | `Shift+Click` or drag to select area |
| Move Element | Drag the green move control point |
| Resize Element | Drag any of the 8 blue control points |
| Rotate Element | Drag the green rotation control point at the top |
| Edit Text | **Double-click the text** → Enter new content → Press Enter to confirm |
| Delete Element | `Delete` key || Undo/Redo | `Ctrl+Z` / `Ctrl+Y` |
| Zoom Page | `Ctrl+Mouse Wheel` or status bar slider |
| Fit to Width | Menu → View → Fit to Width |
| Screen Capture | `Ctrl+Shift+C` → Select area → Generate editable image | 
---

## Core Advantages 
?? Accurate PDF parsing and font preservation 
```
Open PDF → Extract text/images/vector graphics
→ Annotate the original font resource key (e.g. /FT9 → YMVEVT+MicrosoftYaHei)
→ ASCII text automatically matches TrueType fonts
→ CJK text automatically matches Type0/CID embedded fonts ```

Without using OCR, directly read the internal font resources of the PDF. After editing, save with **exactly the same font, font size, color, and layout**. 
2. 💾 Robust Saving Mechanism 
| Save Mode | Explanation | |----------|------|
| **Incremental Save** | Only replace the modified content stream of the page, while retaining the original object structure |
| **Full Save** | Rebuild the entire PDF from the internal model to ensure file consistency |
| **Automatic Save** | Set up regular backups to prevent accidental loss |
| **Version History** | Save multiple versions for easy retrieval at any time | 
When saving automatically:
- Reuse the original embedded font (CID/Type0/TrueType)
- Merge rather than replace the Resources dictionary (retain ExtGState/ColorSpace, etc.)
- Chinese uses UTF-16BE hexadecimal encoding, ASCII uses standard literal string 
3. 🖌️ WPS/Word Style Editing Experience 
- **Double-click to Edit**: Double-click any text area to directly modify the content
- **Drag and Move**: Select and drag to any position
- **8 Control Points Zooming**: Zoom in proportionally / non-proportionally
- **Rotation Handle**: Rotate at any angle
- **Box Select Multiple**: Hold Shift or select multiple elements by box selection
- **Right-click Menu**: Cut / Copy / Paste / Layer Adjustment / Alignment Method 
4. 📐 Precise Centering Display 
```
Rendering area = MediaBox ∪ All content boundaries (never cropped)
Centering calculation = (Viewport width - Image width) / 2.0 (Direct calculation, not dependent on scrolling state)
Minimum font size = max(6, Original font size × Scale) (Even with low scale, it is still legible) ```

391-level zooming (0.10× ~ 4.00×) all verified: The left and right margins are precisely equal. 
5. 🔄 Complete Undo/Redo 
All editing operations are implemented through the **Command Pattern**, which naturally supports:
- Unlimited undo (撤销)
- Unlimited redo (重做)
- Atomicity of operations (either the operation is fully executed or not executed at all) 
6. 🧩 Abundant Function Modules 
| Function | Explanation | |------|------|
| Text Editing | Font/Size/Color/Bold/Italic/Alignment |
| Image Editing | Insert/Replace/Resize/Rotate/Crop |
| Vector Graphics | Rectangle/Ellipse/Line/Polygon/Bézier Curve |
| Formula Editing | LaTeX Formula Rendering |
| Tables | Row/Column Editing, Cell Text |
| Notes | Highlight/Underline/Delete Line/Note/Freehand Drawing |
| Forms | Text Box/Checkbox/Single Choice Button |
| Watermark | Text Watermark/Photo Watermark |
| Header/Footer | Custom Header/Footer |
| Hyperlinks | External URL / Internal Page Jump |
| Bookmarks | Document Bookmark Navigation |
| Measurement | Distance/Area Measurement Tools |
| Search/Replace | Full Text Search and Replacement |
| Spelling Check | Text Spelling Verification |
| OCR | Image Text Recognition (Optional) |
| Document Merging/Splitting | Multiple Document Merging / Page Extraction |
| Document Security | Encryption / Permission Settings | 
7. 🎨 Attractive Interface 
- 3 themes of QSS (default / light / dark)
- 32 SVG vector icons
- Real-time display of selected element information in the property panel
- Page thumbnail navigation
- Zoom slider in the status bar 
---

## Technical Highlights 
| Technology | Explanation | |------|------|
| **PDF Dual Engine** | pikepdf (object level) + PyMuPDF/fitz (rendering level) |
| **Font Separation Strategy** | ASCII → TrueType / CJK → Type0/CID, dynamically switch |
| **Dual Encoding** | CID fonts: 2-byte Unicode hex (without BOM); Type1 fonts: literal/BOM+hex |
| **Command Mode** | All editing can be undone and redone |
| **Rendering Extension** | Automatically include content within the MediaBox |
| **Resource Merging** | Retain the original ExtGState/ColorSpace, only insert new fonts | 
---

## Dependencies 
```
PyQt6          # GUI framework
pikepdf        # PDF object-level operations
PyMuPDF (fitz) # PDF parsing and rendering
Pillow (PIL)   # Image processing
matplotlib     # Chart/formula rendering (optional) ```

---

## License 
MIT License

---


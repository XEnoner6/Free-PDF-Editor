# PDF Editor — WPS/Word 风格全面重构实施计划

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** 将 PDF Editor 重构为具备 WPS PDF 编辑器大部分功能的专业编辑器，实现缩放一致性、WPS 版式对齐、表格编辑、元素分离模式、完整旋转支持、多选框选、公式/图形编辑等。

**Architecture:** 分 8 个阶段推进：渲染与缩放修复 → 选择/操作增强 → 元素分离模式 → 表格编辑 → 公式/图形增强 → 多选与框选 → WPS 对比测试 → 整合优化

**Tech Stack:** PyQt6 + pikepdf 10.9.1 + PyMuPDF (fitz) + matplotlib + PIL/Pillow

---

## 阶段 1：WPS 兼容渲染与缩放系统 (高优先级)

### Task 1.1: 修复文本渲染截断问题

**Objective:** 彻底解决"同一行内字符无法显示完全"的问题

**Files:**
- `pdf_editor/rendering/page_renderer.py::_draw_text_item` (line 215-254)
- `pdf_editor/io_utils/pdf_reader.py::_extract_text_blocks` (line 119-189)

**Changes:**

1. 在 `_extract_text_blocks` 中使用 `fitz.Font.text_length()` 获取精确的文本宽度，替换当前的 `(x1-x0)*1.15+8` 估算：
   - 使用 `fitz.Font(fontname=font_name).text_length(full_text, fontsize=font_size)` 获得精确宽度
   - `width = exact_width * 1.05 + 4` 只添加 5% + 4pt 边距
   - 对中文字体额外添加 10% 扩展（中文字体度量差异较大）

2. 在 `_draw_text_item` 中使用 `QFontMetrics.boundingRect` 精确测量，且结果与 fitz 度量取最大值：
   - `fm = painter.fontMetrics()`
   - `br = fm.boundingRect(item.text)` 获取 Qt 侧的精确边界
   - `text_width = max(fitz_width, br.width()) + 4`
   - 如果 text_width > w，自动扩展 rect

3. 编辑模式改为"混合模式"：先渲染原始 PDF 作为背景（fitz），再叠加编辑覆盖层：
   - `edit` 模式 = fitz 背景 + ContentItem 覆盖层
   - `preview` 模式 = 仅 fitz 背景
   - 添加 `edit_overlay` 模式用于仅显示 ContentItem（当前行为）

**Verification:** 打开任意 PDF → 对比 WPS 打开同一 PDF → 每一行字符完全显示 → 无截断

### Task 1.2: WPS 兼容缩放系统

**Objective:** 任意缩放倍率下内容完整显示，文本按比例缩放

**Files:**
- `pdf_editor/ui/canvas_widget.py` (zoom 相关方法)
- `pdf_editor/rendering/page_renderer.py` (render_page)

**Changes:**

1. 添加 WPS 常用缩放级别预设：`WPS_ZOOM_LEVELS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0]`
   - `zoom_in()` 跳到下一个预设级别
   - `zoom_out()` 跳到上一个预设级别
   - `Ctrl+滚轮` 自由缩放

2. 页面缓存 key 改为 `(page_index, zoom)` 而非仅 `page_index`：
   - `self._cached_images[(i, round(self._zoom, 3))]`
   - Zoom 变化时自动清除旧缓存

3. 缩放时同时缩放内联编辑器：
   - `_start_inline_edit` 的 `move/resize` 考虑 `zoom` 因子

**Verification:** 缩放 25%/50%/100%/200%/400% → 所有内容文字完整可见 → 无截断 → 滚动流畅

### Task 1.3: WPS 版式对齐 —— 精确字符位置匹配

**Objective:** PDF Editor 与 WPS 打开同一文件时，每行字符位置和大小完全一致

**Files:**
- `pdf_editor/io_utils/pdf_reader.py::_extract_text_blocks`
- `pdf_editor/rendering/page_renderer.py::_draw_text_item`

**Changes:**

1. 在文本提取时保留每个 span 的精确字体信息：
   - 提取 `flags` 判断真正的 bold/italic（PDF flags bit 18 = bold, bit 1 = italic）
   - 不使用简单字体名映射，保留原始字体名
   - 提取精确 bbox，不做额外的坐标偏移

2. 渲染时使用双重度量（fitz + Qt）取最大值：
   - fitz 度量：使用 `fitz.Font.text_length()` 
   - Qt 度量：使用 `QFontMetrics.boundingRect()`
   - 最终宽度 = max(fitz_w, qt_w) + 4

3. 测试脚本：提取 fitz 原始 bbox 并与解析后的 ContentItem.rect 对比

**Verification:** WPS 和 PDF Editor 同时打开同一 PDF → 截图对比 → 每行字符位置/大小/颜色一致

---

## 阶段 2：增强选择与操作控件

### Task 2.1: 每个选中项独立显示选择框

**Objective:** 选中每个元素时，选择框精确对齐该元素的文本/图像边界

**Files:**
- `pdf_editor/rendering/selection.py::SelectionManager.draw_selection_handles`
- `pdf_editor/ui/canvas_widget.py::_draw_selection_overlay`

**Changes:**

1. 为每个选中项独立绘制选择框（而非仅绘制组合包围盒）：
   - 遍历 `self._selection.selected_items`
   - 对每个 item 绘制独立的蓝色实线框（精确对齐 `item.rect`）
   - 每个 item 独立绘制 8 个缩放控制点

2. 绘制增强控制点：
   - 8 个白色填充 + 蓝色边框的缩放控制点（四角 + 四边中点）
   - 1 个绿色移动控制点（顶部中间上方 25pt 处）
   - 1 个绿色旋转控制点（顶部中间上方 40pt 处 + 虚线连接线）

3. 多选时绘制组合包围盒（虚线，蓝色半透明），单选中绘制实线框

**Verification:** 选中文本/图片 → 8 个白色手柄 + 绿色移动手柄 + 绿色旋转手柄 → 框精确对齐边界

### Task 2.2: 移动时选择框跟随 + 绿色手柄移动

**Objective:** 所有拖拽操作中，选择框实时跟随元素移动

**Files:**
- `pdf_editor/ui/canvas_widget.py` (`_handle_drag_move`, `_handle_select_press`)

**Changes:**

1. 在 `mousePressEvent` 中存储 `_drag_start_rotation`：
   - `self._drag_start_rotation = self._drag_item.rotation`

2. 在 `_handle_drag_move` 中：
   - MOVE: 计算 dx/dy → 更新 item.rect → 立即 `update_view()`
   - RESIZE: 调用现有的 `_resize_item()` → 立即 `update_view()`
   - ROTATE: 计算角度 → 更新 item.rotation → 立即 `update_view()`

3. 在 `_handle_drag_release` 中：
   - 使用 CommandHistory 记录操作
   - 调用 `_mark_modified()`

**Verification:** 选中元素 → 拖拽移动 → 选择框跟随 → 释放后位置正确 → 绿色手柄移动同样有效

---

## 阶段 3：元素分离模式 (PDF Decomposition)

### Task 3.1: 实现"元素分离"模式

**Objective:** 一键将 PDF 中每个字符和每张图片分离为独立可编辑元素

**Files:**
- Create: `pdf_editor/core/decomposer.py`
- Modify: `pdf_editor/ui/main_window.py` (添加菜单入口)
- Modify: `pdf_editor/ui/canvas_widget.py` (模式切换)

**Changes:**

1. 创建 `PDFDecomposer` 类：
   - `decompose_page(page, fitz_page)` — 将 fitz 页面分解为独立的 ContentItem
   - 文本: 使用 `span["chars"]` 按字符分割，每个字符一个 TextItem
   - 如果没有 chars（旧版 PDF），按 span 文本分割
   - 图片: 每张图片一个独立的 ImageItem

2. 添加菜单入口 `Ctrl+Shift+D`：
   - 切换分离模式
   - 分离后页面 content_items 被替换为分解后的元素

3. 分离后的保存：
   - 所有元素通过现有的 exporter 导出为 PDF
   - 每个字符独立的位置/字体/大小保持不变

**Verification:** 打开 PDF → `Ctrl+Shift+D` → 每个字符成为独立可移动元素 → 框选多选 → 移动/旋转 → 保存

---

## 阶段 4：WPS 风格表格编辑

### Task 4.1: 完整表格插入与编辑

**Objective:** WPS Online 风格的表格插入、编辑、保存

**Files:**
- Create: `pdf_editor/ui/table_dialog.py`
- Modify: `pdf_editor/core/content_items.py` (TableItem 增强)
- Modify: `pdf_editor/rendering/page_renderer.py` (`_draw_table_item` 增强)
- Modify: `pdf_editor/ui/main_window.py` (添加菜单入口)

**Changes:**

1. 创建 WPS 风格表格对话框：
   - 行列选择（WPS 风格的网格选择器，10x8 网格悬停选择）
   - 行数/列数 spinner
   - 表头样式（首行加粗/颜色）
   - 边框样式（颜色/宽度/虚线）

2. 增强 TableItem：
   - 支持 `insert_row()`, `delete_row()`, `insert_col()`, `delete_col()`
   - 支持单元格合并标识（`merge_cells` 字典）
   - 支持列宽数组和行高数组

3. 单元格双击编辑：
   - 在 `mouseDoubleClickEvent` 中检测 TableItem
   - 计算点击位置对应的单元格行列
   - 弹出 QLineEdit 覆盖在单元格位置上

4. CSV 导入：
   - 菜单 "表格 → 从 CSV 导入"
   - 自动检测行列数
   - 创建 TableItem 并插入到当前页

**Verification:** 插入 3x3 表格 → 双击单元格编辑 → 添加行/列 → 导入 CSV → 保存 PDF → WPS 打开验证

### Task 4.2: 表格 PDF 导出

**Objective:** 表格在 PDF 中正确显示并导出

**Files:**
- `pdf_editor/io_utils/pdf_writer.py` (添加 `_draw_table` 函数)
- `pdf_editor/core/exporter.py` (`_build_resource_mapping` 添加 TableItem 处理)

**Changes:**

1. 在 `pdf_writer.py` 添加 `_draw_table()` 函数：
   - 绘制网格线（水平和垂直）
   - 绘制表头背景（浅蓝色填充）
   - 绘制每个单元格的文本（BT/ET 块）
   - PDF 坐标翻转（`y_pdf = page_h - y_screen - h`）

2. 在 `generate_content_stream` 中添加 TableItem 分支：
   - 调用 `_draw_table()` 生成表格内容流

**Verification:** 保存 → WPS 打开 → 表格显示正确 → 网格线和文本对齐

---

## 阶段 5：公式与图形编辑增强

### Task 5.1: 数学公式编辑增强

**Objective:** 完善的公式插入对话框与渲染

**Files:**
- `pdf_editor/ui/formula_dialog.py` (增强)
- `pdf_editor/rendering/formula_editor.py` (修复 LaTeX 检测)
- `pdf_editor/core/exporter.py` (公式导出确认)

**Changes:**

1. 增强公式对话框：
   - 添加常用公式模板按钮（分式、根号、求和、积分、矩阵等）
   - LaTeX 输入框（多行，等宽字体）
   - 实时预览区域（matplotlib 渲染）
   - 字体大小 spinner
   - 颜色选择器

2. 确认 `FormulaRenderer.__init__` 中的 LaTeX 检测：
   - `fig.canvas.draw()` 已在代码中 → 验证其正确性
   - 确保 mathtext 回退正常工作

3. 确认 `FormulaDialog.__init__` 接收 `FormulaRenderer` 而非 `FormulaEditor`：
   - 检查调用方传入 `.renderer` 而非编辑器本身

**Verification:** 点击插入公式 → 选择模板 → 修改 → 预览 → 确认 → 公式显示 → 可移动/缩放/旋转

### Task 5.2: 图形插入工具栏

**Objective:** 插入直线、矩形、椭圆、多边形、曲线等图形

**Files:**
- Create: `pdf_editor/ui/shape_toolbar.py`
- Modify: `pdf_editor/ui/main_window.py` (集成)
- Modify: `pdf_editor/ui/canvas_widget.py` (添加 shape_draw 模式)

**Changes:**

1. 创建 ShapeToolBar 工具栏：
   - 直线、矩形、椭圆、多边形、贝塞尔曲线按钮
   - 每个按钮切换 canvas 到对应绘制模式

2. Canvas 图形绘制交互：
   - 矩形/椭圆：mousedown → drag → mouseup 定义大小
   - 直线：mousedown → drag → mouseup 定义端点
   - 多边形：每 click 添加一个点，double-click 完成
   - 绘制中显示实时预览

3. 图形属性编辑：
   - 选中图形后在 PropertyPanel 中显示填充色/边框色/线宽
   - 支持修改 shape_type（如矩形 → 椭圆）

**Verification:** 点击矩形工具 → 拖拽 → 生成矩形 → 选中移动/缩放/旋转 → 修改填充色

---

## 阶段 6：多选与框选增强

### Task 6.1: 框选多选文本与图片

**Objective:** 框选可选择多个文本和图片元素，Shift+点击追加选择

**Files:**
- `pdf_editor/ui/canvas_widget.py` (`_handle_select_press`, `_finish_box_selection`)
- `pdf_editor/rendering/selection.py`

**Changes:**

1. 增强框选逻辑：
   - Shift+框选 → 追加到现有选择
   - 普通框选 → 替换选择
   - 框选包含文本+图片混合选择

2. 多选操作全部生效：
   - 批量移动（所有选中项同步移动）
   - 批量删除（Delete 键）
   - 批量旋转（以组合包围盒中心为轴）

3. 选中项视觉反馈：
   - 选中项用半透明蓝色高亮
   - 主选中项用实线框 + 控制点
   - 其他选中项用虚线框

**Verification:** 框选 → 多元素高亮 → 拖拽批量移动 → Delete 批量删除 → 文本+图片混合选择

### Task 6.2: 旋转操作完善

**Objective:** 所有类型的元素支持旋转（文本、图片、公式、图形、表格）

**Files:**
- `pdf_editor/ui/canvas_widget.py` (`_handle_drag_move` ROTATE 分支)
- `pdf_editor/rendering/page_renderer.py` (`_apply_item_transform`)

**Changes:**

1. 修复旋转角度计算：
   - 使用 `math.atan2` 计算鼠标相对于 item 中心的角度
   - 存储起始角度，计算增量

2. 确保所有类型绘制时应用旋转：
   - `_apply_item_transform` 已对所有 item 类型统一应用 → 验证正确性
   - 确认旋转后的 `contains_point` 正确工作（使用 `get_transformed_rect()`）

3. 旋转后的 PDF 导出：
   - 在 `pdf_writer.py` 中旋转使用 `cm` 操作符 + `rotate` 操作符
   - 确认旋转后位置计算正确

**Verification:** 选中文本 → 拖拽绿色旋转手柄旋转 45° → 选中图片 → 旋转 90° → 选中公式 → 旋转 180° → 保存 PDF → WPS 打开验证

---

## 阶段 7：WPS 对比测试

### Task 7.1: 创建 WPS 对比测试框架

**Objective:** 自动化对比 PDF Editor 与 fitz 原始数据的渲染差异

**Files:**
- Create: `tests/test_wps_parity.py`
- Create: `scripts/compare_with_wps.py`

**Tests:**

1. `test_line_characters_display` — 对比每行字符：
   - PDF Editor 提取的 TextItem 文本/位置/大小/字体
   - fitz 直接提取的原始 span 文本/位置/大小/字体
   - 位置偏差 < 5pt，宽度偏差 < 10pt

2. `test_zoom_levels` — 各缩放级别渲染：
   - 渲染页面到 QImage
   - 验证图像尺寸正确（width = page_width * zoom）
   - 验证非空白

3. `test_all_content_types` — 所有内容类型提取：
   - 验证 TextItem 数量与 fitz span 数量接近
   - 验证 ImageItem 数量与 fitz 图像数量一致

4. `test_save_roundtrip` — 保存→重新打开→内容一致：
   - 保存 PDF → 重新打开 → 对比内容项数量和类型
   - 文本内容逐行对比

**Verification:** `pytest tests/test_wps_parity.py -v` → 所有测试通过

---

## 阶段 8：整合与优化

### Task 8.1: 文字样式面板

**Objective:** 每一行可以独立修改字体、大小、颜色、粗体/斜体

**Files:**
- `pdf_editor/ui/property_panel.py`
- `pdf_editor/ui/main_window.py`

**Changes:**

1. PropertyPanel 绑定到选择事件：
   - `canvas.selection_changed.connect(self._on_selection_changed)`
   - 单选时显示元素属性
   - 多选时显示"已选择 N 个元素"

2. 文本属性编辑：
   - 字体下拉框（Arial, Times New Roman, Courier New, SimSun, SimHei 等）
   - 字号 spinner（6-72）
   - Bold/Italic 切换按钮
   - 颜色选择按钮
   - 对齐方式（左/中/右/两端）

3. 实时更新：
   - 属性修改 → `text_editor.set_font/set_size/set_color/...`
   - 立即标记 `_page_images_dirty = True`
   - 立即 `update_view()`

**Verification:** 选中文字 → 修改字体为 SimHei → 修改大小为 24 → 颜色改为红色 → Bold → 实时生效 → 保存验证

### Task 8.2: 插入文本与图片的独立编辑

**Objective:** 插入的文本和图片可独立修改、移动、缩放、旋转

**Files:**
- `pdf_editor/ui/canvas_widget.py`

**Changes:**

1. 确保插入后的 item 自动被选中：
   - `_start_create_text` 创建后自动 select
   - `insert_image_at_center` 创建后自动 select

2. 双击编辑确认：
   - TextItem → 内联编辑
   - ImageItem → 弹出替换图片对话框
   - TableItem → 单元格编辑

3. 右键菜单完善：
   - 剪切/复制/粘贴/删除
   - 上移一层/下移一层
   - 旋转 90°/180°/270°
   - 重置旋转

**Verification:** 插入文本 → 选中移动/缩放/旋转 → 双击编辑 → 插入图片 → 同上 → 保存验证

---

## 执行优先级与依赖关系

```
阶段 1 (高优先) → 渲染修复 ───── 无依赖，立即开始
     ↓
阶段 2 (高优先) → 选择控件增强 ── 依赖阶段 1 的渲染修复
     ↓
阶段 3 (中优先) → 元素分离模式 ── 依赖阶段 2 的选择系统
阶段 4 (中优先) → 表格编辑 ──── 独立，可与 3 并行
阶段 5 (中优先) → 公式/图形增强 ─ 独立，可与 3/4 并行
     ↓
阶段 6 (中优先) → 多选框选 ──── 依赖阶段 2
     ↓
阶段 7 (后置)   → WPS 对比测试 ─ 依赖阶段 1-6
     ↓
阶段 8 (后置)   → 整合优化 ──── 依赖所有前序阶段
```

---

## 关键风险

| 风险 | 缓解措施 |
|------|----------|
| fitz 字符级 chars 提取失败 | 回退到 span 级分割 |
| 中文字体 Qt vs PDF 度量差异大 | 双重度量取 max + 10% 中文额外扩展 |
| 大量元素导致性能问题 | 分页缓存 + 视口裁剪渲染 |
| 表格 PDF 导出格式复杂 | 分步：先 UI 渲染验证 → 后 PDF 导出 |
| 公式 LaTeX 不可用 | mathtext 回退已验证可用 |

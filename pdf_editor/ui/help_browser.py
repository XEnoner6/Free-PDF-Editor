"""
帮助浏览器：显示应用程序的内置帮助文档，支持基本导航。
帮助内容以 HTML 格式嵌入，也可从外部文档文件加载。
"""

import logging
from pathlib import Path

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QFont, QDesktopServices
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTextBrowser,
    QPushButton, QDialogButtonBox, QSizePolicy,
)

logger = logging.getLogger(__name__)

# 内置帮助 HTML 内容（中文）
_HELP_HTML = """
<html>
<head>
<style>
body { font-family: "Microsoft YaHei", Arial, sans-serif; font-size: 14px; margin: 20px; }
h1 { color: #2c3e50; }
h2 { color: #34495e; border-bottom: 1px solid #bdc3c7; padding-bottom: 4px; }
ul { margin-left: 20px; }
li { margin: 4px 0; }
code { background-color: #ecf0f1; padding: 2px 6px; border-radius: 3px; }
</style>
</head>
<body>
<h1>PDF 编辑器 帮助</h1>

<h2>基本操作</h2>
<ul>
  <li><b>打开文件：</b> 菜单 <code>文件 → 打开</code> 或工具栏按钮，支持 <code>.pdf</code> 格式。</li>
  <li><b>保存文件：</b> 菜单 <code>文件 → 保存</code>（增量保存），<code>另存为</code> 可输出新文件。</li>
  <li><b>关闭文档：</b> 菜单 <code>文件 → 关闭</code>，有未保存更改时会提示。</li>
</ul>

<h2>页面导航</h2>
<ul>
  <li>左侧 <b>页面缩略图</b> 面板，点击缩略图跳转到对应页。</li>
  <li><b>鼠标滚轮</b> 垂直滚动；<code>Ctrl+滚轮</code> 缩放。</li>
  <li>视图菜单提供：<b>放大/缩小</b>、<b>适合页面/宽度</b>、<b>实际大小</b>。</li>
</ul>

<h2>编辑内容</h2>
<ul>
  <li><b>选择工具：</b> 单击选中对象，可拖拽移动、拉伸控制点缩放、旋转控制点旋转。</li>
  <li><b>文本：</b> 工具栏切换到“文本”模式，在页面点击插入默认文本，或在属性面板编辑已有文本。</li>
  <li><b>图片：</b> 工具栏“图片”模式，或使用菜单 <code>插入 → 图片</code> 添加本地图片。</li>
  <li><b>形状：</b> 工具栏“形状”下拉选择矩形、椭圆、直线等，在画布上拖拽绘制。</li>
  <li><b>公式：</b> 工具栏“公式”或菜单 <code>插入 → 公式</code>，在对话框中输入 LaTeX 代码并预览。</li>
  <li><b>链接：</b> 工具栏“链接”模式，在页面点击并输入 URL 或目标页码。</li>
  <li><b>水印：</b> 菜单 <code>插入 → 水印</code>，可添加文字或图片水印，支持平铺和透明度。</li>
  <li><b>页眉页脚：</b> 菜单 <code>插入 → 页眉页脚</code>，可包含页码、日期等占位符。</li>
</ul>

<h2>注释与批注</h2>
<ul>
  <li>从左侧 <b>注释工具栏</b> 选择高亮、下划线、删除线、便签或自由画笔。</li>
  <li>在页面上拖拽以创建注释区域，属性可调节颜色和透明度。</li>
</ul>

<h2>表单设计</h2>
<ul>
  <li>工具栏“表单设计”提供文本框、复选框、单选按钮、下拉列表、签名域等。</li>
  <li>切换到表单设计模式后，在页面上放置对应控件。</li>
</ul>

<h2>其他功能</h2>
<ul>
  <li><b>搜索与替换：</b> 菜单 <code>编辑 → 查找与替换</code>，支持正则表达式和全字匹配。</li>
  <li><b>测量：</b> 工具栏“测量”模式，点击页面连续标记点，显示距离。</li>
  <li><b>合并/拆分：</b> 菜单 <code>工具 → 合并文档</code> 或 <code>拆分文档</code>。</li>
  <li><b>安全与权限：</b> 菜单 <code>工具 → 文档安全</code> 设置打开密码和权限。</li>
  <li><b>撤销/重做：</b> 使用 <code>Ctrl+Z</code> / <code>Ctrl+Y</code> 或编辑菜单。</li>
</ul>

<h2>快捷键参考</h2>
<ul>
  <li><code>Ctrl+N</code> - 新建文档</li>
  <li><code>Ctrl+O</code> - 打开文件</li>
  <li><code>Ctrl+S</code> - 保存</li>
  <li><code>Ctrl+Shift+S</code> - 另存为</li>
  <li><code>Ctrl+Z</code> - 撤销</li>
  <li><code>Ctrl+Y</code> - 重做</li>
  <li><code>Ctrl+F</code> - 查找与替换</li>
  <li><code>Ctrl+P</code> - 打印</li>
  <li><code>Ctrl++</code> / <code>Ctrl+-</code> - 缩放</li>
  <li><code>Ctrl+0</code> - 实际大小</li>
  <li><code>Delete</code> - 删除所选对象</li>
  <li><code>Esc</code> - 取消当前选择或退出模式</li>
</ul>

<hr>
<p>更多信息请访问项目主页（如有）或查阅用户手册。</p>
</body>
</html>
"""


class HelpBrowser(QDialog):
    """
    独立的帮助查看器对话框。
    使用静态方法 show_help 可以快速打开帮助窗口。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("帮助")
        self.resize(750, 550)

        layout = QVBoxLayout(self)

        # 文本浏览器
        self._browser = QTextBrowser()
        self._browser.setOpenExternalLinks(True)
        self._browser.setHtml(_HELP_HTML)
        layout.addWidget(self._browser)

        # 按钮栏
        button_layout = QHBoxLayout()
        self._home_btn = QPushButton("主页")
        self._home_btn.clicked.connect(self._on_home)
        button_layout.addWidget(self._home_btn)

        self._back_btn = QPushButton("后退")
        self._back_btn.clicked.connect(self._browser.backward)
        self._back_btn.setEnabled(False)
        button_layout.addWidget(self._back_btn)

        self._forward_btn = QPushButton("前进")
        self._forward_btn.clicked.connect(self._browser.forward)
        self._forward_btn.setEnabled(False)
        button_layout.addWidget(self._forward_btn)

        button_layout.addStretch()

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        button_layout.addWidget(close_btn)

        layout.addLayout(button_layout)

        # 连接导航信号以更新按钮状态
        self._browser.backwardAvailable.connect(self._back_btn.setEnabled)
        self._browser.forwardAvailable.connect(self._forward_btn.setEnabled)

    def _on_home(self):
        self._browser.setHtml(_HELP_HTML)

    # ------------------------------------------------------------------
    # 静态便捷方法
    # ------------------------------------------------------------------
    @staticmethod
    def show_help(parent=None):
        """
        显示帮助窗口（非模态）。
        """
        help_win = HelpBrowser(parent)
        help_win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        help_win.show()
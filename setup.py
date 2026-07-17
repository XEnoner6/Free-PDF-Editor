from setuptools import setup, find_packages
from pathlib import Path

# 读取 README.md 作为长描述
readme_path = Path(__file__).parent / "README.md"
long_description = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""

# 读取 requirements.txt 中的依赖列表
requirements_path = Path(__file__).parent / "requirements.txt"
install_requires = []
if requirements_path.exists():
    with open(requirements_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            # 忽略空行和注释
            if line and not line.startswith("#"):
                # 忽略 -r 等特殊选项
                if not line.startswith("-"):
                    install_requires.append(line)

setup(
    name="pdf_editor",
    version="0.1.0",
    description="一个功能丰富的 PDF 编辑器，支持文字、图片、图形、公式编辑",
    long_description=long_description,
    long_description_content_type="text/markdown",
    author="Your Name",
    author_email="your.email@example.com",
    url="https://github.com/your-username/pdf_editor",
    license="MIT",
    packages=find_packages(exclude=["tests", "tests.*", "docs"]),
    python_requires=">=3.9",
    install_requires=install_requires,
    entry_points={
        "console_scripts": [
            "pdf-editor=pdf_editor.app:main",
        ],
    },
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: End Users/Desktop",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Operating System :: OS Independent",
        "Topic :: Office/Business :: Office Suites",
        "Topic :: Multimedia :: Graphics :: Editors",
        "Topic :: Software Development :: User Interfaces",
    ],
    include_package_data=True,
    zip_safe=False,
)
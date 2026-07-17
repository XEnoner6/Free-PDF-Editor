.PHONY: help venv install dev-install lint lint-fix test test-cov run clean

# 配置
PYTHON = python3
VENV = venv
VENV_ACTIVATE = $(VENV)/bin/activate

help: ## 显示帮助信息
	@echo "可用的 make 命令:"
	@echo "  venv         创建虚拟环境"
	@echo "  install      安装项目运行依赖"
	@echo "  dev-install  安装开发依赖（含 lint 和测试工具）"
	@echo "  lint         代码静态检查（flake8 + mypy）"
	@echo "  lint-fix     自动格式化代码（isort + black）"
	@echo "  test         运行单元测试"
	@echo "  test-cov     运行测试并生成覆盖率报告"
	@echo "  run          启动 PDF 编辑器"
	@echo "  clean        清理构建产物、缓存与虚拟环境"

venv: ## 创建 Python 虚拟环境
	@$(PYTHON) -m venv $(VENV)
	@echo "虚拟环境已创建: $(VENV)/"
	@echo "使用 source $(VENV_ACTIVATE) 激活环境"

install: venv ## 安装生产依赖
	. $(VENV_ACTIVATE) && pip install --upgrade pip
	. $(VENV_ACTIVATE) && pip install -r requirements.txt

dev-install: install ## 安装开发依赖
	. $(VENV_ACTIVATE) && pip install flake8 black isort mypy pytest pytest-cov pytest-qt

lint: ## 执行代码检查
	. $(VENV_ACTIVATE) && flake8 pdf_editor tests
	. $(VENV_ACTIVATE) && mypy pdf_editor

lint-fix: ## 自动格式化代码
	. $(VENV_ACTIVATE) && isort pdf_editor tests
	. $(VENV_ACTIVATE) && black pdf_editor tests

test: ## 运行测试
	. $(VENV_ACTIVATE) && pytest tests/

test-cov: ## 运行测试并生成覆盖率报告
	. $(VENV_ACTIVATE) && pytest --cov=pdf_editor tests/ --cov-report=html --cov-report=term

run: ## 启动编辑器
	. $(VENV_ACTIVATE) && python -m pdf_editor.app

clean: ## 清理环境
	rm -rf $(VENV) build/ dist/ *.egg-info .pytest_cache .mypy_cache .coverage htmlcov
	find . -type d -name __pycache__ -exec rm -rf {} +
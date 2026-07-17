"""
OCR 引擎：从图像/页面中提取文字。
优先使用 Tesseract OCR (pytesseract)，若不可用则尝试 PaddleOCR，
若两者均未安装，则返回空结果并在日志中提示。
"""

import logging
import sys
from typing import Dict, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# 尝试导入 OCR 库
# ----------------------------------------------------------------------
TESSERACT_AVAILABLE = False
PADDLEOCR_AVAILABLE = False

# Always import PIL for type annotations (pillow is a core dependency)
try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore

try:
    import pytesseract
    TESSERACT_AVAILABLE = True
    logger.info("已加载 pytesseract OCR 引擎")
except ImportError:
    logger.debug("pytesseract 未安装")

if not TESSERACT_AVAILABLE:
    try:
        from paddleocr import PaddleOCR
        PADDLEOCR_AVAILABLE = True
        logger.info("已加载 PaddleOCR 引擎")
    except ImportError:
        logger.debug("PaddleOCR 未安装")


class OCREngine:
    """
    OCR 文字提取封装。

    可通过指定 language 和引擎参数来配置。
    支持的引擎：'tesseract' 或 'paddle'
    如果引擎未安装，将自动尝试另一个；若都不可用，返回空列表。
    """

    def __init__(self, language: str = "eng", engine: Optional[str] = None):
        """
        Args:
            language: OCR 语言代码，如 'eng', 'chi_sim', 'eng+chi_sim'。
            engine: 强制使用的引擎名，若为 None 则自动选择。
        """
        self.language = language
        self._engine_name = None
        self._engine = self._initialize_engine(engine)

    # ------------------------------------------------------------------
    # 初始化引擎
    # ------------------------------------------------------------------
    def _initialize_engine(self, engine: Optional[str] = None):
        """根据可用性和配置返回 OCR 引擎实例。"""
        if engine is not None:
            if engine.lower() == "tesseract":
                if TESSERACT_AVAILABLE:
                    self._engine_name = "tesseract"
                    return "tesseract"
                else:
                    logger.error("指定的 Tesseract 引擎不可用")
                    return None
            elif engine.lower() == "paddle":
                if PADDLEOCR_AVAILABLE:
                    self._engine_name = "paddle"
                    return PaddleOCR(use_angle_cls=True, lang=self.language)
                else:
                    logger.error("指定的 PaddleOCR 引擎不可用")
                    return None
            else:
                raise ValueError(f"不支持的引擎: {engine}")

        # 自动选择
        if TESSERACT_AVAILABLE:
            self._engine_name = "tesseract"
            return "tesseract"
        elif PADDLEOCR_AVAILABLE:
            self._engine_name = "paddle"
            return PaddleOCR(use_angle_cls=True, lang=self.language)
        else:
            logger.warning("未安装任何 OCR 引擎 (pytesseract 或 paddleocr)")
            self._engine_name = None
            return None

    @property
    def engine_name(self) -> Optional[str]:
        """返回当前使用的引擎名称。"""
        return self._engine_name

    @property
    def is_available(self) -> bool:
        return self._engine is not None

    # ------------------------------------------------------------------
    # 文字提取
    # ------------------------------------------------------------------
    def extract_text(
        self,
        image: Union[str, bytes, Image.Image],
    ) -> str:
        """
        从图像中提取纯文本字符串。

        Args:
            image: 图像路径 (str)、字节流 (bytes) 或 PIL Image 对象。

        Returns:
            提取的文本，若失败或引擎不可用则返回空字符串。
        """
        if not self.is_available:
            return ""
        if isinstance(image, (str, bytes)):
            # 转换为 PIL Image
            if not TESSERACT_AVAILABLE and self._engine_name == "tesseract":
                return ""
            try:
                if isinstance(image, str):
                    pil_img = Image.open(image)
                else:
                    import io
                    pil_img = Image.open(io.BytesIO(image))
            except Exception as e:
                logger.error("无法加载图像: %s", e)
                return ""
        else:
            pil_img = image

        if self._engine_name == "tesseract":
            return self._tesseract_extract(pil_img)
        elif self._engine_name == "paddle":
            return self._paddle_extract(pil_img)
        return ""

    def extract_text_with_positions(
        self,
        image: Union[str, bytes, Image.Image],
    ) -> List[Dict]:
        """
        从图像中提取文字及其位置信息。

        Args:
            image: 图像。

        Returns:
            列表，每项包含：
            {
                "text": str,
                "confidence": float,
                "bbox": (x0, y0, x1, y1),  # 左上和右下坐标（像素）
            }
            如果引擎不可用则返回空列表。
        """
        if not self.is_available:
            return []
        # 加载 PIL 图像（如果需要）
        if isinstance(image, (str, bytes)):
            try:
                import io
                pil_img = Image.open(image) if isinstance(image, str) else Image.open(io.BytesIO(image))
            except Exception as e:
                logger.error("加载图像失败: %s", e)
                return []
        else:
            pil_img = image

        if self._engine_name == "tesseract":
            return self._tesseract_extract_positions(pil_img)
        elif self._engine_name == "paddle":
            return self._paddle_extract_positions(pil_img)
        return []

    # ------------------------------------------------------------------
    # Tesseract 实现
    # ------------------------------------------------------------------
    def _tesseract_extract(self, pil_img: Image.Image) -> str:
        try:
            return pytesseract.image_to_string(pil_img, lang=self.language).strip()
        except Exception as e:
            logger.error("Tesseract 文字提取失败: %s", e)
            return ""

    def _tesseract_extract_positions(self, pil_img: Image.Image) -> List[Dict]:
        try:
            data = pytesseract.image_to_data(pil_img, lang=self.language, output_type=pytesseract.Output.DICT)
            results = []
            for i in range(len(data["text"])):
                text = data["text"][i].strip()
                if not text:
                    continue
                conf = int(data["conf"][i])
                if conf < 0:
                    conf = 0.0
                else:
                    conf = conf / 100.0
                x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                results.append({
                    "text": text,
                    "confidence": conf,
                    "bbox": (x, y, x + w, y + h),
                })
            return results
        except Exception as e:
            logger.error("Tesseract 位置提取失败: %s", e)
            return []

    # ------------------------------------------------------------------
    # PaddleOCR 实现
    # ------------------------------------------------------------------
    def _paddle_extract(self, pil_img: Image.Image) -> str:
        try:
            # PaddleOCR 需要 numpy 数组
            import numpy as np
            img_array = np.array(pil_img)
            result = self._engine.ocr(img_array, cls=True)
            if not result or not result[0]:
                return ""
            texts = [line[1][0] for line in result[0]]
            return "\n".join(texts)
        except Exception as e:
            logger.error("PaddleOCR 文字提取失败: %s", e)
            return ""

    def _paddle_extract_positions(self, pil_img: Image.Image) -> List[Dict]:
        try:
            import numpy as np
            img_array = np.array(pil_img)
            result = self._engine.ocr(img_array, cls=True)
            if not result or not result[0]:
                return []
            items = []
            for line in result[0]:
                # PaddleOCR 返回: [[[x1,y1],[x2,y2],[x3,y3],[x4,y4]], (text, confidence)]
                bbox_points = line[0]
                text, confidence = line[1]
                if not text.strip():
                    continue
                # 转换为 (x0, y0, x1, y1)
                xs = [p[0] for p in bbox_points]
                ys = [p[1] for p in bbox_points]
                items.append({
                    "text": text,
                    "confidence": confidence,
                    "bbox": (min(xs), min(ys), max(xs), max(ys)),
                })
            return items
        except Exception as e:
            logger.error("PaddleOCR 位置提取失败: %s", e)
            return []
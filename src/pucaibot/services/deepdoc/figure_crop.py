"""Keep figure crops inside the rendered page."""


def page_y_shift(page_number, cum_height) -> float:
    # author:AI_orion 页码从 1 计。高度表是数组，不能用真值判断，否则整份 PDF 解析直接失败
    if cum_height is None:
        return 0.0
    try:
        size = len(cum_height)
    except TypeError:
        return 0.0
    if size <= 0:
        return 0.0
    try:
        page = int(page_number)
    except (TypeError, ValueError):
        page = 1
    if page < 1:
        page = 1
    if page > size:
        page = size
    value = cum_height[page - 1]
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def is_solid_black(image) -> bool:
    # author:AI_orion 整幅发黑、几乎没有亮点的裁图没有可读内容，不保存为插图
    if image is None or not hasattr(image, "convert"):
        return True
    gray = image.convert("L")
    lo, hi = gray.getextrema()
    if hi <= 16:
        return True
    if hi <= 48 and hi - lo <= 24:
        return True
    hist = gray.histogram()
    total = 0
    dark = 0
    for level, count in enumerate(hist):
        total += count
        if level < 28:
            dark += count
    if not total:
        return True
    return dark / total >= 0.999


def clip_page_crop(image, left, top, right, bottom, zoom):
    # author:AI_orion 只保留落在页面位图内的区域。完全落在页面外时返回空，避免 PIL 用黑色填出一块图
    if image is None:
        return None
    scale = float(zoom or 1)
    if scale <= 0:
        scale = 1.0
    width, height = image.size
    x0 = int(max(0, min(width, float(left) * scale)))
    y0 = int(max(0, min(height, float(top) * scale)))
    x1 = int(max(0, min(width, float(right) * scale)))
    y1 = int(max(0, min(height, float(bottom) * scale)))
    if x1 - x0 < 32 or y1 - y0 < 32:
        return None
    return image.crop((x0, y0, x1, y1))

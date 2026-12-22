"""author:AI_orion 按页面框限制渲染倍数，避免扫描件把进程撑到 OOM。"""


def cap_zoom(longest_pt, requested, max_px: float = 2000) -> float:
    # author:AI_orion 页面框若按像素建立，固定 3 倍会把单页渲染到几百 MB
    zoom = float(requested or 1)
    if zoom <= 0:
        zoom = 1.0
    longest = float(longest_pt or 0)
    if longest <= 0:
        return zoom
    capped = min(zoom, float(max_px) / longest)
    if capped < 0.2:
        return 0.2
    return capped

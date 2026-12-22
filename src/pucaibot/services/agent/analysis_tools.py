"""只读日志分析的安全统计工具。作者：连茂森（AI）。

本模块仅依赖标准库。没有有效样本时明确返回missing=True与None，
不得用0代替未识别、未采集或无法转换的数据。
"""
from __future__ import annotations

import math
import statistics


def safe_stats(values):
    """返回有限数值的摘要；支持数值和可转换的数值文本，忽略布尔/缺失/NaN/Inf。

    p95使用排序样本上的线性插值，与均值一样只是有效样本的统计；
    discarded用于提醒调用方核对表头和解析匹配率。
    """
    numbers=[]
    discarded=0
    for value in (() if values is None else values):
        if isinstance(value, bool) or value is None:
            discarded+=1
            continue
        try:
            number=float(value)
        except (TypeError, ValueError, OverflowError):
            discarded+=1
            continue
        if not math.isfinite(number):
            discarded+=1
            continue
        numbers.append(number)
    numbers.sort()
    count=len(numbers)
    result={'count':count,'discarded':discarded,'missing':not count,
            'min':None,'max':None,'mean':None,'median':None,'p95':None}
    if not count:
        return result
    middle=count//2
    median=numbers[middle] if count%2 else numbers[middle-1]/2+numbers[middle]/2
    position=(count-1)*0.95
    low=math.floor(position);high=math.ceil(position);weight=position-low
    p95=numbers[low] if low==high else numbers[low]*(1-weight)+numbers[high]*weight
    result.update(min=numbers[0],max=numbers[-1],mean=statistics.mean(numbers),median=median,p95=p95)
    return result

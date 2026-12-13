"""不可信内容边界原语——兼容壳（r332 真身平移 ironman/untrusted.py）。

真身自本仓平移入 ironman 包（AG5 兑现：agent loop 回注面在 ironman 侧消费，
依赖方向 nexus→ironman 正位）。本壳保 nexus.untrusted 旧导入路径零断链
（现役消费=nexus/web_extract.py；r331 census 壳三保险同款配方）。
"""
from ironman.untrusted import UNTRUSTED_CONTENT_RULE, sanitize_untrusted, wrap_untrusted

__all__ = ["UNTRUSTED_CONTENT_RULE", "sanitize_untrusted", "wrap_untrusted"]
